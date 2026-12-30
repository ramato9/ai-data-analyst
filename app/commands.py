"""Clear commands typed in the chat, such as "left join orders with customers", run at once without a model.

Only a sentence that is a command from beginning to end counts. Anything else, even slightly unclear, goes to the model.
"""
from __future__ import annotations

import re

from .joins import find_table
from .workspace import DataError, Workspace

POLITE = re.compile(r"^(?:(?:please|now|ok|okay|hey|hi)\b[ ,]*|(?:can|could|would) you (?:please )?|i(?:'d like| want| would like| need)(?: you)? to |let'?s )+|(?:[ ,]*(?:please|now|thanks|thank you))+$", re.I)
DO = r"(?:(?:do|make|give me|give|run|perform|create|show me|show|i want|i need)\s+)?(?:an?\s+|the\s+)?"
KIND = re.compile(rf"^{DO}(?:(?P<how>inner|left|right|full|left semi|left anti|semi|anti|cross|as[- ]?of|self)(?: outer)? join|(?P<union>union))(?: (?:of|between|for))? ", re.I)
ANY = re.compile(r"^(?:(?:show me|show|give me|give|list|compare|count|what are|try|do) )?(?:(?:all|every) )?(?:of )?(?:the )?(?:possible |different )?(?:(?:types?|kinds?) of )?(?:joins?|join types?)(?: (?:of|between|for))? ", re.I)
KEEP = re.compile(r",? (?:and )?(?:then )?(?:save|keep|store)(?: (?:it|that|them|the results?))? (?:as|in) (?:(?:an?|the) )?(?:new )?(?:table )?(?:(?:called|named) )?", re.I)
ON = re.compile(r" (?:on|by|using|where) ", re.I)
AND = re.compile(r" (?:with|and|to|vs) |, ?", re.I)
AROUND = re.compile(r"^(?:the )?(?:tables? )?|(?: tables?)?$", re.I)
ANALYZE = re.compile(r"^(?:(?:(?:do|make|run|give me|show me|i want|i need)\s+)?(?:an?\s+|the\s+)?(?:complete|full|general|whole|entire|total)\s+analysis|analy[sz]e)"
                     r"(?:\s+(?:of|on|for|all|every|everything|my|the|this|whole|entire|complete|sql|data|database|tables?|dataset))*$", re.I)
LIST = re.compile(r"^(?:(?:show me|show|list|see|open|what are|which are)\s+)?(?:all\s+)?(?:of\s+)?(?:my|the)?\s*(?:saved queries|queries)(?: i(?: have)? saved)?$", re.I)
SAVE = re.compile(r"^(?:save|keep|store) (?:that|this|it|(?:the |that |this |my )?(?:last |latest |previous )?(?:query|result|results|answer)) as (?P<kind>an? (?:new )?table (?:called |named )?|(?:the )?(?:query )?)(?P<name>[^,;]{1,80})$", re.I)
RUN = re.compile(r"^(?:run|re-?run|open|execute) (?:my |the )?(?:saved )?(?:query |table )?(?P<name>.{1,90}?)(?: again| query)?$", re.I)
RENAME = re.compile(r"^rename (?:my |the )?(?:saved )?(?:query )?(?P<name>.{1,80}?)(?: query)? (?:to|as|into) (?P<new>.{1,80})$", re.I)
DELETE = re.compile(r"^(?:delete|remove|forget) (?:my |the )?(?:saved )?(?:query |table |result )?(?P<name>.{1,80}?)(?: query| table)?$", re.I)
RESTORE = re.compile(r"^(?:restore|undelete|recover|bring back) (?:my |the )?(?:saved )?(?:query |table |result )?(?P<name>.{1,80}?)(?: query| table)?$", re.I)


ALSO = re.compile(r"[ ,.;?!](?:and |then )*(save|keep|store) (?:that|this|it|(?:the |that |this )?(?:query|result|results)) as [^,;.?!]{1,80}[.!]?$", re.I)


def flat(name: str) -> str:
    return "".join(c for c in name.lower() if c.isalnum())


def clean(name: str | None) -> str:
    return " ".join((name or "").split()).strip("\"'“”‘’ ")


def understand(ws: Workspace, text: str) -> tuple[str, dict] | None:
    said = " ".join(text.split()).rstrip(".!? ")
    said = POLITE.sub("", POLITE.sub("", said)).strip(" ,")
    if not said or len(said) > 300:
        return None
    try:
        return _query(ws, said, text) or _join(ws, said, text)
    except DataError:  # a name that is not a table or column: the model may still know what was meant
        return None


def also_save(text: str) -> dict | None:
    """The end of "Which category earns most? Save the query as Top": smaller models often forget the second half."""
    said = " ".join(text.split())
    if not (m := ALSO.search(said)) or not (m := SAVE.match(said[m.start(1):].rstrip(".! "))):
        return None
    table = "table" in m["kind"].lower()
    return {"purpose": said[:200], "action": "save_table" if table else "save", "name": clean(m["name"])}


def _join(ws: Workspace, said: str, text: str) -> tuple[str, dict] | None:
    if ANALYZE.match(said):
        return "analyze_data", {"purpose": "Analyze every table"}
    if m := KIND.match(said):
        how = "union" if m["union"] else {"leftsemi": "semi", "leftanti": "anti"}.get(flat(m["how"]), flat(m["how"]))
    elif m := ANY.match(said):
        how = "compare"
    else:
        return None
    # Split step by step rather than with one long pattern, which could take forever on an odd sentence.
    rest, *keep = KEEP.split(said[m.end():], 1)
    rest, *on = ON.split(rest, 1)
    names = [clean(AROUND.sub("", n)) for n in AND.split(rest)]
    if names[1:] == ["itself"]:
        how, names = "self", names[:1]
    if len(names) != (1 if how == "self" else 2) or keep and not clean(keep[0]):
        return None
    pairs = [p.strip() for p in re.split(r",| and ", on[0], flags=re.I) if p.strip()] if on else []
    columns = {c["name"].lower() for t in ws.tables.values() for c in t["columns"]}
    if any(clean(side).split(".")[-1].lower() not in columns for p in pairs for side in p.split("=")):
        return None
    left, *right = (find_table(ws, n) for n in names)
    return "join_tables", {"purpose": text.strip()[:200], "left": left, "right": right[0] if right else "", "how": how, "on": pairs, "save_as": clean(keep[0]) if keep else ""}


def _query(ws: Workspace, said: str, text: str) -> tuple[str, dict] | None:
    saved = [*ws.queries, *(n for n, t in ws.tables.items() if t["derived"])]
    known = lambda name, names: next((n for n in names if flat(n) == flat(name)), "")  # noqa: E731
    do = lambda action, **k: ("manage_queries", {"purpose": text.strip()[:200], "action": action, **k})  # noqa: E731
    if LIST.match(said):
        return do("list")
    if m := SAVE.match(said):
        return do("save_table" if "table" in m["kind"].lower() else "save", name=clean(m["name"]))
    if (m := RENAME.match(said)) and (name := known(m["name"], ws.queries)):
        return do("rename", name=name, new_name=clean(m["new"]))
    for pattern, action, names in ((RUN, "run", saved), (DELETE, "delete", saved), (RESTORE, "restore", [g["name"] for g in ws.meta.get("removed", [])])):
        if (m := pattern.match(said)) and (name := known(m["name"], names)):
            return do(action, name=name)
    return None

"""Joins of every type. Matches are counted on the real data first, so nobody finds out later that rows were lost or doubled."""
from __future__ import annotations

import re

from .suggest import ID_LIKE
from .workspace import DataError, Workspace, one, quote

# type: (name shown, which rows it keeps)
TYPES = {
    "inner": ("Inner join", "only rows that match in both"),
    "left": ("Left join", "every row of {left}, with {right} filled in where it matches"),
    "right": ("Right join", "every row of {right}, with {left} filled in where it matches"),
    "full": ("Full join", "every row of both, matched where possible"),
    "semi": ("Semi join", "rows of {left} that have a match, without adding columns"),
    "anti": ("Anti join", "rows of {left} that have no match"),
    "cross": ("Cross join", "every row of {left} paired with every row of {right}"),
    "asof": ("As-of join", "each row of {left} with the latest earlier row of {right}"),
    "union": ("Union", "the rows of {right} added under the rows of {left}"),
    "self": ("Self join", "rows of {left} paired with other rows of the same table"),
}
PARENT = re.compile(r"parent|manager|boss|supervisor|reports_?to|referr|mentor|leader|replaces|previous", re.I)
MAX_LINK_TABLES = 30


def kind(col_type: str) -> str:
    t = col_type.upper()
    return "number" if re.match(r"(TINY|SMALL|BIG|HUGE|U\w*)?INT|DOUBLE|FLOAT|REAL|DECIMAL", t) else "date" if t.startswith(("DATE", "TIMESTAMP")) else "text"

# Which values each type keeps: matched in both tables, or only in one.
GROUPED = {"inner": ("both",), "semi": ("both",), "anti": ("left",), "left": ("both", "left"), "right": ("both", "right"), "full": ("both", "left", "right")}
MAX_FOUND = 100_000  # counting further than this helps nobody


def singular(name: str) -> str:
    n = name.lower()
    return n[:-3] + "y" if n.endswith("ies") else n[:-2] if n.endswith(("sses", "xes", "ches", "shes")) else n[:-1] if n.endswith("s") and not n.endswith("ss") else n


def find_table(ws: Workspace, name: str) -> str:
    wanted = re.sub(r"\W+", "_", name.strip().strip('"').lower())
    for test in (lambda t: t.lower() == wanted, lambda t: singular(t) == singular(wanted)):
        if hit := next((t for t in ws.tables if test(t)), None):
            return hit
    raise DataError(f"There is no table called {name}. Tables: {', '.join(ws.tables)}.")


def find_column(ws: Workspace, table: str, name: str) -> str | None:
    wanted = name.strip().strip('"`').lower()
    return next((c["name"] for c in ws.tables[table]["columns"] if c["name"].lower() == wanted), None)


def _type(ws: Workspace, table: str, column: str) -> str:
    return next(c["type"] for c in ws.tables[table]["columns"] if c["name"] == column)


# ---------------------------------------------------------------- how tables relate
def _candidates(ws: Workspace, a: str, b: str):
    """Column pairs that may link two tables, the most likely first."""
    out = []
    for k in ws.meta.get("keys", []):  # written down in the database itself
        if (k["table"], k["to"]) == (a, b):
            out.append((0, k["column"], k["to_column"]))
        elif (k["table"], k["to"]) == (b, a):
            out.append((0, k["to_column"], k["column"]))
    for x in ws.tables[a]["columns"]:
        for y in ws.tables[b]["columns"]:
            p, q = x["name"].lower(), y["name"].lower()
            if kind(x["type"]) != kind(y["type"]) or kind(x["type"]) == "date":
                continue
            if p == q and p not in ("id", "key", "code"):  # two tables both have an "id", but not the same one
                out.append((1 if ID_LIKE.search(p) else 3, x["name"], y["name"]))
            else:
                for one_, other, other_table in ((p, q, b), (q, p, a)):
                    s = singular(other_table)
                    if other in ("id", "key", "code", f"{s}_id", f"{s}id") and one_ in (f"{s}_id", f"{s}id", f"{s}_key", f"{s}_code", f"id_{s}", s):
                        out.append((2, x["name"], y["name"]))
    seen, best = set(), []
    for rank, x, y in sorted(out, key=lambda c: c[0]):
        if (x, y) not in seen and find_column(ws, a, x) and find_column(ws, b, y):
            seen.add((x, y))
            best.append((rank, x, y))
    return best


def links(ws: Workspace, only: tuple[str, str] | None = None) -> list[dict]:
    """How the tables connect: `many` points at `one`. Checked against the values, not just the names."""
    names = list(only) if only else [n for n, t in ws.tables.items() if not t["derived"] and t["rows"]][:MAX_LINK_TABLES]
    found = []
    with ws.reader() as con:
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                for rank, x, y in _candidates(ws, a, b)[:6]:
                    c = _count(con, a, b, [(quote(x), quote(y))])
                    if not c["inner"] or not (c["left_unique"] or c["right_unique"]):
                        continue
                    flip = c["left_unique"] and (not c["right_unique"] or _owns(ws, a, x, b, y))
                    many, col, target, to = (b, y, a, x) if flip else (a, x, b, y)
                    total, hit = (c["right"], c["right_matched"]) if flip else (c["left"], c["left_matched"])
                    empty = c["right_empty"] if flip else c["left_empty"]
                    if rank == 3 and hit < total * .5:  # the same everyday word in two tables is not a link
                        continue
                    found.append({"table": many, "column": col, "to": target, "to_column": to, "matched": hit, "rows": total, "empty": empty,
                                  "lost": total - hit - empty, "kind": "one to one" if c["left_unique"] and c["right_unique"] else "many to one"})
                    break
    return found


def _owns(ws: Workspace, a: str, x: str, b: str, y: str) -> bool:
    """Between two unique columns: whether x names a row of a, and y only points at it."""
    if any((k["table"], k["to"]) == (b, a) for k in ws.meta.get("keys", [])):
        return True
    own = lambda t, c: c.lower() in ("id", f"{singular(t)}_id", f"{singular(t)}id")  # noqa: E731
    return own(a, x) and not own(b, y)


def _count(con, a: str, b: str, keys: list[tuple[str, str]]) -> dict:
    """Rows on each side by whether they match, from one pass over each table."""
    names = [f"k{i}" for i in range(len(keys))]
    side = lambda t, i: (f"SELECT {', '.join(f'{k[i]} AS {n}' for k, n in zip(keys, names))}, count(*) AS n FROM {quote(t)} GROUP BY ALL")  # noqa: E731
    empty = lambda s: " OR ".join(f"{s}.{n} IS NULL" for n in names)  # noqa: E731
    r = one(con, f"""WITH l AS ({side(a, 0)}), r AS ({side(b, 1)})
        SELECT coalesce(sum(l.n * r.n), 0), coalesce(sum(l.n) FILTER (r.n IS NOT NULL), 0), coalesce(sum(r.n) FILTER (l.n IS NOT NULL), 0),
               coalesce(sum(l.n), 0), coalesce(sum(r.n), 0), coalesce(max(l.n) FILTER (NOT ({empty('l')})), 0), coalesce(max(r.n) FILTER (NOT ({empty('r')})), 0),
               coalesce(sum(l.n) FILTER ({empty('l')}), 0), coalesce(sum(r.n) FILTER ({empty('r')}), 0)
        FROM l FULL JOIN r ON {' AND '.join(f'l.{n} = r.{n}' for n in names)}""")
    inner, lm, rm, left, right, most_left, most_right, le, re_ = map(int, r)
    return {"inner": inner, "left_matched": lm, "right_matched": rm, "left": left, "right": right, "left_unique": most_left <= 1,
            "right_unique": most_right <= 1, "most": most_right, "left_empty": le, "right_empty": re_}


# ---------------------------------------------------------------- one join
class Join:
    def __init__(self, ws: Workspace, left: str, right: str, how: str, on: list[str], nearest: str = "", ignore_case: bool = False):
        self.ws, self.left = ws, find_table(ws, left)
        self.right = find_table(ws, right) if right.strip() else self.left
        self.how = "self" if self.left == self.right and how in ("inner", "compare") else how
        if self.how == "self":
            self.right = self.left
        self.loose = ignore_case
        self.pairs = [self._pair(p) for p in on if p.strip()]
        self.nearest = self._pair(re.sub(r"[<>]=?", "=", nearest)) if nearest.strip() else None
        self.guessed = False
        if not self.pairs and self.how not in ("cross", "union"):
            self._guess()
        if self.how == "asof":
            self._dates()
        self.counts = self._counts()

    def _pair(self, text: str) -> tuple[str, str]:
        bits = [b.strip() for b in re.split(r"==?", text)]
        x, y = bits[0], bits[1] if len(bits) > 1 else bits[0]
        name = lambda s: s.split(".")[-1]  # noqa: E731
        if self.left != self.right and "." in x and find_column(self.ws, self.right, name(x)) and re.sub(r'"', "", x.rsplit(".", 1)[0]).lower() == self.right.lower():
            x, y = y, x
        a, b = find_column(self.ws, self.left, name(x)), find_column(self.ws, self.right, name(y))
        if not (a and b):
            a, b = find_column(self.ws, self.left, name(y)), find_column(self.ws, self.right, name(x))
        if not (a and b):
            cols = lambda t: f"{t} has {', '.join(c['name'] for c in self.ws.tables[t]['columns'][:40])}"  # noqa: E731
            raise DataError(f"Can't join on {text}. {cols(self.left)}. {cols(self.right)}.")
        return a, b

    def _guess(self) -> None:
        if self.how == "self":
            cols = self.ws.tables[self.left]["columns"]
            ids = [c["name"] for c in cols if ID_LIKE.search(c["name"]) and not PARENT.search(c["name"])]
            up = next((c["name"] for c in cols if PARENT.search(c["name"])), None)
            if not up or not ids:
                raise DataError(f"Say which columns of {self.left} pair its rows, for example manager_id = employee_id, or one column that rows share.")
            self.pairs = [(up, ids[0])]
        else:
            found = links(self.ws, (self.left, self.right))
            if not found:
                raise DataError(f"No columns were found that link {self.left} and {self.right}. Say which columns match, or use a cross join or a union.")
            k = found[0]
            self.pairs = [(k["column"], k["to_column"]) if k["table"] == self.left else (k["to_column"], k["column"])]
        self.guessed = True

    def _dates(self) -> None:
        if self.nearest:
            return
        first = lambda t: next((c["name"] for c in self.ws.tables[t]["columns"] if kind(c["type"]) == "date"), None)  # noqa: E731
        a, b = first(self.left), first(self.right)
        if not (a and b):
            raise DataError("An as-of join needs a date column in both tables.")
        self.nearest = (a, b)
        self.pairs = [p for p in self.pairs if p != self.nearest]

    def _keys(self, a: str = "", b: str = "", loose: bool | None = None) -> list[tuple[str, str]]:
        out = []
        for x, y in self.pairs:
            p, q = a + quote(x), b + quote(y)
            if self.loose if loose is None else loose:
                p, q = f"lower(trim(CAST({p} AS VARCHAR)))", f"lower(trim(CAST({q} AS VARCHAR)))"
            elif kind(_type(self.ws, self.left, x)) != kind(_type(self.ws, self.right, y)):
                p, q = f"CAST({p} AS VARCHAR)", f"CAST({q} AS VARCHAR)"
            out.append((p, q))
        return out

    def _counts(self) -> dict:
        rows = lambda t: self.ws.tables[t]["rows"]  # noqa: E731
        if not self.pairs:
            return {"left": rows(self.left), "right": rows(self.right)}
        with self.ws.reader() as con:
            c = _count(con, self.left, self.right, self._keys())
            if self.how == "self":
                c["pairs"] = one(con, f"SELECT count(*) FROM {quote(self.left)} l JOIN {quote(self.left)} r ON {self._on()}")[0]
            elif not self.loose and any(kind(_type(self.ws, self.left, x)) == "text" for x, _ in self.pairs) and c["left_matched"] < c["left"]:
                c["more_if_loose"] = max(0, _count(con, self.left, self.right, self._keys(loose=True))["left_matched"] - c["left_matched"])
        return c

    def _on(self) -> str:
        tests = [f"{p} = {q}" for p, q in self._keys("l.", "r.")]
        if self.how == "self" and all(x == y for x, y in self.pairs):
            tests.append("l.rowid < r.rowid")  # each pair once, and never a row with itself
        if self.how == "asof":
            tests.append(f"l.{quote(self.nearest[0])} >= r.{quote(self.nearest[1])}")
        return " AND ".join(tests)

    def rows(self, how: str) -> int | None:
        c = self.counts
        if how == "cross":
            return c["left"] * c["right"]
        if how == "union":
            return c["left"] + c["right"]
        if how == "self":
            return c.get("pairs")
        if "inner" not in c:
            return None
        alone_l, alone_r = c["left"] - c["left_matched"], c["right"] - c["right_matched"]
        return {"inner": c["inner"], "left": c["inner"] + alone_l, "right": c["inner"] + alone_r, "full": c["inner"] + alone_l + alone_r,
                "semi": c["left_matched"], "anti": alone_l, "asof": c["left"]}[how]

    def sql(self) -> str:
        l, r = quote(self.left), quote(self.right)
        if self.how == "union":
            name = lambda t: "'" + t.replace("'", "''") + "'"  # noqa: E731
            return f"SELECT {name(self.left)} AS source_table, * FROM {l}\nUNION ALL BY NAME\nSELECT {name(self.right)} AS source_table, * FROM {r}"
        if self.how in ("semi", "anti"):
            return f"SELECT l.*\nFROM {l} l\n{self.how.upper()} JOIN {r} r ON {self._on()}"
        same = {x for x, y in self.pairs if x == y} if self.how not in ("cross", "self") else set()
        taken, cols = set(), []
        for c in self.ws.tables[self.left]["columns"]:
            q = quote(c["name"])
            cols.append(f"coalesce(l.{q}, r.{q}) AS {q}" if c["name"] in same and self.how in ("right", "full") else f"l.{q}")
            taken.add(c["name"].lower())
        for c in self.ws.tables[self.right]["columns"]:
            if c["name"] in same:
                continue
            name = f"matched_{c['name']}" if self.how == "self" else c["name"] if c["name"].lower() not in taken else f"{singular(self.right)}_{c['name']}"
            base, n = name, 2
            while name.lower() in taken:
                name, n = f"{base}_{n}", n + 1
            taken.add(name.lower())
            cols.append(f"r.{quote(c['name'])}" + ("" if name == c["name"] else f" AS {quote(name)}"))
        word = {"inner": "JOIN", "self": "JOIN", "left": "LEFT JOIN", "right": "RIGHT JOIN", "full": "FULL JOIN", "cross": "CROSS JOIN", "asof": "ASOF LEFT JOIN"}[self.how]
        return f"SELECT {', '.join(cols)}\nFROM {l} l\n{word} {r} r" + ("" if self.how == "cross" else f" ON {self._on()}")

    # ---------- in words ----------
    def keys_text(self) -> str:
        return " and ".join(x if x == y else f"{self.left}.{x} = {self.right}.{y}" for x, y in self.pairs)

    def options(self) -> list[dict]:
        """Every type of join that fits these tables, with the rows it would give."""
        dates = all(any(kind(c["type"]) == "date" for c in self.ws.tables[t]["columns"]) for t in (self.left, self.right))
        types = [t for t in TYPES if t != "self" and (t != "asof" or dates)] if self.left != self.right else ["self"]
        return [{"how": t, "name": TYPES[t][0], "rows": self.rows(t), "keeps": TYPES[t][1].format(left=self.left, right=self.right)}
                for t in types if self.rows(t) is not None]

    def notes(self) -> list[str]:
        """What someone should know before trusting this join."""
        c, out = self.counts, []
        if "inner" not in c or self.how in ("cross", "union"):
            return out
        if self.how != "self":
            alone = c["left"] - c["left_matched"]
            text = f"{c['left_matched']:,} of {c['left']:,} rows in {self.left} have a match in {self.right}."
            if alone and self.how in ("inner", "semi", "right", "compare"):
                text += f" An inner join would drop the other {alone:,}." if self.how == "compare" else f" The other {alone:,} are left out."
            out.append(text)
            if c.get("left_empty"):
                out.append(f"{c['left_empty']:,} {'row' if c['left_empty'] == 1 else 'rows'} in {self.left} {'has' if c['left_empty'] == 1 else 'have'} no value to match on.")
            if (unused := c["right"] - c["right_matched"]) and self.how not in ("semi", "anti"):
                out.append(f"{unused:,} of {c['right']:,} rows in {self.right} {'is' if unused == 1 else 'are'} not used by any row of {self.left}.")
            if c.get("more_if_loose"):
                out.append(f"{c['more_if_loose']:,} more would match if capitals and extra spaces were ignored.")
        if not c["right_unique"] and self.how in ("inner", "left", "right", "full", "compare"):
            out.append(f"Careful: one row of {self.left} can match up to {c['most']:,} rows of {self.right}, so its values repeat. "
                       f"Don't add up {self.left} columns after this join.")
        return out

    # ---------- looking inside ----------
    def look(self, search: str = "", show: str = "", limit: int = 50) -> dict:
        """Where the rows meet: one line per value that is matched on, with how many rows each table has for it.
        Types without such a value (cross, as-of, union, self) give their rows. `search` looks through every column of both tables."""
        limit, search = min(max(limit, 1), 500), " ".join(search.split())[:100]
        return self._groups(search, show, limit) if self.how in GROUPED else self._plain(search, limit)

    def _plain(self, search: str, limit: int) -> dict:
        sql = f"SELECT * FROM (\n{self.sql()}\n) t"
        if search and self.how == "cross":
            return self._crossed(search, limit)
        if search:
            columns = self.ws.query(sql, 1)["columns"]
            sql += f" WHERE {_has('t', columns, search)}"
        found = self.ws.query(sql, limit)
        total = self.rows(self.how) if not search else self.ws.query(f"SELECT count(*) FROM (SELECT 1 FROM ({sql}) LIMIT {MAX_FOUND + 1})", 1)["rows"][0][0]
        return {"columns": found["columns"], "rows": found["rows"], "total": min(total, MAX_FOUND) if search else total, "more": bool(search) and total > MAX_FOUND}

    def _crossed(self, search: str, limit: int) -> dict:
        """Every pair where either row has the text. Each table is searched once, not once per pair, which could be billions."""
        hits, sizes = [], [self.ws.tables[t]["rows"] for t in (self.left, self.right)]
        for t in (self.left, self.right):
            test = _has("t", [c["name"] for c in self.ws.tables[t]["columns"]], search)
            hits.append((test, self.ws.query(f"SELECT count(*) FROM {quote(t)} t WHERE {test}", 1)["rows"][0][0]))
        total = hits[0][1] * sizes[1] + hits[1][1] * sizes[0] - hits[0][1] * hits[1][1]
        at = 0 if hits[0][1] else 1  # pairs of the side that has it; the count covers both
        name = quote((self.left, self.right)[at])
        parts = self.sql().split("\nFROM ")[0]
        sides = [f"(SELECT * FROM {name} t WHERE {hits[at][0]} LIMIT {limit + 1})" if i == at else f"(SELECT * FROM {quote(t)} LIMIT {limit + 1})" for i, t in enumerate((self.left, self.right))]
        found = self.ws.query(f"{parts}\nFROM {sides[0]} l\nCROSS JOIN {sides[1]} r", limit)
        return {"columns": found["columns"], "rows": found["rows"], "total": total, "more": False}

    def _groups(self, search: str, show: str, limit: int) -> dict:
        names = [f"k{i}" for i in range(len(self.pairs))]
        keys = self._keys("t.", "t.")

        def side(table: str, at: int) -> str:
            columns = [c["name"] for c in self.ws.tables[table]["columns"]]
            told = next((c for c in columns if re.search(r"name|title|label", c, re.I) and c not in [p[at] for p in self.pairs]), None)
            return (f"SELECT {', '.join(f'{k[at]} AS {n}' for k, n in zip(keys, names))}, count(*) AS n, "
                    f"{f'CASE WHEN count(DISTINCT t.{quote(told)}) = 1 THEN CAST(min(t.{quote(told)}) AS VARCHAR) END' if told else 'NULL'} AS told, "
                    f"{f'bool_or({_has(chr(116), columns, search)})' if search else 'true'} AS hit FROM {quote(table)} t GROUP BY {', '.join(str(i + 1) for i in range(len(names)))}")
        state = "CASE WHEN l.n IS NULL THEN 'right' WHEN r.n IS NULL THEN 'left' ELSE 'both' END"
        gives = {"semi": "l.n", "anti": "l.n"}.get(self.how, "coalesce(l.n, 1) * coalesce(r.n, 1)")
        base = f"""WITH l AS ({side(self.left, 0)}), r AS ({side(self.right, 1)}), g AS (
            SELECT {state} AS state, {', '.join(f'{_shown(f"coalesce(l.{n}, r.{n})")} AS {n}' for n in names)}, {', '.join(f'coalesce(l.{n}, r.{n}) AS o{n}' for n in names)},
                   coalesce(l.n, 0) AS ln, coalesce(r.n, 0) AS rn, {gives} AS gives, l.told AS ltold, r.told AS rtold
            FROM l FULL JOIN r ON {' AND '.join(f'l.{n} = r.{n}' for n in names)}
            WHERE (coalesce(l.hit, false) OR coalesce(r.hit, false)) AND {state} IN ({', '.join(f"'{s}'" for s in GROUPED[self.how])}))"""
        states = {s: {"values": v, "rows": int(n)} for s, v, n in self.ws.query(f"{base} SELECT state, count(*), CAST(sum(gives) AS BIGINT) FROM g GROUP BY 1", 5)["rows"]}
        only = f"WHERE state = '{show}'" if show in GROUPED[self.how] else ""
        rows = self.ws.query(f"{base} SELECT state, {', '.join(names)}, ln, rn, CAST(gives AS BIGINT), ltold, rtold FROM g {only} ORDER BY {', '.join('o' + n for n in names)}, state", limit)
        k = len(names)
        return {"states": {s: states.get(s, {"values": 0, "rows": 0}) for s in GROUPED[self.how]},
                "groups": [{"state": r[0], "key": r[1:k + 1], "left": r[k + 1], "right": r[k + 2], "rows": r[k + 3], "about": next((t for t in r[k + 4:] if t), "")} for r in rows["rows"]],
                "total": states.get(show, {"values": 0})["values"] if only else sum(s["values"] for s in states.values())}

    def one(self, key: list, state: str) -> dict:
        """The rows of both tables behind one value."""
        if len(key) != len(self.pairs):
            raise DataError("That match is not in this join.")

        def rows(table: str, at: int) -> dict:
            tests = [f"{_shown(k[at])} = {_text(v)}" if v is not None else f"{k[at]} IS NULL" for k, v in zip(self._keys("t.", "t."), key)]
            r = self.ws.query(f"SELECT * FROM {quote(table)} t WHERE {' AND '.join(tests)}", 50)
            return {"table": table, "columns": r["columns"], "rows": r["rows"], "more": r["truncated"]}
        return {"sides": [rows(t, i) for i, (t, s) in enumerate(((self.left, "left"), (self.right, "right"))) if state in ("both", s)]}


def _shown(sql: str) -> str:
    """A value as text. A column of whole numbers with gaps can be stored as decimals, but 10.0 is 10."""
    return f"regexp_replace(CAST({sql} AS VARCHAR), '^(-?[0-9]+)[.]0$', '\\1')"


def _text(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _has(alias: str, columns: list[str], search: str) -> str:
    """Any of the columns contains the text, in capitals or not."""
    return f"contains(lower(concat_ws(chr(31), {', '.join(f'CAST({alias}.{quote(c)} AS VARCHAR)' for c in columns)})), {_text(search.lower())})"

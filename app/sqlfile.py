"""Opens .sql files: dumps from MySQL, PostgreSQL, SQL Server and SQLite.

The script is never run. Only its CREATE TABLE and INSERT ... VALUES (or COPY) parts are read, and the rows go into an
empty SQLite file that is allowed to do nothing but take rows.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .workspace import DataError, quote

IDENT = r'(?:"(?:[^"]|"")+"|`[^`]+`|\[[^\]]+\]|[^\W\d][\w$]*)'
NAME = rf"(?:{IDENT}\s*\.\s*)*{IDENT}"
CREATE = re.compile(rf"CREATE\s+(?:(?:GLOBAL|LOCAL|TEMP|TEMPORARY|UNLOGGED)\s+)*TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({NAME})\s*\(", re.I)
INSERT = re.compile(rf"(?:INSERT|REPLACE)\s+(?:(?:IGNORE|LOW_PRIORITY|DELAYED|OR\s+\w+)\s+)*(?:INTO\s+)?({NAME})\s*(\([^()]*\))?\s*(?:OVERRIDING\s+\w+\s+VALUE\s*)?(VALUES?\b.*)", re.I | re.S)
COPY = re.compile(rf"COPY\s+({NAME})\s*(\([^()]*\))?\s+FROM\s+stdin", re.I)
FOREIGN = re.compile(rf"FOREIGN\s+KEY\s*(?:{IDENT}\s*)?\(\s*({IDENT})\s*\)\s*REFERENCES\s+({NAME})\s*\(\s*({IDENT})\s*\)", re.I)
INLINE = re.compile(rf"\bREFERENCES\s+({NAME})\s*\(\s*({IDENT})\s*\)", re.I)
ALTER = re.compile(rf"ALTER\s+TABLE\s+(?:ONLY\s+)?({NAME})\s", re.I)
NOT_A_COLUMN = re.compile(r"(PRIMARY|UNIQUE|KEY|INDEX|CONSTRAINT|FOREIGN|CHECK|FULLTEXT|SPATIAL|EXCLUDE|LIKE|PERIOD)\b", re.I)
STARTS = r"(?:INSERT|REPLACE\s+INTO|CREATE|ALTER|DROP|COPY)\b|GO[ \t]*$"


def bare(name: str) -> str:
    """The last part of schema.table, without its quotes."""
    last = re.findall(IDENT, name)[-1]
    return last[1:-1].replace('""', '"') if last[0] in '"`[' else last


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):  # SQL Server Management Studio saves UTF-16
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def is_mysql(text: str) -> bool:
    return bool(re.search(r"MySQL dump|MariaDB dump|phpMyAdmin|\bENGINE\s*=|^\s*(?:CREATE TABLE|INSERT INTO)[^\n(]*`", text[:200_000], re.I | re.M))


def statements(text: str, mysql: bool):
    """Statements one by one, without comments, and with strings in the one style SQLite reads."""
    hash_ = r"|#[^\n]*" if mysql else ""
    string = r"'(?:[^'\\]|''|\\.)*+'" if mysql else r"'(?:[^']|'')*+'"
    token = re.compile(rf"(?P<skip>--[^\n]*|/\*.*?\*/{hash_})|(?P<dollar>\$(\w*)\$.*?\$\3\$)|(?P<esc>\bE'(?:[^'\\]|''|\\.)*+')|(?P<str>{string})"
                       rf"|(?P<id>\"[^\"]*\"|`[^`]*`|\[[A-Za-z_][^\]\n]*\])|(?P<open>\()|(?P<close>\))|(?P<end>;)|(?P<line>\n(?=\s*(?:{STARTS})))", re.S | re.I | re.M)
    parts, at, depth, pos = [], 0, 0, 0
    while m := token.search(text, pos):
        parts.append(text[at:m.start()])
        pos = at = m.end()
        what = m.lastgroup if m.lastgroup else "dollar"
        if m["skip"] is not None:
            parts.append(" ")
        elif m["dollar"] is not None:
            parts.append("''")
        elif m["esc"] or (m["str"] and mysql):
            parts.append(unescape(m["esc"][1:] if m["esc"] else m["str"]))
        elif what in ("str", "id"):
            parts.append(m[0])
        elif what in ("open", "close"):
            depth = max(0, depth + (1 if what == "open" else -1))
            parts.append(m[0])
        elif what == "end" or depth == 0:
            done = "".join(parts).strip()
            parts, depth = [], 0
            if what == "end" and (c := COPY.match(done)):  # rows follow as plain lines, up to \.
                start = text.find("\n", pos) + 1
                stop = text.find("\n\\.", start - 1)
                stop = len(text) if stop < 0 else stop
                yield done, text[start:max(start, stop)]
                pos = at = min(len(text), stop + 3)
            elif done:
                yield done, None
        else:
            parts.append("\n")
    if done := "".join([*parts, text[at:]]).strip():
        yield done, None


def unescape(s: str) -> str:
    if "\\" not in s:
        return s
    chars = {"n": "\n", "t": "\t", "r": "\r", "0": "", "'": "''", "b": "", "Z": ""}
    return re.sub(r"\\(.)", lambda m: chars.get(m[1], m[1]), s, flags=re.S)


def pieces(body: str) -> list[str]:
    """What stands between the commas that are not inside brackets or quotes."""
    out, depth, start = [], 0, 0
    for m in re.finditer(r"'(?:[^']|'')*'|\"[^\"]*\"|`[^`]*`|\[[^\]]*\]|[(),]", body):
        c = m[0]
        if c == "(":
            depth += 1
        elif c == ")":
            if not depth:
                return [*out, body[start:m.start()].strip()]
            depth -= 1
        elif c == "," and not depth:
            out.append(body[start:m.start()].strip())
            start = m.end()
    return [*out, body[start:].strip()]


def affinity(kind: str) -> str:
    k = kind.lower().lstrip()
    if re.match(r"bool|tinyint\s*\(\s*1\s*\)|\[?bit\b(?!\s*\()", k):
        return "BOOLEAN"
    if re.match(r"\[?\w*(int|serial)\b|\[?int\d|\[?integer", k):
        return "INTEGER"
    if re.match(r"\[?(real|double|float)", k):
        return "REAL"
    return "NUMERIC" if re.match(r"\[?(decimal|numeric|number|money|smallmoney|dec\b|fixed)", k) else "TEXT"


def to_sqlite(source: Path, target: Path) -> tuple[set[str], list[tuple]]:
    """Fill `target` with the tables of a script. Returns the tables that miss some rows, and the links written in it."""
    text = read_text(source)
    text = text.replace("\r\n", "\n")
    mysql = is_mysql(text)
    tables: dict[str, dict[str, str]] = {}
    keys: dict[str, list] = {}
    rows, short, waiting = 0, set(), []
    db = sqlite3.connect(target)
    allowed = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_SELECT, sqlite3.SQLITE_TRANSACTION}

    def create(name: str, columns: dict[str, str]) -> None:
        db.set_authorizer(None)
        db.execute(f"CREATE TABLE {quote(name)} ({', '.join(f'{quote(c)} {t}' for c, t in columns.items())})")
        db.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)
        tables[name] = columns

    def known(raw: str, columns: str | None) -> str | None:
        name = bare(raw)
        hit = next((t for t in tables if t.lower() == name.lower()), None)
        if not hit and columns:  # a script with rows only
            create(name, {bare(c): "NUMERIC" for c in pieces(columns[1:-1])})
            hit = name
        return hit

    try:
        for sql, lines in statements(text, mysql):
            if lines is not None:
                m = COPY.match(sql)
                if not (name := known(m[1], m[2])):
                    continue
                cols = [bare(c) for c in pieces(m[2][1:-1])] if m[2] else list(tables[name])
                flags = [tables[name].get(c) == "BOOLEAN" for c in cols]
                back = {"n": "\n", "t": "\t", "r": "\r"}

                def value(v, flag):
                    if v == "\\N":
                        return None
                    if flag:
                        return {"t": 1, "f": 0}.get(v, v)
                    return re.sub(r"\\(.)", lambda e: back.get(e[1], e[1]), v) if "\\" in v else v
                data = [[value(v, f) for v, f in zip(row, flags)] for line in lines.split("\n") if len(row := line.rstrip("\r").split("\t")) == len(cols)]
                db.executemany(f"INSERT INTO {quote(name)} ({', '.join(map(quote, cols))}) VALUES ({', '.join('?' * len(cols))})", data)
                rows += len(data)
            elif m := CREATE.match(sql):
                name, columns = bare(m[1]), {}
                if any(t.lower() == name.lower() for t in tables):
                    continue
                for item in pieces(sql[m.end():]):
                    if NOT_A_COLUMN.match(item):
                        keys.setdefault(name, []).extend((bare(f[1]), bare(f[2]), bare(f[3])) for f in FOREIGN.finditer(item))
                    elif c := re.match(rf"({IDENT})\s*(.*)", item, re.S):
                        columns[bare(c[1])] = affinity(c[2])
                        if ref := INLINE.search(c[2]):
                            keys.setdefault(name, []).append((bare(c[1]), bare(ref[1]), bare(ref[2])))
                if columns:
                    create(name, columns)
            elif m := INSERT.match(sql):
                if not (name := known(m[1], m[2])):
                    short.add(bare(m[1]))
                    continue
                values = re.sub(r"\bCAST\s*\(\s*N?('(?:[^']|'')*'|-?[\d.]+)\s+AS\s+\w+(?:\s*\([\d\s,]*\))?\s*\)", r"\1", m[3], flags=re.I) if "CAST" in m[3].upper() else m[3]
                values = re.sub(r"(?<=[\s(,])(?:N|_binary\s+|_utf8(?:mb4)?\s+)(?=')", "", values)
                values = re.sub(r"::[a-z_ ]+(?:\(\d+(?:,\s*\d+)?\))?(\[\])?(?=\s*[,)])", "", values)
                values = re.sub(r"\bON\s+(?:CONFLICT|DUPLICATE)\b[^']*$", "", re.sub(r"^VALUE\b", "VALUES", values, flags=re.I), flags=re.I)
                cols = f"({', '.join(quote(bare(c)) for c in pieces(m[2][1:-1]))})" if m[2] else ""
                try:
                    rows += db.execute(f"INSERT INTO {quote(name)} {cols} {values}").rowcount
                except (sqlite3.Error, sqlite3.Warning):
                    short.add(name)
            elif (m := ALTER.match(sql)) and (f := FOREIGN.search(sql)):
                waiting.append((bare(m[1]), bare(f[1]), bare(f[2]), bare(f[3])))
        db.commit()
        db.set_authorizer(None)
        if not rows:
            raise DataError("This SQL file has no rows to read. It needs CREATE TABLE and INSERT statements, like a database export.")
    finally:
        db.close()
    return short, [*waiting, *((t, *k) for t, ks in keys.items() for k in ks)]

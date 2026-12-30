"""Workspaces: one folder per dataset, holding a DuckDB file, metadata and the chat.

Every source (CSV, Excel, SQLite, Postgres...) is copied into the workspace's own
DuckDB file. The original is never written to, and all questions run on one dialect.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import math
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlparse

import duckdb
import pandas as pd

from . import public

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / ("website" if public.on() else "workspaces")

MAX_UPLOAD_BYTES = 300 * 1024 * 1024
MAX_IMPORT_ROWS = 1_000_000  # per table, when copying from a live database
MAX_IMPORT_TABLES = 60
MAX_SAVED_ROWS = 2_000_000  # a cross join can be endless
MAX_QUERIES = 100
QUERY_TIMEOUT = 30.0
FILE_TYPES = {
    ".csv", ".tsv", ".txt", ".xlsx", ".xls", ".parquet", ".json", ".jsonl", ".ndjson",
    ".db", ".sqlite", ".sqlite3", ".duckdb", ".sql",
    ".pbix", ".pbit", ".twbx", ".tdsx", ".twb", ".tds", ".hyper",
}


class DataError(Exception):
    """A problem worth showing to the user (or the model) as is."""


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def clean_name(raw: str, taken: set[str], fallback: str = "table") -> str:
    name = re.sub(r"\W+", "_", raw.strip().lower()).strip("_") or fallback
    if name[0].isdigit():
        name = "t_" + name
    base, n = name[:56], 2
    name = base
    while name in taken:
        name = f"{base}_{n}"
        n += 1
    return name


def one(con, sql: str) -> tuple:
    """First row of a result, read to the end so the connection is free again."""
    return con.execute(sql).fetchall()[0]


def json_value(v):
    """Turn a database value into something JSON can carry without losing meaning."""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v if abs(v) < 2**53 else str(v)
    if isinstance(v, decimal.Decimal):
        v = float(v)
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0) and v.tzinfo is None:
            return v.date().isoformat()
        return v.isoformat(sep=" ")
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return v.hex()[:64]
    if isinstance(v, (list, tuple, dict)):
        return json.dumps(v, default=str)
    return str(v)


def write_json(path: Path, value) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    for wait in (.02, .05, .1, .2, .4, None):  # on Windows a virus scanner or a reader can hold the file for a moment
        try:
            return tmp.replace(path)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


class Workspace:
    def __init__(self, folder: Path):
        self.folder = folder
        self.id = folder.name
        self.db = folder / "data.duckdb"
        # One user of the database file at a time: DuckDB does not allow a writer
        # next to readers in other processes, and the Python tool is another process.
        self.lock = threading.RLock()
        self.board_lock = threading.Lock()
        self.busy = False
        self.meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))

    # ---------- metadata and chat ----------
    def save(self) -> None:
        write_json(self.folder / "meta.json", self.meta)

    @property
    def tables(self) -> dict:
        return self.meta["tables"]

    def chat(self) -> list[dict]:
        path = self.folder / "chat.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def save_chat(self, turns: list[dict]) -> None:
        write_json(self.folder / "chat.json", turns)

    def board(self) -> list[dict]:
        path = self.folder / "dashboard.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def save_board(self, cards: list[dict]) -> None:
        write_json(self.folder / "dashboard.json", cards)

    def summary(self) -> dict:
        return {
            "id": self.id,
            "name": self.meta["name"],
            "created": self.meta["created"],
            "tables": len([t for t in self.tables.values() if not t["derived"]]),
            "rows": sum(t["rows"] for t in self.tables.values() if not t["derived"]),
        }

    # ---------- connections ----------
    @contextmanager
    def writer(self, sealed: bool = False):
        """`sealed` cuts it off from files and the network, for SQL that a model wrote."""
        with self.lock:
            con = duckdb.connect(str(self.db), config={**({"enable_external_access": "false", "lock_configuration": "true"} if sealed else {}),
                                                       **(public.DATABASE if public.on() else {})})
            try:
                yield con
            finally:
                con.close()

    @contextmanager
    def reader(self):
        """Read-only, and cut off from the file system and network."""
        with self.lock:
            con = duckdb.connect(
                str(self.db),
                read_only=True,
                config={"enable_external_access": "false", "lock_configuration": "true", **(public.DATABASE if public.on() else {})},
            )
            try:
                yield con
            finally:
                con.close()

    # ---------- querying ----------
    @staticmethod
    def one_select(sql: str):
        try:
            statements = duckdb.extract_statements(sql)
        except duckdb.Error as e:
            raise DataError(str(e)) from None
        if len(statements) != 1:
            raise DataError("Send exactly one SQL statement.")
        if statements[0].type != duckdb.StatementType.SELECT:
            raise DataError("Only read-only SELECT queries are allowed.")
        return statements[0]

    @staticmethod
    @contextmanager
    def watched(con, cancel: threading.Event | None = None, timeout: float = QUERY_TIMEOUT):
        """Whatever runs inside ends when the user stops it or it takes too long."""
        finished = threading.Event()
        why: list[str] = []

        def watch():
            deadline = time.monotonic() + timeout
            while not finished.wait(0.05):
                if cancel and cancel.is_set():
                    why.append("Stopped.")
                elif time.monotonic() > deadline:
                    why.append(f"The query took longer than {timeout:g} seconds and was stopped.")
                if why:
                    con.interrupt()
                    return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            yield
        except duckdb.Error as e:
            raise DataError(why[0] if why else str(e)) from None
        finally:
            finished.set()
            watcher.join()

    def query(self, sql: str, limit: int = 200, cancel: threading.Event | None = None,
              timeout: float = QUERY_TIMEOUT) -> dict:
        statement = self.one_select(sql)
        with self.reader() as con:
            started = time.perf_counter()
            with self.watched(con, cancel, timeout):
                cur = con.execute(statement)
                columns = [d[0] for d in cur.description]
                types = [str(d[1]) for d in cur.description]
                rows = cur.fetchmany(limit + 1)
        return {
            "columns": columns,
            "types": types,
            "rows": [[json_value(v) for v in r] for r in rows[:limit]],
            "truncated": len(rows) > limit,
            "ms": round((time.perf_counter() - started) * 1000),
        }

    # ---------- adding data ----------
    def _register(self, con, name: str, source: str, *, derived=False, partial=False) -> None:
        columns = [
            {"name": r[0], "type": r[1]}
            for r in con.execute(f"DESCRIBE {quote(name)}").fetchall()
        ]
        rows = one(con, f"SELECT count(*) FROM {quote(name)}")[0]
        self.tables[name] = {
            "source": source, "rows": rows, "columns": columns, "derived": derived,
            "partial": partial, "profile": profile_table(con, name, columns),
        }

    def add_file(self, path: Path, original: str) -> list[str]:
        ext = Path(original).suffix.lower()
        if ext not in FILE_TYPES:
            raise DataError(f"{ext or 'This file type'} is not supported. Use CSV, Excel, Power BI, Tableau, Parquet, JSON, SQL, SQLite or DuckDB.")
        if public.on() and ext in public.BLOCKED_FILES:
            raise DataError(f"{ext} files can only be opened when you run the app on your own computer. Use CSV, Excel, JSON, Parquet or SQLite here.")
        stem = Path(original).stem
        with self.writer() as con:
            before = set(self.tables)
            created: list[str] = []
            try:
                if ext in (".csv", ".tsv", ".txt"):
                    created = [self._load_csv(con, path, stem)]
                elif ext in (".xlsx", ".xls"):
                    created = self._load_excel(con, path, stem)
                elif ext == ".parquet":
                    created = [self._load_scan(con, "read_parquet", path, stem)]
                elif ext in (".json", ".jsonl", ".ndjson"):
                    created = [self._load_scan(con, "read_json_auto", path, stem)]
                elif ext == ".duckdb":
                    con.execute(f"ATTACH '{sql_path(path)}' AS src (READ_ONLY)")
                    created = self._copy_attached(con)
                elif ext in (".pbix", ".pbit"):
                    created = self._load_power_bi(con, path, original)
                elif ext in (".twbx", ".tdsx", ".twb", ".tds", ".hyper"):
                    created = self._load_tableau(con, path, original)
                elif ext == ".sql":
                    created = self._load_sql(con, path, original)
                else:
                    created = self._load_sqlite(con, path, original)
                for name in created:
                    if name not in self.tables:
                        self._register(con, name, original)
            except DataError:
                raise
            except Exception as e:
                for name in set(created) - before:
                    con.execute(f"DROP TABLE IF EXISTS {quote(name)}")
                first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
                raise DataError(f"Could not read {original}: {first[:300]}") from e
        self.save()
        return created

    def _taken(self, con) -> set[str]:
        return {r[0] for r in con.execute("SELECT table_name FROM duckdb_tables() WHERE database_name = current_database()").fetchall()}

    def _load_scan(self, con, fn: str, path: Path, stem: str, options: str = "") -> str:
        name = clean_name(stem, self._taken(con))
        con.execute(f"CREATE TABLE {quote(name)} AS SELECT * FROM {fn}('{sql_path(path)}'{options})")
        return name

    def _load_csv(self, con, path: Path, stem: str) -> str:
        try:
            name = self._load_scan(con, "read_csv", path, stem, ", sample_size=-1")
        except duckdb.Error:
            # Most often a non-UTF-8 export or ragged rows; pandas is more forgiving.
            name = clean_name(stem, self._taken(con))
            frame = None
            for encoding in ("utf-8-sig", "cp1252"):
                try:
                    frame = pd.read_csv(path, encoding=encoding, sep=None, engine="python")
                    break
                except UnicodeDecodeError:
                    continue
            if frame is None:
                raise DataError("The text encoding of this file could not be recognised.")
            self._frame_to_table(con, frame, name)
        self._fix_decimal_commas(con, name)
        return name

    def _fix_decimal_commas(self, con, name: str) -> None:
        """Turn text columns such as '1.234,50' into numbers.

        '1,234' alone could be a thousands separator, so a column is only converted
        when every value fits and at least one can only be a decimal comma.
        """
        t = quote(name)
        for col, kind, *_ in con.execute(f"DESCRIBE {t}").fetchall():
            if kind != "VARCHAR":
                continue
            c = quote(col)
            total, fits, certain = one(con, f"""
                SELECT count({c}),
                       count(*) FILTER (regexp_full_match(trim({c}), '-?(\\d+|\\d{{1,3}}(\\.\\d{{3}})+)(,\\d+)?')),
                       count(*) FILTER (regexp_full_match(trim({c}), '-?[\\d.]+,(\\d{{1,2}}|\\d{{4,}})'))
                FROM {t}""")
            if total and total == fits and certain:
                con.execute(f"ALTER TABLE {t} ALTER {c} TYPE DOUBLE USING "
                            f"CAST(replace(replace(trim({c}), '.', ''), ',', '.') AS DOUBLE)")

    def _frame_to_table(self, con, frame: pd.DataFrame, name: str) -> None:
        taken: set[str] = set()
        names = []
        for i, col in enumerate(frame.columns):
            label = str(col).strip() or f"column_{i + 1}"
            unique, n = label, 2
            while unique.lower() in taken:
                unique, n = f"{label}_{n}", n + 1
            taken.add(unique.lower())
            names.append(unique)
        frame = frame.copy()
        frame.columns = names
        for col in frame.columns:  # mixed-type columns cannot be stored as they are
            if frame[col].dtype == object:
                kinds = {type(v) for v in frame[col].dropna()}
                if len(kinds) > 1:
                    frame[col] = frame[col].map(lambda v: None if pd.isna(v) else str(v))
        con.register("_incoming", frame)
        try:
            con.execute(f"CREATE TABLE {quote(name)} AS SELECT * FROM _incoming")
        finally:
            con.unregister("_incoming")

    def _load_excel(self, con, path: Path, stem: str) -> list[str]:
        with pd.ExcelFile(path, engine="calamine") as book:
            sheets = {s: self._read_sheet(book, s) for s in book.sheet_names}
        sheets = {k: v for k, v in sheets.items() if len(v) and len(v.columns)}
        if not sheets:
            raise DataError("This workbook has no rows.")
        created = []
        for sheet, frame in sheets.items():
            label = stem if len(sheets) == 1 else f"{stem}_{sheet}"
            name = clean_name(label, self._taken(con))
            self._frame_to_table(con, frame, name)
            created.append(name)
        return created

    @staticmethod
    def _read_sheet(book: pd.ExcelFile, sheet: str) -> pd.DataFrame:
        """Reports often start with a title or notes. The header is the first well-filled row."""
        top = pd.read_excel(book, sheet_name=sheet, header=None, nrows=25)
        filled = top.notna().sum(axis=1)
        header = int((filled >= max(filled.max() * 0.6, 1)).idxmax()) if len(top) else 0
        frame = pd.read_excel(book, sheet_name=sheet, header=header).dropna(how="all")
        empty = [c for c in frame.columns if str(c).startswith("Unnamed:") and frame[c].isna().all()]
        return frame.drop(columns=empty)

    def _load_power_bi(self, con, path: Path, original: str) -> list[str]:
        from .bi_import import read_power_bi
        frames, formulas = read_power_bi(path)
        if not frames:
            raise DataError("This Power BI file has no tables.")
        created = []
        for table, frame in frames.items():
            name = clean_name(table, self._taken(con))
            self._frame_to_table(con, frame.head(MAX_IMPORT_ROWS), name)
            self._register(con, name, original, partial=len(frame) > MAX_IMPORT_ROWS)
            created.append(name)
        self._keep_formulas(original, "DAX measure", formulas)
        return created

    def _load_tableau(self, con, path: Path, original: str) -> list[str]:
        from .bi_import import read_hyper, unpack_tableau
        created: list[str] = []
        with tempfile.TemporaryDirectory(dir=self.folder, ignore_cleanup_errors=True) as tmp:
            files, formulas = ([path], []) if path.suffix == ".hyper" else unpack_tableau(path, Path(tmp))
            # A workbook often packs both the extract and the file it was made from.
            extracts = [f for f in files if f.suffix.lower() == ".hyper"]
            for file in extracts or files:
                stem = Path(original).stem if file == path else file.stem
                ext = file.suffix.lower()
                if ext == ".hyper":
                    for table, parquet in read_hyper(file, Path(tmp)).items():
                        created.append(self._load_scan(con, "read_parquet", parquet, stem if table == file.stem else table))
                        self._register(con, created[-1], original,
                                       partial=one(con, f"SELECT count(*) FROM {quote(created[-1])}")[0] >= MAX_IMPORT_ROWS)
                elif ext in (".xlsx", ".xls"):
                    created += self._load_excel(con, file, stem)
                elif ext == ".json":
                    created.append(self._load_scan(con, "read_json_auto", file, stem))
                else:
                    created.append(self._load_csv(con, file, stem))
        if not created:
            raise DataError("This Tableau file has no tables.")
        self._keep_formulas(original, "Tableau field", formulas)
        return created

    def _keep_formulas(self, source: str, kind: str, formulas: list[dict]) -> None:
        """Business definitions such as 'Margin'. The model is told about them."""
        kept = [f for f in self.meta.get("formulas", []) if f["source"] != source]
        self.meta["formulas"] = kept + [{**f, "kind": kind, "source": source} for f in formulas]

    def _load_sql(self, con, path: Path, original: str) -> list[str]:
        from .sqlfile import to_sqlite
        with tempfile.TemporaryDirectory(dir=self.folder, ignore_cleanup_errors=True) as tmp:
            short, keys = to_sqlite(path, Path(tmp) / "script.db")
            return self._load_sqlite(con, Path(tmp) / "script.db", original, short, keys)

    def _load_sqlite(self, con, path: Path, original: str, short: set[str] = frozenset(), keys: list[tuple] = ()) -> list[str]:
        src = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            names = [r[0] for r in src.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            if not names:
                raise DataError("This database has no tables.")
            created, renamed, keys = [], {}, list(keys)
            for table in names[:MAX_IMPORT_TABLES]:
                frame = pd.read_sql_query(f"SELECT * FROM {quote(table)} LIMIT {MAX_IMPORT_ROWS + 1}", src)
                partial = len(frame) > MAX_IMPORT_ROWS or table in short
                name = clean_name(table, self._taken(con))
                self._frame_to_table(con, frame.head(MAX_IMPORT_ROWS), name)
                self._parse_iso_dates(con, name)
                self._declared_types(con, name, {r[1]: r[2].upper() for r in src.execute(f"PRAGMA table_info({quote(table)})")})
                self._register(con, name, original, partial=partial)
                created.append(name)
                renamed[table.lower()] = name
                keys += [(table, r[3], r[2], r[4] or r[3]) for r in src.execute(f"PRAGMA foreign_key_list({quote(table)})")]
            self.meta["keys"] = self.meta.get("keys", []) + [
                {"table": renamed[a.lower()], "column": c, "to": renamed[b.lower()], "to_column": d}
                for a, c, b, d in keys if a.lower() in renamed and b.lower() in renamed]
            return created
        finally:
            src.close()

    def _declared_types(self, con, name: str, declared: dict[str, str]) -> None:
        """Whole numbers with gaps arrive as decimals, and yes/no as 0 and 1. The database says what they were."""
        for col, kind, *_ in con.execute(f"DESCRIBE {quote(name)}").fetchall():
            c, was = quote(col), declared.get(col, "")
            if kind == "DOUBLE" and "INT" in was:
                want, wrong = "BIGINT", f"{c} <> floor({c}) OR abs({c}) > 9e15"
            elif was.startswith("BOOL") and kind in ("BIGINT", "DOUBLE"):
                want, wrong = "BOOLEAN", f"{c} NOT IN (0, 1)"
            elif kind == '"NULL"':  # an empty column has no type of its own
                want, wrong = "BIGINT" if "INT" in was else "VARCHAR", "false"
            else:
                continue
            if one(con, f"SELECT count({c}), count(*) FILTER ({wrong}) FROM {quote(name)}")[1] == 0:
                con.execute(f"ALTER TABLE {quote(name)} ALTER {c} TYPE {want}")

    def _parse_iso_dates(self, con, name: str) -> None:
        """SQLite has no date type, so ISO dates arrive as text."""
        t = quote(name)
        for col, kind, *_ in con.execute(f"DESCRIBE {t}").fetchall():
            if kind != "VARCHAR":
                continue
            c = quote(col)
            total, ok = one(con, 
                f"SELECT count({c}), count(*) FILTER (regexp_matches({c}, '^\\d{{4}}-\\d{{2}}-\\d{{2}}') "
                f"AND TRY_CAST({c} AS TIMESTAMP) IS NOT NULL) FROM {t}")
            if total and total == ok:
                con.execute(f"ALTER TABLE {t} ALTER {c} TYPE TIMESTAMP USING CAST({c} AS TIMESTAMP)")

    def _copy_attached(self, con, label: str | None = None) -> list[str]:
        """Copy every table of the attached database `src` into the workspace."""
        found = con.execute(
            "SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = 'src' AND NOT internal "
            "UNION SELECT schema_name, view_name FROM duckdb_views() WHERE database_name = 'src' AND NOT internal "
            "AND schema_name NOT IN ('information_schema', 'pg_catalog') ORDER BY 1, 2").fetchall()
        if not found:
            raise DataError("Connected, but this database has no tables you can read.")
        created = []
        for schema, table in found[:MAX_IMPORT_TABLES]:
            name = clean_name(table, self._taken(con))
            source = f"src.{quote(schema)}.{quote(table)}"
            con.execute(f"CREATE TABLE {quote(name)} AS SELECT * FROM {source} LIMIT {MAX_IMPORT_ROWS}")
            partial = one(con, 
                f"SELECT count(*) FROM (SELECT 1 FROM {source} LIMIT {MAX_IMPORT_ROWS + 1})")[0] > MAX_IMPORT_ROWS
            if label:
                self._register(con, name, label, partial=partial)
            created.append(name)
        con.execute("DETACH src")
        return created

    def add_database(self, url: str) -> list[str]:
        """Copy tables from Postgres or MySQL. The address is used once and not stored."""
        parts = urlparse(url.strip())
        scheme = parts.scheme.lower().split("+")[0]
        kind = {"postgres": "postgres", "postgresql": "postgres", "mysql": "mysql", "mariadb": "mysql"}.get(scheme)
        if not kind or not parts.hostname:
            raise DataError("Use an address like postgresql://user:password@host:5432/database or mysql://user:password@host:3306/database.")
        database = unquote(parts.path.lstrip("/"))
        fields = {
            "host": parts.hostname, "port": parts.port or (5432 if kind == "postgres" else 3306),
            "user": unquote(parts.username or ""), "password": unquote(parts.password or ""),
            ("dbname" if kind == "postgres" else "database"): database,
        }
        if kind == "postgres":
            fields["connect_timeout"] = 10
            if "sslmode=" in parts.query:
                fields["sslmode"] = parts.query.split("sslmode=")[1].split("&")[0]
        def esc(v):
            return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"
        dsn = " ".join(f"{k}={esc(v)}" for k, v in fields.items() if v != "")
        label = f"{kind}: {parts.hostname}/{database}"
        with self.writer() as con:
            try:
                con.execute(f"INSTALL {kind}; LOAD {kind};")
                con.execute(f"ATTACH '{dsn.replace(chr(39), chr(39) * 2)}' AS src (TYPE {kind}, READ_ONLY)")
                created = self._copy_attached(con, label)
            except duckdb.Error as e:
                text = str(e)
                for secret in (parts.password, fields["password"]):
                    if secret:
                        text = text.replace(secret, "•••")
                raise DataError(f"Could not connect: {text.strip().splitlines()[-1][:300]}") from None
        self.save()
        return created

    def add_derived(self, name: str, parquet: Path) -> str:
        """Store a table produced by the Python tool so SQL and charts can use it."""
        with self.writer() as con:
            name = clean_name(name, {n for n, t in self.tables.items() if not t["derived"]}, "result")
            con.execute(f"CREATE OR REPLACE TABLE {quote(name)} AS SELECT * FROM read_parquet('{sql_path(parquet)}')")
            self._register(con, name, "Created by the analyst", derived=True)
        self.save()
        return name

    # ---------- results and queries kept by name ----------
    def save_result(self, name: str, sql: str, cancel: threading.Event | None = None, source: str = "Created by the analyst") -> str:
        """Keep the rows of a query as a table of its own. The tables it reads are not changed."""
        self.one_select(sql)
        name = clean_name(name, {n for n, t in self.tables.items() if not (t["derived"] and t.get("sql"))}, "result")  # only over what can come back
        sql = sql.strip().rstrip(";")
        with self.writer(sealed=True) as con:
            with self.watched(con, cancel):
                con.execute("BEGIN")
                con.execute(f"CREATE TABLE new_result_ AS SELECT * FROM (\n{sql}\n) LIMIT {MAX_SAVED_ROWS + 1}")
                rows = one(con, "SELECT count(*) FROM new_result_")[0]
                if rows > MAX_SAVED_ROWS:
                    con.execute("ROLLBACK")
                    raise DataError(f"That gives more than {MAX_SAVED_ROWS:,} rows, which is too many to save. Filter or group it first.")
                con.execute(f"DROP TABLE IF EXISTS {quote(name)}")
                con.execute(f"ALTER TABLE new_result_ RENAME TO {quote(name)}")
                con.execute("COMMIT")
            self._remember(name)
            self._register(con, name, source, derived=True)
        if not re.search(rf"\b{re.escape(name)}\b", sql, re.I):  # one that reads itself can't be made again
            self.tables[name]["sql"] = sql
        self.save()
        return name

    def _remember(self, name: str) -> None:
        """What a removed or replaced query or result was, so it can come back."""
        gone = self.meta.setdefault("removed", [])
        if q := self.queries.get(name):
            gone.append({"name": name, "query": q})
        elif self.tables.get(name, {}).get("sql"):
            gone.append({"name": name, "table": self.tables[name]["sql"]})
        del gone[:-20]

    @property
    def queries(self) -> dict:
        return self.meta.setdefault("queries", {})

    def save_query(self, name: str, sql: str, purpose: str = "") -> str:
        name = " ".join(name.split())[:80]
        if not name:
            raise DataError("Give the query a name.")
        self.query(sql, 1)  # only one that works is worth keeping
        name = next((n for n in self.queries if n.lower() == name.lower()), name)
        if name not in self.queries and len(self.queries) >= MAX_QUERIES:
            raise DataError(f"You can keep up to {MAX_QUERIES} queries. Delete one first.")
        self._remember(name)
        self.queries[name] = {"sql": sql.strip().rstrip(";"), "purpose": purpose[:200], "created": time.time()}
        self.save()
        return name

    def forget(self, name: str) -> str:
        """Remove a saved query or result. Tables with the user's own data are never removed this way."""
        if name in self.queries:
            self._remember(name)
            del self.queries[name]
            self.save()
            return "query"
        table = self.tables.get(name)
        if table and table["derived"] and table.get("sql"):
            self._remember(name)
            self.drop_table(name)
            return "table"
        if table:
            raise DataError(f"{name} can only be removed by hand, because it can't be brought back: click it in the sidebar, then Remove table.")
        raise DataError(f"There is no saved query or result called {name}.")

    def bring_back(self, name: str) -> str:
        gone = self.meta.get("removed", [])
        item = next((g for g in reversed(gone) if not name or g["name"].lower() == name.lower()), None)
        if not item:
            raise DataError("There is nothing with that name to bring back.")
        gone.remove(item)
        if "query" in item:
            self._remember(item["name"])
            self.queries[item["name"]] = item["query"]
            self.save()
            return item["name"]
        return self.save_result(item["name"], item["table"])

    def _remake(self) -> None:
        """Saved results follow the tables they were made from. One that no longer works keeps its old rows."""
        for name in [n for n, t in self.tables.items() if t.get("sql")]:
            try:
                self.save_result(name, self.tables[name]["sql"], source=self.tables[name]["source"])
                self.meta["removed"].pop()  # a refresh is not something to undo
            except DataError:
                continue
        self.save()

    def replace_table(self, name: str, path: Path, original: str) -> None:
        """Swap in newer data under the same name, so saved charts keep working."""
        if name not in self.tables or self.tables[name]["derived"]:
            raise DataError("That table does not exist.")
        need = {c["name"] for c in self.tables[name]["columns"]}
        with self.lock:
            created = self.add_file(path, original)
            missing = {n: need - {c["name"] for c in self.tables[n]["columns"]} for n in created}
            fits = [n for n in created if not missing[n]]
            for n in created:
                if len(fits) != 1 or n != fits[0]:
                    self.drop_table(n)
            if len(fits) > 1:
                raise DataError(f"{original} has {len(fits)} tables that could replace {name}. Use a file with one table.")
            if not fits:
                gone = sorted(min(missing.values(), key=len))
                raise DataError(f"{original} can't replace {name}: it has no column {', '.join(gone[:5])}. Nothing was changed.")
            with self.writer() as con:
                con.execute("BEGIN")
                con.execute(f"DROP TABLE {quote(name)}")
                con.execute(f"ALTER TABLE {quote(fits[0])} RENAME TO {quote(name)}")
                con.execute("COMMIT")
            self.tables[name] = self.tables.pop(fits[0])
            self.meta["keys"] = [k for k in self.meta.get("keys", []) if k["table"] in self.tables and k["to"] in self.tables]
            self.save()
            self._remake()

    def drop_table(self, name: str) -> None:
        if name not in self.tables:
            raise DataError("That table does not exist.")
        with self.writer() as con:
            con.execute(f"DROP TABLE IF EXISTS {quote(name)}")
        del self.tables[name]
        sources = {t["source"] for t in self.tables.values()}
        self.meta["formulas"] = [f for f in self.meta.get("formulas", []) if f["source"] in sources]
        self.save()


def sql_path(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "''")


def profile_table(con, name: str, columns: list[dict]) -> dict:
    """Per-column facts, computed once at import: shown in the UI and given to the model."""
    t, out = quote(name), {}
    total = one(con, f"SELECT count(*) FROM {t}")[0]
    for col in columns:
        c = quote(col["name"])
        kind = col["type"].upper()
        info: dict = {}
        nulls, distinct = one(con, f"SELECT count(*) - count({c}), approx_count_distinct({c}) FROM {t}")
        info["nulls"], info["distinct"] = nulls, min(distinct, total)
        if re.match(r"(TINY|SMALL|BIG|HUGE|U\w*)?INT|DOUBLE|FLOAT|REAL|DECIMAL", kind):
            info["role"] = "number"
            lo, hi, avg = one(con, f"SELECT min({c}), max({c}), avg({c}) FROM {t}")
            info.update(min=json_value(lo), max=json_value(hi), mean=json_value(avg))
        elif kind.startswith(("DATE", "TIMESTAMP")):
            info["role"] = "date"
            lo, hi = one(con, f"SELECT min({c}), max({c}) FROM {t}")
            info.update(min=json_value(lo), max=json_value(hi))
        elif kind == "BOOLEAN":
            info["role"] = "category"
        else:
            info["role"] = "category" if distinct <= 60 or distinct < total * 0.05 else "text"
        if info["role"] in ("category", "text"):
            top = con.execute(
                f"SELECT CAST({c} AS VARCHAR), count(*) FROM {t} WHERE {c} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 8").fetchall()
            info["top"] = [[v[:60], n] for v, n in top]
        out[col["name"]] = info
    return out


class Store:
    def __init__(self, folder: Path = DATA_DIR):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._items: dict[str, Workspace] = {}
        self._lock = threading.Lock()

    def create(self, name: str) -> Workspace:
        if public.on():
            self._make_room()
        folder = self.folder / uuid.uuid4().hex[:12]
        folder.mkdir()
        write_json(folder / "meta.json", {
            "name": name.strip()[:80] or "Untitled", "created": time.time(), "tables": {}, "sample": False,
            **({"owner": public.owner()} if public.on() else {})})
        duckdb.connect(str(folder / "data.duckdb")).close()
        return self.get(folder.name)

    def get(self, wid: str) -> Workspace:
        if not re.fullmatch(r"[0-9a-f]{12}", wid) or not (self.folder / wid / "meta.json").exists():
            raise KeyError(wid)
        with self._lock:
            if wid not in self._items:
                self._items[wid] = Workspace(self.folder / wid)
            ws = self._items[wid]
        if not public.owns(ws.meta):  # the same answer as for one that never existed
            raise KeyError(wid)
        return ws

    def _make_room(self) -> None:
        """On a website: old datasets go, and nobody can fill the disk."""
        mine = total = 0
        for path in self.folder.glob("*/meta.json"):
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if "owner" not in meta:
                continue
            if meta["created"] < time.time() - public.KEEP_HOURS * 3600:
                with self._lock:
                    self._items.pop(path.parent.name, None)
                shutil.rmtree(path.parent, ignore_errors=True)
                continue
            total += 1
            mine += meta["owner"] == public.owner()
        if mine >= public.MAX_DATASETS:
            raise DataError(f"You can have {public.MAX_DATASETS} datasets here. Delete one first.")
        if total >= public.MAX_ALL_DATASETS:
            raise DataError("The site is full right now. Try again later.")

    def list(self) -> list[dict]:
        found = []
        for p in self.folder.glob("*/meta.json"):
            try:
                found.append(self.get(p.parent.name))
            except KeyError:  # someone else's
                continue
        items = [w.summary() for w in found if not w.meta.get("draft")]  # drafts are files being transformed
        return sorted(items, key=lambda i: -i["created"])

    def delete(self, wid: str) -> None:
        ws = self.get(wid)
        with ws.lock:
            shutil.rmtree(ws.folder)
            self._items.pop(wid, None)

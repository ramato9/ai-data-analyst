import sqlite3
import threading
import time

import duckdb
import pandas as pd
import pytest

from app.workspace import DataError


def add(ws, tmp_path, name, content):
    p = tmp_path / ("src_" + name)
    p.write_bytes(content) if isinstance(content, bytes) else p.write_text(content, encoding="utf-8")
    return ws.add_file(p, name)




def types(ws, t):
    return {c["name"]: c["type"] for c in ws.tables[t]["columns"]}


def test_csv(empty, tmp_path):
    assert add(empty, tmp_path, "My Sales 2024.csv", "day,amount,who\n2024-01-01,10.5,Ann\n2024-01-02,,Bob\n") == ["my_sales_2024"]
    assert types(empty, "my_sales_2024") == {"day": "DATE", "amount": "DOUBLE", "who": "VARCHAR"}
    assert empty.tables["my_sales_2024"]["profile"]["amount"]["nulls"] == 1


def test_european_csv(empty, tmp_path):
    add(empty, tmp_path, "vendite.csv", "data;importo;codice\n31/01/2024;1.234,50;1,234\n28/02/2024;99,9;5,678\n")
    r = empty.query('SELECT sum(importo), max(data) FROM vendite')
    assert r["rows"][0][0] == pytest.approx(1334.4) and r["rows"][0][1] == "2024-02-28"


def test_ambiguous_commas_stay_text(empty, tmp_path):
    add(empty, tmp_path, "a.csv", 'x;y\n1,234;a\n5,678;b\n')
    assert empty.tables["a"]["columns"][0]["type"] == "VARCHAR"


def test_latin1_csv(empty, tmp_path):
    add(empty, tmp_path, "citta.csv", "città,n\nForlì,3\n".encode("cp1252"))
    assert empty.query("FROM citta")["rows"] == [["Forlì", 3]]


def test_excel_sheets_and_mixed_columns(empty, tmp_path):
    p = tmp_path / "book.xlsx"
    with pd.ExcelWriter(p) as w:
        pd.DataFrame({"a": [1, "x", None], "a ": [1, 2, 3]}).to_excel(w, sheet_name="One", index=False)
        pd.DataFrame({"b": [1.5]}).to_excel(w, sheet_name="Two", index=False)
    assert empty.add_file(p, "book.xlsx") == ["book_one", "book_two"]


def test_json_parquet_duckdb(empty, tmp_path):
    add(empty, tmp_path, "j.json", '[{"a":1,"b":{"c":2}},{"a":3,"b":null}]')
    pq = tmp_path / "p.parquet"
    duckdb.execute(f"COPY (SELECT 1 AS q) TO '{pq.as_posix()}' (FORMAT parquet)")
    empty.add_file(pq, "p.parquet")
    db = tmp_path / "o.duckdb"
    con = duckdb.connect(str(db)); con.execute("CREATE TABLE inner_t AS SELECT 7 AS z"); con.close()
    empty.add_file(db, "o.duckdb")
    assert set(empty.tables) == {"j", "p", "inner_t"}


def test_sqlite_dates(empty, tmp_path):
    p = tmp_path / "s.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE sales (d TEXT, v REAL)"); con.executemany("INSERT INTO sales VALUES (?,?)", [("2024-01-05", 1), ("2024-02-05", 2)])
    con.commit(); con.close()
    empty.add_file(p, "s.db")
    assert types(empty, "sales")["d"] == "TIMESTAMP"


def test_bad_files_leave_nothing_behind(empty, tmp_path):
    for name, content in [("x.exe", b"hi"), ("bad.parquet", b"nope"), ("bad.xlsx", b"nope"), ("bad.db", b"nope" * 300)]:
        with pytest.raises(DataError):
            add(empty, tmp_path, name, content)
    assert empty.tables == {}


def test_same_name_twice(empty, tmp_path):
    for _ in range(2):
        add(empty, tmp_path, "t.csv", "a,b\n1,2\n")
    assert list(empty.tables) == ["t", "t_2"]


@pytest.mark.parametrize("sql", [
    "DROP TABLE orders", "DELETE FROM orders", "SELECT 1; SELECT 2", "COPY orders TO 'x.csv'",
    "SELECT * FROM read_csv('C:/Windows/win.ini')", "SELECT * FROM read_text('/etc/passwd')",
    "ATTACH 'x.db'", "SET enable_external_access=true", "INSTALL httpfs", "CREATE TABLE x AS SELECT 1", "", "nonsense",
])
def test_sql_cannot_write_or_read_files(ws, sql):
    with pytest.raises(DataError):
        ws.query(sql)
    assert ws.query("SELECT count(*) FROM orders")["rows"] == [[7200]]


SLOW = "SELECT sum(a.i * b.i) FROM range(1000000000) a(i), range(100000) b(i)"


def test_query_timeout_and_stop(ws):
    with pytest.raises(DataError, match="longer than"):
        ws.query(SLOW, timeout=0.5)
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    began = time.time()
    with pytest.raises(DataError, match="Stopped"):
        ws.query(SLOW, cancel=stop)
    assert time.time() - began < 5


def test_connection_error_hides_password(empty):
    with pytest.raises(DataError) as e:
        empty.add_database("postgresql://me:s3cret-pw@127.0.0.1:1/db")
    assert "s3cret" not in str(e.value)
    with pytest.raises(DataError):
        empty.add_database("ftp://x/y")


def test_ids_cannot_escape_folder(store):
    for bad in ("..", "../../x", "abc", "0" * 12):
        with pytest.raises(KeyError):
            store.get(bad)


def test_excel_title_rows_are_skipped(empty, tmp_path):
    p = tmp_path / "report.xlsx"
    pd.DataFrame([["Sales report 2025", None, None], [None, None, None], ["city", "units", "price"],
                  ["Rome", 3, 1.5], ["Milan", 4, 2.5]]).to_excel(p, header=False, index=False)
    assert empty.add_file(p, "report.xlsx") == ["report"]
    assert empty.query("SELECT city, units * price AS v FROM report ORDER BY 1")["rows"] == [["Milan", 10.0], ["Rome", 4.5]]


def test_old_xls(empty):
    from pathlib import Path
    assert empty.add_file(Path(__file__).with_name("old.xls"), "old.xls") == ["old"]
    assert empty.query("SELECT sum(sales) FROM old")["rows"] == [[460.5]]


def test_replace_table(empty, tmp_path):
    def csv(text):
        p = tmp_path / "f.csv"
        p.write_text(text)
        return p
    empty.add_file(csv("city,sales\nRome,1\n"), "a.csv")
    empty.replace_table("a", csv("city,sales,extra\nRome,5,x\nMilan,6,y\n"), "new.csv")
    assert list(empty.tables) == ["a"] and empty.tables["a"]["rows"] == 2
    with pytest.raises(DataError, match="no column .*sales"):
        empty.replace_table("a", csv("city\nRome\n"), "bad.csv")
    assert list(empty.tables) == ["a"] and empty.query("SELECT sum(sales) FROM a")["rows"] == [[11]]

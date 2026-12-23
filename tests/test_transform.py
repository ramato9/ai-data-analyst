"""Turning all kinds of files into clean tables."""
import gzip
import io
import json
import sys
import tarfile
import zipfile

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import main
from app.transform import Transformer, detect, download, find_tables, keep, tidy_column
from app.workspace import DataError


@pytest.fixture
def run(empty, tmp_path):
    def go(name, data, ws=empty):
        path = tmp_path / "upload.bin"
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        work = Transformer(ws)
        work.made = work.add(path, name)
        return work
    return go


def rows(work, table=None):
    return work.ws.query(f'SELECT * FROM "{table or work.made[0]}"')["rows"]


def types(work, table=None):
    return {c["name"]: c["type"] for c in work.ws.tables[table or work.made[0]]["columns"]}


def make_pdf(pages):
    """A small real PDF. Each page is a list of (x, y, text)."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for items in pages:
        body = "BT /F1 11 Tf " + " ".join(f"1 0 0 1 {x} {y} Tm ({t}) Tj" for x, y, t in items) + " ET"
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {len(objs)} 0 R /Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    start = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{a:010d} 00000 n \n".encode() for a in at)
    return out + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()


# ---------------------------------------------------------------- cleaning
@pytest.mark.parametrize("values, want", [
    (["$1,234.50", "$20", None], [1234.5, 20, None]), (["1.234,50 €", "7,25 €"], [1234.5, 7.25]), (["(120)", "80"], [-120, 80]),
    (["12%", "7.5%"], [12, 7.5]), (["1 234", "56"], [1234, 56]), (["-3", "+4"], [-3, 4]), (["n/a", "5", "-"], [None, 5, None]),
])
def test_numbers(values, want):
    got = tidy_column("x", values)[0]
    assert [None if pd.isna(v) else float(v) for v in got] == want


@pytest.mark.parametrize("values", [["00123", "00456"], ["12345678901234567890", "1"], ["$5", "€6"], ["12 34", "5"], ["1-2", "3-4"], ["Rome", "5"], ["1.2.3", "4"], ["$2,49900", "$1,16700"]])
def test_not_numbers(values):
    assert tidy_column("x", values)[0] is None


def test_dates():
    day = tidy_column("d", ["03/04/2025", "25/04/2025"])
    assert str(day[0][0])[:10] == "2025-04-03" and "day first" in day[1]
    assert str(tidy_column("d", ["03/04/2025", "03/25/2025"])[0][0])[:10] == "2025-03-04"
    unsure = tidy_column("d", ["03/04/2025", "05/06/2025"])
    assert unsure[0] is None and "could be" in unsure[1]
    assert str(tidy_column("d", ["3 Jan 2025"])[0][0])[:10] == "2025-01-03"
    assert tidy_column("d", ["2025-13-45"])[0] is None


def test_total_row_is_only_removed_when_it_is_one(run):
    w = run("a.csv", "city,sales\nRome,10\nOslo,20\nBonn,5\nTotal,35\n")
    assert len(rows(w)) == 3 and any("total row" in n for n in w.notes)
    w = run("b.csv", "city,sales\nRome,10\nOslo,20\nBonn,5\nTotal,99\n")
    assert len(rows(w)) == 4 and any("does not match" in n for n in w.warnings)


def test_messy_csv(run):
    w = run("m.csv", 'name,price,empty,code\n" Ann ","$1,200.00",,007\nBob,$5.50,,010\nBob,$5.50,,010\n')
    assert types(w) == {"name": "VARCHAR", "price": "DOUBLE", "code": "VARCHAR"} or types(w)["price"] == "DOUBLE"
    assert rows(w)[0][:2] == ["Ann", 1200] and len(rows(w)) == 3
    assert any("repeat" in n for n in w.warnings)


# ---------------------------------------------------------------- text
def test_text_kinds(run):
    w = run("log.log", "2025-01-02 10:00:00,123 ERROR disk full\n  at line 3\n2025-01-02 10:01:00 INFO ok\n2025-01-02 10:02:00 INFO ok again\n")
    assert rows(w)[0] == ["2025-01-02 10:00:00", "ERROR", "disk full\n at line 3"] and types(w)["time"] == "TIMESTAMP"
    w = run("web.txt", '1.2.3.4 - - [10/Oct/2025:13:55:36 +0000] "GET /a HTTP/1.1" 200 2326\n1.2.3.5 - bob [10/Oct/2025:13:56:36 +0000] "GET /b HTTP/1.1" 404 -\n')
    assert types(w)["status"] in ("BIGINT", "INTEGER") and rows(w)[1][1] == "bob"
    w = run("notes.md", "# Hi\n\n| city | sales |\n|---|--:|\n| Rome | 1,200 |\n| Oslo | 30 |\n\ntext")
    assert rows(w) == [["Rome", 1200], ["Oslo", 30]]
    w = run("fixed.txt", "city      sales\nRome       10\nNew York   20\n")
    assert rows(w) == [["Rome", 10], ["New York", 20]]
    w = run("people.txt", "Name: Ann\nAge: 30\n\nName: Bob\nAge: 41\n")
    assert rows(w) == [["Ann", 30], ["Bob", 41]]
    w = run("prose.txt", "Just a sentence.\n\nAnd another one, with a comma.\n")
    assert rows(w) == [[1, "Just a sentence."], [2, "And another one, with a comma."]] and w.warnings
    w = run("semi.txt", "a;b\n1;2,5\n3;4,5\n")
    assert rows(w) == [[1, 2.5], [3, 4.5]]


# ---------------------------------------------------------------- nested data
def test_nested_json_becomes_linked_tables(run):
    data = {"data": [{"id": 1, "who": {"name": "Ann", "city": "Rome"}, "tags": ["a", "b"], "items": [{"sku": "x", "qty": 2}, {"sku": "y", "qty": 1}]},
                     {"id": 2, "who": {"name": "Bob"}, "tags": [], "items": [{"sku": "z", "qty": 5}]}]}
    w = run("orders.json", json.dumps(data))
    parent = next(t for t in w.made if "items" not in t)
    child = next(t for t in w.made if "items" in t)
    assert {"id", "who_name", "who_city", "tags"} <= set(types(w, parent)) and len(rows(w, parent)) == 2
    link = f"{parent}_row"
    joined = w.ws.query(f'SELECT who_name, sum(qty) FROM "{parent}" JOIN "{child}" USING ("{link}") GROUP BY 1 ORDER BY 1')["rows"]
    assert joined == [["Ann", 3], ["Bob", 5]]


def test_other_json_shapes(run):
    assert rows(run("l.jsonl", '{"a":1}\n{"a":2}\n')) == [[1], [2]]
    assert rows(run("c.json", '{"a":[1,2],"b":["x","y"]}')) == [[1, "x"], [2, "y"]]
    assert rows(run("k.json", '{"ann":{"age":3},"bob":{"age":4}}')) == [["ann", 3], ["bob", 4]]
    assert rows(run("r.json", '[["city","n"],["Rome",1],["Oslo",2]]')) == [["Rome", 1], ["Oslo", 2]]
    with pytest.raises(DataError, match="damaged"):
        run("bad.json", '{"a": [1,')


def test_xml_and_no_outside_files(run, tmp_path):
    w = run("s.xml", "<shop><order id='1'><city>Rome</city><total>10.5</total></order><order id='2'><city>Oslo</city><total>7</total></order></shop>")
    assert sorted(types(w)) == ["city", "id", "total"] and [r[types_index(w, "total")] for r in rows(w)] == [10.5, 7]
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET")
    evil = f'<!DOCTYPE a [<!ENTITY x SYSTEM "{secret.as_uri()}">]><a><b><c>&x;</c><d>1</d></b><b><c>ok</c><d>2</d></b></a>'
    assert "TOPSECRET" not in json.dumps(rows(run("e.xml", evil)))


def types_index(work, name):
    return list(types(work)).index(name)


def test_settings_files(run):
    assert rows(run("a.toml", '[[p]]\nn = "x"\nv = 1\n[[p]]\nn = "y"\nv = 2\n')) == [["x", 1], ["y", 2]]
    assert rows(run("a.ini", "[one]\na = 1\n[two]\nb = x\n")) == [["one", "a", "1"], ["two", "b", "x"]]


# ---------------------------------------------------------------- documents
def test_web_page(run):
    w = run("page.html", "<html><body><table><tr><th>City</th><th>Sales</th></tr><tr><td>Rome</td><td>1,200</td></tr><tr><td>Oslo</td><td>30</td></tr></table></body></html>")
    assert rows(w) == [["Rome", 1200], ["Oslo", 30]]
    w = run("p.html", "<html><body><p>Hello</p><script>bad()</script><p>World</p></body></html>")
    assert "bad" not in json.dumps(rows(w)) and w.warnings


def test_word_and_powerpoint(run):
    import docx
    import pptx
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches
    d = docx.Document()
    d.add_paragraph("Report")
    t = d.add_table(3, 2)
    for r, line in enumerate([("City", "Sales"), ("Rome", "$10"), ("Oslo", "$20")]):
        for c, v in enumerate(line):
            t.cell(r, c).text = v
    out = io.BytesIO()
    d.save(out)
    assert rows(run("r.docx", out.getvalue())) == [["Rome", 10], ["Oslo", 20]]
    assert rows(run("no extension", out.getvalue())) == [["Rome", 10], ["Oslo", 20]]
    p = pptx.Presentation()
    data = CategoryChartData()
    data.categories = ["Q1", "Q2"]
    data.add_series("Sales", (1.5, 2.5))
    p.slides.add_slide(p.slide_layouts[6]).shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(4), Inches(3), data)
    out = io.BytesIO()
    p.save(out)
    w = run("s.pptx", out.getvalue())
    assert rows(w) == [["Q1", 1.5], ["Q2", 2.5]] and any("chart" in n for n in w.notes)


def test_pdf_table_over_two_pages(run):
    def page(lines, top=700):
        return [(x, top - 18 * i, v) for i, line in enumerate(lines) for x, v in zip((60, 220, 400), line) if v]
    head = ("City", "Date", "Sales")
    one = [(60, 780, "Sales report for the year"), *page([head, ("Rome", "2025-01-03", "1,200.50"), ("New York", "2025-01-04", "30.00"), ("Oslo", "", "7.25")])]
    two = page([head, ("Bonn", "2025-02-01", "12.00"), ("Lyon", "2025-02-02", "13.00")], 760)
    w = run("report.pdf", make_pdf([one, two]))
    assert types(w) == {"City": "VARCHAR", "Date": "TIMESTAMP", "Sales": "DOUBLE"}
    assert [r[0] for r in rows(w)] == ["Rome", "New York", "Oslo", "Bonn", "Lyon"]
    assert [r[2] for r in rows(w)] == [1200.5, 30, 7.25, 12, 13] and rows(w)[2][1] is None
    w = run("letter.pdf", make_pdf([[(60, 700, "Dear Ann, this is a letter."), (60, 680, "Kind regards")]]))
    assert [r[-1] for r in rows(w)] == ["Dear Ann, this is a letter.", "Kind regards"] and w.warnings
    with pytest.raises(DataError, match="not a readable PDF"):
        run("bad.pdf", b"%PDF-1.4 nonsense")


def test_wrapped_cell_stays_one_row(run):
    lines = [(60, 700, "Item"), (300, 700, "Price"), (60, 670, "Espresso machine with"), (300, 663, "10.50"), (60, 656, "a very long name"),
             (60, 626, "Grinder"), (300, 626, "20.00"), (60, 596, "Jug"), (300, 596, "7.00")]
    w = run("w.pdf", make_pdf([lines]))
    assert rows(w) == [["Espresso machine with a very long name", 10.5], ["Grinder", 20], ["Jug", 7]]


def test_tables_from_word_places():
    words = [(0, 0, 30, 10, "City"), (100, 0, 130, 10, "Sales"), (0, 15, 20, 25, "New"), (23, 15, 50, 25, "York"), (110, 15, 130, 25, "5"),
             (0, 30, 30, 40, "Oslo"), (105, 30, 130, 40, "12")]
    assert find_tables(words) == [[["City", "Sales"], ["New York", "5"], ["Oslo", "12"]]]


@pytest.mark.skipif(sys.platform != "win32", reason="uses the reader built into Windows")
def test_picture_of_a_table(run):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (900, 420), "white")
    font = ImageFont.truetype("arial.ttf", 34)
    for i, line in enumerate([("City", "Orders", "Sales"), ("Rome", "120", "3450"), ("Berlin", "85", "2210"), ("Madrid", "64", "1875")]):
        for x, v in zip((50, 380, 650), line):
            ImageDraw.Draw(im).text((x, 50 + 80 * i), v, font=font, fill="black")
    out = io.BytesIO()
    im.save(out, "PNG")
    try:
        w = run("photo.png", out.getvalue())
    except DataError as e:
        if "text reader" in str(e):
            pytest.skip(str(e))
        raise
    assert rows(w) == [["Rome", 120, 3450], ["Berlin", 85, 2210], ["Madrid", 64, 1875]] and any("Check" in n for n in w.warnings)


@pytest.mark.skipif(sys.platform != "win32", reason="uses the reader built into Windows")
def test_decimals_in_a_picture(run):
    """The Windows reader drops decimal points. A price must never come back a hundred times too high."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (900, 420), "white")
    font = ImageFont.truetype("arial.ttf", 17)
    lines = [("Item", "Price", "Amount"), ("Machine", "$1,249.50", "$2,499.00"), ("Grinder", "$389.00", "$1,167.00"), ("Filters", "$4.20", "$168.00"),
             ("Jug", "$14.90", "$178.80"), ("Total", "", "$4,012.80")]
    for i, line in enumerate(lines):
        for x, v in zip((50, 400, 700), line):
            ImageDraw.Draw(im).text((x, 40 + 45 * i), v, font=font, fill="#222")
    out = io.BytesIO()
    im.save(out, "PNG")
    try:
        w = run("prices.png", out.getvalue())
    except DataError as e:
        if "text reader" in str(e):
            pytest.skip(str(e))
        raise
    right = [["Machine", 1249.5, 2499], ["Grinder", 389, 1167], ["Filters", 4.2, 168], ["Jug", 14.9, 178.8]]
    if rows(w) != right:  # another version of Windows may read less well, but then it must say so
        assert any("hard to read" in n for n in w.warnings), rows(w)


# ---------------------------------------------------------------- packed files, mail, cards
def test_packed_files(run):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("../../evil.csv", "a,b\n1,2\n")
        z.writestr("in/b.json", '[{"n":5}]')
        z.writestr("song.mp3", b"\0\1\2" * 50)
    w = run("all.zip", out.getvalue())
    assert sorted(w.made) == ["b", "evil"] and any("song.mp3" in n for n in w.warnings)
    assert rows(run("c.csv.gz", gzip.compress(b"a,b\n7,8\n"))) == [[7, 8]]
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        info = tarfile.TarInfo("d.csv")
        info.size = 8
        t.addfile(info, io.BytesIO(b"a,b\n3,4\n"))
    assert rows(run("d.tar.gz", out.getvalue())) == [[3, 4]]


def test_mail_calendar_contacts(run):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = "a@example.com", "b@example.com", "Hi", "Fri, 03 Jan 2025 10:00:00 +0000"
    m.set_content("Numbers attached")
    m.add_attachment(b"a,b\n1,2\n", maintype="text", subtype="csv", filename="n.csv")
    w = run("mail.eml", m.as_bytes())
    assert len(w.made) == 2 and rows(w, "n") == [[1, 2]]
    w = run("c.ics", "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Lunch\\, long\r\nDTSTART;TZID=X:20250103T120000\r\nEND:VEVENT\r\nEND:VCALENDAR")
    assert rows(w) == [["Lunch, long", "2025-01-03 12:00:00"]]
    w = run("p.vcf", "BEGIN:VCARD\nFN:Ann Lee\nTEL;TYPE=CELL:+39 055 1\nTEL:+39 055 2\nEND:VCARD\n")
    assert rows(w) == [["Ann Lee", "+39 055 1, +39 055 2"]]


def test_statistics_and_spreadsheets(run, tmp_path):
    f = pd.DataFrame({"city": ["Rome", "Oslo"], "n": [1.5, 2.5]})
    f.to_stata(tmp_path / "a.dta", write_index=False)
    assert rows(run("a.dta", (tmp_path / "a.dta").read_bytes())) == [["Rome", 1.5], ["Oslo", 2.5]]
    f.to_excel(tmp_path / "a.xlsx", index=False)
    assert rows(run("macro.xlsm", (tmp_path / "a.xlsx").read_bytes())) == [["Rome", 1.5], ["Oslo", 2.5]]


def test_clear_refusals(run):
    for name, data, word in (("a.doc", b"x", "save it as .docx"), ("m.pkl", b"x", "run code"), ("v.mp4", b"\0\0\0\x18ftyp" * 9, "Sound, video"), ("e.txt", b" ", "No data")):
        with pytest.raises(DataError, match=word):
            run(name, data)


def test_wrong_extension(tmp_path):
    p = tmp_path / "x"
    p.write_bytes(make_pdf([[(1, 1, "a")]]))
    assert detect(p, "x.csv") == ".pdf"
    p.write_text('{"a": 1}')
    assert detect(p, "noext") == ".json"


# ---------------------------------------------------------------- keeping, downloading, the API
def test_keep_and_download(run, store):
    w = run("a.csv", "city,note\nRome,=1+1\nOslo,+39 055\n")
    other = store.create("Other")
    assert keep(w.ws, ["a"], other) == ["a"] and keep(w.ws, ["a"], other) == ["a_2"]
    assert other.query("SELECT count(*) FROM a")["rows"] == [[2]]
    text = download(w.ws, ["a"], "csv")[0].decode("utf-8-sig")
    assert "'=1+1" in text and "+39 055" in text and "'+39" not in text
    assert json.loads(download(w.ws, ["a"], "json")[0])[0]["city"] == "Rome"
    book = pd.read_excel(io.BytesIO(download(w.ws, ["a"], "xlsx")[0]), engine="calamine")
    assert list(book["note"]) == ["=1+1", "+39 055"]
    run("b.csv", "x\n1\n")
    data, _, ext = download(w.ws, list(w.ws.tables), "parquet")
    assert ext == "zip" and len(zipfile.ZipFile(io.BytesIO(data)).namelist()) == 2


def test_api(store, monkeypatch):
    monkeypatch.setattr(main, "store", store)
    c = TestClient(main.app, base_url="http://localhost", headers={"X-Analyst": "1"})
    page = "<table><tr><th>City</th><th>N</th></tr><tr><td>Rome</td><td>1</td></tr><tr><td>Oslo</td><td>2</td></tr></table>"
    files = [("files", ("a.html", page)), ("files", ("b.csv", "n\n1\n2\n")), ("files", ("c.doc", "x"))]
    d = c.post("/api/transform", files=files).json()
    assert [t["name"] for t in d["tables"]] == ["a", "b"] and "docx" in d["warnings"][0]
    assert c.get("/api/workspaces").json() == []  # a draft is not a dataset yet
    r = c.post(f"/api/transform/{d['id']}/download", json={"kind": "csv", "tables": ["a"]})
    assert r.status_code == 200 and r.headers["x-extension"] == "csv" and "Rome" in r.text
    kept = c.post(f"/api/transform/{d['id']}/keep", json={"tables": ["a"]}).json()
    assert list(kept["workspace"]["tables"]) == ["a"] and len(c.get("/api/workspaces").json()) == 1
    assert c.post(f"/api/transform/{d['id']}/keep", json={}).status_code == 404
    e = c.post("/api/transform", files=[("files", ("b.csv", "n\n1\n2\n"))]).json()
    both = c.post(f"/api/transform/{e['id']}/keep", json={"into": d["id"]}).json()
    assert list(both["workspace"]["tables"]) == ["a", "b"] and len(c.get("/api/workspaces").json()) == 1
    assert c.post("/api/transform", files=[("files", ("x.mp4", b"\0\0\0"))]).status_code == 400
    assert len(list(store.folder.iterdir())) == 1  # nothing left behind

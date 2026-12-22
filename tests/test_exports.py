import base64
import csv
import io
import json
import re
import zipfile
import zlib
from xml.etree import ElementTree

import pytest

from app import bi_export, exports
from app.llm import Call, Reply
from tests.test_agent import play

PNG = "data:image/png;base64," + base64.b64encode(base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")).decode()


def chart(n, kind, sql, x, y, series="", title=None, unit=""):
    return Call(f"c{n}", "create_chart", {"purpose": "p", "title": title or f"{kind} <&' \"chart\"", "chart_type": kind, "sql": sql, "x": x, "y": y, "series": series, "unit": unit})


@pytest.fixture
def report(ws):
    calls = [
        chart(1, "line", "SELECT date_trunc('month', order_date)::DATE AS month, sum(revenue) AS revenue FROM orders GROUP BY 1 ORDER BY 1", "month", ["revenue"], unit="$"),
        chart(2, "horizontal_bar", "SELECT product_name, count(*) AS n FROM orders JOIN products USING (product_id) GROUP BY 1 ORDER BY 2 DESC", "product_name", ["n"]),
        chart(3, "stacked_bar", "SELECT country, category, sum(revenue) AS r FROM orders JOIN customers USING (customer_id) JOIN products USING (product_id) GROUP BY 1, 2 ORDER BY 1, 2", "country", ["r"], "category"),
        chart(4, "scatter", "SELECT delivery_days, rating FROM orders WHERE rating IS NOT NULL LIMIT 200", "delivery_days", ["rating"]),
        chart(5, "bar", "SELECT category, avg(list_price) AS price, avg(unit_cost) AS cost FROM products GROUP BY 1 ORDER BY 1", "category", ["price", "cost"]),
        chart(6, "area", "SELECT date_trunc('month', order_date)::DATE AS m, returned, count(*) AS n FROM orders GROUP BY 1, 2 ORDER BY 1", "m", ["n"], "returned"),
    ]
    turn, *_ = play(ws, Reply("", calls), Reply("## Result\n**Coffee** sells most.\n\n- one\n- two\n\n| a | b |\n|---|---|\n| x | y |"))
    assert all(s["ok"] for s in turn["steps"]), [s["view"] for s in turn["steps"]]
    ws.save_chat([turn])
    return ws, exports.collect(ws, "chat", []), {s["id"]: PNG for s in turn["steps"]}


def test_office_files(report):
    from docx import Document
    from openpyxl import load_workbook
    from pptx import Presentation
    ws, sections, images = report
    doc = Document(io.BytesIO(exports.to_docx("My report", sections, True, images)))
    assert len(doc.inline_shapes) == 6 and any("Coffee" in p.text for p in doc.paragraphs) and "**" not in "".join(p.text for p in doc.paragraphs)
    deck = Presentation(io.BytesIO(exports.to_pptx("My report", sections, True, images)))
    charts = [s.chart for page in deck.slides for s in page.shapes if s.has_chart]
    assert len(charts) == 6 and len(list(charts[2].plots[0].series)) == 4
    book = load_workbook(io.BytesIO(exports.to_xlsx("My report", sections, True, images)))
    assert len(book.worksheets) == 7 and all(s._charts for s in book.worksheets[1:])
    monthly = book.worksheets[1]
    assert monthly.max_row == 25 and round(sum(r[0].value for r in monthly["B2:B25"]), 2) == ws.query("SELECT round(sum(revenue), 2) FROM orders")["rows"][0][0]


def test_pdf_is_made_and_checked(monkeypatch):
    if not exports.find_browser():
        pytest.skip("needs Edge or Chrome")
    assert exports.to_pdf("<!doctype html><h1>Hello</h1>").startswith(b"%PDF")


def test_raw_data_is_not_read_as_formatting():
    from docx import Document
    r = exports.Result("a", "T", ["name", "n"], [["**bold** `x`", 5]], None)
    doc = Document(io.BytesIO(exports.to_docx("t", [exports.Section("s", "", [r], [])], False, {})))
    assert [c.text for c in doc.tables[0].rows[1].cells] == ["**bold** `x`", "5"]


def test_tableau_uses_only_tags_its_version_knows(report):
    ws, sections, _ = report
    with zipfile.ZipFile(io.BytesIO(bi_export.to_twbx("r", sections, ws))) as z:
        text = z.read("r.twb").decode()
    assert "<sort class='computed'" in text and "<computed-sort" not in text  # Tableau refuses the whole file otherwise


def test_data_and_images(report):
    _, sections, images = report
    z = zipfile.ZipFile(io.BytesIO(exports.to_csv("r", sections, False, {})))
    assert len(z.namelist()) == 6 and len(list(csv.reader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig"))))) == 25
    assert len(zipfile.ZipFile(io.BytesIO(exports.to_png("r", sections, False, images))).namelist()) == 6
    assert exports.image_bytes({"a": "data:image/png;base64,AAAA"}, "a") is None


def test_power_bi_project(report):
    ws, sections, _ = report
    z = zipfile.ZipFile(io.BytesIO(bi_export.to_pbip("My report", sections, ws)))
    files = {n: json.loads(z.read(n)) for n in z.namelist() if not n.endswith(".txt")}
    model = next(v for n, v in files.items() if n.endswith("model.bim"))["model"]
    known = {t["name"]: {c["name"] for c in t["columns"]} for t in model["tables"]}
    assert len(known) == 9 and len(model["tables"]) == 9
    packed = {t["name"]: re.search(r'FromText\("([^"]+)"', "".join(t["partitions"][0]["source"]["expression"]))[1] for t in model["tables"]}
    rows = {n: json.loads(zlib.decompress(base64.b64decode(v), -15)) for n, v in packed.items()}
    assert len(rows["orders"]) == 7200 and len(rows["products"]) == 14 and all(len(r) == len(known["orders"]) for r in rows["orders"])
    visuals = [v for n, v in files.items() if n.endswith("visual.json")]
    assert len(visuals) == 6
    for v in visuals:  # every field a visual uses exists in the model
        for role in v["visual"]["query"]["queryState"].values():
            for p in role["projections"]:
                col = p["field"].get("Column") or p["field"]["Aggregation"]["Expression"]["Column"]
                assert col["Property"] in known[col["Expression"]["SourceRef"]["Entity"]]


def test_tableau_workbook_can_be_read_back(report, store):
    ws, sections, _ = report
    path = ws.folder / "out.twbx"
    path.write_bytes(bi_export.to_twbx("My report", sections, ws))
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("My-report.twb"))
    assert len(root.findall(".//worksheet")) == 6 and len(root.findall(".//dashboard//zone")) == 7
    other = store.create("Back")
    assert len(other.add_file(path, "out.twbx")) == 6
    assert other.query("SELECT round(sum(\"Revenue\"), 2) FROM chart_1")["rows"] == ws.query("SELECT round(sum(revenue), 2) FROM orders")["rows"]

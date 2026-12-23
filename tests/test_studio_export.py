"""The built dashboard as files: what is in them, and that hidden charts, filters, colours and fonts carry over."""
import base64
import csv
import io
import json
import re
import zipfile
import zlib
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from app import main, studio_export
from app.samples import pokemon, sample_store
from app.studio import Studio
from app.workspace import DataError, Store
from tests.test_exports import PNG
from tests.test_studio import HEADERS, make

COLOURS = {"colors": ["#0078a3", "#31bba3", "#464bc6", "#b47e09", "#a91b14", "#01b856", "#b935a2", "#dd8952"], "page": "#0a1730", "surface": "#122345", "ink": "#edf2f7", "soft": "#b0bfd8", "line": "#243a66"}


def body(ws, **more):
    spec = Studio(ws).auto()
    return {**spec, "style": {"palette": "ocean", "font": "georgia", "head": "arial"}, "colours": COLOURS, **more}


@pytest.fixture
def monsters(tmp_path):
    return make(tmp_path, pokemon(), overview={"measure": "avg:total_stats", "split": "pokemon.primary_type"})


@pytest.fixture
def shop(tmp_path):
    return make(tmp_path, sample_store(), sample=True)


def in_view(ws):
    s = Studio(ws)
    return s.data(s.auto())["shown"]  # the store shows its last twelve months


def parts(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    return {n: z.read(n) for n in z.namelist()}


def test_layout_and_style_are_checked(monsters):
    s = Studio(monsters)
    spec = s.auto()
    one = spec["tiles"][0]
    clean = lambda **k: s.clean({**spec, "tiles": [{**one, **k}]})["tiles"][0]  # noqa: E731
    assert clean(w=5, h=333.4, hide=True, paint="#AABBCC") == {**one, "w": 5, "h": 333, "hide": True, "paint": "#aabbcc"}
    assert clean(w=99, h=float("inf"), hide="yes", paint="red;}") == {**one, "w": 6}
    assert clean(w="x", h=5)["h"] == 140 and clean(h=99999)["h"] == 1000 and clean(w=[4])["w"] == 6
    style = lambda x: s.clean({**spec, "style": x})["style"]  # noqa: E731
    good = {"palette": "custom", "colors": ["#0078A3"] * 8, "font": "georgia", "head": "arial", "look": "navy"}
    assert style(good) == {**good, "colors": ["#0078a3"] * 8}
    assert style({"palette": "custom", "colors": ["red"] * 8, "font": "Comic", "look": ["x"], "head": {}}) == {} == style("x") == style(None)


@pytest.mark.parametrize("which", ["monsters", "shop"])
def test_office_and_data_files(which, request):
    from docx import Document
    from openpyxl import load_workbook
    from pptx import Presentation
    ws = request.getfixturevalue(which)
    spec = body(ws)
    spec["tiles"][1]["hide"] = True
    shown = [t for t in spec["tiles"] if not t.get("hide")]
    deck = Presentation(io.BytesIO(studio_export.write(ws, "pptx", spec)))
    charts = [x.chart for page in deck.slides for x in page.shapes if x.has_chart]
    tables = [x for page in deck.slides for x in page.shapes if x.has_table]
    assert len(charts) + len(tables) == len(shown) and charts[0].font.name == "Georgia"
    assert str(deck.slides[0].background.fill.fore_color.rgb) == "0A1730"
    book = load_workbook(io.BytesIO(studio_export.write(ws, "xlsx", spec)))
    assert len(book.worksheets) == len(shown) + 1
    doc = Document(io.BytesIO(studio_export.write(ws, "docx", {**spec, "images": {t["id"]: PNG for t in shown}})))
    assert len(doc.inline_shapes) == len(shown) and doc.styles["Normal"].font.name == "Georgia" and doc.styles["Title"].font.name == "Arial"
    assert len(parts(studio_export.write(ws, "csv", spec))) == len(shown)


def test_a_filter_reaches_the_files(monsters):
    d = pokemon()["pokemon"]
    spec = body(monsters, filters={"dims": {"pokemon.primary_type": ["Dragon"]}})
    files = parts(studio_export.write(monsters, "csv", spec))
    hist = next(v for n, v in files.items() if "spread" in n)
    assert sum(int(r[1]) for r in list(csv.reader(io.StringIO(hist.decode("utf-8-sig"))))[1:]) == (d.primary_type == "Dragon").sum()
    with pytest.raises(DataError, match="Nothing matches"):
        studio_export.write(monsters, "pbip", {**spec, "filters": {"ranges": {"total_stats": [99999, None]}}})


@pytest.mark.parametrize("which", ["monsters", "shop"])
def test_power_bi_uses_one_table_that_filters_everything(which, request):
    ws = request.getfixturevalue(which)
    spec = body(ws)
    next(t for t in spec["tiles"] if t["kind"] == "bar")["paint"] = "#123456"
    files = parts(studio_export.write(ws, "pbip", spec))
    docs = {n: json.loads(v) for n, v in files.items() if not n.endswith(".txt")}
    model = next(v for n, v in docs.items() if n.endswith("model.bim"))["model"]
    (table,) = model["tables"]
    columns, measures = {c["name"] for c in table["columns"]}, {m["name"]: m["expression"] for m in table["measures"]}
    assert not {c.lower() for c in columns} & {m.lower() for m in measures}
    for expression in measures.values():  # every column in a formula exists
        assert set(re.findall(r"'Data'\[([^\]]+)\]", expression)) <= columns
    packed = re.search(r'FromText\("([^"]+)"', "".join(table["partitions"][0]["source"]["expression"]))[1]
    rows = json.loads(zlib.decompress(base64.b64decode(packed), -15))
    assert len(rows) == in_view(ws) and all(len(r) == len(columns) for r in rows)
    names = [c["name"] for c in table["columns"]]
    for c in table["columns"]:  # Power BI refuses a sort column with two values for one name
        if c.get("sortByColumn"):
            i, j = names.index(c["name"]), names.index(c["sortByColumn"])
            assert len({r[i] for r in rows}) == len({(r[i], r[j]) for r in rows})
    visuals = [v for n, v in docs.items() if n.endswith("visual.json")]
    assert len(visuals) == len(spec["tiles"]) + len(spec["kpis"]) + 1
    boxes = []
    for v in visuals:
        p = v["position"]
        assert p["x"] >= 0 and p["x"] + p["width"] <= 1280
        boxes.append((p["x"], p["y"], p["x"] + p["width"], p["y"] + p["height"]))
        for role in v["visual"].get("query", {}).get("queryState", {}).values():
            for f in (x["field"] for x in role["projections"]):
                assert f["Column"]["Property"] in columns if "Column" in f else f["Measure"]["Property"] in measures
    assert not [1 for i, a in enumerate(boxes) for b in boxes[i + 1:] if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]]
    page = next(v for n, v in docs.items() if n.endswith("page.json"))
    assert max(b[3] for b in boxes) <= page["height"]
    theme = next(v for n, v in docs.items() if n.endswith("Analyst.json"))
    assert theme["dataColors"][0] == "#0078A3" and theme["textClasses"]["label"]["fontFace"] == "Georgia"
    assert "#123456" in json.dumps(visuals)


@pytest.mark.parametrize("which", ["monsters", "shop"])
def test_tableau_shares_one_source_with_a_filter_action(which, request, store):
    ws = request.getfixturevalue(which)
    spec = body(ws)
    data = studio_export.write(ws, "twbx", spec)
    files = parts(data)
    root = ElementTree.fromstring(next(v for n, v in files.items() if n.endswith(".twb")))
    sheets = root.findall(".//worksheet")
    assert len(sheets) == len(spec["tiles"]) + len(spec["kpis"]) and root.find("actions/action") is not None
    names = {w.get("name") for w in sheets}
    assert {z.get("name") for z in root.findall(".//zone") if z.get("name")} == names
    known = {c.get("name") for c in root.find("datasources/datasource[@name='federated.data']").findall("column")}
    for w in sheets:
        for dep in w.findall(".//datasource-dependencies"):
            have, inst = {c.get("name") for c in dep.findall("column")}, {i.get("name") for i in dep.findall("column-instance")}
            assert {i.get("column") for i in dep.findall("column-instance")} <= have
            if dep.get("datasource") == "federated.data":
                assert have <= known
                for f in dep.findall("column/calculation"):
                    assert {f"[{c}]" for c in re.findall(r"\[([^\]]+)\]", f.get("formula"))} <= have
            used = " ".join([w.find("table/rows").text or "", w.find("table/cols").text or "", *(e.get("column") for e in w.findall(".//encodings/*"))])
            assert {f"[{x}]" for x in re.findall(re.escape(dep.get("datasource")) + r"\]\.\[([^\]]+)\]", used)} <= inst
    path = ws.folder / "back.twbx"
    path.write_bytes(data)
    other = store.create("Back")
    other.add_file(path, "back.twbx")
    assert max(t["rows"] for t in other.tables.values()) == in_view(ws)


def test_too_many_rows_falls_back_to_the_results(monsters, monkeypatch):
    monkeypatch.setattr(studio_export, "MAX_MODEL_ROWS", 100)
    files = parts(studio_export.write(monsters, "pbip", body(monsters, tiles=[t for t in Studio(monsters).auto()["tiles"] if t["kind"] in ("bar", "hist")])))
    assert sum(n.endswith("visual.json") for n in files) == 3


def test_route(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "store", Store(tmp_path))
    ws = make(tmp_path, pokemon())
    with TestClient(main.app, base_url="http://127.0.0.1:8765", headers=HEADERS) as c:
        url = f"/api/workspaces/{ws.id}/studio/export"
        assert c.post(url, json=body(ws, format="xlsx")).content[:2] == b"PK"
        assert c.post(url, json={"format": "exe"}).status_code == 400 == c.post(url, json={"format": "csv", "tiles": 3}).status_code == c.post(url, json=body(ws, format="png")).status_code
        assert c.post(url, json=body(ws, format="csv", style=3, colours=[1], images=4, filters="x")).status_code == 200

"""Writes the charts as a Power BI project (.pbip) and as a Tableau workbook (.twbx), with the data inside."""
from __future__ import annotations

import base64
import io
import json
import re
import tempfile
import uuid
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import quoteattr

from .exports import COLORS, Result, Section, as_date, file_name, kind_of, long_rows
from .workspace import DataError, Workspace, quote

MAX_MODEL_ROWS = 100_000  # per source table packed into the Power BI model
SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/"


def _charts(sections: list[Section]) -> list[Result]:
    return [r for s in sections for r in s.results if r.chart]


def _unique(name: str, taken: set[str], limit: int = 60) -> str:
    base = name = re.sub(r"[\[\]'\"/\\:*?<>|\r\n]", " ", name).strip()[:limit] or "Chart"
    n = 2
    while name.lower() in taken:
        name, n = f"{base} ({n})", n + 1
    taken.add(name.lower())
    return name


# ---------------------------------------------------------------- Power BI
def _m_text(s: str) -> str:
    return '"' + s.replace("#(", "#(#)(").replace('"', '""') + '"'


def _model_table(name: str, columns: list[str], rows: list[list]) -> dict:
    """A table with its rows packed inside the query, the way Power BI's own 'Enter data' does it."""
    kinds = [kind_of([r[i] for r in rows]) for i in range(len(columns))]
    data = [[None if v is None else v if k in ("integer", "number", "boolean") else str(v) for v, k in zip(r, kinds)] for r in rows]
    pack = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = base64.b64encode(pack.compress(json.dumps(data, ensure_ascii=False).encode()) + pack.flush()).decode()
    has_time = [k == "date" and any(isinstance(as_date(r[i]), datetime) for r in rows) for i, k in enumerate(kinds)]
    m_type = {"integer": "Int64.Type", "number": "type number", "boolean": "type logical", "text": "type text"}
    steps = ", ".join("{%s, %s}" % (_m_text(c), "type datetime" if t else m_type.get(k, "type date")) for c, k, t in zip(columns, kinds, has_time))
    return {
        "name": name,
        "columns": [{
            "name": c, "dataType": {"integer": "int64", "number": "double", "boolean": "boolean", "date": "dateTime"}.get(k, "string"),
            "sourceColumn": c, "summarizeBy": "sum" if k in ("integer", "number") else "none",
            **({"formatString": "General Date" if t else "yyyy-mm-dd"} if k == "date" else {}),
        } for c, k, t in zip(columns, kinds, has_time)],
        "partitions": [{"name": name, "mode": "import", "source": {"type": "m", "expression": [
            "let",
            f'    Packed = Binary.Decompress(Binary.FromText("{packed}", BinaryEncoding.Base64), Compression.Deflate),',
            f"    Rows = Table.FromRows(Json.Document(Packed, TextEncoding.Utf8), {{{', '.join(_m_text(c) for c in columns)}}}),",
            f'    Typed = Table.TransformColumnTypes(Rows, {{{steps}}}, "en-US")',
            "in",
            "    Typed"]}}],
    }


def _field(table: str, column: str, total: bool = False) -> dict:
    col = {"Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": column}}
    if total:
        return {"field": {"Aggregation": {"Expression": col, "Function": 0}}, "queryRef": f"Sum({table}.{column})", "nativeQueryRef": f"Sum of {column}"}
    return {"field": col, "queryRef": f"{table}.{column}", "nativeQueryRef": column}


def _visual(r: Result, table: str, columns: list[str], place: dict) -> dict:
    kind, x, y = r.chart["type"], columns[0], columns[-1]
    many = len(columns) == 3
    if kind == "scatter":
        roles = {"X": [_field(table, x)], "Y": [_field(table, y)]}
    else:
        roles = {"Category": [{**_field(table, x), "active": True}], "Y": [_field(table, y, True)]}
    if many:
        roles["Series"] = [_field(table, columns[1])]
    query = {"queryState": {role: {"projections": p} for role, p in roles.items()}}
    if kind != "scatter":
        ranked = "bar" in kind and not all(as_date(row[0]) for row in r.rows)
        query["sortDefinition"] = {"sort": [{"field": _field(table, y if ranked else x, ranked)["field"],
                                             "direction": "Descending" if ranked else "Ascending"}], "isDefaultSort": False}

    zero = kind != "scatter" and all(row[-1] is None or row[-1] >= 0 for row in r.rows) if not many else kind != "scatter"

    def text(v):
        return {"expr": {"Literal": {"Value": "'" + v.replace("'", "''") + "'"}}}
    return {"$schema": SCHEMA + "item/report/definition/visualContainer/2.7.0/schema.json", "name": uuid.uuid4().hex[:20],
            "position": place, "visual": {
                "visualType": {"bar": "clusteredColumnChart", "horizontal_bar": "clusteredBarChart", "stacked_bar": "columnChart",
                               "line": "lineChart", "area": "areaChart", "scatter": "scatterChart"}[kind],
                "query": query, "visualContainerObjects": {"title": [{"properties": {
                    "show": {"expr": {"Literal": {"Value": "true"}}}, "text": text(r.title),
                    "fontSize": {"expr": {"Literal": {"Value": "12D"}}}, "bold": {"expr": {"Literal": {"Value": "true"}}},
                    "fontColor": {"solid": {"color": text("#14202B")}}}}]},
                "objects": {"valueAxis": [{"properties": {"start": {"expr": {"Literal": {"Value": "0D"}}}}}]} if zero else {},
                "drillFilterOtherVisuals": True}}


def to_pbip(title: str, sections: list[Section], ws: Workspace) -> bytes:
    charts = _charts(sections)
    if not charts:
        raise DataError("Power BI export needs at least one chart.")
    taken, tables, visuals, left_out = set(), [], [], []
    for t, info in ws.tables.items():
        if info["rows"] > MAX_MODEL_ROWS:
            left_out.append(t)
            continue
        q = ws.query(f"SELECT * FROM {quote(t)}", MAX_MODEL_ROWS)
        tables.append(_model_table(_unique(t, taken), q["columns"], q["rows"]))
    per_page = 4
    for i, r in enumerate(charts):
        columns, rows = long_rows(r)
        table = _unique("Chart - " + r.title, taken)
        tables.append(_model_table(table, columns, rows))
        on_page = len(charts[i // per_page * per_page:][:per_page])
        slot = i % per_page
        wide = on_page == 1 or (on_page == 3 and slot == 2)
        tall = on_page <= 2
        place = {"x": 20 if wide or slot % 2 == 0 else 645, "y": 20 if slot < 2 else 365, "z": slot * 1000,
                 "width": 1240 if wide else 615, "height": 680 if tall else 335, "tabOrder": slot * 1000}
        visuals.append((i // per_page, _visual(r, table, columns, place)))

    notes = []
    if left_out:
        notes = ["", f"Left out because they have more than {MAX_MODEL_ROWS:,} rows: {', '.join(left_out)}. Their charts are included."]
    pages = [(720, [v for p, v in visuals if p == i]) for i in range(visuals[-1][0] + 1)]
    return pack_pbip(title, tables, pages, {"name": "Analyst", "dataColors": ["#" + c for c in COLORS]}, notes)


def pack_pbip(title: str, tables: list[dict], sheets: list[tuple[int, list[dict]]], theme: dict, more: list[str]) -> bytes:
    """The project folder. Each page is its height and its visuals."""
    name = file_name(title)

    def platform(kind):
        return {"$schema": SCHEMA + "gitIntegration/platformProperties/2.0.0/schema.json",
                "metadata": {"type": kind, "displayName": name}, "config": {"version": "2.0", "logicalId": str(uuid.uuid4())}}
    report, model = f"{name}/{name}.Report", f"{name}/{name}.SemanticModel"
    defs = f"{report}/definition"
    pages = [uuid.uuid4().hex[:20] for _ in sheets]
    files: dict[str, object] = {
        f"{name}/{name}.pbip": {"$schema": SCHEMA + "pbip/pbipProperties/1.0.0/schema.json", "version": "1.0",
                                "artifacts": [{"report": {"path": f"{name}.Report"}}], "settings": {"enableAutoRecovery": True}},
        f"{report}/.platform": platform("Report"),
        f"{report}/definition.pbir": {"$schema": SCHEMA + "item/report/definitionProperties/2.0.0/schema.json", "version": "4.0",
                                      "datasetReference": {"byPath": {"path": f"../{name}.SemanticModel"}}},
        f"{defs}/version.json": {"$schema": SCHEMA + "item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"},
        f"{defs}/report.json": {
            "$schema": SCHEMA + "item/report/definition/report/3.2.0/schema.json",
            "themeCollection": {"customTheme": {"name": "Analyst.json", "type": "RegisteredResources",
                                                "reportVersionAtImport": {"visual": "2.7.0", "report": "3.2.0", "page": "2.1.0"}}},
            "resourcePackages": [{"name": "RegisteredResources", "type": "RegisteredResources",
                                  "items": [{"name": "Analyst.json", "path": "Analyst.json", "type": "CustomTheme"}]}]},
        f"{report}/StaticResources/RegisteredResources/Analyst.json": theme,
        f"{defs}/pages/pages.json": {"$schema": SCHEMA + "item/report/definition/pagesMetadata/1.0.0/schema.json",
                                     "pageOrder": pages, "activePageName": pages[0]},
        f"{model}/.platform": platform("SemanticModel"),
        f"{model}/definition.pbism": {"$schema": SCHEMA + "item/semanticModel/definitionProperties/1.0.0/schema.json", "version": "4.0", "settings": {}},
        f"{model}/model.bim": {"compatibilityLevel": 1600, "model": {
            "culture": "en-US", "defaultPowerBIDataSourceVersion": "powerBI_V3", "sourceQueryCulture": "en-US",
            "tables": tables, "annotations": [{"name": "__PBI_TimeIntelligenceEnabled", "value": "0"}]}},
    }
    for i, (page, (height, _)) in enumerate(zip(pages, sheets)):
        files[f"{defs}/pages/{page}/page.json"] = {
            "$schema": SCHEMA + "item/report/definition/page/2.1.0/schema.json", "name": page,
            "displayName": title[:50] if not i else f"Page {i + 1}", "displayOption": "FitToPage" if height <= 720 else "FitToWidth", "height": height, "width": 1280}
    for page, (_, visuals) in zip(pages, sheets):
        for v in visuals:
            files[f"{defs}/pages/{page}/visuals/{v['name']}/visual.json"] = v
    notes = [f"{title}", "", "1. Unzip this folder first.", f"2. Open {name}.pbip in Power BI Desktop.",
             "3. Click Refresh on the Home tab. The data is packed inside, so no login is needed.",
             "4. To get a single file, use File > Save as and pick .pbix.", *more]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{name}/READ ME FIRST.txt", "\r\n".join(notes))
        for path, body in files.items():
            z.writestr(path, json.dumps(body, ensure_ascii=False, indent=2))
    return out.getvalue()


# ---------------------------------------------------------------- Tableau
def _write_hyper(path: Path, columns: list[str], kinds: list[str], rows: list[list], hyper) -> None:
    from tableauhyperapi import Connection, CreateMode, Inserter, NULLABLE, SqlType, TableDefinition, TableName
    types = {"integer": SqlType.big_int(), "number": SqlType.double(), "boolean": SqlType.bool(), "date": SqlType.date(), "text": SqlType.text()}
    table = TableDefinition(TableName("Extract", "Extract"), [TableDefinition.Column(c, types[k], NULLABLE) for c, k in zip(columns, kinds)])

    def value(v, k):
        if v is None:
            return None
        if k == "date":
            d = as_date(v)
            return d.date() if isinstance(d, datetime) else d
        return float(v) if k == "number" else v if k in ("integer", "boolean") else str(v)
    with Connection(hyper.endpoint, str(path), CreateMode.CREATE_AND_REPLACE) as con:
        con.catalog.create_schema("Extract")
        con.catalog.create_table(table)
        with Inserter(con, table) as ins:
            ins.add_rows([[value(v, k) for v, k in zip(r, kinds)] for r in rows])
            ins.execute()


def to_twbx(title: str, sections: list[Section], ws: Workspace) -> bytes:
    from tableauhyperapi import HyperProcess, Telemetry
    charts = _charts(sections)
    if not charts:
        raise DataError("Tableau export needs at least one chart.")
    sources, sheets, names, windows, zones, taken = [], [], [], [], [], set()
    name, out = file_name(title), io.BytesIO()
    rows_of = (len(charts) + 1) // 2 if len(charts) > 1 else 1
    with tempfile.TemporaryDirectory(prefix="analyst_twb_", ignore_cleanup_errors=True) as tmp, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        packed = []
        with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hyper:
            for i, r in enumerate(charts):
                columns, rows = long_rows(r)
                columns = [re.sub(r"[\[\]]", " ", c) for c in columns]
                kinds = [kind_of([row[j] for row in rows]) for j in range(len(columns))]
                file = Path(tmp) / f"chart_{i + 1}.hyper"
                _write_hyper(file, columns, kinds, rows, hyper)
                packed.append(file)
                sheet, ds = _unique(r.title, taken, 90), f"federated.chart{i + 1}"
                source, view = _tableau_sheet(r, sheet, ds, file.name, columns, kinds)
                sources.append(source)
                names.append(sheet)
                sheets.append(view)
                windows.append(f"<window class='worksheet' name={quoteattr(sheet)}><cards><edge name='left'><strip size='160'><card type='pages'/><card type='filters'/><card type='marks'/></strip></edge>"
                               "<edge name='top'><strip size='2147483647'><card type='columns'/></strip><strip size='2147483647'><card type='rows'/></strip><strip size='31'><card type='title'/></strip></edge></cards></window>")
                last = i == len(charts) - 1 and i % 2 == 0
                h = 98000 // rows_of
                zones.append(f"<zone h='{h}' id='{i + 4}' name={quoteattr(sheet)} w='{98400 if last else 49200}' x='{800 + 49200 * (i % 2)}' y='{1000 + h * (i // 2)}'/>")
        board = _unique("Dashboard", taken)
        tall = max(800, 380 * rows_of)
        xml = ("<?xml version='1.0' encoding='utf-8' ?>\n"
               "<workbook original-version='18.1' source-build='2024.1.0 (20241.24.0312.1557)' source-platform='win' version='18.1' xmlns:user='http://www.tableausoftware.com/xml/user'>"
               f"<preferences><color-palette custom='true' name='Analyst' type='regular'>{''.join(f'<color>#{c.lower()}</color>' for c in COLORS)}</color-palette></preferences>"
               f"<datasources>{''.join(sources)}</datasources><worksheets>{''.join(sheets)}</worksheets>"
               f"<dashboards><dashboard name={quoteattr(board)}><style/><size maxheight='{tall}' maxwidth='1200' minheight='{tall}' minwidth='1200'/>"
               f"<zones><zone h='100000' id='3' type-v2='layout-basic' w='100000' x='0' y='0'>{''.join(zones)}</zone></zones></dashboard></dashboards>"
               f"<windows><window class='dashboard' maximized='true' name={quoteattr(board)}><viewpoints>"
               f"{''.join(f'<viewpoint name={quoteattr(n)}/>' for n in names)}</viewpoints><active id='-1'/></window>{''.join(windows)}</windows></workbook>")
        z.writestr(f"{name}.twb", xml)
        for file in packed:
            z.write(file, f"Data/Extracts/{file.name}")
    return out.getvalue()


def _tableau_sheet(r: Result, sheet: str, ds: str, file: str, columns: list[str], kinds: list[str]) -> tuple[str, str]:
    chart, many = r.chart["type"], len(columns) == 3
    types = {"integer": "integer", "number": "real", "boolean": "boolean", "date": "date", "text": "string"}
    scatter, over_time = chart == "scatter", kinds[0] == "date"
    defs, instances, refs = [], [], []
    for j, (c, k) in enumerate(zip(columns, kinds)):
        measure = j == len(columns) - 1 or (scatter and j == 0)
        kind = "quantitative" if measure or (over_time and j == 0) else "nominal"
        total = measure and not scatter
        ref = f"[{'sum' if total else 'none'}:{c}:{'qk' if kind == 'quantitative' else 'nk'}]"
        defs.append(f"<column caption={quoteattr(c)} datatype='{types[k]}' name={quoteattr(f'[{c}]')} role='{'measure' if measure else 'dimension'}' type='{kind if measure else 'ordinal' if k == 'date' else 'nominal'}'/>")
        instances.append(f"<column-instance column={quoteattr(f'[{c}]')} derivation='{'Sum' if total else 'None'}' name={quoteattr(ref)} pivot='key' type='{kind}'/>")
        refs.append(f"[{ds}].{ref}")
    connection = (f"<connection class='federated'><named-connections><named-connection caption={quoteattr(file)} name='hyper.{ds[10:]}'>"
                  f"<connection authentication='auth-none' author-locale='en_US' class='hyper' dbname={quoteattr('Data/Extracts/' + file)} default-settings='yes' schema='Extract' sslmode='' tablename='Extract' username='tableau_internal_user'/>"
                  f"</named-connection></named-connections><relation connection='hyper.{ds[10:]}' name='Extract' table='[Extract].[Extract]' type='table'/></connection>")
    source = f"<datasource caption={quoteattr(sheet)} inline='true' name='{ds}' version='18.1'>{connection}<aliases enabled='yes'/>{''.join(defs)}</datasource>"
    x, y = refs[0], refs[-1]
    rows, cols = (x, y) if chart == "horizontal_bar" else (y, x)
    if many and chart in ("bar", "horizontal_bar"):  # side by side: the series becomes an inner heading
        rows, cols = (f"({x} / {refs[1]})", cols) if chart == "horizontal_bar" else (rows, f"({x} / {refs[1]})")
    sort = "" if over_time or scatter or "bar" not in chart else f"<sort class='computed' column={quoteattr(x)} direction='DESC' using={quoteattr(y)}/>"
    mark = {"line": "Line", "area": "Area", "scatter": "Circle"}.get(chart, "Bar")
    color = f"<encodings><color column={quoteattr(refs[1])}/></encodings>" if many else ""
    title = f"<layout-options><title><formatted-text><run>{sheet.replace('&', '&amp;').replace('<', '&lt;')}</run></formatted-text></title></layout-options>"
    look = "" if many else f"<style><style-rule element='mark'><format attr='mark-color' value='#{(r.color or COLORS[0]).lower()}'/></style-rule></style>"
    view = (f"<worksheet name={quoteattr(sheet)}>{title}<table><view><datasources><datasource caption={quoteattr(sheet)} name='{ds}'/></datasources>"
            f"<datasource-dependencies datasource='{ds}'>{''.join(defs)}{''.join(instances)}</datasource-dependencies>{sort}<aggregation value='{'false' if scatter else 'true'}'/></view>"
            f"<style/><panes><pane><view><breakdown value='auto'/></view><mark class='{mark}'/>{color}{look}</pane></panes>"
            f"<rows>{rows.replace('&', '&amp;').replace('<', '&lt;')}</rows><cols>{cols.replace('&', '&amp;').replace('<', '&lt;')}</cols></table></worksheet>")
    return source, view

"""Writes the built dashboard as files, the way it stands on the screen: filters, order, sizes, colours and fonts.

Office files get one chart per slide or sheet. Power BI and Tableau get one table with the rows in view and calculations on it,
so choosing something in one chart filters the others there too.
"""
from __future__ import annotations

import io
import re
import tempfile
import uuid
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from . import bi_export, exports
from .bi_export import MAX_MODEL_ROWS, SCHEMA, _model_table, _tableau_sheet, _unique, _write_hyper
from .exports import Look, Result, Section, kind_of
from .studio import COLOR, FONTS, SLICES, Studio, say
from .workspace import DataError, Workspace, quote

WIDTH, GAP, EDGE = 1280, 16, 20
MAIN = {"bar": 0, "heat": 0, "trend": 0, "scatter": 0, "hist": 6, "box": 6, "radar": 2, "meters": 2, "table": 1}  # the palette colour of a chart in one colour


def write(ws: Workspace, kind: str, body: dict) -> bytes:
    s = Studio(ws)
    tiles = body.get("tiles")
    if not isinstance(tiles, list) or not isinstance(body.get("kpis"), list):
        raise DataError("This dashboard can't be read.")
    spec = s.clean({**body, "tiles": [t for t in tiles if not (isinstance(t, dict) and t.get("hide"))]})
    page = s.data(spec, body.get("filters"))
    look = _look(body.get("colours"), spec["style"])
    title = spec["title"]
    if kind == "pbip" or kind == "twbx":
        if not page["shown"]:
            raise DataError("Nothing matches the filters, so there is nothing to export.")
        if page["shown"] <= MAX_MODEL_ROWS:
            return (to_pbip if kind == "pbip" else to_twbx)(title, s, spec, page, look)
        return getattr(bi_export, "to_" + kind)(title, sections(s, page, look), ws)  # too many rows to pack: the results of each chart
    images = body["images"] if isinstance(body.get("images"), dict) else {}
    found = sections(s, page, look)
    if kind == "csv":
        return exports.to_csv(title, found, False, {})
    return getattr(exports, "to_" + kind)(title, found, False, images, look)


def _look(sent, style: dict) -> Look:
    sent = sent if isinstance(sent, dict) else {}
    ok = lambda c: isinstance(c, str) and COLOR.fullmatch(c)  # noqa: E731
    look = Look(font=FONTS[style.get("font", "app")], head=FONTS[style.get("head") or style.get("font", "app")])
    if isinstance(colors := sent.get("colors"), list) and len(colors) == 8 and all(map(ok, colors)):
        look.colors = [c[1:].upper() for c in colors]
    for key in ("page", "surface", "ink", "soft", "line"):
        if ok(sent.get(key)):
            setattr(look, key, sent[key][1:].upper())
    return look


def _color(t: dict, look: Look) -> str:
    return t["paint"][1:].upper() if t.get("paint") else look.colors[MAIN.get(t["kind"], 0)]


def _bins(t: dict) -> list[str]:
    unit, out = t["unit"], []
    for a, b, _ in t["rows"]:
        out.append(f"Under {say(b, unit)}" if a is None and b is not None else "All" if a is None else f"{say(a, unit)} and up" if b is None
                   else say(a, unit) if t["whole"] and t["step"] == 1 else f"{say(a, unit)} to {say(b, unit)}")
    return out


# ---------------------------------------------------------------- the results of each chart, for Office and CSV
def sections(s: Studio, page: dict, look: Look) -> list[Section]:
    out = []
    for t in page["tiles"]:
        if not t.get("error") and t["rows"]:
            r = _result(s, t)
            r.color, r.note = _color(t, look), t.get("caption") or " "
            out.append(r)
    lines = [f"- **{k['label']}**: {say(k['value'], k['unit'])}" for k in page["kpis"]]
    only = [f"{s.dims[k]['label']}: {', '.join(s.show(k, v) for v in vs)}" for k, vs in s.picked.items()]
    only += [f"{s.numbers[c]['label']} " + " and ".join([f"from {say(a)}"] * (a is not None) + [f"below {say(b)}"] * (b is not None)) for c, (a, b) in s.ranges.items()]
    if s.date:
        only.append(f"{page['from']} to {page['to']}")
    text = "\n".join([f"{page['shown']:,} of {page['rows']:,} rows." + (f" Only {'; '.join(only)}." if only else ""), *lines])
    return [Section("Key numbers", text, out)]


def _result(s: Studio, t: dict) -> Result:
    kind, cols, by = t["kind"], t["columns"], t.get("dim")
    name = lambda v, k=by: s.show(k, v) if k and v is not None else "Other"  # noqa: E731

    def chart(shape, columns, rows, series=False, unit=t.get("unit", "")):
        y = columns[1:2] if series else columns[1:]
        return Result(t["id"], t["title"], columns, rows, {"type": shape, "title": t["title"], "columns": columns, "rows": rows, "x": columns[0], "y": y, "series": columns[2] if series else "", "unit": unit})

    if kind == "bar":
        return chart("bar" if t["upright"] else "horizontal_bar", cols[:2], [[name(r[0]), r[1]] for r in t["rows"]])
    if kind == "donut":
        return chart("donut", cols, [[name(r[0]), r[1]] for r in t["rows"]])
    if kind == "hist":
        return chart("bar", [t["name"], "Rows"], [[b, r[2]] for b, r in zip(_bins(t), t["rows"])], unit="")
    if kind == "scatter":
        rows = [[r[0], r[1], name(r[2])] for r in t["rows"]]
        return chart("scatter", cols[:3], rows, True, "") if by else chart("scatter", cols[:2], [r[:2] for r in rows], unit="")
    if kind == "stacked":
        return chart("stacked_bar", [cols[0], "Share (%)", cols[1]], [[name(r[0]), r[3], name(r[1], t["dim2"])] for r in t["rows"]], True, "%")
    if kind == "trend":
        rows = [[r[0], r[1], name(r[2])] for r in t["rows"]]
        shape = "area" if t["adds"] and not by else "line"
        return chart(shape, cols[:3], rows, True) if by else chart(shape, cols[:2], [r[:2] for r in rows])
    if kind == "radar":
        n = 3 if t["compared"] else 2
        return chart("radar" if n == 2 else "bar", cols[:n], [r[:n] for r in t["rows"]])
    if kind == "meters":
        n = 3 if t["compared"] else 2
        return chart("horizontal_bar", ["Value", *cols[2:1 + n]], [[f"{s.dims[r[0]]['label']}: {s.show(r[0], r[1])}", *r[2:1 + n]] for r in t["rows"]], unit="%")
    if kind == "heat":
        at = {(r[0], r[1]): r[2] for r in t["rows"]}
        return Result(t["id"], t["title"], [cols[0], *(name(x, t["dim2"]) for x in t["xs"])], [[name(y), *(at.get((y, x)) for x in t["xs"])] for y in t["ys"]])
    if kind == "box":
        return Result(t["id"], t["title"], cols, [[name(r[0]), *r[1:]] for r in t["rows"]])
    return Result(t["id"], t["title"], cols, [[r[0], r[1], *(name(v) for v in r[2:])] for r in t["rows"]])


# ---------------------------------------------------------------- one table for Power BI and Tableau
class Model:
    """The rows in view as one flat table, with a column for everything the charts split, count or place."""

    def __init__(self, s: Studio):
        self.s, self.taken, self.columns, self.order = s, {"data"}, {}, {}
        self.measures: dict[str, dict] = {}
        self.dax = lambda c: f"'Data'[{c}]"

    def column(self, key: str, name: str, sql: str, words=None) -> str:
        if key not in self.columns:
            self.columns[key] = {"name": _unique(name, self.taken), "sql": sql, "words": words}
        return self.columns[key]["name"]

    def number(self, col: str) -> str:
        return self.column("n:" + col, self.s.numbers[col]["label"], f"f.{quote(col)}")

    def names(self) -> str:
        c = self.s.title_col
        return self.column("title", exports.label(c), f"CAST(f.{quote(c)} AS VARCHAR)")

    def dim(self, by: str, count: int = 0) -> str:
        """A category, or its largest groups with the rest together. A hidden number keeps the order of the app, and so the colours."""
        s, d = self.s, self.s.dims[by]
        names = s._top(by, count) if count else s.ordered(by) or [v[0] for v in s.values(by)]
        if count and len(names) == len(s.values(by)):
            count = 0
            names = s.ordered(by) or names
        field = f"coalesce({d['sql']}, 'empty')"
        rank = {n: i for i, n in enumerate(names)}
        key = f"d:{by}:{count}"
        name = self.column(key, d["label"] + (f" (top {count})" if count else ""), field, lambda v: s.show(by, v) if v in rank or not count else "Other")
        self.order[name] = self.column(key + ":order", name + " order", field, lambda v: rank.get(v, 999))
        return name

    def when(self) -> str:
        grain, sql = self.s._bucket()
        return self.column("when", exports.label(grain), sql)

    def bins(self, t: dict) -> str:
        labels, x = _bins(t), f"f.{quote(t['col'])}"
        index = f"CAST(least({len(labels) - 1}, greatest(0, floor({x} / {t['step']!r} + 1e-9) - {round(t['start'] / t['step'])})) AS INTEGER)"
        name = self.column("b:" + t["col"], t["name"] + " range", index, lambda i: None if i is None else labels[i])
        self.order[name] = self.column("b:" + t["col"] + ":order", name + " order", index, lambda i: 999 if i is None else i)
        return name

    def add(self, name: str, dax: str, tableau: str, unit: str = "") -> str:
        """The same calculation in both languages. Used twice, it is written once."""
        if dax not in self.measures:
            self.measures[dax] = {"name": _unique(name, self.taken), "dax": dax, "tableau": tableau, "unit": unit}
        return self.measures[dax]["name"]

    def measure(self, key: str) -> str:
        m, (calc, _, rest) = self.s.measure(key), key.partition(":")
        if key == "rows":
            one = self.column("one", "Row", "1")
            return self.add(m["label"], "COUNTROWS('Data')", f"SUM([{one}])")
        if calc == "share":
            c = self.column("s:" + rest, m["label"] + " (1 = yes)", f"CASE WHEN f.{quote(rest)} THEN 1 ELSE 0 END")
            return self.add(m["label"], f"100 * AVERAGE({self.dax(c)})", f"100 * AVG([{c}])", "%")
        if calc in ("ratio", "pct"):
            a, b = map(self.number, rest.split(":"))
            both = f"KEEPFILTERS(NOT ISBLANK({self.dax(a)})), KEEPFILTERS(NOT ISBLANK({self.dax(b)}))"
            times = "100 * " if calc == "pct" else ""
            known = f"NOT ISNULL([{a}]) AND NOT ISNULL([{b}])"
            return self.add(m["label"], f"{times}DIVIDE(CALCULATE(SUM({self.dax(a)}), {both}), CALCULATE(SUM({self.dax(b)}), {both}))",
                            f"{times}SUM(IF {known} THEN [{a}] END) / SUM(IF {known} THEN [{b}] END)", m["unit"])
        c = self.number(rest)
        dax, tab = {"sum": ("SUM", "SUM"), "avg": ("AVERAGE", "AVG"), "median": ("MEDIAN", "MEDIAN"), "max": ("MAX", "MAX"), "min": ("MIN", "MIN")}[calc]
        return self.add(m["label"], f"{dax}({self.dax(c)})", f"{tab}([{c}])", m["unit"])

    def percentile(self, col: str, q: float, name: str) -> str:
        c = self.number(col)
        return self.add(f"{self.s.numbers[col]['label']}, {name}", f"PERCENTILE.INC({self.dax(c)}, {q})", f"PERCENTILE([{c}], {q})", self.s.numbers[col]["unit"])

    def share(self, by: str, value: str) -> str:
        c, word = self.dim(by), self.s.show(by, value)
        return self.add(f"{self.s.dims[by]['label']}: {word}", '100 * DIVIDE(CALCULATE(COUNTROWS(\'Data\'), KEEPFILTERS(%s = "%s")), COUNTROWS(\'Data\'))' % (self.dax(c), word.replace('"', '""')),
                        f"100 * AVG(IF [{c}] = {_tab_text(word)} THEN 1 ELSE 0 END)", "%")

    def rows(self) -> tuple[list[str], list[list]]:
        cols = list(self.columns.values())
        found = self.s.rows(f"SELECT {', '.join(c['sql'] for c in cols)} FROM {self.s.source}{self.s.where()}", MAX_MODEL_ROWS)
        return [c["name"] for c in cols], [[c["words"](v) if c["words"] else v for c, v in zip(cols, row)] for row in found]


def _tab_text(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def _places(tiles: list[dict], top: int) -> tuple[list[tuple], int]:
    """Where each chart goes on a page 1280 wide: rows of twelve columns, as on the screen."""
    rows, used = [[]], 0
    for t in tiles:
        if used + t["w"] > 12:
            rows.append([])
            used = 0
        rows[-1].append(t)
        used += t["w"]
    unit, out, y = (WIDTH - EDGE * 2 + GAP) / 12, [], top
    for row in (r for r in rows if r):
        high, x = max(t.get("h") or 300 for t in row) + 60, 0
        for t in row:
            out.append((t, round(EDGE + x * unit), y, round(t["w"] * unit - GAP), high))
            x += t["w"]
        y += high + GAP
    return out, y - GAP + EDGE


# ---------------------------------------------------------------- Power BI
def _lit(v) -> dict:
    return {"expr": {"Literal": {"Value": v if isinstance(v, str) else "true" if v is True else "false" if v is False else f"{v}D"}}}


def _str(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def _fill(color: str) -> dict:
    return {"solid": {"color": _lit(_str("#" + color))}}


def _m(name: str) -> dict:
    return {"field": {"Measure": {"Expression": {"SourceRef": {"Entity": "Data"}}, "Property": name}}, "queryRef": f"Data.{name}", "nativeQueryRef": name}


def _c(name: str, active: bool = False) -> dict:
    return {**bi_export._field("Data", name), **({"active": True} if active else {})}


def _box(kind: str, place: tuple, number: int, roles: dict | None = None, title: str = "", sort=None, objects: dict | None = None) -> dict:
    x, y, w, h = place
    visual: dict = {"visualType": kind, "objects": objects or {}, "drillFilterOtherVisuals": True}
    if roles:
        visual["query"] = {"queryState": {k: {"projections": p} for k, p in roles.items()}}
        if sort:
            visual["query"]["sortDefinition"] = {"sort": [{"field": sort[0]["field"], "direction": sort[1]}], "isDefaultSort": False}
        visual["visualContainerObjects"] = {"title": [{"properties": {"show": _lit(True), "text": _lit(_str(title))}}]}
    return {"$schema": SCHEMA + "item/report/definition/visualContainer/2.7.0/schema.json", "name": uuid.uuid4().hex[:20],
            "position": {"x": x, "y": y, "z": number * 1000, "width": w, "height": h, "tabOrder": number * 1000}, "visual": visual}


def _power_visual(m: Model, t: dict, place: tuple, number: int, look: Look) -> dict:
    s, kind, color = m.s, t["kind"], _color(t, look)
    box = lambda shape, roles, sort=None, **objects: _box(shape, place, number, roles, t["title"], sort, objects)  # noqa: E731
    one = lambda name: [{"properties": {"fill": _fill(color)}}]  # noqa: E731
    if kind == "bar":
        by, y = m.dim(t["by"]), m.measure(t["measure"])
        own = bool(s.ordered(t["by"]))
        return box("clusteredColumnChart" if t["upright"] else "clusteredBarChart", {"Category": [_c(by, True)], "Y": [_m(y)]},
                   (_c(by), "Ascending") if own else (_m(y), "Descending"), dataPoint=one(y), labels=[{"properties": {"show": _lit(True)}}])
    if kind == "donut":
        by, y = m.dim(t["by"], SLICES), m.measure(t["measure"])
        return box("donutChart", {"Category": [_c(by, True)], "Y": [_m(y)]}, (_c(by), "Ascending"), labels=[{"properties": {"show": _lit(True), "labelStyle": _lit("'Percent of total'")}}])
    if kind == "hist":
        by, c = m.bins(t), m.number(t["col"])
        y = m.add(f"Rows with {t['name']}", f"COUNT({m.dax(c)})", f"COUNT([{c}])")
        return box("clusteredColumnChart", {"Category": [_c(by, True)], "Y": [_m(y)]}, (_c(by), "Ascending"), dataPoint=one(y),
                   categoryAxis=[{"properties": {"innerPadding": _lit("5L")}}])
    if kind == "trend":
        x, y = m.when(), m.measure(t["measure"])
        roles = {"Category": [_c(x, True)], "Y": [_m(y)], **({"Series": [_c(m.dim(t["by"], 3))]} if t.get("by") else {})}
        return box("areaChart" if t["adds"] and not t.get("by") else "lineChart", roles, (_c(x), "Ascending"), **({} if t.get("by") else {"dataPoint": one(y)}))
    if kind == "scatter":
        a, b = (m.number(t[k]) for k in ("x", "y"))
        if s.title_col:  # one dot for each name
            ax, ay = (m.add(s.measure(f"avg:{t[k]}")["label"], f"AVERAGE({m.dax(c)})", f"AVG([{c}])", s.numbers[t[k]]["unit"]) for k, c in (("x", a), ("y", b)))
            roles = {"Category": [_c(m.names(), True)], "X": [_m(ax)], "Y": [_m(ay)]}
        else:
            roles = {"X": [_c(a)], "Y": [_c(b)]}
        if t.get("color"):
            roles["Series"] = [_c(m.dim(t["color"], 2))]
        return box("scatterChart", roles, **({} if t.get("color") else {"dataPoint": [{"properties": {"fill": _fill(color)}}]}))
    if kind == "stacked":
        by = m.dim(t["by"])
        return box("hundredPercentStackedBarChart", {"Category": [_c(by, True)], "Series": [_c(m.dim(t["by2"], 5))], "Y": [_m(m.measure("rows"))]}, (_c(by), "Ascending"))
    if kind == "heat":
        y = m.measure(t["measure"])
        end = lambda c: {"color": {"Literal": {"Value": _str("#" + c)}}}  # noqa: E731
        rule = {"linearGradient2": {"min": end(_mix(color, look.surface, .1)), "max": end(_mix(color, look.surface, .75)), "nullColoringStrategy": {"strategy": {"Literal": {"Value": "'noColor'"}}}}}
        back = {"solid": {"color": {"expr": {"FillRule": {"Input": _m(y)["field"], "FillRule": rule}}}}}
        return box("pivotTable", {"Rows": [_c(m.dim(t["by"]), True)], "Columns": [_c(m.dim(t["by2"]), True)], "Values": [_m(y)]},
                   values=[{"properties": {"backColor": back}, "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": f"Data.{y}"}}],
                   subTotals=[{"properties": {"rowSubtotals": _lit(False), "columnSubtotals": _lit(False)}}])
    if kind == "box":
        steps = [m.percentile(t["col"], q, n) for q, n in ((.05, "5% are below"), (.25, "25% are below"), (.5, "middle value"), (.75, "75% are below"), (.95, "95% are below"))]
        return box("tableEx", {"Values": [_c(m.dim(t["by"])), *map(_m, steps)]}, (_m(steps[2]), "Descending"))
    if kind == "radar":
        return box("clusteredBarChart", {"Y": [_m(m.measure(f"avg:{c}")) for c in t["cols"]]}, labels=[{"properties": {"show": _lit(True)}}])
    if kind == "meters":
        return box("multiRowCard", {"Values": [_m(m.share(k, v)) for k, v, *_ in t["rows"]]})
    y = m.measure(f"max:{t['col']}")
    values = [_c(m.names()), _m(y), *([_c(m.dim(t["dim"]))] if t.get("dim") else [])]
    return box("tableEx", {"Values": values}, (_m(y), "Ascending" if t.get("order") == "asc" else "Descending"))


def _mix(color: str, under: str, part: float) -> str:
    return "".join(f"{round(int(color[i:i + 2], 16) * part + int(under[i:i + 2], 16) * (1 - part)):02X}" for i in (0, 2, 4))


def _dax_format(unit: str) -> str:
    return '#,##0.0"%"' if unit == "%" else f'"{unit}"#,##0' if unit else "#,##0.##"


def to_pbip(title: str, s: Studio, spec: dict, page: dict, look: Look) -> bytes:
    m = Model(s)
    head = [{"textRuns": [{"value": title, "textStyle": {"fontFamily": look.head, "fontSize": "22pt", "fontWeight": "bold", "color": "#" + look.ink}}]}]
    visuals = [_box("textbox", (EDGE, 12, WIDTH - EDGE * 2, 52), 0, objects={"general": [{"properties": {"paragraphs": head}}]})]
    top = 76
    if page["kpis"]:
        wide = (WIDTH - EDGE * 2 + GAP) / len(page["kpis"])
        for i, k in enumerate(page["kpis"]):
            v = _box("card", (round(EDGE + i * wide), top, round(wide - GAP), 104), len(visuals), {"Values": [_m(m.measure(k["id"]))]}, k["label"],
                     objects={"categoryLabels": [{"properties": {"show": _lit(False)}}], "labels": [{"properties": {"fontSize": _lit(24), "labelDisplayUnits": _lit(1), "color": _fill(look.ink)}}]})
            visuals.append(v)
        top += 104 + GAP
    placed, height = _places([t for t in page["tiles"] if not t.get("error")], top)
    for t, *place in placed:
        visuals.append(_power_visual(m, t, tuple(place), len(visuals), look))
    m.measure("rows")  # so the table is never empty
    columns, rows = m.rows()
    table = _model_table("Data", columns, rows)
    helpers = set(m.order.values())
    for c in table["columns"]:
        if c["name"] in helpers:
            c.update(isHidden=True, summarizeBy="none")
        if c["name"] in m.order:
            c["sortByColumn"] = m.order[c["name"]]
    table["measures"] = [{"name": x["name"], "expression": x["dax"], "formatString": _dax_format(x["unit"])} for x in m.measures.values()]
    color = lambda c: {"solid": {"color": "#" + c}}  # noqa: E731
    text = {"fontFace": look.font, "color": "#" + look.ink}
    theme = {"name": "Analyst", "dataColors": ["#" + c for c in look.colors], "background": "#" + look.surface, "foreground": "#" + look.ink, "tableAccent": "#" + look.colors[0],
             "textClasses": {"label": {**text, "fontSize": 10}, "title": {**text, "fontFace": look.head, "fontSize": 13}, "header": text, "callout": {**text, "fontFace": look.head, "fontSize": 24}},
             "visualStyles": {"*": {"*": {
                 "background": [{"show": True, "color": color(look.surface), "transparency": 0}],
                 "border": [{"show": True, "color": color(look.line), "radius": 12}],
                 "title": [{"show": True, "fontColor": color(look.ink), "fontFamily": look.head, "fontSize": 13, "bold": True}],
                 "categoryAxis": [{"labelColor": color(look.soft), "fontFamily": look.font, "showAxisTitle": False}], "valueAxis": [{"fontFamily": look.font, "labelColor": color(look.soft), "showAxisTitle": False, "gridlineColor": color(look.line)}],
                 "legend": [{"labelColor": color(look.soft), "fontFamily": look.font}], "labels": [{"color": color(look.soft), "fontFamily": look.font}]}},
                 **{k: {"*": {p: [{"fontFamily": look.font}] for p in parts}} for k, parts in {"tableEx": ("values", "columnHeaders", "total"), "pivotTable": ("values", "columnHeaders", "rowHeaders"), "multiRowCard": ("dataLabels", "categoryLabels")}.items()},
                 "card": {"*": {"labels": [{"color": color(look.ink), "fontFamily": look.head}]}},
                 "scatterChart": {"*": {"categoryAxis": [{"showAxisTitle": True, "titleColor": color(look.soft)}], "valueAxis": [{"showAxisTitle": True, "titleColor": color(look.soft)}]}},
                 "textbox": {"*": {"background": [{"show": False}], "border": [{"show": False}]}},
                 "page": {"*": {"background": [{"color": color(look.page), "transparency": 0}], "outspace": [{"color": color(look.page), "transparency": 0}]}}}}
    notes = ["", "Choose something in one chart to filter the others.", f"The file holds the {page['shown']:,} rows that were in view when it was saved."]
    if any(t["kind"] in ("box", "radar") for t in page["tiles"]):
        notes.append("Power BI has no built-in box plot or radar chart, so those are shown as a table and as bars.")
    return bi_export.pack_pbip(title, [table], [(height, visuals)], theme, notes)


# ---------------------------------------------------------------- Tableau
class Sheets:
    """Worksheets that share one data source, so a choice in one can filter the rest."""

    def __init__(self, m: Model, look: Look):
        self.m, self.look, self.out, self.taken = m, look, [], set()

    def ref(self, name: str, kind: str = "dim") -> str:
        """dim: a category. raw: a number or date as it is. calc: a calculation."""
        short = {"dim": f"none:{name}:nk", "raw": f"none:{name}:qk", "calc": f"usr:{name}:qk"}[kind]
        self.used[name] = (short, kind)
        return f"[federated.data].[{short}]"

    def draw(self, title: str, mark: str, make, color: str = "", raw: bool = False, big: bool = False) -> str:
        """make() returns rows, columns, marks as {encoding: field} and the sort."""
        self.used: dict[str, tuple] = {}
        rows, cols, marks, sort = make()
        name = _unique(title, self.taken, 90)
        self.out.append({"name": name, "used": self.used, "rows": rows, "cols": cols, "marks": marks, "sort": sort, "mark": mark, "color": color, "raw": raw, "big": big})
        return name

    def xml(self, w: dict, defs: dict[str, str]) -> str:
        parts = "".join(defs[n] for n in dict.fromkeys(self.needs(w["used"])))
        inst = "".join(f"<column-instance column={quoteattr(f'[{n}]')} derivation='{'User' if k == 'calc' else 'None'}' name={quoteattr(f'[{short}]')} pivot='key' type='{'nominal' if k == 'dim' else 'quantitative'}'/>" for n, (short, k) in w["used"].items())
        marks = "".join(f"<{tag} column={quoteattr(f)}/>" for tag, f in w["marks"])
        look = self.look
        size = "<style-rule element='cell'><format attr='font-size' value='20'/><format attr='text-align' value='center'/></style-rule>" if w["big"] else ""
        paint = f"<format attr='mark-color' value='#{w['color'].lower()}'/>" if w["color"] else ""
        labels = "<format attr='mark-labels-show' value='true'/>" if any(t == "text" for t, _ in w["marks"]) else ""
        return (f"<worksheet name={quoteattr(w['name'])}><layout-options><title><formatted-text><run bold='true' fontcolor='#{look.ink.lower()}' fontname={quoteattr(look.head)} fontsize='{10 if w['big'] else 12}'>{escape(w['name'])}</run></formatted-text></title></layout-options>"
                f"<table><view><datasources><datasource caption='Data' name='federated.data'/></datasources><datasource-dependencies datasource='federated.data'>{parts}{inst}</datasource-dependencies>{w['sort']}"
                f"<aggregation value='{'false' if w['raw'] else 'true'}'/></view><style>{size}<style-rule element='gridline'><format attr='stroke-color' scope='cols' value='#{look.line.lower()}'/><format attr='stroke-color' scope='rows' value='#{look.line.lower()}'/></style-rule><style-rule element='table'><format attr='background-color' value='#{look.surface.lower()}'/></style-rule></style>"
                f"<panes><pane><view><breakdown value='auto'/></view><mark class='{w['mark']}'/>{f'<encodings>{marks}</encodings>' if marks else ''}<style><style-rule element='mark'>{labels}{paint}</style-rule></style></pane></panes>"
                f"<rows>{escape(w['rows'])}</rows><cols>{escape(w['cols'])}</cols></table></worksheet>")

    def needs(self, used) -> list[str]:
        """A calculation comes with the columns in its formula."""
        calc = {x["name"]: x["tableau"] for x in self.m.measures.values()}
        return [n for u in used for n in [*re.findall(r"\[([^\]]+)\]", calc.get(u, "")), u]]


def _tableau_chart(d: Sheets, t: dict) -> str | None:
    m, s, kind, color = d.m, d.m.s, t["kind"], _color(t, d.look)

    def sort(field: str, by: str, down: bool = False) -> str:
        return f"<sort class='computed' column={quoteattr(field)} direction='{'DESC' if down else 'ASC'}' using={quoteattr(by)}/>"

    def ranked(name: str) -> tuple[str, str]:
        order = m.order[name]
        field = d.ref(name)
        return field, sort(field, d.ref(m.add(order + " of group", f"MIN({m.dax(order)})", f"MIN([{order}])"), "calc"))

    if kind == "bar":
        def make():
            by, y = m.dim(t["by"]), d.ref(m.measure(t["measure"]), "calc")
            field, own = ranked(by)
            how = own if s.ordered(t["by"]) else sort(field, y, True)
            return (y, field, [("text", y)], how) if t["upright"] else (field, y, [("text", y)], how)
        return d.draw(t["title"], "Bar", make, color)
    if kind == "donut":
        def make():
            y = d.ref(m.measure(t["measure"]), "calc")
            field, own = ranked(m.dim(t["by"], SLICES))
            return "", "", [("color", field), ("wedge-size", y), ("text", y)], own
        return d.draw(t["title"], "Pie", make)
    if kind == "hist":
        def make():
            c = m.number(t["col"])
            field, own = ranked(m.bins(t))
            return d.ref(m.add(f"Rows with {t['name']}", f"COUNT({m.dax(c)})", f"COUNT([{c}])"), "calc"), field, [], own
        return d.draw(t["title"], "Bar", make, color)
    if kind == "trend":
        def make():
            marks, own = [], ""
            if t.get("by"):
                field, own = ranked(m.dim(t["by"], 3))
                marks = [("color", field)]
            return d.ref(m.measure(t["measure"]), "calc"), d.ref(m.when(), "raw"), marks, own
        return d.draw(t["title"], "Area" if t["adds"] and not t.get("by") else "Line", make, "" if t.get("by") else color)
    if kind == "scatter":
        def make():
            marks = [("color", d.ref(m.dim(t["color"], 2)))] if t.get("color") else []
            marks += [("lod", d.ref(m.names()))] if s.title_col else []
            return d.ref(m.number(t["y"]), "raw"), d.ref(m.number(t["x"]), "raw"), marks, ""
        return d.draw(t["title"], "Circle", make, "" if t.get("color") else color, raw=True)
    if kind == "stacked":
        def make():
            part = m.dim(t["by2"], 5)
            field, own = ranked(m.dim(t["by"]))
            inner, also = ranked(part)
            one = m.column("one", "Row", "1")
            y = m.add(f"Share by {s.dims[t['by2']]['label']} (%)", f"-- share of {part}", f"100 * SUM([{one}]) / MIN({{EXCLUDE [{part}], [{m.order[part]}] : SUM([{one}])}})", "%")
            return field, d.ref(y, "calc"), [("color", inner)], own + also
        return d.draw(t["title"], "Bar", make)
    if kind == "heat":
        def make():
            (a, one), (b, two), y = ranked(m.dim(t["by"])), ranked(m.dim(t["by2"])), d.ref(m.measure(t["measure"]), "calc")
            return a, b, [("color", y), ("text", y)], one + two
        return d.draw(t["title"], "Square", make)
    if kind == "box":
        def make():
            q1, q3 = m.percentile(t["col"], .25, "25% are below"), m.percentile(t["col"], .75, "75% are below")
            c = m.number(t["col"])
            wide = m.add(f"Middle half of {s.numbers[t['col']]['label']}", f"-- range of {c}", f"PERCENTILE([{c}], 0.75) - PERCENTILE([{c}], 0.25)", s.numbers[t["col"]]["unit"])
            mid = d.ref(m.percentile(t["col"], .5, "middle value"), "calc")
            field = d.ref(m.dim(t["by"]))
            return field, d.ref(q1, "calc"), [("size", d.ref(wide, "calc")), ("tooltip", mid), ("tooltip", d.ref(q3, "calc"))], sort(field, mid, True)
        return d.draw(f"{t['title']} (middle half)", "GanttBar", make, color)
    return None


def to_twbx(title: str, s: Studio, spec: dict, page: dict, look: Look) -> bytes:
    from tableauhyperapi import HyperProcess, Telemetry
    m = Model(s)
    d = Sheets(m, look)
    zones, single, top = [], [], 64
    if page["kpis"]:
        wide = (WIDTH - EDGE * 2 + GAP) / len(page["kpis"])
        for i, k in enumerate(page["kpis"]):
            def make(key=k["id"]):
                return "", "", [("text", d.ref(m.measure(key), "calc"))], ""
            zones.append((d.draw(k["label"], "Text", make, big=True), round(EDGE + i * wide), top, round(wide - GAP), 104))
        top += 104 + GAP
    placed, height = _places([t for t in page["tiles"] if not t.get("error") and t["rows"]], top)
    for t, *place in placed:
        sheet = _tableau_chart(d, t)
        if not sheet:  # several columns side by side or a short list: its own small table with the results
            r = _result(s, t)
            r.color = _color(t, look)
            if r.chart:
                r.chart["type"] = "horizontal_bar"
            else:
                r = Result(r.id, r.title, r.columns[:2], [row[:2] for row in r.rows], {"type": "horizontal_bar", "x": r.columns[0], "y": [r.columns[1]], "series": "", "unit": ""})
            sheet = _unique(t["title"], d.taken, 90)
            single.append((sheet, r))
        zones.append((sheet, *place))
    m.measure("rows")
    columns, rows = m.rows()
    kinds = [kind_of([r[i] for r in rows]) for i in range(len(columns))]
    types = {"integer": "integer", "number": "real", "boolean": "boolean", "date": "date", "text": "string"}
    helpers = set(m.order.values())
    numbers = {c["name"] for k, c in m.columns.items() if k[:2] in ("n:", "s:") or k == "one"} | helpers
    defs = {}
    for c, k in zip(columns, kinds):
        role = "role='measure' type='quantitative'" if c in numbers else f"role='dimension' type='{'ordinal' if k == 'date' else 'nominal'}'"
        defs[c] = f"<column caption={quoteattr(c)} datatype='{types[k]}'{' hidden=' + quoteattr('true') if c in helpers else ''} name={quoteattr(f'[{c}]')} {role}/>"
    for x in m.measures.values():
        fmt = quoteattr("*" + _dax_format(x["unit"]).replace(".##", ".0" if x["name"] not in helpers and ("AV" in x["tableau"] or "/" in x["tableau"]) else ""))
        defs[x["name"]] = f"<column caption={quoteattr(x['name'])} datatype='real' default-format={fmt} name={quoteattr('[' + x['name'] + ']')} role='measure' type='quantitative'><calculation class='tableau' formula={quoteattr(x['tableau'])}/></column>"
    # The same colours as in the app, by name.
    paints = []
    for w in d.out:
        for tag, field in w["marks"]:
            name = next((n for n, (short, k) in w["used"].items() if k == "dim" and field.endswith(f"[{short}]")), None)
            if tag == "color" and name and name not in [p[0] for p in paints]:
                i, j = columns.index(name), columns.index(m.order[name])
                ranks = sorted({(r[j], r[i]) for r in rows})
                paints.append((name, "".join(f"<map to='#{look.colors[min(rank, len(ranks) - 1) % 8].lower()}'><bucket>{escape(chr(34) + str(v) + chr(34))}</bucket></map>" for rank, v in ranks)))
    inst = "".join(f"<column-instance column={quoteattr(f'[{n}]')} derivation='None' name={quoteattr(f'[none:{n}:nk]')} pivot='key' type='nominal'/>" for n, _ in paints)
    maps = "".join(f"<encoding attr='color' field={quoteattr(f'[none:{n}:nk]')} type='palette'>{x}</encoding>" for n, x in paints)
    style = f"<style><style-rule element='mark'>{maps}</style-rule></style>" if maps else ""
    connection = ("<connection class='federated'><named-connections><named-connection caption='data.hyper' name='hyper.data'><connection authentication='auth-none' author-locale='en_US' class='hyper' dbname='Data/Extracts/data.hyper' "
                  "default-settings='yes' schema='Extract' sslmode='' tablename='Extract' username='tableau_internal_user'/></named-connection></named-connections><relation connection='hyper.data' name='Extract' table='[Extract].[Extract]' type='table'/></connection>")
    sources = [f"<datasource caption='Data' inline='true' name='federated.data' version='18.1'>{connection}<aliases enabled='yes'/>{''.join(defs.values())}{inst}{style}</datasource>"]
    sheets = [d.xml(w, defs) for w in d.out]
    out, name = io.BytesIO(), exports.file_name(title)
    with tempfile.TemporaryDirectory(prefix="analyst_twb_", ignore_cleanup_errors=True) as tmp, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        files = [Path(tmp) / "data.hyper"]
        with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hyper:
            _write_hyper(files[0], columns, kinds, rows, hyper)
            for i, (sheet, r) in enumerate(single, 1):
                cols, lines = exports.long_rows(r)
                cols = [re.sub(r"[\[\]]", " ", c) for c in cols]
                sorts = [kind_of([row[j] for row in lines]) for j in range(len(cols))]
                files.append(Path(tmp) / f"chart_{i}.hyper")
                _write_hyper(files[-1], cols, sorts, lines, hyper)
                source, view = _tableau_sheet(r, sheet, f"federated.chart{i}", files[-1].name, cols, sorts)
                sources.append(source)
                sheets.append(view.replace("<style/>", f"<style><style-rule element='table'><format attr='background-color' value='#{look.surface.lower()}'/></style-rule></style>", 1))
        board = _unique(title, d.taken, 90)
        across, down = 100000 / WIDTH, 100000 / height
        places = "".join(f"<zone h='{round(h * down)}' id='{i}' name={quoteattr(n)} w='{round(w * across)}' x='{round(x * across)}' y='{round(y * down)}'/>" for i, (n, x, y, w, h) in enumerate(zones, 5))
        heading = f"<zone h='{round(44 * down)}' id='4' type-v2='title' w='{round((WIDTH - 2 * EDGE) * across)}' x='{round(EDGE * across)}' y='{round(12 * down)}'/>"
        names = [n for n, *_ in zones]
        windows = "".join(f"<window class='worksheet' name={quoteattr(n)}><cards><edge name='left'><strip size='160'><card type='pages'/><card type='filters'/><card type='marks'/></strip></edge>"
                          "<edge name='top'><strip size='2147483647'><card type='columns'/></strip><strip size='2147483647'><card type='rows'/></strip><strip size='31'><card type='title'/></strip></edge></cards></window>" for n in names)
        views = "".join(f"<viewpoint name={quoteattr(n)}><zoom type='entire-view'/></viewpoint>" for n in names)
        action = (f"<actions><action caption='Filter by click' name='[Action1]'><activation auto-clear='true' type='on-select'/><source dashboard={quoteattr(board)} type='sheet'/>"
                  f"<command command='tsc:tsl-filter'><param name='special-fields' value='all'/><param name='target' value={quoteattr(board)}/></command></action></actions>")
        xml = ("<?xml version='1.0' encoding='utf-8' ?>\n"
               "<workbook original-version='18.1' source-build='2024.1.0 (20241.24.0312.1557)' source-platform='win' version='18.1' xmlns:user='http://www.tableausoftware.com/xml/user'>"
               f"<preferences><color-palette custom='true' name='Analyst' type='regular'>{''.join(f'<color>#{c.lower()}</color>' for c in look.colors)}</color-palette></preferences>"
               f"<style><style-rule element='all'><format attr='font-family' value={quoteattr(look.font)}/><format attr='color' value='#{look.ink.lower()}'/></style-rule></style>"
               f"<datasources>{''.join(sources)}</datasources>{action}<worksheets>{''.join(sheets)}</worksheets>"
               f"<dashboards><dashboard name={quoteattr(board)}><style><style-rule element='table'><format attr='background-color' value='#{look.page.lower()}'/></style-rule></style><size maxheight='{height}' maxwidth='{WIDTH}' minheight='{height}' minwidth='{WIDTH}'/>"
               f"<zones><zone h='100000' id='3' type-v2='layout-basic' w='100000' x='0' y='0'>{heading}{places}</zone></zones></dashboard></dashboards>"
               f"<windows><window class='dashboard' maximized='true' name={quoteattr(board)}><viewpoints>{views}</viewpoints><active id='-1'/></window>{windows}</windows></workbook>")
        z.writestr(f"{name}.twb", xml)
        for file in files:
            z.write(file, f"Data/Extracts/{file.name}")
    return out.getvalue()

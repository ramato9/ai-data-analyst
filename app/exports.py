"""Turns saved answers and dashboard cards into files: Office, PDF, data, Tableau and Power BI.

Everything comes from results that are already stored. The model is not asked again.
"""
from __future__ import annotations

import base64
import binascii
import csv
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .workspace import DataError, Workspace

COLORS = ["257DE0", "F47230", "00B894", "F2A600", "EE7FAC", "008A17", "6A4CE2", "EC4647"]
INK, SOFT = "14202B", "51606D"
PDF_TIMEOUT = 180  # seconds; a busy computer can be very slow to start a browser
TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf", "csv": "application/zip", "png": "application/zip",
    "twbx": "application/octet-stream", "pbip": "application/zip",
}


@dataclass
class Result:
    """One chart or table, ready to be written anywhere."""
    id: str
    title: str
    columns: list[str]
    rows: list[list]
    chart: dict | None = None
    color: str = ""  # for a chart in one colour: six hex digits
    note: str = ""   # a sentence under the chart


@dataclass
class Look:
    """Colours (six hex digits) and fonts. What is written here is the app's own look."""
    colors: list[str] = field(default_factory=lambda: COLORS)
    font: str = "Segoe UI"
    head: str = "Segoe UI"
    page: str = "FFFFFF"
    surface: str = "FFFFFF"
    ink: str = INK
    soft: str = SOFT
    line: str = "E7E7E7"


@dataclass
class Section:
    title: str
    text: str = ""
    results: list[Result] = field(default_factory=list)
    code: list[tuple[str, str]] = field(default_factory=list)


def collect(ws: Workspace, kind: str, ids: list[str]) -> list[Section]:
    if kind == "dashboard":
        results = [_result(c["id"], c["title"], c["view"]) for c in ws.board() if not ids or c["id"] in ids]
        sections = [Section(ws.meta["name"], results=[r for r in results if r])]
        return sections if sections[0].results else []
    out = []
    for t in ws.chat():
        if t["status"] != "done" or (ids and t["id"] not in ids):
            continue
        charts = [r for s in t["steps"] if s["ok"] and s["view"].get("chart") and (r := _result(s["id"], "", s["view"]))]
        tables = [r for s in t["steps"] if s["ok"] and s["tool"] == "run_sql" and (r := _result(s["id"], s["args"].get("purpose", "Result"), s["view"]))]
        code = [(s["args"].get("purpose", ""), s["args"].get("sql") or s["args"].get("code", "")) for s in t["steps"]
                if s["ok"] and (s["args"].get("sql") or s["args"].get("code"))]
        out.append(Section(t["question"], t["answer"], charts or tables[-1:], code))
    return out


def _result(rid: str, title: str, view: dict) -> Result | None:
    if chart := view.get("chart"):
        return Result(rid, title or chart["title"], chart["columns"], chart["rows"], chart)
    return Result(rid, title, view["columns"], view["rows"]) if view.get("rows") else None


# ---------------------------------------------------------------- shared helpers
def label(name) -> str:
    text = str(name).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def as_date(v):
    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}.*)?", v):
        try:
            return date.fromisoformat(v) if len(v) == 10 else datetime.fromisoformat(v).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def kind_of(values) -> str:
    seen = [v for v in values if v is not None]
    if seen and all(isinstance(v, bool) for v in seen):
        return "boolean"
    if seen and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in seen):
        return "integer" if all(isinstance(v, int) for v in seen) else "number"
    if seen and all(as_date(v) is not None for v in seen):
        return "date"
    return "text"


def series_of(r: Result) -> tuple[list, dict[str, list]]:
    """Category labels, and one list of values per series."""
    c = r.chart
    xs = list(dict.fromkeys(row[0] for row in r.rows))
    if all(as_date(x) for x in xs):
        xs.sort()
    at = {x: i for i, x in enumerate(xs)}
    out: dict[str, list] = {}
    for row in r.rows:
        pairs = [(str(row[-1]) if row[-1] is not None else "empty", row[1])] if c["series"] else [
            (label(y), row[i + 1]) for i, y in enumerate(c["y"])]
        for name, v in pairs:
            out.setdefault(name, [None] * len(xs))[at[row[0]]] = v
    return ["empty" if x is None else x for x in xs], out


def long_rows(r: Result) -> tuple[list[str], list[list]]:
    """x, series, value: one shape for every chart, which Tableau and Power BI can both plot."""
    c, x = r.chart, label(r.chart["x"])
    y = label(c["y"][0]) if len(c["y"]) == 1 else "Value"
    y = y if y != x else y + " value"
    if c["series"]:
        s = label(c["series"])
        return [x, s if s not in (x, y) else s + " group", y], [[row[0], row[-1], row[1]] for row in r.rows]
    if len(c["y"]) == 1:
        return [x, y], [[row[0], row[1]] for row in r.rows]
    return [x, "Measure", y], [[row[0], label(name), row[i + 1]] for row in r.rows for i, name in enumerate(c["y"])]


def blocks(md: str) -> list[tuple[str, object]]:
    """The answer's Markdown as ('heading' | 'bullet' | 'text' | 'table', content)."""
    out: list[tuple[str, object]] = []
    table: list[list[str]] = []
    for line in [*md.replace("\r", "").split("\n"), ""]:
        s = line.strip()
        if s.startswith("|") or (table and "|" in s):
            if not re.fullmatch(r"[|\s:-]+", s):
                table.append([c.strip() for c in s.strip("|").split("|")])
            continue
        if table:
            out.append(("table", table))
            table = []
        if not s or re.fullmatch(r"([-*_]\s*){3,}", s) or s.startswith("```"):
            continue
        if m := re.match(r"#{1,4}\s+(.*)", s):
            out.append(("heading", m[1]))
        elif m := re.match(r"(?:[-*•]|\d+[.)])\s+(.*)", s):
            out.append(("bullet", m[1]))
        else:
            out.append(("text", s.lstrip("> ")))
    return out


def runs(text: str) -> list[tuple[str, bool]]:
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("`", "")
    return [(re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", part), i % 2 == 1) for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)) if part]


def plain(text: str) -> str:
    return "".join(t for t, _ in runs(text))


def cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    return f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) and abs(v) >= 10000 else str(v)


def file_name(text: str, fallback: str = "report") -> str:
    return re.sub(r"[^\w-]+", "-", text).strip("-_")[:60] or fallback


def image_bytes(images: dict, rid: str) -> bytes | None:
    data = images.get(rid, "")
    if not isinstance(data, str) or not data.startswith("data:image/png;base64,"):
        return None
    try:
        raw = base64.b64decode(data.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw if raw.startswith(b"\x89PNG") else None


# ---------------------------------------------------------------- Word
def to_docx(title: str, sections: list[Section], code: bool, images: dict, look: Look | None = None) -> bytes:
    look = look or Look()
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor
    doc = Document()
    for sec in doc.sections:
        sec.left_margin = sec.right_margin = Cm(2.2)
        sec.top_margin = sec.bottom_margin = Cm(2)
    for style, size in (("Normal", 11), ("Title", 26), ("Heading 1", 17), ("Heading 2", 13)):
        st = doc.styles[style]
        st.font.name, st.font.size, st.font.color.rgb = look.font if style == "Normal" else look.head, Pt(size), RGBColor.from_string(INK)
        fonts = st.element.get_or_add_rPr().get_or_add_rFonts()
        for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            fonts.attrib.pop(qn(a), None)

    def write(p, text):
        for t, bold in runs(text):
            p.add_run(t).bold = bold

    def flag(parent, name, **attrs):
        el = OxmlElement(name)
        for k, v in attrs.items():
            el.set(qn("w:" + k), v)
        parent.append(el)
        return el

    def table(rows, limit=30, raw=False):
        width = max(len(r) for r in rows)
        t = doc.add_table(rows=0, cols=width)
        numeric = [any(isinstance(r[j], (int, float)) for r in rows[1:] if j < len(r)) for j in range(width)]
        for i, row in enumerate(rows[: limit + 1]):
            line = t.add_row()
            props = line._tr.get_or_add_trPr()
            flag(props, "w:cantSplit")
            if not i:
                flag(props, "w:tblHeader")  # repeated when the table runs on to another page
            for j, v in enumerate(row):
                p = line.cells[j].paragraphs[0]
                p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(2)
                p.paragraph_format.keep_with_next = i < 2
                if numeric[j]:
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for text, bold in [(cell_text(v), False)] if raw else runs(cell_text(v)):
                    p.add_run(text).bold = bold or not i
                borders = flag(line.cells[j]._tc.get_or_add_tcPr(), "w:tcBorders")
                flag(borders, "w:bottom", val="single", sz="4" if i else "8", space="0", color="D9E1E7" if i else INK)
        if len(rows) - 1 > limit:
            doc.add_paragraph(f"First {limit} of {len(rows) - 1} rows. The Excel or CSV export has all of them.")

    doc.core_properties.title, doc.core_properties.author = title, "AI Data Analyst"
    doc.add_paragraph(title, "Title")
    for s in sections:
        if s.title != title:
            doc.add_heading(s.title, 1)
        for kind, body in blocks(s.text):
            if kind == "table":
                table(body)
            elif kind == "heading":
                doc.add_heading(plain(body), 2)
            else:
                write(doc.add_paragraph(style="List Bullet" if kind == "bullet" else None), body)
        for r in s.results:
            png = image_bytes(images, r.id)
            if png:
                if r.note:  # the picture of a dashboard chart has no title of its own
                    doc.add_heading(r.title, 2)
                doc.add_picture(io.BytesIO(png), width=Cm(16.4))
            else:
                doc.add_heading(r.title, 2)
                table([[label(c) for c in r.columns], *r.rows], raw=True)
            if r.note.strip():
                doc.add_paragraph(r.note)
        if code and s.code:
            doc.add_heading("How it was worked out", 2)
            for purpose, source in s.code:
                write(doc.add_paragraph(), f"**{purpose}**")
                run = doc.add_paragraph().add_run(source)
                run.font.name, run.font.size = "Consolas", Pt(9)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- PowerPoint, with charts that stay editable
def to_pptx(title: str, sections: list[Section], code: bool, images: dict, look: Look | None = None) -> bytes:
    look = look or Look()
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData, XyChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE as T, XL_LEGEND_POSITION, XL_MARKER_STYLE
    from pptx.util import Inches, Pt
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    deck.core_properties.title, deck.core_properties.author = title, "AI Data Analyst"

    def slide(heading, size=26):
        s = deck.slides.add_slide(deck.slide_layouts[5])
        if look.page != "FFFFFF":
            s.background.fill.solid()
            s.background.fill.fore_color.rgb = RGBColor.from_string(look.page)
        h = s.shapes.title
        h.left, h.top, h.width, h.height = Inches(.7), Inches(.45), Inches(11.9), Inches(1)
        h.text_frame.word_wrap = True
        h.text_frame.text = heading
        style(h.text_frame.paragraphs[0], size if len(heading) < 90 else 20, True, face=look.head)
        return s

    def style(p, size, bold=None, color=look.ink, face=look.font):
        from pptx.enum.text import PP_ALIGN
        p.alignment = PP_ALIGN.LEFT
        for r in p.runs:
            r.font.size, r.font.name, r.font.color.rgb = Pt(size), face, RGBColor.from_string(color)
            if bold is not None:
                r.font.bold = bold

    def words(heading, items):
        pages, page, used = [], [], 0
        for kind, body in items:
            lines = 1 + len(body) // 95
            if page and used + lines > 11:
                pages.append(page)
                page, used = [], 0
            page.append((kind, body))
            used += lines
        for page in pages + ([page] if page else []):
            box = slide(heading).shapes.add_textbox(Inches(.7), Inches(1.7), Inches(11.9), Inches(5.2)).text_frame
            box.word_wrap = True
            for i, (kind, body) in enumerate(page):
                p = box.paragraphs[0] if not i else box.add_paragraph()
                for t, bold in [("•  ", False)] * (kind == "bullet") + runs(body):
                    r = p.add_run()
                    r.text, r.font.bold = t, bold or kind == "heading"
                p.space_after = Pt(9)
                style(p, 18)

    def grid(heading, rows, limit=12):
        rows, more = rows[: limit + 1], len(rows) - 1 - limit
        cols = min(8, max(len(r) for r in rows))
        s = slide(heading)
        t = s.shapes.add_table(len(rows), cols, Inches(.7), Inches(1.7), Inches(11.9), Inches(.38 * len(rows))).table
        for i, row in enumerate(rows):
            for j in range(cols):
                c = t.cell(i, j)
                c.text = plain(cell_text(row[j] if j < len(row) else ""))
                style(c.text_frame.paragraphs[0], 13, i == 0, "FFFFFF" if i == 0 else look.ink)
                c.fill.solid()
                c.fill.fore_color.rgb = RGBColor.from_string("16324F" if i == 0 else look.surface if look.page != "FFFFFF" else "F5F8FA" if i % 2 else "FFFFFF")
        if more > 0:
            note = s.shapes.add_textbox(Inches(.7), Inches(6.9), Inches(8), Inches(.4)).text_frame
            note.text = f"First {limit} of {more + limit} rows"
            style(note.paragraphs[0], 12, color=look.soft)

    def chart(r):
        kind = r.chart["type"]
        if kind == "scatter":
            data = XyChartData()
            groups: dict[str, list] = {}
            for row in r.rows:
                groups.setdefault(str(row[-1]) if r.chart["series"] else label(r.chart["y"][0]), []).append(row)
            for name, rows in groups.items():
                s = data.add_series(name)
                for row in rows:
                    if row[0] is not None and row[1] is not None:
                        s.add_data_point(row[0], row[1])
            names, shape = list(groups), T.XY_SCATTER
        else:
            xs, series = series_of(r)
            data = CategoryChartData(number_format=number_format(r))
            data.categories = [as_date(x) if as_date(x) else str(x) for x in xs] if all(as_date(x) for x in xs) else [str(x) for x in xs]
            for name, values in series.items():
                data.add_series(name, values)
            names = list(series)
            shape = {"bar": T.COLUMN_CLUSTERED, "horizontal_bar": T.BAR_CLUSTERED, "stacked_bar": T.COLUMN_STACKED,
                     "line": T.LINE, "area": T.AREA, "donut": T.DOUGHNUT, "radar": T.RADAR}[kind]
        page = slide(r.title)
        c = page.shapes.add_chart(shape, Inches(.7), Inches(1.6), Inches(11.9), Inches(5 if r.note.strip() else 5.4), data).chart
        if r.note.strip():
            under = page.shapes.add_textbox(Inches(.7), Inches(6.7), Inches(11.9), Inches(.5)).text_frame
            under.word_wrap, under.text = True, r.note
            style(under.paragraphs[0], 14, color=look.soft)
        c.has_title = False
        c.font.size, c.font.name, c.font.color.rgb = Pt(13), look.font, RGBColor.from_string(look.ink)
        c.has_legend = len(names) > 1 or kind == "donut"
        if c.has_legend:
            c.legend.position, c.legend.include_in_layout = XL_LEGEND_POSITION.TOP, False
        if kind == "donut":
            c.legend.position, plot = XL_LEGEND_POSITION.RIGHT, c.plots[0]
            plot.has_data_labels = True
            plot.data_labels.show_percentage, plot.data_labels.show_value = True, False
            plot.data_labels.number_format, plot.data_labels.number_format_is_linked = '[<0.04]"";0%', False  # no room for a number on a thin slice
            for i in range(len(r.rows)):
                fill = plot.series[0].points[i].format.fill
                fill.solid()
                fill.fore_color.rgb = RGBColor.from_string(look.colors[i % 8])
            return
        c.value_axis.major_gridlines.format.line.color.rgb = RGBColor.from_string(look.line)
        c.value_axis.format.line.fill.background()
        if kind == "horizontal_bar":
            c.category_axis.reverse_order = True
            c.value_axis.visible = False
        if kind == "scatter":
            for axis, name in ((c.category_axis, r.columns[0]), (c.value_axis, r.columns[1])):
                axis.axis_title.text_frame.text = label(name)
                style(axis.axis_title.text_frame.paragraphs[0], 13, color=look.soft)
        elif all(as_date(x) for x in xs):
            days = [as_date(x) for x in xs]
            c.category_axis.tick_labels.number_format = "mmm yyyy" if all(d.day == 1 for d in days) else "d mmm yyyy"
            c.category_axis.tick_labels.number_format_is_linked = False
        plot = c.plots[0]
        if "bar" in kind:
            plot.gap_width = 60
            if kind == "bar" and len(r.rows) > 14:
                c.category_axis.tick_labels.font.size = Pt(10)
                c.category_axis.tick_labels.font.name, c.category_axis.tick_labels.font.color.rgb = look.font, RGBColor.from_string(look.ink)
            if len(names) == 1 and len(r.rows) <= 20:
                plot.has_data_labels = True
                plot.data_labels.number_format, plot.data_labels.number_format_is_linked = number_format(r), False
        for i, s in enumerate(plot.series):
            color = RGBColor.from_string(r.color if r.color and not i else look.colors[i % 8])
            if kind in ("line", "radar"):
                s.format.line.color.rgb, s.format.line.width = color, Pt(2.5)
                if kind == "line":
                    s.smooth = False
                s.marker.style = XL_MARKER_STYLE.NONE if len(r.rows) > 12 else XL_MARKER_STYLE.CIRCLE
                s.marker.format.fill.solid()
                s.marker.format.fill.fore_color.rgb = color
                s.marker.format.line.color.rgb = color
            elif kind == "scatter":
                s.format.line.fill.background()
                s.marker.format.fill.solid()
                s.marker.format.fill.fore_color.rgb = color
            else:
                s.format.fill.solid()
                s.format.fill.fore_color.rgb = color

    first = slide(title, 40)
    first.shapes.title.top, first.shapes.title.height = Inches(2.6), Inches(1.6)
    sub = first.shapes.add_textbox(Inches(.7), Inches(4.2), Inches(11), Inches(.5)).text_frame
    sub.text = f"{datetime.now():%d %B %Y}".lstrip("0")
    style(sub.paragraphs[0], 18, color=look.soft)
    for s in sections:
        parts = blocks(s.text)
        words(s.title, [b for b in parts if b[0] != "table"])
        for _, rows in (b for b in parts if b[0] == "table"):
            grid(s.title, rows)
        for r in s.results:
            chart(r) if r.chart else grid(r.title or s.title, [[label(c) for c in r.columns], *r.rows])
        if code and s.code:  # in the notes, where it does not crowd the slide
            deck.slides[-1].notes_slide.notes_text_frame.text = "\n\n".join(f"{p}\n{c}" for p, c in s.code)
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def number_format(r: Result) -> str:
    unit = r.chart["unit"]
    values = [v for row in r.rows for v in row[1:] if isinstance(v, (int, float)) and not isinstance(v, bool)]
    base = "#,##0" if all(float(v).is_integer() for v in values) or max(map(abs, values), default=0) >= 1000 else "#,##0.0" if max(map(abs, values)) >= 10 else "#,##0.00"
    return f'"{unit}"{base}' if unit in ("$", "€", "£") else f'{base}"%"' if unit == "%" else base


# ---------------------------------------------------------------- Excel, also with real charts
def to_xlsx(title: str, sections: list[Section], code: bool, images: dict, look: Look | None = None) -> bytes:
    import xlsxwriter
    look = look or Look()
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True})
    big, head = book.add_format({"bold": True, "font_size": 18}), book.add_format({"bold": True, "bg_color": "#E8EDF1", "bottom": 1})
    bold, wrap = book.add_format({"bold": True, "font_size": 12, "text_wrap": True}), book.add_format({"text_wrap": True, "valign": "top"})
    day, stamp = book.add_format({"num_format": "yyyy-mm-dd"}), book.add_format({"num_format": "yyyy-mm-dd hh:mm"})
    mono = book.add_format({"font_name": "Consolas", "font_size": 9, "text_wrap": True, "valign": "top"})
    cover = book.add_worksheet("Report")
    cover.hide_gridlines(2)
    cover.set_column(0, 0, 110)
    cover.write_string(0, 0, title, big)
    at, used = 2, {"report"}
    for s in sections:
        if s.title != title:
            cover.write_string(at, 0, s.title, bold)
            at += 1
        for kind, body in blocks(s.text):
            for text in ["   ".join(row) for row in body] if kind == "table" else [("•  " if kind == "bullet" else "") + body]:
                cover.write_string(at, 0, plain(text)[:32000], wrap)
                at += 1
        for r in s.results:
            name = base = re.sub(r"[\[\]:*?/\\']", " ", r.title or s.title).strip()[:28] or "Result"
            n = 2
            while name.lower() in used:
                name, n = f"{base[:26]} {n}", n + 1
            used.add(name.lower())
            cover.write_url(at, 0, f"internal:'{name}'!A1", string=f"See sheet: {name}")
            at += 1
            _sheet(book, book.add_worksheet(name), r, head, day, stamp, look)
        for purpose, source in s.code if code else []:
            cover.write_string(at, 0, purpose, wrap)
            cover.write_string(at + 1, 0, source[:32000], mono)
            at += 2
        at += 1
    book.close()
    return out.getvalue()


def _sheet(book, sheet, r: Result, head, day, stamp, look: Look) -> None:
    # Charts with a series column are written wide, one column per series, as Excel plots them.
    if r.chart and r.chart["type"] != "scatter":
        xs, series = series_of(r)
        columns, rows = [label(r.columns[0]), *series], [[x, *(v[i] for v in series.values())] for i, x in enumerate(xs)]
    else:
        columns, rows = [label(c) for c in r.columns], r.rows
    fmt = book.add_format({"num_format": number_format(r)}) if r.chart else None
    for j, c in enumerate(columns):
        sheet.write_string(0, j, str(c), head)
        width = max([len(str(c))] + [len(cell_text(row[j])) for row in rows[:200]])
        sheet.set_column(j, j, min(44, width + 3))
        dates = kind_of([row[j] for row in rows]) == "date"
        for i, row in enumerate(rows, 1):
            v = row[j]
            if v is None:
                continue
            if dates:
                d = as_date(v)
                sheet.write_datetime(i, j, d, stamp if isinstance(d, datetime) else day)
            elif isinstance(v, bool):
                sheet.write_boolean(i, j, v)
            elif isinstance(v, (int, float)):
                sheet.write_number(i, j, v, fmt if fmt and j else None)
            else:
                sheet.write_string(i, j, str(v)[:32000])
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, len(rows), len(columns) - 1)
    if not r.chart or not rows:
        return
    kind = r.chart["type"]
    chart = book.add_chart({"bar": {"type": "column"}, "horizontal_bar": {"type": "bar"}, "stacked_bar": {"type": "column", "subtype": "stacked"},
                            "line": {"type": "line"}, "area": {"type": "area"}, "scatter": {"type": "scatter"}, "donut": {"type": "doughnut"}, "radar": {"type": "radar"}}[kind])
    count = len(columns) - 1 if kind != "scatter" or not r.chart["series"] else 1
    for j in range(1, count + 1):
        color = "#" + (r.color if r.color and j == 1 else look.colors[(j - 1) % 8])
        paint = {"points": [{"fill": {"color": "#" + look.colors[i % 8]}} for i in range(len(rows))], "data_labels": {"percentage": True, "num_format": '[<0.04]"";0%'}} if kind == "donut" else {"line": {"color": color, "width": 2.25}} if kind in ("line", "radar") else {"marker": {"type": "circle", "fill": {"color": color}, "border": {"color": color}}} if kind == "scatter" else {"fill": {"color": color}, "gap": 60}
        chart.add_series({"name": [sheet.name, 0, j], "categories": [sheet.name, 1, 0, len(rows), 0], "values": [sheet.name, 1, j, len(rows), j], **paint})
    chart.set_title({"name": r.title, "name_font": {"size": 13, "name": look.head}, "overlay": False})
    chart.set_legend({"position": "right" if kind == "donut" else "top"} if count > 1 or kind == "donut" else {"none": True})
    chart.set_y_axis({"major_gridlines": {"visible": True, "line": {"color": "#E7E7E7"}}} if kind != "horizontal_bar" else {"reverse": True})
    chart.set_size({"width": 820, "height": 440})
    sheet.insert_chart(1, len(columns) + 1, chart)


# ---------------------------------------------------------------- plain data and images
def _zip(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def _numbered(sections: list[Section]):
    n = 0
    for s in sections:
        for r in s.results:
            n += 1
            yield f"{n:02d}-{file_name(r.title or s.title, 'result')}", r


def to_csv(title: str, sections: list[Section], code: bool, images: dict) -> bytes:
    files = {}
    for name, r in _numbered(sections):
        text = io.StringIO()
        w = csv.writer(text)
        w.writerow(r.columns)
        # A leading = + - @ in text would run as a formula in Excel.
        w.writerows([["'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v for v in row] for row in r.rows])
        files[name + ".csv"] = text.getvalue().encode("utf-8-sig")
    if not files:
        raise DataError("There are no tables or charts to export.")
    return _zip(files)


def to_png(title: str, sections: list[Section], code: bool, images: dict) -> bytes:
    files = {name + ".png": png for name, r in _numbered(sections) if r.chart and (png := image_bytes(images, r.id))}
    if not files:
        raise DataError("There are no charts to export as images.")
    return _zip(files)


# ---------------------------------------------------------------- PDF
def find_browser() -> str | None:
    roots = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    places = [Path(r) / p for r in roots if r for p in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")]
    places += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"), Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    return next((str(p) for p in places if p.exists()), None) or next(
        (p for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge") if (p := shutil.which(n))), None)


def _whole_pdf(path: Path) -> bool:
    try:
        return b"%%EOF" in path.read_bytes()[-32:]
    except OSError:
        return False


def _close_browser(run: subprocess.Popen, folder: Path) -> None:
    """Ends only the browser that uses this temporary folder as its profile."""
    if sys.platform != "win32":
        if run.poll() is None:
            os.killpg(run.pid, signal.SIGKILL)
        run.wait(30)
        return
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "creationflags": subprocess.CREATE_NO_WINDOW}
    if run.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(run.pid)], **quiet)
    for _ in range(30):  # it normally closes by itself; the profile can be deleted once it has
        shutil.rmtree(folder / "profile", ignore_errors=True)
        if not (folder / "profile").exists():
            return
        time.sleep(.1)
    script = f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*{folder.name}*' -and $_.ProcessId -ne $PID }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }}"
    subprocess.Popen(["powershell", "-NoProfile", "-Command", script], **quiet)


def to_pdf(html: str) -> bytes:
    """Prints the web report with the installed Edge or Chrome, so it looks the same."""
    browser = find_browser()
    if not browser:
        raise DataError("PDF needs Edge or Chrome on this computer. You can export a web page and print it instead.")
    for old in Path(tempfile.gettempdir()).glob("analyst_pdf_*"):  # left by a browser that was still closing
        try:
            if time.time() - old.stat().st_mtime > 600:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    with tempfile.TemporaryDirectory(prefix="analyst_pdf_", ignore_cleanup_errors=True) as tmp:
        page, pdf = Path(tmp) / "report.html", Path(tmp) / "report.pdf"
        page.write_text(html, encoding="utf-8")
        run = subprocess.Popen(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
             "--disable-sync", "--disable-background-networking", "--disable-component-update", "--disable-default-apps",
             "--no-pdf-header-footer", f"--user-data-dir={Path(tmp) / 'profile'}", f"--print-to-pdf={pdf}", page.as_uri()],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0, start_new_session=sys.platform != "win32")
        # Edge may hand the work to a second process and exit at once, or stay open after the file is written.
        # So only the file says when it is done.
        end = time.monotonic() + PDF_TIMEOUT
        while time.monotonic() < end and not _whole_pdf(pdf) and not run.poll():
            time.sleep(.1)
        data = pdf.read_bytes() if _whole_pdf(pdf) else b""
        _close_browser(run, Path(tmp))
        if not data:
            raise DataError("The PDF could not be made. You can export a web page and print it instead.")
        return data

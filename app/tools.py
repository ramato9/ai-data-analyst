"""What the agent can do: plan, query, join tables, analyze everything, keep queries, run Python, draw a chart."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import analysis, joins, public
from .sandbox import run_python
from .workspace import DataError, Workspace

MODEL_ROWS = 60   # rows the model reads back
SCREEN_ROWS = 200  # rows the user can scroll through
CHART_ROWS = 3000
MAX_BARS = 40
MAX_SERIES = 8

Purpose = Field(description="What this step finds out, in under 10 words, in the user's language. Shown to the user.")


class MakePlan(BaseModel):
    steps: list[str] = Field(description="2 to 5 short analysis steps, in the user's language.", min_length=1, max_length=8)


class RunSQL(BaseModel):
    purpose: str = Purpose
    sql: str = Field(description="One read-only DuckDB SELECT statement.")


class RunPython(BaseModel):
    purpose: str = Purpose
    code: str = Field(description="Python code. Use print() for everything you need to read.")


class CreateChart(BaseModel):
    purpose: str = Purpose
    title: str = Field(description="What the chart shows, in the user's language.")
    chart_type: Literal["bar", "horizontal_bar", "stacked_bar", "line", "area", "scatter"]
    sql: str = Field(description="One DuckDB SELECT returning exactly the rows to plot, already sorted.")
    x: str = Field(description="Result column for the x axis (the category for bars).")
    y: list[str] = Field(description="Numeric result column(s) to plot.", min_length=1)
    series: str = Field(default="", description="Optional column that splits one y column into series.")
    unit: str = Field(default="", description="Unit of the y values: $, €, £, %, days... For % the values must already be 0-100. Leave empty if unknown.")

    @field_validator("y", mode="before")
    @classmethod
    def _one_or_many(cls, v):
        return [v] if isinstance(v, str) else v


class JoinTables(BaseModel):
    purpose: str = Purpose
    left: str = Field(description="First table.")
    right: str = Field(default="", description="Second table. Leave empty to join a table with itself.")
    how: Literal["compare", "inner", "left", "right", "full", "semi", "anti", "cross", "asof", "union", "self"] = Field(
        default="compare", description="compare shows the row count of every type without joining: use it when the user did not say which type, or asks for all types. "
        "inner: matches only. left, right, full: keep unmatched rows. semi, anti: rows of left with, or without, a match. cross: all combinations. "
        "asof: the latest earlier row by date. union: stack rows. self: a table with itself.")
    on: list[str] = Field(default=[], description='Matching columns, such as ["customer_id"] or ["buyer = id"]. Leave empty to find them automatically.')
    nearest: str = Field(default="", description='Only for asof: the two date columns, such as "order_date = price_date".')
    ignore_case: bool = Field(default=False, description="Ignore capitals and extra spaces when matching text.")
    save_as: str = Field(default="", description="Name for a new table that keeps the result. Only if the user wants to keep it.")

    @field_validator("on", mode="before")
    @classmethod
    def _one_or_many(cls, v):
        return [p for p in v.split(",") if p.strip()] if isinstance(v, str) else v or []


class AnalyzeData(BaseModel):
    purpose: str = Purpose


class ManageQueries(BaseModel):
    purpose: str = Purpose
    action: Literal["save", "run", "list", "rename", "delete", "restore", "save_table"] = Field(
        description="save: keep a query by name, or replace it. run: run a saved one. list: show all. rename. delete: a saved query or result. "
        "restore: bring back what was deleted or replaced. save_table: keep the rows of a query as a new table, for example a cleaned copy.")
    name: str = Field(default="", description="Name of the query or table.")
    sql: str = Field(default="", description="For save and save_table: one DuckDB SELECT. Leave empty to use the last query that worked.")
    new_name: str = Field(default="", description="Only for rename.")


TOOLS: dict[str, tuple[type[BaseModel], str]] = {
    "make_plan": (MakePlan, "Share a short plan with the user before a question that needs several steps. "
                            "Call it together with your first query. Skip it when one query is enough."),
    "run_sql": (RunSQL, f"Run a read-only DuckDB SQL query on the dataset. You see at most {MODEL_ROWS} rows, "
                        "so aggregate instead of listing raw rows."),
    "join_tables": (JoinTables, "Join two tables, with any type of join. Matches are checked first and problems are reported. "
                                "Use it when the user asks to join, combine, match or stack tables. For other questions that need several tables, write the JOIN in run_sql."),
    "analyze_data": (AnalyzeData, "A complete analysis of all tables at once: links, data problems, key numbers, what stands out, and charts. "
                                  "Use it when the user wants a complete or general analysis, a summary of the data, or its quality checked. Call it alone, then write the answer."),
    "manage_queries": (ManageQueries, "Save, run, list, rename, delete or restore the user's named queries and results. Use it only when the user asks for one of these."),
    "run_python": (RunPython, "Run Python for statistics, forecasting, clustering or anything awkward in SQL. "
                              "Each call starts fresh. Ready to use: sql(query) returns a DataFrame, pd, np, and "
                              "save_table(df, 'name') which keeps a result as a table for later SQL and charts. scipy, "
                              "sklearn and statsmodels can be imported. No network, files or plotting: use create_chart to draw."),
    "create_chart": (CreateChart, "Draw a chart for the user from a SQL query. The chart appears in the answer by itself. "
                                  "Use line or area for time, horizontal_bar for rankings or long names, bar for a few "
                                  "categories, stacked_bar for parts of a whole, scatter for two numeric columns."),
}


def tool_schemas() -> list[dict]:
    out = []
    for name, (model, description) in TOOLS.items():
        if name == "run_python" and public.on():
            continue
        schema = model.model_json_schema()
        schema.pop("title", None)
        for prop in schema["properties"].values():
            prop.pop("title", None)
        out.append({"name": name, "description": description, "input_schema": schema})
    return out


@dataclass
class ToolResult:
    ok: bool
    text: str                              # what the model reads
    view: dict = field(default_factory=dict)  # what the interface shows


def as_text_table(columns: list[str], rows: list[list], limit: int = MODEL_ROWS) -> str:
    def cell(v):
        if v is None:
            return "NULL"
        if isinstance(v, float):
            return f"{v:.6g}" if abs(v) < 1e-3 and v else f"{round(v, 4):.15g}"
        return str(v).replace("\n", " ").replace("|", "/")[:200]
    lines = [" | ".join(columns)] + [" | ".join(cell(v) for v in r) for r in rows[:limit]]
    return "\n".join(lines)


def execute(ws: Workspace, name: str, args: dict, cancel: threading.Event, steps: list[dict] = ()) -> ToolResult:
    if name not in TOOLS:
        return ToolResult(False, f"There is no tool called {name}. Available: {', '.join(TOOLS)}.")
    try:
        call = TOOLS[name][0].model_validate(args)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, p['loc'])) or 'input'}: {p['msg']}" for p in e.errors())
        return ToolResult(False, f"Invalid input, nothing was run. {problems}", {"error": problems})
    try:
        if isinstance(call, MakePlan):
            return ToolResult(True, "Plan shown to the user. Carry on.", {"steps": call.steps})
        if isinstance(call, RunSQL):
            return _sql(ws, call, cancel)
        if isinstance(call, RunPython):
            r = run_python(ws, call.code, cancel)
            text = r["output"].strip() or "(The code ran but printed nothing. Use print() to see results.)"
            return ToolResult(True, text, {"output": r["output"], "saved": r["saved"], "ms": r["ms"]})
        if isinstance(call, JoinTables):
            return _join(ws, call, cancel)
        if isinstance(call, AnalyzeData):
            work = analysis.Analysis(ws, cancel)
            found = work.build()
            return ToolResult(True, analysis.as_text(found) + "\nThe user already sees this as a report with charts. Write a short summary of what matters most.",
                              {"analysis": found, "charts": work.charts, "say": analysis.report(found)})
        if isinstance(call, ManageQueries):
            return _manage(ws, call, cancel, steps)
        return _chart(ws, call, cancel)
    except DataError as e:
        return ToolResult(False, f"Error: {e}", {"error": str(e)})


def _join(ws: Workspace, call: JoinTables, cancel) -> ToolResult:
    j = joins.Join(ws, call.left, call.right, call.how, call.on, call.nearest, call.ignore_case)
    options, notes = j.options(), j.notes()
    keys = f" on {j.keys_text()}" if j.pairs else ""
    view = {"join": {"left": j.left, "right": j.right, "how": j.how, "on": j.keys_text(), "pairs": [f"{a} = {b}" for a, b in j.pairs], "loose": j.loose, "guessed": j.guessed,
                     "options": options, "notes": notes, "counts": j.counts}}
    warn = "\n".join(f"- {n}" for n in notes)
    if j.how == "compare":
        lines = "\n".join(f"- **{o['name']}**: {analysis.plural(o['rows'], 'row')}. It gives {o['keeps']}." for o in options)
        view["say"] = f"**{j.left}** and **{j.right}** can be joined{keys}. This is what each type gives:\n\n{lines}" + (f"\n\n### Before you join\n\n{warn}" if warn else "")
        return ToolResult(True, view["say"] + "\nNothing was joined yet. The user sees this as cards and can pick one.", view)
    sql, title = j.sql(), joins.TYPES[j.how][0]
    result = ws.query(sql, SCREEN_ROWS, cancel)
    total = j.rows(j.how)
    said = f"**{title}** of {j.left}" + (f" and {j.right}" if j.how != "self" else " with itself") + f"{keys}: **{analysis.plural(total, 'row')}** and {len(result['columns'])} columns."
    if call.save_as.strip():
        saved = ws.save_result(call.save_as, sql, cancel, f"{title} of {j.left} and {j.right}")
        view["saved"] = [saved]
        said += f" Saved as the table **{saved}**, so you can now ask questions about it."
    view.update(result, sql=sql, total=total, say=said + (f"\n\n{warn}" if warn else ""))
    return ToolResult(True, f"{view['say']}\nFirst rows:\n{as_text_table(result['columns'], result['rows'], 8)}\nThe query was:\n{sql}", view)


def _manage(ws: Workspace, call: ManageQueries, cancel, steps) -> ToolResult:
    flat = lambda s: "".join(c for c in s.lower() if c.isalnum())  # noqa: E731
    known = [*ws.queries, *(n for n, t in ws.tables.items() if t["derived"])]

    def pick(names) -> str:
        if hit := next((n for n in names if flat(n) == flat(call.name)), None):
            return hit
        raise DataError(f"There is nothing saved as {call.name or 'that'}. Saved: {', '.join(names) or 'nothing yet'}.")

    if call.action == "list":
        rows = [["query", n, q["purpose"], q["sql"]] for n, q in ws.queries.items()] + [
            ["table", n, f"{t['rows']:,} rows", t.get("sql", "")] for n, t in ws.tables.items() if t["derived"]]
        return ToolResult(True, as_text_table(["kind", "name", "about", "sql"], rows) if rows else "Nothing is saved yet.", {
            "columns": ["kind", "name", "about"], "rows": [r[:3] for r in rows],
            "say": f"You have {analysis.plural(len(rows), 'saved item')}. Type “run” and a name to use one." if rows else "Nothing is saved yet. After an answer, type “save that as” and a name."})
    if call.action in ("save", "save_table"):
        sql = call.sql.strip() or last_query(ws, steps)
        if not call.name.strip():
            raise DataError("Give it a name.")
        if call.action == "save_table":
            name = ws.save_result(call.name, sql, cancel)
            return ToolResult(True, f"Saved as the table {name}, with {ws.tables[name]['rows']:,} rows. The original tables were not changed.", {"saved": [name], "sql": sql})
        name = ws.save_query(call.name, sql, call.purpose)
        return ToolResult(True, f'Saved the query as "{name}". The user can run it any time by typing its name.',
                          {"saved": [name], "sql": sql, "say": f"Saved as **{name}**. Type “run {name}” to use it again."})
    if call.action == "run":
        name = pick(known)
        q = ws.queries.get(name)
        sql = q["sql"] if q else f'SELECT * FROM "{name}"'
        out = _sql(ws, RunSQL(purpose=call.purpose, sql=sql), cancel)
        total = ws.query(f"SELECT count(*) FROM (\n{sql.strip().rstrip(';')}\n)", 1, cancel)["rows"][0][0] if out.view["truncated"] else len(out.view["rows"])
        return ToolResult(True, f"{out.text}\nThe query was:\n{sql}", {**out.view, "sql": sql, "total": total, "say": f"**{name}** gives **{analysis.plural(total, 'row')}**."})
    if call.action == "rename":
        name = pick(list(ws.queries))
        new = " ".join(call.new_name.split())[:80]
        if not new or any(flat(n) == flat(new) and n != name for n in ws.queries):
            raise DataError("Give it a new name that is not used yet.")
        ws.meta["queries"] = {new if n == name else n: q for n, q in ws.queries.items()}
        ws.save()
        return ToolResult(True, f'"{name}" is now called "{new}".', {"saved": [new]})
    if call.action == "delete":
        name = pick(known)
        what = ws.forget(name)
        return ToolResult(True, f'Deleted the saved {what} "{name}". It can be brought back by asking to restore it.', {"saved": [name]})
    name = ws.bring_back(call.name.strip())
    return ToolResult(True, f'"{name}" is back.', {"saved": [name]})


def last_query(ws: Workspace, steps) -> str:
    """The latest query that worked, in this answer or the ones before."""
    for step in reversed([*(s for t in ws.chat() for s in t["steps"]), *steps]):
        sql = step["args"].get("sql") or step["view"].get("sql")
        if step["ok"] and sql and step["tool"] in ("run_sql", "join_tables", "manage_queries", "create_chart"):
            return sql
    raise DataError("There is no earlier query to save. Write one first.")


def _sql(ws: Workspace, call: RunSQL, cancel) -> ToolResult:
    r = ws.query(call.sql, SCREEN_ROWS, cancel)
    n = len(r["rows"])
    text = as_text_table(r["columns"], r["rows"]) if n else "The query returned no rows."
    if n > MODEL_ROWS or r["truncated"]:
        total = f"more than {n}" if r["truncated"] else str(n)
        text += f"\n(First {min(n, MODEL_ROWS)} of {total} rows. Aggregate or filter to see the rest.)"
    elif n:
        text += f"\n({n} row{'s' if n != 1 else ''}, complete)"
    return ToolResult(True, text + _extremes(r), r)


def _extremes(r: dict) -> str:
    """The lowest and highest row of each measure: small models misread these from a table."""
    cols, rows = r["columns"], r["rows"]
    if r["truncated"] or not 3 <= len(rows) <= 200:
        return ""
    names = [i for i in range(len(cols)) if all(isinstance(row[i], str) for row in rows)][:2]
    lines = []
    for i, col in enumerate(cols):
        found = [row for row in rows if _is_number(row[i])]
        if not names or not found or col.lower() == "id" or col.lower().endswith("_id"):
            continue

        def show(pick):
            row = pick(found, key=lambda x: x[i])
            same = sum(x[i] == row[i] for x in found) - 1
            return f"{round(row[i], 4):.15g} ({', '.join(row[n][:60] for n in names)}{f', and {same} more' if same else ''})"
        lines.append(f"{col}: lowest {show(min)}, highest {show(max)}")
    return "\nExtremes: " + "; ".join(lines[:6]) if lines else ""


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _chart(ws: Workspace, call: CreateChart, cancel) -> ToolResult:
    r = ws.query(call.sql, CHART_ROWS, cancel)
    cols, rows = r["columns"], r["rows"]
    wanted = [call.x, *call.y] + ([call.series] if call.series else [])
    missing = [c for c in wanted if c not in cols]
    if missing:
        raise DataError(f"The query does not return {', '.join(missing)}. It returns: {', '.join(cols)}.")
    if not rows:
        raise DataError("The query returned no rows, so there is nothing to draw.")
    for y in call.y:
        i = cols.index(y)
        if not any(_is_number(r_[i]) for r_ in rows) or any(isinstance(r_[i], str) for r_ in rows):
            raise DataError(f"Column {y} is not numeric.")
    if call.series and len(call.y) > 1:
        raise DataError("Use either several y columns or one y column with series, not both.")
    if r["truncated"]:
        raise DataError(f"More than {CHART_ROWS} rows. Aggregate the data first (scatter: USING SAMPLE {CHART_ROWS // 3} ROWS).")

    groups = len({row[cols.index(call.series)] for row in rows}) if call.series else len(call.y)
    limit = 3 if call.chart_type == "scatter" else MAX_SERIES
    if groups > limit:
        raise DataError(f"{groups} series is too many to tell apart. Keep the top {limit - 1} and group the rest as 'Other'.")
    xs = [row[cols.index(call.x)] for row in rows]
    if call.chart_type == "scatter" and not all(_is_number(v) or v is None for v in xs):
        raise DataError("A scatter chart needs a numeric x column.")
    if "bar" in call.chart_type and len(set(xs)) > MAX_BARS:
        raise DataError(f"{len(set(xs))} bars is too many to read. Show the top {MAX_BARS // 2}, or use a line for dates.")
    if call.chart_type != "scatter":
        keys = [(row[cols.index(call.x)], row[cols.index(call.series)] if call.series else None) for row in rows]
        if len(keys) != len(set(keys)):
            raise DataError("Some x values appear more than once. Add GROUP BY so there is one row per point, or set series.")

    keep = [cols.index(c) for c in wanted]
    chart = {
        "title": call.title, "type": call.chart_type, "x": call.x, "y": call.y, "series": call.series,
        "unit": call.unit.strip()[:12], "columns": wanted, "rows": [[row[i] for i in keep] for row in rows],
    }
    text = ("The chart is now visible to the user. It plots:\n" + as_text_table(wanted, chart["rows"], 40)
            + (f"\n(first 40 of {len(rows)} points)" if len(rows) > 40 else ""))
    return ToolResult(True, text, {"chart": chart, "ms": r["ms"]})

"""The four things the agent can do: plan, query, run Python, draw a chart."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import public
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


TOOLS: dict[str, tuple[type[BaseModel], str]] = {
    "make_plan": (MakePlan, "Share a short plan with the user before a question that needs several steps. "
                            "Call it together with your first query. Skip it when one query is enough."),
    "run_sql": (RunSQL, f"Run a read-only DuckDB SQL query on the dataset. You see at most {MODEL_ROWS} rows, "
                        "so aggregate instead of listing raw rows."),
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


def execute(ws: Workspace, name: str, args: dict, cancel: threading.Event) -> ToolResult:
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
        return _chart(ws, call, cancel)
    except DataError as e:
        return ToolResult(False, f"Error: {e}", {"error": str(e)})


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

"""A dashboard built straight from the data, without a model: headline numbers, a trend, breakdowns and daily activity."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import threading

from .joins import links
from .suggest import ID_LIKE, MONEY
from .workspace import DataError, Workspace, one, quote

AVERAGE = re.compile(r"price|rate|rating|ratio|percent|pct|avg|average|mean|median|score|age$|days|hours|minutes|discount|margin|temp|speed|index", re.I)
# Added together these mean nothing. Only without a date column: the weight of all orders is a fair total.
TRAIT = re.compile(r"(^|_)(hp|height|weight|width|length|depth|attack|defen[cs]e|stats?|level|power|strength|base)(_|$)", re.I)
PERIODS = {"30d": ("30 days", 30), "3m": ("3 months", 91), "12m": ("12 months", 365), "all": ("All time", 0)}
TOP = 8


def label(name: str) -> str:
    text = re.sub(r"[_\s]+", " ", name).strip()
    text = re.sub(r"\b(hp|id|url|bmi|gdp|vat)\b", lambda m: m[0].upper(), text)
    return re.sub(r" (m|kg|cm|km)$", r" (\1)", text[:1].upper() + text[1:])


def text(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class Overview:
    """What can be shown for a dataset, and the queries that show it."""

    def __init__(self, ws: Workspace):
        self.ws = ws
        tables = {n: t for n, t in ws.tables.items() if not t["derived"] and t["rows"]}
        if not tables:
            raise DataError("Add some data first.")
        numbers = lambda t: [c["name"] for c in t["columns"] if self._role(t, c["name"]) == "number" and not ID_LIKE.search(c["name"])]  # noqa: E731
        self.table = max(tables, key=lambda n: (bool(numbers(tables[n])), tables[n]["rows"]))
        self.fact = tables[self.table]
        self.joins: list[str] = []
        self.dims = self._dims_of(self.table, self.fact, "f")
        self._join_lookups(tables)
        self.date = next((c["name"] for c in self.fact["columns"] if self._role(self.fact, c["name"]) == "date"
                          and self.fact["profile"][c["name"]].get("min")), None)
        self.unit = "$" if ws.meta.get("sample") is True else ""
        self.measures = self._measures(numbers(self.fact))

    @staticmethod
    def _role(table: dict, column: str) -> str:
        return table["profile"].get(column, {}).get("role", "")

    def _dims_of(self, name: str, table: dict, alias: str) -> dict[str, dict]:
        out = {}
        for col in table["columns"]:
            p = table["profile"].get(col["name"], {})
            if p.get("role") == "category" and 2 <= p.get("distinct", 0) <= 60 and not ID_LIKE.search(col["name"]):
                out[f"{name}.{col['name']}"] = {"label": label(col["name"]), "sql": f"CAST({alias}.{quote(col['name'])} AS VARCHAR)",
                                                "n": p["distinct"], "flag": col["type"].upper() == "BOOLEAN"}
        return out

    def _join_lookups(self, tables: dict) -> None:
        """orders.product_id finds products.product_id. Only unique keys are used, so no row is counted twice."""
        for other, table in tables.items():
            if other == self.table:
                continue
            types = {c["name"]: c["type"] for c in table["columns"]}
            for col in self.fact["columns"]:
                key = col["name"]
                if types.get(key) != col["type"] or not ID_LIKE.search(key):
                    continue
                with self.ws.reader() as con:
                    total, unique = one(con, f"SELECT count(*), count(DISTINCT {quote(key)}) FROM {quote(other)}")
                if total != unique:
                    continue
                alias = f"j{len(self.joins)}"
                self.joins.append(f"LEFT JOIN {quote(other)} {alias} ON f.{quote(key)} = {alias}.{quote(key)}")
                self.dims.update(self._dims_of(other, table, alias))
                break
            else:  # orders.customer_id finds customers.id
                k = next((k for k in links(self.ws, (self.table, other)) if k["table"] == self.table), None)
                if k:
                    alias = f"j{len(self.joins)}"
                    self.joins.append(f"LEFT JOIN {quote(other)} {alias} ON f.{quote(k['column'])} = {alias}.{quote(k['to_column'])}")
                    self.dims.update(self._dims_of(other, table, alias))

    def _measures(self, numbers: list[str]) -> dict[str, dict]:
        money = lambda c: self.unit if MONEY.search(c) and "discount" not in c else ""  # noqa: E731
        averaged = lambda c: AVERAGE.search(c) or (not self.date and TRAIT.search(c))  # noqa: E731
        sums = sorted((c for c in numbers if not averaged(c)), key=lambda c: not MONEY.search(c))
        out = {f"sum:{c}": {"label": label(c), "sql": f"sum(f.{quote(c)})", "unit": money(c), "adds": True} for c in sums}
        out["rows"] = {"label": label(self.table), "sql": "count(*)", "unit": "", "adds": True}
        for c in [*sums[:1], *(c for c in numbers if averaged(c))]:
            out[f"avg:{c}"] = {"label": "Average " + " ".join(w if w.isupper() else w.lower() for w in label(c).split(" ")), "sql": f"avg(f.{quote(c)})", "unit": money(c), "adds": False}
        for col in self.fact["columns"]:
            if col["type"].upper() == "BOOLEAN":
                out[f"share:{col['name']}"] = {"label": label(col["name"]), "adds": False, "unit": "%",
                                               "sql": f"100.0 * avg(CASE WHEN f.{quote(col['name'])} THEN 1 ELSE 0 END)"}
        return out

    # ---------- time ----------
    def _limits(self) -> tuple[dt.date, dt.date]:
        p = self.fact["profile"][self.date]
        return dt.date.fromisoformat(str(p["min"])[:10]), dt.date.fromisoformat(str(p["max"])[:10])

    def _start_sql(self, period: str) -> str:
        """Counted back from the newest row, so a saved chart moves along when newer data arrives."""
        last = f"SELECT max(CAST({quote(self.date)} AS DATE)) FROM {quote(self.table)}"
        if period == "12m":
            return f"(SELECT CAST(date_trunc('month', ({last})) - INTERVAL 11 MONTH AS DATE))"
        return f"(({last}) - {PERIODS[period][1] - 1})" if period != "all" else f"(SELECT min(CAST({quote(self.date)} AS DATE)) FROM {quote(self.table)})"

    @staticmethod
    def _start(period: str, first: dt.date, last: dt.date) -> dt.date:
        if period == "all":
            return first
        if period == "12m":
            months = last.year * 12 + last.month - 1 - 11
            return dt.date(months // 12, months % 12 + 1, 1)
        return last - dt.timedelta(PERIODS[period][1] - 1)

    @staticmethod
    def _before(period: str, start: dt.date, last: dt.date) -> tuple[dt.date, dt.date]:
        if period == "12m":
            day = lambda d: d.replace(year=d.year - 1, day=28 if (d.month, d.day) == (2, 29) else d.day)  # noqa: E731
            return day(start), day(last)
        length = (last - start).days + 1
        return start - dt.timedelta(length), start - dt.timedelta(1)

    # ---------- the page ----------
    def build(self, measure: str = "", split: str = "", period: str = "", dim: str = "", value: str = "") -> dict:
        ms = self.measures
        first_view = self.ws.meta.get("overview", {})
        measure, split = measure or first_view.get("measure", ""), split or first_view.get("split", "")
        measure = measure if measure in ms else next(iter(ms))
        m = ms[measure]
        ranked = sorted((k for k, d in self.dims.items() if not d["flag"]), key=lambda k: (not 3 <= self.dims[k]["n"] <= 12, "name" in k))
        split = split if split in self.dims else (ranked[0] if ranked else "")
        others = [k for k in ranked if k != split]  # a different table usually tells more than a second column of the same one
        second = next((k for k in others if k.split(".")[0] != split.split(".")[0]), others[0] if others else "")
        chosen = (dim, value) if dim in self.dims and value else None

        day = f"CAST(f.{quote(self.date)} AS DATE)" if self.date else ""
        periods, before, start, last, bucket = [], None, None, None, ""
        if self.date:
            first, last = self._limits()
            span = (last - first).days + 1
            fits = lambda p: first <= self._before(p, self._start(p, first, last), last)[0] + dt.timedelta(3)  # noqa: E731
            periods = [p for p in PERIODS if p == "all" or span > PERIODS[p][1] * 1.05]
            if period not in periods:
                period = next((p for p in ("12m", "3m", "30d") if p in periods and fits(p)), "all")
            start = self._start(period, first, last)
            if period != "all" and fits(period):
                before = self._before(period, start, last)
            days = (last - start).days + 1
            grain = "day" if days <= 45 else "week" if days <= 120 else "month" if days <= 366 * 6 else "year"
            since = self._start_sql(period)
            bucket = {"day": day, "week": f"{since} + CAST(floor(({day} - {since}) / 7) AS INTEGER) * 7"}.get(grain, f"CAST(date_trunc('{grain}', {day}) AS DATE)")

        source = f"{quote(self.table)} f {' '.join(self.joins)}"

        def where(now=True, skip="", dates=None):
            tests = []
            if self.date and dates:
                tests.append(f"{day} BETWEEN DATE '{dates[0]}' AND DATE '{dates[1]}'")
            elif self.date and now and period != "all":
                tests.append(f"{day} >= {self._start_sql(period)}")
            elif self.date:
                tests.append(f"{day} IS NOT NULL")
            if chosen and chosen[0] != skip:
                tests.append(f"coalesce({self.dims[chosen[0]]['sql']}, 'empty') = {text(chosen[1])}")
            return " WHERE " + " AND ".join(tests) if tests else ""

        run = lambda sql, limit=1000: self.ws.query(sql, limit)["rows"]  # noqa: E731
        suffix = f", {chosen[1]}" if chosen else ""

        # headline numbers
        keys = [k for k in (next(iter(ms)), "rows", next((k for k in ms if k.startswith("avg:")), ""),
                            next((k for k in ms if "rating" in k or k.startswith("share:")), ""), *ms) if k]
        keys = list(dict.fromkeys(keys))[:4]
        columns = ", ".join(ms[k]["sql"] for k in keys)
        now = run(f"SELECT {columns} FROM {source}{where()}")[0]
        then = run(f"SELECT {columns} FROM {source}{where(dates=before)}")[0] if before else [None] * len(keys)
        lines = run(f"SELECT {bucket} AS b, {columns} FROM {source}{where()} GROUP BY 1 ORDER BY 1") if self.date else []
        kpis = [{"id": k, "label": ms[k]["label"], "unit": ms[k]["unit"], "value": now[i], "before": then[i],
                 "line": [row[i + 1] for row in lines]} for i, k in enumerate(keys)]

        from .tools import execute  # here, because the tools use this page too
        cards, notes = [], []

        def card(key, title, kind, sql, x, y, wide=False, **extra):
            title += "" if chosen and extra.get("dim") == chosen[0] else suffix
            args = {"purpose": "From the overview", "title": title, "chart_type": kind, "sql": sql, "x": x, "y": [y], "unit": m["unit"]}
            result = execute(self.ws, "create_chart", args, threading.Event())
            if result.ok:
                step = "ov" + hashlib.sha1((title + sql).encode()).hexdigest()[:12]
                cards.append({"key": key, "step": step, "args": args, "chart": result.view["chart"], "view": result.view, "wide": wide, **extra})
                return result.view["chart"]["rows"]
            return []

        name = m["label"]
        col = quote(name)
        if self.date:
            rows = card("trend", f"{name} by {grain}", "area" if m["adds"] else "line",
                        f"SELECT {bucket} AS {quote(label(grain))}, {m['sql']} AS {col} FROM {source}{where()} GROUP BY 1 ORDER BY 1", label(grain), name, True)
            ends = {"month": (last + dt.timedelta(1)).day == 1, "year": (last.month, last.day) == (12, 31), "week": days % 7 == 0}.get(grain, True)
            whole = rows if ends else rows[:-1]
            known = [r for r in whole if r[1] is not None]
            if len(known) >= 3:
                best, worst = max(known, key=lambda r: r[1]), min(known, key=lambda r: r[1])
                notes.append({"kind": "peak", "at": best[0], "grain": grain, "value": best[1], "low_at": worst[0], "low": worst[1]})

        def breakdown(key, by, wide=False):
            d = self.dims[by]
            field = quote(d["label"]) if d["label"] != name else quote(d["label"] + " ")
            full = f"SELECT coalesce({d['sql']}, 'empty') AS {field}, {m['sql']} AS {col} FROM {source}"
            rows = card(key, f"{name} by {d['label'].lower()}", "horizontal_bar", f"{full}{where(skip=by)} GROUP BY 1 HAVING {m['sql']} IS NOT NULL ORDER BY 2 DESC, 1 LIMIT {d['n'] if d['n'] <= TOP + 2 else TOP}",
                        field.strip('"').replace('""', '"'), name, wide, dim=by)
            if not rows:
                return
            everything = run(f"{full}{where(skip=by)} GROUP BY 1")
            cards[-1]["groups"] = len(everything)
            if m["adds"] and all((r[1] or 0) >= 0 for r in everything):
                cards[-1]["total"] = total = sum(r[1] or 0 for r in everything)
                if total and len(everything) > 1 and not (chosen and chosen[0] == by):
                    notes.append({"kind": "share", "by": d["label"], "name": rows[0][0], "value": rows[0][1], "share": rows[0][1] / total * 100})
            if before and not (chosen and chosen[0] == by):
                old = dict(run(f"{full}{where(skip=by, dates=before)} GROUP BY 1"))
                moves = [(r[0], r[1] - old[r[0]], old[r[0]]) for r in everything if r[1] is not None and old.get(r[0])]
                if moves:
                    who, diff, was = max(moves, key=lambda x: abs(x[1]))
                    notes.append({"kind": "move", "by": d["label"], "name": who, "diff": diff, "percent": diff / abs(was) * 100})

        if split:
            breakdown("split", split)
        if second:
            breakdown("second", second)

        heat = None
        if self.date and (last - first).days >= 60:
            days_sql = f"SELECT {day} AS d, {m['sql']} FROM {source}{where(dates=(max(first, last - dt.timedelta(370)), last))} GROUP BY 1 ORDER BY 1"
            rows = run(days_sql, 400)
            if len(rows) >= 40:
                heat = {"title": f"{name}, day by day over the last year{suffix}", "name": name, "rows": rows, "last": str(last), "unit": m["unit"]}

        order = {"move": 0, "peak": 1, "share": 2}
        picked, seen = [], set()
        for n in sorted(notes, key=lambda n: order[n["kind"]]):
            if n["kind"] not in seen:
                seen.add(n["kind"])
                picked.append(n)
        return {
            "table": self.table, "rows": self.fact["rows"], "partial": self.fact["partial"],
            "measure": measure, "measures": [{"id": k, "label": v["label"]} for k, v in ms.items()], "unit": m["unit"], "name": name,
            "split": split, "splits": [{"id": k, "label": d["label"]} for k, d in self.dims.items()],
            "period": period, "periods": [{"id": p, "label": PERIODS[p][0]} for p in periods],
            "from": str(start) if start else None, "to": str(last) if last else None, "compared": bool(before),
            "filter": {"dim": chosen[0], "label": self.dims[chosen[0]]["label"], "value": chosen[1]} if chosen else None,
            "kpis": kpis, "cards": cards, "heat": heat, "notes": picked,
        }

"""A complete look at a whole database: its tables, how they link, what is wrong with the data, and what stands out. No model needed."""
from __future__ import annotations

import datetime as dt
import threading

from .joins import kind, links, singular
from .overview import PERIODS, Overview, label
from .suggest import ID_LIKE
from .workspace import DataError, Workspace, one, quote

BIG = 2_000_000  # rows above which whole-row comparisons are skipped
MAX_TABLES, MAX_NUMBERS = 30, 12


def say(v, unit: str = "") -> str:
    if v is None:
        return "none"
    text = f"{abs(v):,.0f}" if float(v).is_integer() or abs(v) >= 1000 else f"{abs(v):,.1f}" if abs(v) >= 100 else f"{abs(v):,.2f}"
    return ("-" if v < 0 else "") + (f"{text}%" if unit == "%" else unit + text)


def plural(n: int, one_: str) -> str:
    return f"{n:,} {one_}{'' if n == 1 else 's'}"


class Analysis:
    def __init__(self, ws: Workspace, cancel: threading.Event | None = None):
        self.ws, self.cancel = ws, cancel
        self.names = [n for n, t in ws.tables.items() if not t["derived"]][:MAX_TABLES]
        if not self.names:
            raise DataError("Add some data first.")
        self.tables, self.numbers, self.issues, self.findings, self.charts, self.kpis = [], [], [], [], [], []
        self.period = ""

    def _stop(self) -> None:
        if self.cancel and self.cancel.is_set():
            raise DataError("Stopped.")

    def build(self) -> dict:
        self.links = links(self.ws)
        with self.ws.reader() as con:
            for name in self.names:
                self._stop()
                with self.ws.watched(con, self.cancel, 60):
                    self._table(con, name)
        self._broken_links()
        self._stands_out()
        order = {"bad": 0, "warn": 1, "info": 2}
        self.issues.sort(key=lambda i: order[i["level"]])
        return {"tables": self.tables, "links": self.links, "numbers": self.numbers, "issues": self.issues, "findings": self.findings, "kpis": self.kpis, "period": self.period,
                "left_out": max(0, len([1 for t in self.ws.tables.values() if not t["derived"]]) - MAX_TABLES)}

    def issue(self, level: str, table: str, text: str, column: str = "") -> None:
        self.issues.append({"level": level, "table": table, "column": column, "text": text})

    # ---------- one table ----------
    def _table(self, con, name: str) -> None:
        t, q = self.ws.tables[name], quote(name)
        rows, cols, profile = t["rows"], t["columns"], t["profile"]
        if not rows:
            self.tables.append({"name": name, "rows": 0, "columns": len(cols), "key": "", "missing": 0.0, "copies": 0})
            return self.issue("info", name, "The table is empty.")
        key = ""
        for c in sorted(cols, key=lambda c: (not ID_LIKE.search(c["name"]), c["name"].lower() not in ("id", f"{singular(name)}_id"))):
            p = profile.get(c["name"], {})
            if ID_LIKE.search(c["name"]) and not p.get("nulls") and p.get("distinct", 0) > rows * .8:
                if one(con, f"SELECT count(DISTINCT {quote(c['name'])}) FROM {q}")[0] == rows:
                    key = c["name"]
                    break
        copies = 0
        if not key and rows <= BIG:
            copies = rows - one(con, f"SELECT count(*) FROM (SELECT DISTINCT * FROM {q})")[0]
            if copies:
                self.issue("warn", name, f"{plural(copies, 'row')} {'is' if copies == 1 else 'are'} an exact copy of another row.")
            if len(cols) > 1 and (first := next((c["name"] for c in cols if c["name"].lower() in ("id", f"{singular(name)}_id")), None)):
                self.issue("warn", name, "The same value appears on more than one row, so it does not identify a row.", first)
        gaps = sum(profile.get(c["name"], {}).get("nulls", 0) for c in cols)
        dates = [profile[c["name"]] for c in cols if profile.get(c["name"], {}).get("role") == "date" and profile[c["name"]].get("min")]
        self.tables.append({"name": name, "rows": rows, "columns": len(cols), "key": key, "missing": round(gaps / (rows * len(cols)) * 100, 1), "copies": copies,
                            **({"from": str(dates[0]["min"])[:10], "to": str(dates[0]["max"])[:10]} if dates else {})})
        if t["partial"]:
            self.issue("bad", name, "Only part of this table was copied, so its totals are too low.")
        for c in cols:
            self._column(con, name, q, c, profile.get(c["name"], {}), rows)
        self._numbers(con, name, q, cols, profile, rows)

    def _column(self, con, name: str, q: str, col: dict, p: dict, rows: int) -> None:
        c, nulls = quote(col["name"]), p.get("nulls", 0)
        if nulls == rows:
            return self.issue("warn", name, "The column is empty.", col["name"])
        if nulls / rows >= .05:
            self.issue("warn" if nulls / rows >= .2 else "info", name, f"{nulls / rows * 100:.0f}% of the values are missing ({nulls:,} of {rows:,}).", col["name"])
        if p.get("distinct") == 1 and rows > 10 and not nulls:
            self.issue("info", name, "Every row has the same value.", col["name"])
        what = kind(col["type"])
        if what == "date" and str(p.get("max", ""))[:10] > str(dt.date.today()):
            n = one(con, f"SELECT count(*) FROM {q} WHERE {c} > current_date + 1")[0]
            if n:
                self.issue("info", name, f"{plural(n, 'date')} {'is' if n == 1 else 'are'} in the future.", col["name"])
        if col["type"].upper() == "VARCHAR":
            seen, number, day, tidy, raw = one(con, f"""SELECT count({c}), count(TRY_CAST({c} AS DOUBLE)), count(*) FILTER (TRY_CAST({c} AS DATE) IS NOT NULL AND length({c}) >= 8),
                count(DISTINCT lower(trim({c}))), count(DISTINCT {c}) FROM {q}""")
            if seen and number == seen and not ID_LIKE.search(col["name"]):
                self.issue("warn", name, "Numbers are stored as text, so they can't be added up.", col["name"])
            elif seen and day == seen:
                self.issue("warn", name, "Dates are stored as text, so they can't be put in order.", col["name"])
            elif raw > tidy and p.get("role") == "category":
                self.issue("warn", name, f"{plural(raw - tidy, 'value')} {'differs' if raw - tidy == 1 else 'differ'} from another only by capitals or spaces, so groups are split.", col["name"])

    def _numbers(self, con, name: str, q: str, cols: list, profile: dict, rows: int) -> None:
        mine = [c["name"] for c in cols if profile.get(c["name"], {}).get("role") == "number" and not ID_LIKE.search(c["name"]) and profile[c["name"]].get("distinct", 0) > 2][:MAX_NUMBERS]
        for col in mine:
            c = quote(col)
            lo, q1, mid, q3, hi, avg, sd = one(con, f"SELECT min({c}), quantile_cont({c}, .25), median({c}), quantile_cont({c}, .75), max({c}), avg({c}), stddev_samp({c}) FROM {q}")
            lo, q1, mid, q3, hi, avg, sd = (float(v or 0) for v in (lo, q1, mid, q3, hi, avg, sd))
            far = one(con, f"SELECT count(*) FROM {q} WHERE {c} > {q3 + 3 * (q3 - q1)} OR {c} < {q1 - 3 * (q3 - q1)}")[0] if q3 > q1 else 0
            self.numbers.append({"table": name, "column": col, "min": lo, "median": mid, "mean": avg, "max": hi, "spread": sd, "far": far})
            if far:
                self.issue("info", name, f"{plural(far, 'value')} {'lies' if far == 1 else 'lie'} far outside the usual range of {say(q1)} to {say(q3)}. The highest is {say(hi)}, the lowest {say(lo)}.", col)
        if len(mine) > 1 and rows >= 20:
            pairs = [(a, b) for i, a in enumerate(mine) for b in mine[i + 1:]]
            found = one(con, f"SELECT {', '.join(f'corr({quote(a)}, {quote(b)})' for a, b in pairs)} FROM {q}")
            strong = sorted(((r, a, b) for r, (a, b) in zip(found, pairs) if r is not None and r == r and abs(r) >= .4), key=lambda x: -abs(x[0]))
            for r, a, b in strong[:3]:
                how = "almost perfectly" if abs(r) >= .95 else "strongly" if abs(r) >= .7 else "moderately"
                self.findings.append({"kind": "link", "strength": abs(r), "text": f"In {name}, {label(a).lower()} and {label(b).lower()} are {how} linked (r = {r:.2f}): when one is higher, the other tends to be {'higher' if r > 0 else 'lower'}."})

    # ---------- between tables ----------
    def _broken_links(self) -> None:
        linked = {n for k in self.links for n in (k["table"], k["to"])}
        for k in self.links:
            if k["lost"]:
                self.issue("bad" if k["lost"] / k["rows"] > .02 else "warn", k["table"],
                           f"{plural(k['lost'], 'row')} {'points' if k['lost'] == 1 else 'point'} to a {singular(k['to'])} that is not in {k['to']}, so an inner join loses {'it' if k['lost'] == 1 else 'them'}.", k["column"])
        if len(self.names) > 1:
            for n in self.names:
                if n not in linked and self.ws.tables[n]["rows"]:
                    self.issue("info", n, "No link to another table was found.")

    # ---------- what the numbers say ----------
    def _stands_out(self) -> None:
        try:
            view = Overview(self.ws)
            page = view.build()
        except DataError:
            return
        unit = page["unit"]
        self.period = f"last {PERIODS[page['period']][0]}" if page["period"] in PERIODS and page["period"] != "all" else ""
        during = f" in the {self.period}" if self.period else ""

        def when(day, grain):
            d = dt.date.fromisoformat(str(day)[:10])
            return f"{d:%B %Y}" if grain == "month" else str(d.year) if grain == "year" else f"{d:%B} {d.day}, {d.year}"
        self.kpis = [{"label": k["label"], "value": say(k["value"], k["unit"]), "raw": k["value"]} for k in page["kpis"] if k["value"] is not None]
        for n in page["notes"]:
            if n["kind"] == "share":
                text = f"{n['name']} is the largest {n['by'].lower()}, with {say(n['value'], unit)}, or {n['share']:.1f}% of {page['name'].lower()}{during}."
            elif n["kind"] == "peak":
                text = f"The best {n['grain']} for {page['name'].lower()}{during} was {when(n['at'], n['grain'])}, with {say(n['value'], unit)}. The weakest was {when(n['low_at'], n['grain'])}, with {say(n['low'], unit)}."
            else:
                text = f"{n['name']} changed most compared with the period before: {'+' if n['percent'] > 0 else ''}{n['percent']:.1f}% ({say(n['diff'], unit)})."
            self.findings.insert(0, {"kind": n["kind"], "strength": 1, "text": text})
        self._drivers(view)
        self.charts = [c["args"] for c in page["cards"][:3]]

    def _drivers(self, view: Overview) -> None:
        """Which group a row belongs to says most about its numbers: the share of the variation between groups."""
        measures = [(k[4:], m) for k, m in view.measures.items() if k.startswith("avg:")][:3]
        dims = [(k, d) for k, d in view.dims.items() if 2 <= d["n"] <= 30][:12]
        source, best = f"{quote(view.table)} f {' '.join(view.joins)}", []
        with self.ws.reader() as con, self.ws.watched(con, self.cancel, 45):
            for col, m in measures:
                x = f"CAST(f.{quote(col)} AS DOUBLE)"
                for _, d in dims:
                    groups = con.execute(f"SELECT {d['sql']}, count({x}), avg({x}), var_pop({x}) FROM {source} WHERE {d['sql']} IS NOT NULL AND {x} IS NOT NULL GROUP BY 1").fetchall()
                    total = sum(g[1] for g in groups)
                    if len(groups) < 2 or total < 30:
                        continue
                    mean = sum(g[1] * g[2] for g in groups) / total
                    between, within = sum(g[1] * (g[2] - mean) ** 2 for g in groups), sum(g[1] * g[3] for g in groups)
                    fair = [g for g in groups if g[1] >= max(5, total * .01)]
                    if between + within and len(fair) > 1 and (share := between / (between + within)) >= .02:
                        best.append((share, m, d, max(fair, key=lambda g: g[2]), min(fair, key=lambda g: g[2])))
        used = set()
        for share, m, d, top, low in sorted(best, key=lambda b: -b[0]):
            if m["label"] in used or len(used) == 3:
                continue
            used.add(m["label"])
            self.findings.append({"kind": "driver", "strength": share, "text": f"{m['label']} differs most by {d['label'].lower()}: {say(top[2], m['unit'])} for {top[0]}, against {say(low[2], m['unit'])} for {low[0]}."})


def as_text(a: dict) -> str:
    """The whole analysis as lines, for the model."""
    lines = ["TABLES"] + [f"{t['name']}: {t['rows']:,} rows, {t['columns']} columns, key {t['key'] or 'none'}, {t['missing']}% of cells missing"
                          + (f", from {t['from']} to {t['to']}" if t.get("from") else "") for t in a["tables"]]
    if a["links"]:
        lines += ["LINKS"] + [f"{k['table']}.{k['column']} -> {k['to']}.{k['to_column']} ({k['kind']}): {k['matched']:,} of {k['rows']:,} rows match" for k in a["links"]]
    if a["kpis"]:
        lines += ["HEADLINE NUMBERS" + (f" ({a['period']} only)" if a["period"] else "")] + [f"{k['label']}: {k['value']}" for k in a["kpis"]]
    lines += ["WHAT STANDS OUT"] + [f["text"] for f in a["findings"][:12]]
    lines += ["PROBLEMS IN THE DATA"] + ([f"{i['table']}{'.' + i['column'] if i['column'] else ''}: {i['text']}" for i in a["issues"][:20]] or ["None found."])
    lines += ["NUMBERS (lowest, median, average, highest)"] + [f"{n['table']}.{n['column']}: {say(n['min'])}, {say(n['median'])}, {say(n['mean'])}, {say(n['max'])}" for n in a["numbers"][:30]]
    return "\n".join(lines)


def report(a: dict) -> str:
    """The same as a short answer, for when no model is asked."""
    rows = sum(t["rows"] for t in a["tables"])
    many = len(a["tables"]) > 1
    serious = [i for i in a["issues"] if i["level"] != "info"]
    out = [f"Your data has **{plural(len(a['tables']), 'table')}** with **{plural(rows, 'row')}**" + (f" in total, connected by **{plural(len(a['links']), 'link')}**. " if many else ". ")
           + (f"{plural(len(serious), 'thing')} in the data need{'s' if len(serious) == 1 else ''} attention before you rely on it." if serious else "No serious problems were found in the data.")]
    if a["findings"]:
        out += ["### What stands out", "\n".join(f"- {f['text']}" for f in a["findings"][:6])]
    shown = (serious or a["issues"])[:6]
    if shown:
        out += ["### What to check" if serious else "### Good to know", "\n".join(f"- **{i['table']}{'.' + i['column'] if i['column'] else ''}**: {i['text']}" for i in shown)]
    return "\n\n".join(out)

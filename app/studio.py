"""The dashboard builder: picks charts that suit the data, lets people change them, and filters all of them together.

The browser only sends names of columns and values. They are checked here and the SQL is written here.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import uuid

from .overview import PERIODS, Overview, label, text
from .suggest import ID_LIKE
from .workspace import DataError, Workspace, quote, write_json

KINDS = {  # what each chart needs; "?" may be left out
    "bar": ("measure", "by"), "donut": ("measure", "by"), "hist": ("col",), "box": ("col", "by"), "scatter": ("x", "y", "color?"),
    "stacked": ("by", "by2"), "heat": ("measure", "by", "by2"), "radar": ("cols",), "meters": (), "table": ("col", "order?"), "trend": ("measure", "by?"),
}
SIZES = range(3, 13)  # columns out of twelve
PALETTES, LOOKS = {"standard", "ocean", "sunset", "forest", "berry", "custom"}, {"app", "light", "white", "paper", "dark", "navy"}
FONTS = {"app": "Segoe UI", "segoe": "Segoe UI", "arial": "Arial", "verdana": "Verdana", "trebuchet": "Trebuchet MS", "bahnschrift": "Bahnschrift", "georgia": "Georgia",
         "times": "Times New Roman", "palatino": "Palatino Linotype", "consolas": "Consolas"}  # the name Office, Power BI and Tableau know it by
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
CALCS = {"avg": ("Average {}", "avg({})"), "median": ("Median {}", "median({})"), "sum": ("Total {}", "sum({})"),
         "max": ("Highest {}", "max({})"), "min": ("Lowest {}", "min({})")}
MAX_TILES, MAX_KPIS, ROWS, SLICES, POINTS = 24, 8, 20, 6, 1200
# Pairs that are normally read together: the first against the second, and whether that is a percentage.
PAIRS = [("^attack$", "^defen[cs]e$", "ratio"), ("profit|margin", "revenue|sales", "pct"), ("cost|expense|spend", "revenue|sales|income", "pct"),
         ("clicks", "impressions|views", "pct"), ("conversions|purchases", "clicks|visits|sessions", "pct"), ("^wins?$", "^(losses|games|matches)$", "ratio"),
         ("revenue|sales|amount", "quantity|units|qty", "ratio")]


def low(name: str) -> str:
    return " ".join(w if w.isupper() else w.lower() for w in name.split(" "))


def say(v, unit: str = "") -> str:
    if v is None:
        return "no value"
    if unit == "%":
        return f"{v:,.1f}%"
    out = f"{v:,.0f}" if float(v).is_integer() or abs(v) >= 1000 else f"{v:,.2f}" if unit else f"{v:,.1f}" if abs(v) >= 10 else f"{v:,.2f}"
    return f"-{unit}{out[1:]}" if out.startswith("-") else unit + out


def clean_style(style) -> dict:
    style = style if isinstance(style, dict) else {}
    out = {k: style[k] for k, known in (("palette", PALETTES), ("look", LOOKS), ("font", FONTS), ("head", FONTS)) if isinstance(style.get(k), str) and style[k] in known}
    colors = style.get("colors")
    if isinstance(colors, list) and len(colors) == 8 and all(isinstance(c, str) and COLOR.fullmatch(c) for c in colors):
        out["colors"] = [c.lower() for c in colors]
    elif out.get("palette") == "custom":
        del out["palette"]
    return out


def natural(value: str):
    found = re.fullmatch(r"\D*?(-?\d+(?:\.\d+)?)\D*", value)
    return float(found[1]) if found else None


def nice_step(span: float, count: int) -> float:
    raw = span / count
    size = 10 ** math.floor(math.log10(raw))
    return next(m * size for m in (1, 2, 2.5, 5, 10) if m * size >= raw * 0.999)


class Studio(Overview):
    def __init__(self, ws: Workspace):
        super().__init__(ws)
        self.numbers = {c["name"]: {"label": label(c["name"]), "unit": self._unit(c["name"])} for c in self.fact["columns"]
                        if self._role(self.fact, c["name"]) == "number" and not ID_LIKE.search(c["name"])}
        texts = [c["name"] for c in self.fact["columns"] if self._role(self.fact, c["name"]) == "text" and not ID_LIKE.search(c["name"])
                 and self.fact["profile"][c["name"]].get("distinct", 0) > self.fact["rows"] * 0.6]
        self.title_col = next((c for c in texts if re.search("name|title", c, re.I)), texts[0] if texts else None)
        self.source = f"{quote(self.table)} f {' '.join(self.joins)}"
        self._values: dict[str, list] = {}

    def _unit(self, column: str) -> str:
        return next((m["unit"] for k, m in self.measures.items() if k.split(":", 1)[-1] == column and not k.startswith("share")), "")

    def rows(self, sql: str, limit: int = 2000) -> list:
        return self.ws.query(sql, limit)["rows"]

    # ---------- what can be chosen ----------
    def measure(self, key) -> dict:
        """A calculation by its name: avg:hp, share:legendary, ratio:attack:defense, pct:profit:revenue, rows."""
        if key in self.measures:
            m = self.measures[key]
            return {**m, "label": m["label"] + " share"} if key.startswith("share:") else m
        calc, _, rest = str(key).partition(":")
        if calc in CALCS and rest in self.numbers:
            words, sql = CALCS[calc]
            n = self.numbers[rest]
            return {"label": words.format(low(n["label"])), "sql": sql.format(f"f.{quote(rest)}"), "unit": n["unit"], "adds": calc == "sum"}
        a, _, b = rest.partition(":")
        if calc in ("ratio", "pct") and a in self.numbers and b in self.numbers and a != b:
            # Only rows that have both numbers, so the two sides describe the same records.
            both = f"FILTER (WHERE f.{quote(a)} IS NOT NULL AND f.{quote(b)} IS NOT NULL)"
            sql = f"sum(f.{quote(a)}) {both} / nullif(sum(f.{quote(b)}) {both}, 0)"
            one_, two = self.numbers[a]["label"], low(self.numbers[b]["label"])
            if calc == "pct":
                return {"label": f"{one_} as % of {two}", "sql": f"100.0 * {sql}", "unit": "%", "adds": False}
            money = self.numbers[a]["unit"] if not self.numbers[b]["unit"] else ""
            return {"label": f"{one_} per {two}" if money else f"{one_} to {two} ratio", "sql": f"1.0 * {sql}", "unit": money, "adds": False}
        raise DataError("A column used here is no longer in the data.")

    def values(self, by: str) -> list:
        """Every value of a category, most common first. The order decides its colour, so a filter never repaints anything."""
        if by not in self._values:
            self._values[by] = self.rows(f"SELECT coalesce({self.dims[by]['sql']}, 'empty'), count(*) FROM {self.source} GROUP BY 1 ORDER BY 2 DESC, 1", 200)
        return self._values[by]

    def ordered(self, by: str) -> list[str] | None:
        """Gen 1, Gen 2, ... keep their own order. Other names are ranked by size."""
        names = [v[0] for v in self.values(by) if v[0] != "empty"]
        order = {n: natural(n) for n in names}
        return sorted(names, key=order.get) if names and None not in order.values() and len(set(order.values())) == len(names) else None

    def show(self, by: str, value: str) -> str:
        d = self.dims[by]
        if d["flag"] and value in ("true", "false"):
            return d["label"] if value == "true" else "Not " + low(d["label"])
        return "None" if value == "empty" else value

    def fields(self) -> dict:
        return {
            "table": self.table, "rows": self.fact["rows"], "partial": self.fact["partial"], "date": bool(self.date), "named": bool(self.title_col),
            "numbers": [{"id": k, "label": v["label"]} for k, v in self.numbers.items()],
            "dims": [{"id": k, "label": d["label"], "flag": d["flag"], "values": [[v, self.show(k, v), n] for v, n in self.values(k)]} for k, d in self.dims.items()],
            "flags": [{"id": k, "label": m["label"]} for k, m in self.measures.items() if k.startswith("share:")],
            "count": self.measures["rows"]["label"], "adding": [k for k, m in self.measures.items() if m["adds"]],
            "periods": [{"id": p, "label": PERIODS[p][0]} for p in self._periods()],
        }

    def _periods(self) -> list[str]:
        if not self.date:
            return []
        first, last = self._limits()
        return [p for p in PERIODS if p == "all" or (last - first).days + 1 > PERIODS[p][1] * 1.05]

    # ---------- the first dashboard ----------
    def auto(self, measure: str = "", by: str = "") -> dict:
        saved = self.ws.meta.get("overview", {})
        plain = [k for k, d in self.dims.items() if not d["flag"] and self._gaps(k) <= 0.3]
        ranked = sorted(plain, key=lambda k: (not 3 <= self.dims[k]["n"] <= 12, "name" in k))
        main = measure or saved.get("measure") or next(iter(self.measures))
        self.measure(main)
        split = next((k for k in (by, saved.get("split"), *ranked) if k in self.dims), "")
        rest = [k for k in ranked if k != split]
        ring = next((k for k in rest if self.dims[k]["n"] <= 8), split if split and self.dims[split]["n"] <= 12 else rest[0] if rest else "")
        second = next((k for k in rest if k != ring), ring if ring != split else "")
        flag = next((k for k in self.measures if k.startswith("share:")), "")
        flag_dim = next((k for k in self.dims if self.dims[k]["flag"] and k == f"{self.table}.{flag[6:]}"), "")
        col = next((c for c in self.numbers if main.split(":")[-1] == c), next(iter(self.numbers), ""))
        pair = self._pair()
        parts = self._profile_columns()
        y, x = pair[1:] if pair else self._linked(parts)
        tile = lambda kind, w, **k: {"id": uuid.uuid4().hex[:8], "kind": kind, "w": w, **k}  # noqa: E731
        size = main if self.measure(main)["adds"] else "rows"
        grid = [
            [self.date and tile("trend", 12, measure=main)],
            [ring and tile("donut", 4, measure=size, by=ring), col and tile("hist", 8, col=col)],
            [split and tile("bar", 6, measure=main, by=split), split and col and tile("box", 6, col=col, by=split)],
            [parts and tile("radar", 4, cols=parts), x and tile("scatter", 8, x=x, y=y, **({"color": flag_dim} if flag_dim else {}))],
            [second and ring and second != ring and tile("stacked", 6, by=second, by2=ring), flag and (second or split) and tile("bar", 6, measure=flag, by=second or split)],
            [split and second and tile("heat", 12, measure=main, by=split, by2=second)],
            [self.dims and tile("meters", 4), self.title_col and col and tile("table", 8, col=col)],
        ]
        tiles = []
        for row in grid:
            row = [t for t in row if t]
            if len(row) == 1:
                row[0]["w"] = 12
            tiles += row
        kpis = ["rows", main, f"avg:{col}" if main.startswith("sum:") else f"max:{col}" if col else "", flag, ":".join(pair) if pair else "",
                next(iter(sorted((k for k in self.measures if k.startswith("avg:") and k not in (main, f"avg:{col}")), key=lambda k: not re.search("rating|score", k))), "")]
        return {"title": f"{label(self.table)} dashboard", "kpis": list(dict.fromkeys(k for k in kpis if k)), "tiles": tiles}

    def _gaps(self, by: str) -> float:
        table, col = by.split(".", 1)
        t = self.ws.tables[table]
        return t["profile"].get(col, {}).get("nulls", 0) / max(1, t["rows"])

    def _pair(self) -> tuple | None:
        for a, b, calc in PAIRS:
            one_ = next((c for c in self.numbers if re.search(a, c, re.I)), None)
            two = next((c for c in self.numbers if c != one_ and re.search(b, c, re.I)), None)
            if one_ and two:
                return calc, one_, two
        return None

    def _profile_columns(self) -> list[str]:
        """Columns that can share one scale: the parts of a total (HP + attack + ... = total stats), or neighbours with the same range."""
        names = list(self.numbers)
        for i, total in enumerate(names):
            if re.search("total|overall|sum", total, re.I):
                tries = [names[i + 1:i + 1 + n] for n in range(8, 3, -1)] + [names[max(0, i - n):i] for n in range(8, 3, -1)]
                tries = [t for t in tries if len(t) >= 4]
                if tries:
                    hits = self.rows("SELECT " + ", ".join(f"bool_and(abs({' + '.join(f'f.{quote(c)}' for c in t)} - f.{quote(total)}) < 0.01)" for t in tries) + f" FROM {self.source}")[0]
                    if found := next((t for t, ok in zip(tries, hits) if ok), None):
                        return found
        info = self.fact["profile"]
        run: list[str] = []
        for c in [*names, None]:
            if c and (not run or (info[c].get("max"), info[c].get("min")) == (info[run[0]].get("max"), info[run[0]].get("min"))):
                run.append(c)
            elif len(run) >= 4:
                return run[:8]
            else:
                run = [c] if c else []
        return []

    def _linked(self, parts: list[str]) -> tuple[str, str]:
        """The two numbers that move together most, leaving out pairs that are nearly the same thing."""
        names = [c for c in self.numbers if not (parts and re.search("total|overall|sum", c, re.I))][:7]
        pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1:]]
        if not pairs:
            return "", ""
        found = self.rows("SELECT " + ", ".join(f"corr(f.{quote(a)}, f.{quote(b)})" for a, b in pairs) + f" FROM {self.source}")[0]
        ranked = sorted(((abs(r), p) for r, p in zip(found, pairs) if isinstance(r, (int, float)) and abs(r) < 0.97), reverse=True)
        return ranked[0][1] if ranked else pairs[0]

    # ---------- checking what the browser sent ----------
    def clean(self, spec: dict) -> dict:
        if not isinstance(spec.get("tiles"), list) or not isinstance(spec.get("kpis"), list):
            raise DataError("This dashboard can't be read.")
        if len(spec["tiles"]) > MAX_TILES:
            raise DataError(f"A dashboard holds up to {MAX_TILES} charts. Remove one first.")
        kpis = [k for k in dict.fromkeys(map(str, spec["kpis"])) if self.measure(k)][:MAX_KPIS]
        return {"title": str(spec.get("title") or "").strip()[:120] or f"{label(self.table)} dashboard", "kpis": kpis, "tiles": [self.clean_tile(t) for t in spec["tiles"]], "style": clean_style(spec.get("style"))}

    def clean_tile(self, t) -> dict:
        if not isinstance(t, dict) or str(t.get("kind")) not in KINDS:
            raise DataError("Choose a kind of chart.")
        out = {"id": re.sub(r"\W", "", str(t.get("id") or ""))[:12] or uuid.uuid4().hex[:8], "kind": t["kind"], "w": int(t["w"]) if isinstance(t.get("w"), (int, float)) and t["w"] in SIZES else 6}
        if isinstance(t.get("h"), (int, float)) and math.isfinite(t["h"]):
            out["h"] = int(min(1000, max(140, t["h"])))
        if t.get("hide") is True:
            out["hide"] = True
        if isinstance(t.get("paint"), str) and COLOR.fullmatch(t["paint"]):
            out["paint"] = t["paint"].lower()
        if name := str(t.get("title") or "").strip():
            out["title"] = name[:120]
        for need in KINDS[t["kind"]]:
            key, value = need.rstrip("?"), t.get(need.rstrip("?"))
            if need.endswith("?") and not value:
                continue
            if key == "cols":
                if not isinstance(value, list) or not 3 <= len(value) <= 8 or len(set(map(str, value))) < len(value) or any(c not in self.numbers for c in map(str, value)):
                    raise DataError("Choose three to eight numbers.")
                value = list(map(str, value))
            elif key == "measure":
                self.measure(value := str(value or ""))
            elif key == "order":
                value = "asc" if value == "asc" else "desc"
            elif str(value) not in (self.dims if key in ("by", "by2", "color") else self.numbers):
                raise DataError("A column used here is no longer in the data." if value else "Choose a column.")
            out[key] = value
        if out.get("by") and out.get("by") == out.get("by2") or out["kind"] == "scatter" and out["x"] == out["y"]:
            raise DataError("Choose two different columns.")
        if out["kind"] == "donut" and not self.measure(out["measure"])["adds"]:
            raise DataError("Parts of a whole need a count or a total. An average can't be split into slices.")
        if out["kind"] == "trend" and not self.date:
            raise DataError("This data has no date column.")
        if out["kind"] == "table" and not self.title_col:
            raise DataError("This data has no column with names to list.")
        return out

    def set_filters(self, body) -> None:
        body = body if isinstance(body, dict) else {}
        self.picked, self.ranges = {}, {}
        for by, values in (body.get("dims") or {}).items():
            if by in self.dims and isinstance(values, list) and values:
                self.picked[by] = [str(v)[:500] for v in values[:200]]
        for col, ends in (body.get("ranges") or {}).items():
            if col in self.numbers and isinstance(ends, list) and len(ends) == 2:
                ends = [float(e) if isinstance(e, (int, float)) and math.isfinite(e) else None for e in ends]
                if ends != [None, None]:
                    self.ranges[col] = ends
        self.period, self.start, self.before, self.last = "", None, None, None
        if self.date:
            first, self.last = self._limits()
            allowed = self._periods()
            fits = lambda p: p != "all" and first <= self._before(p, self._start(p, first, self.last), self.last)[0] + dt.timedelta(3)  # noqa: E731
            asked = body.get("period")
            self.period = asked if asked in allowed else next((p for p in ("12m", "3m", "30d") if p in allowed and fits(p)), "all")
            self.start = self._start(self.period, first, self.last)
            self.before = self._before(self.period, self.start, self.last) if fits(self.period) else None

    def where(self, skip: str = "", dates=None, only_dates=False, extra: str = "") -> str:
        """A chart ignores the filter on its own column: it keeps showing every bar and fades those not chosen."""
        tests = [extra] if extra else []
        if self.date:
            day = f"CAST(f.{quote(self.date)} AS DATE)"
            a, b = dates or (self.start, self.last)
            tests.append(f"{day} BETWEEN DATE '{a}' AND DATE '{b}'")
        if not only_dates:
            tests += [f"coalesce({self.dims[k]['sql']}, 'empty') IN ({', '.join(map(text, v))})" for k, v in self.picked.items() if k != skip]
            for c, (a, b) in self.ranges.items():
                if c != skip:
                    tests += [f"f.{quote(c)} >= {a!r}"] * (a is not None) + [f"f.{quote(c)} < {b!r}"] * (b is not None)
        return " WHERE " + " AND ".join(tests) if tests else ""

    @property
    def filtered(self) -> bool:
        return bool(self.picked or self.ranges)

    # ---------- data ----------
    def data(self, spec: dict, filters=None) -> dict:
        self.set_filters(filters)
        tiles = []
        for t in spec["tiles"]:
            try:
                t = self.clean_tile(t)
                tiles.append({"title": "", **t, **getattr(self, "_" + t["kind"])(t), **({"title": t["title"]} if t.get("title") else {})})
            except DataError as e:
                tiles.append({"id": t.get("id"), "kind": t.get("kind"), "w": t.get("w", 6), "title": t.get("title") or "Chart", "error": str(e)})
        shown = self.rows(f"SELECT count(*) FROM {self.source}{self.where()}")[0][0]
        return {"kpis": self._kpis(spec["kpis"]), "tiles": tiles, "shown": shown, "rows": self.fact["rows"], "period": self.period,
                "from": str(self.start) if self.start else None, "to": str(self.last) if self.last else None}

    def _bucket(self) -> tuple[str, str]:
        day = f"CAST(f.{quote(self.date)} AS DATE)"
        days = (self.last - self.start).days + 1
        grain = "day" if days <= 45 else "week" if days <= 120 else "month" if days <= 366 * 6 else "year"
        return grain, {"day": day, "week": f"DATE '{self.start}' + CAST(floor(({day} - DATE '{self.start}') / 7) AS INTEGER) * 7"}.get(grain, f"CAST(date_trunc('{grain}', {day}) AS DATE)")

    def _kpis(self, keys: list[str]) -> list[dict]:
        known = []
        for k in keys:
            try:
                known.append((k, self.measure(k)))
            except DataError:
                continue
        if not known:
            return []
        columns = ", ".join(m["sql"] for _, m in known)
        now = self.rows(f"SELECT {columns} FROM {self.source}{self.where()}")[0]
        # With a filter the useful comparison is everything else in view; without one it is the period before.
        base, against = None, ""
        if self.filtered:
            base, against = self.rows(f"SELECT {columns} FROM {self.source}{self.where(only_dates=True)}")[0], "all"
        elif self.before:
            base, against = self.rows(f"SELECT {columns} FROM {self.source}{self.where(dates=self.before)}")[0], "before"
        lines = self.rows(f"SELECT {self._bucket()[1]}, {columns} FROM {self.source}{self.where()} GROUP BY 1 ORDER BY 1") if self.date else []
        return [{"id": k, "label": m["label"], "unit": m["unit"], "adds": m["adds"], "value": now[i], "base": base[i] if base else None, "against": against,
                 "line": [r[i + 1] for r in lines]} for i, (k, m) in enumerate(known)]

    def _bar(self, t) -> dict:
        m, by = self.measure(t["measure"]), t["by"]
        d, field = self.dims[by], f"coalesce({self.dims[by]['sql']}, 'empty')"
        found = self.rows(f"SELECT {field}, {m['sql']}, count(*) FROM {self.source}{self.where(skip=by)} GROUP BY 1 HAVING {m['sql']} IS NOT NULL ORDER BY 2 DESC, 1")
        order = self.ordered(by)
        rows = sorted(found, key=lambda r: (r[0] not in order, order.index(r[0]) if r[0] in order else 0)) if order else found
        out = {"title": f"{m['label']} by {low(d['label'])}", "dim": by, "unit": m["unit"], "rows": rows[:ROWS], "groups": len(rows), "upright": bool(order) and len(rows) <= 14,
               "columns": [d["label"], m["label"], "Rows"], "caption": ""}
        if len(found) > 1:
            best, worst = found[0], found[-1]
            if m["adds"]:
                total = sum(r[1] for r in found)
                if total > 0 and worst[1] >= 0:
                    out["caption"] = f"{self.show(by, best[0])} makes up {best[1] / total * 100:.0f}% of the total."
            elif best[1] != worst[1]:
                out["average"] = self.rows(f"SELECT {m['sql']} FROM {self.source}{self.where(skip=by)}")[0][0]
                out["caption"] = f"Highest: {self.show(by, best[0])} at {say(best[1], m['unit'])}. Lowest: {self.show(by, worst[0])} at {say(worst[1], m['unit'])}."
                if out["upright"] and out.get("average") is not None:
                    out["caption"] += f" Dashed line: the average, {say(out['average'], m['unit'])}."
        return out

    def _top(self, by: str, count: int) -> list[str]:
        names = [v[0] for v in self.values(by)]
        return names if len(names) <= count + 1 else names[:count]

    def _grouped(self, by: str, count: int) -> tuple[str, list[str]]:
        """The largest groups by name, everything else together."""
        top = self._top(by, count)
        return f"CASE WHEN coalesce({self.dims[by]['sql']}, 'empty') IN ({', '.join(map(text, top))}) THEN coalesce({self.dims[by]['sql']}, 'empty') END", top

    def _donut(self, t) -> dict:
        m, by = self.measure(t["measure"]), t["by"]
        field, top = self._grouped(by, SLICES)
        found = self.rows(f"SELECT {field}, {m['sql']} FROM {self.source}{self.where(skip=by)} GROUP BY 1")
        if any((r[1] or 0) < 0 for r in found):
            raise DataError("Some groups are below zero, so they can't be shown as parts of a whole. Use bars instead.")
        rows = sorted((r for r in found if r[1]), key=lambda r: (r[0] is None, -r[1]))
        total = sum(r[1] for r in rows)
        caption = ""
        if total and rows[0][0] is not None:
            caption = f"{self.show(by, rows[0][0])} is {rows[0][1] / total * 100:.0f}% of the whole."
        return {"title": f"{m['label']} by {low(self.dims[by]['label'])}", "dim": by, "unit": m["unit"], "name": m["label"], "total": total, "rows": rows, "order": top,
                "columns": [self.dims[by]["label"], m["label"]], "caption": caption}

    def _hist(self, t) -> dict:
        col, n = t["col"], self.numbers[t["col"]]
        x = f"f.{quote(col)}"
        # Bins come from all rows, so they stay in place while filters change.
        lo, hi, near, far, whole = self.rows(f"SELECT min({x}), max({x}), quantile_cont({x}, 0.025), quantile_cont({x}, 0.975), bool_and({x} = floor({x})) FROM {self.source}")[0]
        if lo is None or lo == hi:
            raise DataError("All values are the same, so there is no spread to show.")
        a = near if near - lo > (far - near) * 0.6 else lo  # a few extreme values must not squeeze everything else into one bar
        b = far if hi - far > (far - near) * 0.6 else hi
        step = nice_step(b - a, 24) if b > a else nice_step(hi - lo, 24)
        step = max(1, math.ceil(step)) if whole else step
        first = math.floor(a / step + 1e-9)
        count = max(1, math.floor(b / step + 1e-9) - first + 1)
        cut = lambda i: float(f"{(first + i) * step:.12g}")  # noqa: E731
        found = dict(self.rows(f"SELECT CAST(least({count - 1}, greatest(0, floor({x} / {step!r} + 1e-9) - {first})) AS INTEGER), count(*) FROM {self.source}{self.where(skip=col, extra=f'{x} IS NOT NULL')} GROUP BY 1"))
        q1, mid, q3, mean = self.rows(f"SELECT quantile_cont({x}, 0.25), median({x}), quantile_cont({x}, 0.75), avg({x}) FROM {self.source}{self.where(skip=col)}")[0]
        rows = [[None if i == 0 and lo < cut(0) else cut(i), None if i == count - 1 and hi >= cut(count) else cut(i + 1), found.get(i, 0)] for i in range(count)]
        return {"title": f"How {low(n['label'])} is spread", "col": col, "unit": n["unit"], "rows": rows, "start": cut(0), "step": step, "median": mid, "mean": mean, "whole": bool(whole),
                "columns": ["From", "Up to", "Rows"], "name": n["label"],
                "caption": f"Half are between {say(q1, n['unit'])} and {say(q3, n['unit'])}. The middle value is {say(mid, n['unit'])}." if mid is not None else ""}

    def _box(self, t) -> dict:
        by, col, n = t["by"], t["col"], self.numbers[t["col"]]
        x, field = f"f.{quote(col)}", f"coalesce({self.dims[t['by']]['sql']}, 'empty')"
        found = self.rows(f"SELECT {field}, {', '.join(f'quantile_cont({x}, {q})' for q in (.05, .25, .5, .75, .95))}, count({x}) FROM {self.source}{self.where(skip=by)} GROUP BY 1 HAVING count({x}) > 0 ORDER BY 4 DESC, 1")
        order = self.ordered(by)
        rows = sorted(found, key=lambda r: (r[0] not in order, order.index(r[0]) if r[0] in order else 0)) if order else found
        wide = max((r for r in found if r[6] >= 5), key=lambda r: r[4] - r[2], default=None)
        return {"title": f"{n['label']} range by {low(self.dims[by]['label'])}", "dim": by, "unit": n["unit"], "rows": rows[:ROWS], "groups": len(rows),
                "columns": [self.dims[by]["label"], "5% below", "25% below", "Middle", "75% below", "95% below", "Rows"],
                "caption": "Box: the middle half. Line: 90% of the values." + (f" {self.show(by, wide[0])} varies the most." if wide and len(found) > 1 else "")}

    def _scatter(self, t) -> dict:
        x, y, color = t["x"], t["y"], t.get("color")
        a, b = f"f.{quote(x)}", f"f.{quote(y)}"
        both = f"{a} IS NOT NULL AND {b} IS NOT NULL"
        field, top = self._grouped(color, 2) if color else ("NULL", [])
        name = f"CAST(f.{quote(self.title_col)} AS VARCHAR)" if self.title_col else "NULL"
        # A fixed sample: the same rows every time, so points don't jump around.
        rows = self.rows(f"SELECT {a}, {b}, {field}, {name} FROM {self.source}{self.where(extra=both)} ORDER BY hash({a}, {b}, {name}) LIMIT {POINTS}")
        r, slope, start, n = self.rows(f"SELECT corr({a}, {b}), regr_slope({b}, {a}), regr_intercept({b}, {a}), count(*) FROM {self.source}{self.where(extra=both)}")[0]
        la, lb = self.numbers[x]["label"], self.numbers[y]["label"]
        caption, line = "", None
        if isinstance(r, (int, float)) and math.isfinite(r) and n >= 10:
            size = abs(r)
            word = "no clear" if size < 0.1 else "a weak" if size < 0.3 else "a moderate" if size < 0.6 else "a strong"
            caption = f"There is {word} link (r = {r:.2f})." + ("" if size < 0.1 else f" Higher {low(la)} tends to come with {'higher' if r > 0 else 'lower'} {low(lb)}.")
            line = [slope, start] if size >= 0.1 else None
        return {"title": f"{la} and {low(lb)}", "rows": rows, "names": [la, lb], "units": [self.numbers[x]["unit"], self.numbers[y]["unit"]], "dim": color, "order": top, "line": line,
                "count": n, "columns": [la, lb, self.dims[color]["label"] if color else "Group", "Name"], "caption": caption}

    def _stacked(self, t) -> dict:
        by, by2 = t["by"], t["by2"]
        field, top = self._grouped(by2, 5)
        first = f"coalesce({self.dims[by]['sql']}, 'empty')"
        found = self.rows(f"SELECT {first}, {field}, count(*) FROM {self.source}{self.where(skip=by)} GROUP BY 1, 2")
        order = self.ordered(by) or [v[0] for v in self.values(by)]
        present = {r[0] for r in found}
        names = [n for n in [*order, *(["empty"] if "empty" not in order else [])] if n in present]
        rows = []
        for name in names[:ROWS]:
            parts = {r[1]: r[2] for r in found if r[0] == name}
            total = sum(parts.values())
            rows += [[name, k, parts[k], parts[k] / total * 100] for k in [*top, None] if parts.get(k)]
        return {"title": f"{self.dims[by2]['label']} mix by {low(self.dims[by]['label'])}", "dim": by, "dim2": by2, "order": top, "rows": rows, "groups": len(names),
                "columns": [self.dims[by]["label"], self.dims[by2]["label"], "Rows", "Share (%)"], "caption": "Each bar adds up to 100%."}

    def _heat(self, t) -> dict:
        m, by, by2 = self.measure(t["measure"]), t["by"], t["by2"]
        a, b = (f"coalesce({self.dims[k]['sql']}, 'empty')" for k in (by, by2))
        ys, xs = ((self.ordered(k) or [v[0] for v in self.values(k)])[:n] for k, n in ((by, ROWS), (by2, 14)))
        rows = [r for r in self.rows(f"SELECT {a}, {b}, {m['sql']}, count(*) FROM {self.source}{self.where()} GROUP BY 1, 2") if r[0] in ys and r[1] in xs and r[2] is not None]
        best = max((r for r in rows if m["adds"] or r[3] >= 3), key=lambda r: r[2], default=None)
        return {"title": f"{m['label']} by {low(self.dims[by]['label'])} and {low(self.dims[by2]['label'])}", "dim": by, "dim2": by2, "unit": m["unit"], "xs": xs, "ys": ys, "rows": rows, "name": m["label"],
                "columns": [self.dims[by]["label"], self.dims[by2]["label"], m["label"], "Rows"],
                "caption": f"Highest{'' if m['adds'] else ' with at least 3 rows'}: {self.show(by, best[0])} and {self.show(by2, best[1])}, at {say(best[2], m['unit'])}{'' if m['adds'] else f' from {best[3]:,} rows'}." if best else ""}

    def _radar(self, t) -> dict:
        cols = ", ".join(f"avg(f.{quote(c)})" for c in t["cols"])
        now = self.rows(f"SELECT {cols} FROM {self.source}{self.where()}")[0]
        base = self.rows(f"SELECT {cols} FROM {self.source}{self.where(only_dates=True)}")[0]
        rows = [[self.numbers[c]["label"], now[i], base[i]] for i, c in enumerate(t["cols"])]
        known = [r for r in rows if r[1] is not None]
        caption = ""
        if known:
            change = lambda r: (r[1] - r[2]) / abs(r[2] or 1)  # noqa: E731
            far = max(known, key=lambda r: abs(change(r)))
            caption = ("Very close to the average of all rows." if self.filtered and abs(change(far)) < 0.03
                       else f"Furthest from the average of all rows: {low(far[0])}, {say(far[1])} against {say(far[2])}." if self.filtered
                       else f"Highest on average: {low(max(known, key=lambda r: r[1])[0])}.")
        return {"title": "Average profile", "rows": rows, "compared": self.filtered, "columns": ["Measure", "Average", "Average of all"], "caption": caption}

    def _meters(self, t) -> dict:
        wanted = [(k, "true") for k, d in self.dims.items() if d["flag"]]
        for k in sorted((k for k, d in self.dims.items() if not d["flag"] and self._gaps(k) <= 0.3), key=lambda k: self.dims[k]["n"]):
            wanted.append((k, self.values(k)[0][0]))
        wanted = wanted[:7]
        share = ", ".join(f"100.0 * avg(CASE WHEN coalesce({self.dims[k]['sql']}, 'empty') = {text(v)} THEN 1 ELSE 0 END)" for k, v in wanted)
        now = self.rows(f"SELECT {share} FROM {self.source}{self.where()}")[0]
        base = self.rows(f"SELECT {share} FROM {self.source}{self.where(only_dates=True)}")[0]
        return {"title": "Key ratios", "rows": [[k, v, now[i], base[i]] for i, (k, v) in enumerate(wanted)], "compared": self.filtered,
                "columns": ["Column", "Value", "Share (%)", "Share of all (%)"], "caption": "The share of rows with each value." + (" The mark shows the share without filters." if self.filtered else "")}

    def _table(self, t) -> dict:
        col, n, down = t["col"], self.numbers[t["col"]], t.get("order") != "asc"
        dims = [k for k in self.dims if k.startswith(self.table + ".") and not self.dims[k]["flag"]][:1]
        name = f"CAST(f.{quote(self.title_col)} AS VARCHAR)"
        extra = "".join(f", coalesce({self.dims[k]['sql']}, 'empty')" for k in dims)
        rows = self.rows(f"SELECT {name}, f.{quote(col)}{extra} FROM {self.source}{self.where(extra=f'f.{quote(col)} IS NOT NULL')} ORDER BY 2 {'DESC' if down else 'ASC'}, 1 LIMIT 10")
        ties = self.rows(f"SELECT count(*) FROM {self.source}{self.where(extra=f'f.{quote(col)} = {rows[-1][1]!r}')}")[0][0] - sum(r[1] == rows[-1][1] for r in rows) if len(rows) == 10 else 0
        return {"title": f"{'Highest' if down else 'Lowest'} {low(n['label'])}", "unit": n["unit"], "dim": dims[0] if dims else None, "rows": rows, "top": self.fact["profile"][col].get("max"),
                "columns": [label(self.title_col), n["label"], *(self.dims[k]["label"] for k in dims)], "caption": f"{ties:,} more have the same value as the last one shown." if ties > 0 else ""}

    def _trend(self, t) -> dict:
        m, by = self.measure(t["measure"]), t.get("by")
        grain, bucket = self._bucket()
        field, top = self._grouped(by, 3) if by else ("NULL", [])
        rows = self.rows(f"SELECT {bucket}, {m['sql']}, {field} FROM {self.source}{self.where(skip=by or '')} GROUP BY 1, 3 ORDER BY 1", 4000)
        caption = ""
        ends = {"month": (self.last + dt.timedelta(1)).day == 1, "year": (self.last.month, self.last.day) == (12, 31), "week": ((self.last - self.start).days + 1) % 7 == 0}.get(grain, True)
        known = [r for r in rows if r[1] is not None and (ends or r[0] != rows[-1][0])]
        if not by and len(known) >= 3:
            best, worst = max(known, key=lambda r: r[1]), min(known, key=lambda r: r[1])
            when = lambda d: dt.date.fromisoformat(str(d)[:10]).strftime({"month": "%B %Y", "year": "%Y"}.get(grain, "%d %B %Y")).lstrip("0")  # noqa: E731
            caption = f"Highest in {when(best[0])} at {say(best[1], m['unit'])}. Lowest in {when(worst[0])} at {say(worst[1], m['unit'])}."
        return {"title": f"{m['label']} by {grain}" + (f" and {low(self.dims[by]['label'])}" if by else ""), "unit": m["unit"], "grain": grain, "dim": by, "order": top, "rows": rows, "name": m["label"], "adds": m["adds"],
                "columns": [label(grain), m["label"], self.dims[by]["label"] if by else "Group"], "caption": caption}


# ---------- keeping it ----------
def load(ws: Workspace, studio: Studio) -> tuple[dict, bool]:
    path = ws.folder / "studio.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8")), False
    return studio.auto(), True


def save(ws: Workspace, spec: dict) -> dict:
    spec = Studio(ws).clean(spec)
    with ws.board_lock:
        write_json(ws.folder / "studio.json", spec)
    return spec


def reset(ws: Workspace) -> None:
    (ws.folder / "studio.json").unlink(missing_ok=True)

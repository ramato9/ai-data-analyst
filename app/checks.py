"""The "interpret results" safeguard: every figure in an answer must come from somewhere.

After the model writes its answer, each number in it is looked up in what the tools
actually returned. This catches invented and miscopied figures. It does not prove that
the query behind a figure was the right one, so the interface links each to its step.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SCALES = {"k": 1e3, "thousand": 1e3, "mila": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "millions": 1e6, "milioni": 1e6,
          "milione": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9, "billions": 1e9, "miliardi": 1e9, "miliardo": 1e9}
NUMBER = re.compile(
    r"(?<![\w.,/#-])(?P<num>\d(?:[\d.,\u202f\u00a0]*\d)?)"
    r"(?P<tail>\s?%|(?:\s?(?:" + "|".join(sorted(SCALES, key=len, reverse=True)) + r")\b))?(?![\w/])", re.I)
RESULT_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?(?:e[+-]?\d+)?(?![\w])", re.I)
SKIP = re.compile(r"```.*?```|`[^`]*`|\b\d{4}-\d{2}(?:-\d{2})?(?:[ T]\d{2}:\d{2}(?::\d{2})?)?\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b"
                  r"|^\s*\d+[.)]\s|\bQ[1-4]\b", re.S | re.M)


@dataclass
class Figure:
    text: str           # exactly as written, so the interface can find it
    readings: list[tuple[float, float]]  # (value, tolerance) for each way to read it
    percent: bool


def _readings(raw: str, scale: float) -> list[tuple[float, float]]:
    raw = re.sub(r"[\u202f\u00a0]", "", raw)
    found = []
    for thousands, point in ((",", "."), (".", ",")):  # 1,234.5 and 1.234,5
        whole, _, frac = raw.partition(point)
        if point in frac or thousands in frac:
            continue
        if thousands in whole and not re.fullmatch(r"\d{1,3}(?:%s\d{3})+" % re.escape(thousands), whole):
            continue
        whole = whole.replace(thousands, "")
        if whole.isdigit() and (not frac or frac.isdigit()):
            reading = (float(f"{whole}.{frac or 0}") * scale, 0.5 * 10 ** -len(frac) * scale)
            if reading not in found:
                found.append(reading)
    return found


def figures(answer: str) -> list[Figure]:
    text = SKIP.sub(lambda m: " " * len(m.group()), answer)
    out, seen = [], set()
    for m in NUMBER.finditer(text):
        tail = (m["tail"] or "").strip().lower()
        percent, scale = tail == "%", SCALES.get(tail, 1.0)
        raw = m["num"]
        if not tail and raw.isdigit():
            n = int(raw)
            if n <= 12 or 1900 <= n <= 2100:  # "top 5", "3 regions", years
                continue
        label = m.group().strip()
        readings = _readings(raw, scale)
        if label in seen or not readings:
            continue
        seen.add(label)
        out.append(Figure(label, readings, percent))
    return out


def numbers_in(text: str) -> list[float]:
    out = []
    for m in RESULT_NUMBER.finditer(text):
        try:
            out.append(abs(float(m.group().replace(",", ""))))
        except ValueError:
            pass
    return out


def trace(answer: str, sources: list[tuple[str, list[float]]]) -> tuple[list[dict], list[str]]:
    """Match figures to sources. Later sources win, as they are usually the final result."""
    matched, missing = [], []
    for fig in figures(answer):
        home = None
        for source, values in reversed(sources):
            if any(_close(fig, v) for v in values):
                home = source
                break
        if home:
            matched.append({"text": fig.text, "step": home})
        else:
            missing.append(fig.text)
    return matched, missing


def _close(fig: Figure, value: float) -> bool:
    options = (value, value * 100) if fig.percent else (value,)
    return any(abs(v - want) <= tol * 1.0001 + abs(want) * 1e-9 for v in options for want, tol in fig.readings)

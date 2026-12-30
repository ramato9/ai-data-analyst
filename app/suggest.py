"""Starter questions built from the columns, without calling a model."""
from __future__ import annotations

import re

from .workspace import Workspace

ID_LIKE = re.compile(r"(^|_)(id|key|code|uuid|index|zip|phone|lat|lon|latitude|longitude|year)$|^id", re.I)
MONEY = re.compile(r"revenue|sales|amount|total|price|profit|cost|value|spend|income|fatturato|importo|vendite|prezzo", re.I)


def nice(name: str) -> str:
    return re.sub(r"[_\s]+", " ", name).strip().lower()


def suggestions(ws: Workspace) -> list[str]:
    if ws.meta.get("sample") == "pokemon":
        return [
            "Which type has the strongest Pokémon on average?",
            "Are legendary Pokémon really stronger, and by how much?",
            "Do heavier Pokémon move more slowly?",
            "Have Pokémon become stronger with each generation?",
        ]
    if ws.meta.get("sample"):
        return [
            "How has monthly revenue changed, and what drives the peaks?",
            "Why do some orders get returned more often than others?",
            "Which product categories make the most profit after discounts?",
            "Forecast revenue for the next 3 months",
        ]
    tables = [(n, t) for n, t in ws.tables.items() if not t["derived"]]
    if not tables:
        return []
    linked = len(tables) > 1
    name, table = max(tables, key=lambda item: item[1]["rows"])
    roles: dict[str, list[str]] = {"number": [], "date": [], "category": []}
    for col in table["columns"]:
        p = table["profile"].get(col["name"], {})
        if p.get("role") in roles and not ID_LIKE.search(col["name"]) and p.get("distinct", 0) > 1:
            roles[p["role"]].append(col["name"])
    numbers = sorted(roles["number"], key=lambda c: not MONEY.search(c))
    out = []
    if numbers and roles["date"]:
        out.append(f"How has {nice(numbers[0])} changed over time?")
    if numbers and roles["category"]:
        out.append(f"Which {nice(roles['category'][0])} has the highest {nice(numbers[0])}?")
    if len(numbers) > 1:
        out.append(f"Is {nice(numbers[0])} related to {nice(numbers[1])}?")
    if len(roles["category"]) > 1:
        out.append(f"How does {nice(roles['category'][1])} differ across {nice(roles['category'][0])}?")
    out.append(f"What are the most important things to know about {nice(name)}?")
    out.append("Are there missing values, duplicates or outliers I should worry about?")
    if linked:
        out.insert(1, f"Join {tables[0][0]} with {tables[1][0]}: what does each type of join give?")
    return out[:4]

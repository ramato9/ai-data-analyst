"""Saved charts and results. Each card keeps its query and runs it again when the dashboard opens."""
from __future__ import annotations

import threading
import uuid

from .tools import execute
from .workspace import DataError, Workspace

MAX_CARDS = 40


def add(ws: Workspace, turn_id: str, step_id: str) -> None:
    """Save a step of an answer. It is looked up here, so the browser never sends SQL to run."""
    step = next((s for t in ws.chat() if t["id"] == turn_id for s in t["steps"] if s["id"] == step_id), None)
    if not step or not step["ok"] or not (step["tool"] in ("create_chart", "run_sql") or step["view"].get("sql") and step["view"].get("rows")):
        raise DataError("This result can't be saved to the dashboard.")
    if step["tool"] in ("create_chart", "run_sql"):
        return keep(ws, step_id, step["tool"], step["args"], step["view"])
    view = {k: v for k, v in step["view"].items() if k in ("columns", "types", "rows", "truncated", "ms")}  # a join or a saved query is kept as its query
    keep(ws, step_id, "run_sql", {"purpose": step["args"].get("purpose", "Result"), "sql": step["view"]["sql"]}, view)


def keep(ws: Workspace, step_id: str, tool: str, args: dict, view: dict, wide: bool = False) -> None:
    with ws.board_lock:
        cards = ws.board()
        if any(c["step"] == step_id for c in cards):
            return
        if len(cards) >= MAX_CARDS:
            raise DataError(f"A dashboard holds up to {MAX_CARDS} cards. Remove one first.")
        title = args.get("title") or args.get("purpose") or "Result"
        cards.append({"id": uuid.uuid4().hex[:8], "step": step_id, "tool": tool, "args": args,
                      "title": title[:120], "wide": wide, "view": view, "error": ""})
        ws.save_board(cards)


def load(ws: Workspace) -> list[dict]:
    """All cards with current data. If a query no longer works, its last good result stays, with the reason."""
    if ws.busy:  # an answer may be holding the database for a while
        return ws.board()
    fresh = {c["id"]: execute(ws, c["tool"], c["args"], threading.Event()) for c in ws.board()}
    with ws.board_lock:
        cards = ws.board()  # read again: cards may have been moved or removed meanwhile
        for card in cards:
            if result := fresh.get(card["id"]):
                card["error"] = "" if result.ok else result.view.get("error", "This query no longer works.")
                if result.ok:
                    card["view"] = result.view
        ws.save_board(cards)
    return cards


def change(ws: Workspace, card_id: str, body: dict) -> None:
    with ws.board_lock:
        cards = ws.board()
        card = _find(cards, card_id)
        if title := str(body.get("title", "")).strip():
            card["title"] = title[:120]
        if "wide" in body:
            card["wide"] = bool(body["wide"])
        if isinstance(body.get("position"), int):
            cards.remove(card)
            cards.insert(max(0, body["position"]), card)
        ws.save_board(cards)


def remove(ws: Workspace, card_id: str) -> None:
    with ws.board_lock:
        cards = ws.board()
        cards.remove(_find(cards, card_id))
        ws.save_board(cards)


def _find(cards: list[dict], card_id: str) -> dict:
    card = next((c for c in cards if c["id"] == card_id), None)
    if not card:
        raise DataError("This card is no longer on the dashboard.")
    return card

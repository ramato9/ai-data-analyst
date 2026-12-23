"""Website mode: strangers share one server, so each visitor gets a private space and the risky tools are off.

Switched on with ANALYST_PUBLIC=1. Off, every function here does nothing and the app trusts its one local user.
"""
from __future__ import annotations

import os
import secrets
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar

COOKIE = "visitor"
KEEP_HOURS = 24
MAX_UPLOAD_BYTES = 15 << 20
MAX_REQUEST_BYTES = 40 << 20
MAX_UNPACKED = 100 << 20
MAX_DATASETS = 8     # for one visitor
MAX_ALL_DATASETS = 200
MAX_AT_ONCE = 3      # answers and uploads being worked on, for the whole site
# These files can hold instructions that read the server's own files, or need far more memory than a small server has.
BLOCKED_FILES = {".duckdb", ".hyper", ".twbx", ".tdsx", ".pbix", ".pbit"}
BLOCKED_EXPORTS = {"pdf", "twbx"}  # both start another program on the server
DATABASE = {"memory_limit": "160MB", "threads": "2", "max_temp_directory_size": "200MB"}

visitor: ContextVar[str] = ContextVar("visitor", default="")
_lock = threading.Lock()
_prefs: dict[str, dict] = {}
_asked: dict[str, int] = {}
_day = ""
_running = 0


class Refused(Exception):
    """Turned into a normal message for the visitor."""


def on() -> bool:
    return os.environ.get("ANALYST_PUBLIC") == "1"


def number(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


def new_visitor() -> str:
    return secrets.token_urlsafe(24)


def owner() -> str:
    return visitor.get() if on() else ""


def owns(meta: dict) -> bool:
    return not on() or (bool(owner()) and secrets.compare_digest(str(meta.get("owner", "")), owner()))


def prefs(local: dict) -> dict:
    """This visitor's model choice and key. Kept in memory only, and never shared with another visitor."""
    if not on():
        return local
    with _lock:
        if owner() not in _prefs:
            while len(_prefs) >= 2000:  # the longest unused one goes first
                _prefs.pop(next(iter(_prefs)))
            _prefs[owner()] = {"provider": None, "model": None, "key": None, "channel": None}
        _prefs[owner()] = _prefs.pop(owner())
        return _prefs[owner()]


def not_here(what: str) -> None:
    if on():
        raise Refused(f"{what} is only available when you run the app on your own computer.")


# ---------------------------------------------------------------- the site's own AI budget
def _today() -> None:
    global _day
    if _day != (now := time.strftime("%Y-%m-%d", time.gmtime())):
        _day = now
        _asked.clear()


def questions_left() -> int:
    with _lock:
        _today()
        return max(0, min(number("ANALYST_VISITOR_QUESTIONS", 10) - _asked.get(owner(), 0),
                          number("ANALYST_DAILY_QUESTIONS", 100) - sum(_asked.values())))


def count_question() -> None:
    """The daily total is the real limit: a visitor who clears cookies looks like a new one."""
    if questions_left() <= 0:
        raise Refused("The free questions for today are used up. Add your own Claude API key under the model name, or come back tomorrow.")
    with _lock:
        _asked[owner()] = _asked.get(owner(), 0) + 1


# ---------------------------------------------------------------- sharing one small server
def take_slot() -> None:
    global _running
    if not on():
        return
    with _lock:
        if _running >= MAX_AT_ONCE:
            raise Refused("The site is busy right now. Try again in a minute.")
        _running += 1


def free_slot() -> None:
    global _running
    if on():
        with _lock:
            _running = max(0, _running - 1)


@contextmanager
def slot():
    take_slot()
    try:
        yield
    finally:
        free_slot()

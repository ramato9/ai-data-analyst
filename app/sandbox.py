"""Starts the Python tool in its own process, with a time limit and no secrets."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import public
from .workspace import DataError, Workspace

HARNESS = Path(__file__).with_name("py_harness.py")
# The real limit is processor time, so code is not stopped just because the computer is busy.
# The elapsed limit is a backstop for code that only waits.
CPU_LIMIT = 120.0
TIMEOUT = 600.0
MAX_OUTPUT = 16_000


def run_python(ws: Workspace, code: str, cancel: threading.Event | None = None, timeout: float = TIMEOUT,
               cpu_limit: float = CPU_LIMIT) -> dict:
    if public.on():  # the last line of defence: strangers never run code on the server
        raise DataError("Python is not available on this site. Use SQL.")
    started = time.perf_counter()
    with ws.lock, tempfile.TemporaryDirectory(prefix="analyst_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        (work / "code.py").write_text(code, encoding="utf-8")
        # Only what Python needs to start. API keys stay in the parent process.
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "SYSTEMDRIVE", "NUMBER_OF_PROCESSORS", "LANG") if k in os.environ}
        env |= {"TEMP": tmp, "TMP": tmp, "TMPDIR": tmp, "HOME": tmp, "USERPROFILE": tmp, "PATH": "",
                "OMP_NUM_THREADS": "4", "OPENBLAS_NUM_THREADS": "4", "LOKY_MAX_CPU_COUNT": "1"}
        out_path, err_path = work / "stdout.txt", work / "stderr.txt"
        with out_path.open("wb") as out, err_path.open("wb") as err:
            proc = subprocess.Popen(
                [sys.executable, "-I", str(HARNESS), tmp, str(ws.db), str(cpu_limit)],
                stdout=out, stderr=err, stdin=subprocess.DEVNULL, cwd=tmp, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline, problem = time.monotonic() + timeout, None
            while proc.poll() is None:
                if cancel and cancel.is_set():
                    problem = "Stopped."
                elif time.monotonic() > deadline:
                    problem = f"The code ran longer than {timeout:g} seconds and was stopped."
                elif out_path.stat().st_size > 5_000_000:
                    problem = "The code printed too much output and was stopped."
                if problem:
                    proc.kill()
                    proc.wait()
                    break
                time.sleep(0.03)
        if problem:
            raise DataError(problem)

        output = _read(out_path)
        if proc.returncode != 0:
            raise DataError((_read(err_path).strip() or "The code failed without a message.")[-3000:])
        saved = []
        names = json.loads((work / "saved.json").read_text(encoding="utf-8"))
        for i, name in enumerate(names):
            saved.append(ws.add_derived(name, work / f"table_{i}.parquet"))
    return {"output": output, "saved": saved, "ms": round((time.perf_counter() - started) * 1000)}


def _read(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if len(text) > MAX_OUTPUT:
        text = text[:MAX_OUTPUT] + f"\n... output cut at {MAX_OUTPUT:,} characters"
    return text

"""Runs one piece of model-written Python. Started by sandbox.py as a separate process.

Usage: python -I py_harness.py <work folder> <duckdb file> <processor seconds allowed>

The audit hook below blocks network access, starting programs, and touching files
outside the work folder. It limits accidents and simple attacks. It is NOT a hard
security boundary: do not expose this app to people you do not trust.
"""
import ast
import json
import os
import sys
import threading
import time
import traceback

work, db, cpu_limit = os.path.realpath(sys.argv[1]), sys.argv[2], float(sys.argv[3])
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import duckdb  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

pd.set_option("display.width", 160, "display.max_columns", 30, "display.max_rows", 60)

_con = duckdb.connect(db, read_only=True, config={"enable_external_access": "false", "lock_configuration": "true"})
_out = duckdb.connect()
_saved: list[str] = []


def sql(query: str) -> pd.DataFrame:
    """Run a read-only SQL query on the dataset and return a DataFrame."""
    return _con.execute(query).df()


def save_table(df: pd.DataFrame, name: str) -> None:
    """Keep a DataFrame as a table that later SQL queries and charts can use."""
    if isinstance(df, pd.Series):
        df = df.reset_index()
    if not isinstance(df, pd.DataFrame):
        raise TypeError("save_table needs a DataFrame")
    df = df.copy()
    df.columns = [str(c) for c in df.columns]
    if not isinstance(df.index, pd.RangeIndex) and df.index.name:
        df = df.reset_index()
    path = os.path.join(work, f"table_{len(_saved)}.parquet").replace("\\", "/").replace("'", "''")
    _out.register("_df", df)
    _out.execute(f"COPY (SELECT * FROM _df) TO '{path}' (FORMAT parquet)")
    _out.unregister("_df")
    _saved.append(name)
    print(f"[saved table {name}: {len(df)} rows, columns {list(df.columns)}]")


def _blocked(*_a, **_k):
    raise PermissionError("Use sql() to read the dataset.")


_READ_OK = tuple({os.path.normcase(os.path.realpath(p)) for p in (sys.prefix, sys.base_prefix, work)})
_WORK = os.path.normcase(work)
_NEVER = ("subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile", "os.fork",
          "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto", "_winapi.CreateProcess",
          "winreg.SetValue", "winreg.DeleteKey", "winreg.CreateKey", "winreg.DeleteValue", "os.kill",
          "ftplib.", "smtplib.", "urllib.Request")
_CHANGES = {"os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.link", "os.symlink", "os.truncate", "os.chmod",
            "shutil.rmtree", "shutil.move", "shutil.copyfile"}


def _inside(path, roots) -> bool:
    try:
        p = os.path.normcase(os.path.realpath(os.fsdecode(path)))
    except (TypeError, ValueError):
        return False
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def _guard(event, args):
    if event.startswith(_NEVER):
        raise PermissionError(f"Not allowed in the sandbox: {event}")
    if event == "open":
        path, mode, flags = args
        if isinstance(path, int):
            return
        writing = (isinstance(mode, str) and any(m in mode for m in "wax+")) or (
            isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        if not _inside(path, (_WORK,) if writing else _READ_OK):
            if str(path).lower() not in (os.devnull.lower(), "\\\\.\\nul"):
                raise PermissionError("Files outside the sandbox are not available. Use sql() to read the dataset.")
    elif event in _CHANGES and not _inside(args[0], (_WORK,)):
        raise PermissionError("Files outside the sandbox cannot be changed.")
    elif event in ("os.listdir", "os.scandir") and not _inside(args[0] or ".", _READ_OK):
        raise PermissionError("Folders outside the sandbox are not available.")


def _watch_cpu(limit: float, used=time.process_time, sleep=time.sleep, leave=os._exit) -> None:
    while used() < limit:
        sleep(0.1)
    os.write(2, f"The code used more than {limit:g} seconds of processor time and was stopped.".encode())
    leave(1)


def main() -> int:
    with open(os.path.join(work, "code.py"), encoding="utf-8") as f:
        source = f.read()
    duckdb.connect = _blocked
    scope = {"__name__": "__main__", "pd": pd, "np": np, "sql": sql, "save_table": save_table}
    threading.Thread(target=_watch_cpu, args=(cpu_limit,), daemon=True).start()
    sys.addaudithook(_guard)
    code = 0
    try:
        tree = ast.parse(source, "analysis.py")
        last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
        exec(compile(tree, "analysis.py", "exec"), scope)
        if last is not None:  # like a notebook: show the value of the last line
            value = eval(compile(ast.Expression(last.value), "analysis.py", "eval"), scope)
            if value is not None:
                print(value)
    except SystemExit:
        pass
    except BaseException as e:
        lines = [f for f in traceback.extract_tb(e.__traceback__) if f.filename == "analysis.py"]
        where = f" (line {lines[-1].lineno})" if lines else ""
        print(f"{type(e).__name__}{where}: {e}", file=sys.stderr)
        code = 1
    sys.stdout.flush()
    with open(os.path.join(work, "saved.json"), "w", encoding="utf-8") as f:
        json.dump(_saved, f)
    return code


if __name__ == "__main__":
    status = main()
    sys.stderr.flush()
    os._exit(status)

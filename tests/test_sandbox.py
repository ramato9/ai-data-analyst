import pytest

from app.sandbox import run_python
from app.workspace import DataError


def test_result_is_saved_and_last_line_shown(ws):
    r = run_python(ws, "d = sql('SELECT returned, sum(revenue) AS r FROM orders GROUP BY 1')\nsave_table(d, 'By returned')\nlen(d)")
    assert r["saved"] == ["by_returned"] and r["output"].strip().endswith("2")
    assert ws.tables["by_returned"]["derived"]
    assert len(ws.query("FROM by_returned")["rows"]) == 2


def test_cannot_replace_source_table(ws):
    r = run_python(ws, "save_table(pd.DataFrame({'a':[1]}), 'orders')")
    assert r["saved"] == ["orders_2"] and ws.tables["orders"]["rows"] == 7200


def test_libraries(ws):
    r = run_python(ws, "from sklearn.linear_model import LinearRegression\nimport scipy.stats\nprint(LinearRegression().fit([[1],[2]],[2,4]).coef_[0].round(3))")
    assert r["output"].strip() == "2.0"


@pytest.mark.parametrize("code", [
    "open('C:/Windows/win.ini').read()", "open('/etc/passwd').read()", "import os; os.system('echo hi')",
    "import subprocess; subprocess.run(['cmd'])", "import socket; socket.create_connection(('127.0.0.1', 11434))",
    "import urllib.request as u; u.urlopen('http://127.0.0.1:11434')", "import duckdb; duckdb.connect()",
    "import os; os.listdir('C:/Users' if os.name == 'nt' else '/home')", "sql('DROP TABLE orders')",
])
def test_blocked(ws, code):
    with pytest.raises(DataError):
        run_python(ws, code)


def test_no_secrets_and_errors_have_lines(ws, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    assert "sk-secret" not in run_python(ws, "import os; print(dict(os.environ))")["output"]
    with pytest.raises(DataError, match=r"ZeroDivisionError \(line 2\)"):
        run_python(ws, "x = 1\nx / 0")


def test_limits(ws):
    with pytest.raises(DataError, match="processor time"):
        run_python(ws, "while True: pass", cpu_limit=6)
    with pytest.raises(DataError, match="longer than"):
        run_python(ws, "import time; time.sleep(999)", timeout=3)

"""Website mode: what a stranger can and cannot do."""
import io
import json
import time
import zipfile

import duckdb
import pytest
from fastapi.testclient import TestClient

from app import agent, main, public
from app.llm import Call, Reply
from app.sandbox import run_python
from app.workspace import DataError, Store

CSV = b"city,sales\nRome,120\nMilan,340\n"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYST_PUBLIC", "1")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(main, "claude_ready", lambda key: bool(key or main.os.environ.get("ANTHROPIC_API_KEY")))
    monkeypatch.setattr(main, "store", Store(tmp_path / "ws"))
    for part in (public._prefs, public._asked):
        part.clear()
    monkeypatch.setattr(public, "_running", 0)

    def visit():
        c = TestClient(main.app, base_url="https://demo.example.com", headers={"X-Analyst": "1", "X-Forwarded-Proto": "https"})
        assert c.get("/").status_code == 200
        return c
    return visit


def add(c, name="a.csv", data=CSV):
    wid = c.post("/api/workspaces", json={"name": "Mine"}).json()["id"]
    return wid, c.post(f"/api/workspaces/{wid}/files", files=[("files", (name, data))])


def test_visitors_cannot_see_each_other(site):
    ann, bob = site(), site()
    wid, r = add(ann)
    assert r.json()["added"] == ["a"] and len(ann.get("/api/workspaces").json()) == 1
    assert bob.get("/api/workspaces").json() == []
    for method, path, body in [("GET", "", None), ("DELETE", "", None), ("PATCH", "", {"name": "x"}), ("GET", "/tables/a", None), ("GET", "/overview", None),
                               ("GET", "/dashboard", None), ("GET", "/studio", None), ("POST", "/studio/data", {"tiles": [], "kpis": []}), ("PUT", "/studio", {"tiles": [], "kpis": []}), ("DELETE", "/studio", None), ("POST", "/studio/export", {"format": "csv", "spec": {"tiles": [], "kpis": []}}), ("POST", "/ask", {"question": "?"}), ("POST", "/export", {"format": "csv"}), ("POST", "/stop", None)]:
        assert bob.request(method, f"/api/workspaces/{wid}{path}", json=body).status_code == 404, path
    assert ann.get(f"/api/workspaces/{wid}").status_code == 200
    assert "owner" not in ann.get(f"/api/workspaces/{wid}").text


def test_cookie_and_origin(site):
    c = TestClient(main.app, base_url="https://demo.example.com", headers={"X-Forwarded-Proto": "https"})
    cookie = c.get("/").headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert c.post("/api/workspaces", json={}).status_code == 403
    assert c.post("/api/workspaces", json={}, headers={"X-Analyst": "1", "Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/workspaces", json={}, headers={"X-Analyst": "1", "Origin": "https://demo.example.com"}).status_code == 200
    # without a cookie there is no shared space either
    bare = TestClient(main.app, base_url="https://demo.example.com", headers={"X-Analyst": "1"})
    assert bare.get("/api/workspaces").json() == []
    add(site())
    odd = bare.get("/api/workspaces", headers={"Cookie": b"visitor=" + b"\xe9" * 32})
    assert odd.status_code == 200 and odd.json() == []


def test_risky_tools_are_off(site):
    c = site()
    wid, _ = add(c)
    assert c.post(f"/api/workspaces/{wid}/connect", json={"url": "postgresql://a:b@10.0.0.1/x"}).status_code == 429
    for kind in ("pdf", "twbx"):
        assert c.post(f"/api/workspaces/{wid}/export", json={"format": kind, "html": "<iframe src=file:///etc/passwd>"}).status_code == 429
    assert c.post("/api/share", json={"title": "a", "text": "b"}).status_code == 429
    assert c.post("/api/settings", json={"channel": "https://hooks.slack.com/x"}).status_code == 429
    assert "run_python" not in [t["name"] for t in agent.tool_schemas()] and "Python instead" not in agent.instructions()
    with pytest.raises(DataError):
        run_python(None, "print(1)")


def test_a_database_file_cannot_read_the_server(site, tmp_path):
    """A view inside an uploaded DuckDB file would run with file access while it is copied."""
    secret, bad = tmp_path / "secret.txt", tmp_path / "bad.duckdb"
    secret.write_text("TOP-SECRET")
    con = duckdb.connect(str(bad))
    con.execute(f"CREATE VIEW v AS SELECT * FROM read_text('{secret.as_posix()}')")
    con.close()
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.write(bad, "bad.duckdb")
        z.writestr("ok.csv", "n,m\n1,2\n2,3\n")
    c = site()
    _, r = add(c, "bad.duckdb", bad.read_bytes())
    assert r.status_code == 400 and "TOP-SECRET" not in r.text
    r = c.post("/api/transform", files=[("files", ("pack.zip", packed.getvalue()))])
    assert "TOP-SECRET" not in r.text
    r = c.post("/api/transform", files=[("files", ("bad.duckdb", bad.read_bytes()))])
    assert r.status_code == 400 and "TOP-SECRET" not in r.text


def test_limits(site, monkeypatch):
    c = site()
    monkeypatch.setattr(public, "MAX_UPLOAD_BYTES", 1000)
    assert "larger than" in add(c, "big.csv", b"n\n" + b"1\n" * 2000)[1].json()["detail"]
    monkeypatch.setattr(public, "MAX_REQUEST_BYTES", 500)
    assert add(c, "big.csv", b"n\n" + b"1\n" * 2000)[1].status_code == 413
    for _ in range(public.MAX_DATASETS):
        last = c.post("/api/workspaces", json={"name": "x"})
    assert last.status_code == 400 and "Delete one" in last.json()["detail"]
    assert site().post("/api/workspaces", json={"name": "x"}).status_code == 200  # others are not affected


def test_old_datasets_go_but_never_local_ones(site):
    c = site()
    wid, _ = add(c)
    local = main.store.folder / "0123456789ab"
    local.mkdir()
    (local / "meta.json").write_text(json.dumps({"name": "Local", "created": 0, "tables": {}}))
    meta = main.store.folder / wid / "meta.json"
    meta.write_text(json.dumps({**json.loads(meta.read_text("utf-8")), "created": time.time() - 25 * 3600}), "utf-8")
    c.post("/api/workspaces", json={"name": "New"})
    assert not meta.exists() and local.exists()
    assert c.get(f"/api/workspaces/{wid}").status_code == 404 and c.get("/api/workspaces/0123456789ab").status_code == 404


def test_keys_and_free_questions(site, monkeypatch):
    from tests.test_agent import Script
    used = []

    def chat(provider, model, messages):
        used.append((public.prefs({})["key"], model))
        return Script(Reply("", [Call("1", "run_sql", {"purpose": "Top", "sql": "SELECT * FROM a"})]), Reply("Milan has 340."))
    monkeypatch.setattr(main, "make_chat", chat)
    ann, bob = site(), site()
    (a, _), (b, _) = add(ann), add(bob)
    assert ann.get("/api/status").json()["provider"] is None
    assert ann.post("/api/settings", json={"key": "sk-ant-ann"}).json()["provider"] == "claude"
    assert bob.get("/api/status").json()["provider"] is None  # Ann's key is Ann's
    assert '"done"' in ann.post(f"/api/workspaces/{a}/ask", json={"question": "Top?"}).text and used[-1][0] == "sk-ant-ann"
    assert bob.post(f"/api/workspaces/{b}/ask", json={"question": "Top?"}).status_code == 400

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-owner")
    monkeypatch.setenv("ANALYST_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("ANALYST_VISITOR_QUESTIONS", "2")
    monkeypatch.setenv("ANALYST_DAILY_QUESTIONS", "3")
    s = bob.post("/api/settings", json={"provider": "claude", "model": "claude-opus-5-6"}).json()
    assert s["model"] == "claude-haiku-5-5" and s["left"] == 2 and "sk-ant" not in json.dumps(s)  # visitors cannot pick a dearer model
    codes = [bob.post(f"/api/workspaces/{b}/ask", json={"question": "Top?"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429] and used[-1] == (None, "claude-haiku-5-5")
    cat = site()
    c, _ = add(cat)
    assert [cat.post(f"/api/workspaces/{c}/ask", json={"question": "Top?"}).status_code for _ in range(2)] == [200, 429]  # the daily total
    assert ann.post(f"/api/workspaces/{a}/ask", json={"question": "Top?"}).status_code == 200  # an own key is not limited
    assert public._running == 0


def test_busy_site(site, monkeypatch):
    c = site()
    wid, _ = add(c)
    monkeypatch.setattr(public, "_running", public.MAX_AT_ONCE)
    r = c.post(f"/api/workspaces/{wid}/files", files=[("files", ("b.csv", CSV))])
    assert r.status_code == 429 and "busy" in r.json()["detail"]


def test_pokemon_sample(site):
    c = site()
    ws = c.post("/api/workspaces/sample", json={"name": "pokemon"}).json()
    assert ws["tables"]["pokemon"]["rows"] == 1025 and len(ws["suggestions"]) == 4
    assert len(ws["chat"]) == 2 and all(t["status"] == "done" and not t["unmatched"] for t in ws["chat"])
    for turn in ws["chat"]:  # the example answers must still be what the data says
        for s in turn["steps"]:
            if s["args"].get("sql"):
                now, then = main.store._items[ws["id"]].query(s["args"]["sql"])["rows"], s["view"].get("rows", s["view"].get("chart", {}).get("rows"))
                assert sorted(now) == sorted(then)  # without ORDER BY, the order may differ
    page = c.get(f"/api/workspaces/{ws['id']}/overview").json()
    assert page["measure"] == "avg:total_stats" and page["split"] == "pokemon.primary_type"
    assert not [m["id"] for m in page["measures"] if m["id"].startswith("sum:")]  # adding up HP means nothing
    values = {k["id"]: k["value"] for k in page["kpis"]}
    assert values["rows"] == 1025 and values["avg:total_stats"] == pytest.approx(427.69, abs=.01)
    assert page["cards"][0]["chart"]["rows"][0][0] == "Dragon"


def test_local_mode_is_unchanged(monkeypatch):
    monkeypatch.delenv("ANALYST_PUBLIC", raising=False)
    assert "run_python" in [t["name"] for t in agent.tool_schemas()] and agent.instructions() == agent.SYSTEM
    c = TestClient(main.app, base_url="http://demo.example.com", headers={"X-Analyst": "1"})
    assert c.get("/api/workspaces").status_code == 403

import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from app import main
from app.llm import Call, Reply
from app.workspace import Store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "store", Store(tmp_path / "ws"))

    async def ready():
        return {"provider": "ollama", "model": "script"}
    monkeypatch.setattr(main, "model_status", ready)
    with TestClient(main.app, base_url="http://localhost:8765", headers={"X-Analyst": "1"}) as c:
        yield c


def test_upload_ask_and_reload(client, monkeypatch):
    from tests.test_agent import Script
    wid = client.post("/api/workspaces", json={"name": "Shop"}).json()["id"]
    r = client.post(f"/api/workspaces/{wid}/files", files=[("files", ("../../a.csv", b"city,sales\nRome,120.5\nMilan,340\n")), ("files", ("b.exe", b"x"))])
    assert r.json()["added"] == ["a"] and len(r.json()["errors"]) == 1
    assert not list((main.store.folder / wid).glob("upload_*"))
    monkeypatch.setattr(main, "make_chat", lambda *a: Script(
        Reply("", [Call("1", "run_sql", {"purpose": "Top", "sql": "SELECT * FROM a ORDER BY sales DESC"})]), Reply("Milan leads with 340.")))
    body = client.post(f"/api/workspaces/{wid}/ask", json={"question": "Best city?"}).text
    events = [json.loads(b[6:]) for b in body.split("\n\n") if b.startswith("data: ")]
    assert events[-1]["turn"]["status"] == "done"
    saved = client.get(f"/api/workspaces/{wid}").json()
    assert saved["chat"][0]["answer"] == "Milan leads with 340." and not saved["busy"]
    assert client.get(f"/api/workspaces/{wid}/tables/a").json()["preview"]["rows"][0][0] == "Rome"
    assert client.delete(f"/api/workspaces/{wid}").json()["ok"] and client.get(f"/api/workspaces/{wid}").status_code == 404


def test_stop_while_finding_the_model(client, monkeypatch):
    from tests.test_agent import Script
    wid = client.post("/api/workspaces", json={"name": "Early"}).json()["id"]
    client.post(f"/api/workspaces/{wid}/files", files=[("files", ("a.csv", b"n\n1\n2\n"))])

    async def slow():
        await asyncio.sleep(0.6)
        return {"provider": "ollama", "model": "script"}
    monkeypatch.setattr(main, "model_status", slow)
    monkeypatch.setattr(main, "make_chat", lambda *a: Script(Reply("There are 2 rows.")))
    threading.Timer(0.2, lambda: main.stops[wid].set()).start()
    client.post(f"/api/workspaces/{wid}/ask", json={"question": "How many?"})
    w = client.get(f"/api/workspaces/{wid}").json()
    assert w["chat"][0]["status"] == "stopped" and not w["busy"] and wid not in main.stops


def test_stop_during_query(client, monkeypatch):
    from tests.test_agent import Script
    from tests.test_data import SLOW
    wid = client.post("/api/workspaces/sample").json()["id"]
    monkeypatch.setattr(main, "make_chat", lambda *a: Script(Reply("", [Call("1", "run_sql", {"purpose": "x", "sql": SLOW})])))
    threading.Timer(1.0, lambda: main.stops[wid].set()).start()
    client.post(f"/api/workspaces/{wid}/ask", json={"question": "slow"})
    w = client.get(f"/api/workspaces/{wid}").json()
    assert w["chat"][0]["status"] == "stopped" and not w["busy"]


def test_other_sites_are_refused(client):
    assert client.post("/api/workspaces", json={"name": "x"}, headers={"X-Analyst": "0"}).status_code == 403
    assert client.get("/api/workspaces", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/workspaces", headers={"Host": "evil.example"}).status_code == 403


def test_bad_requests(client):
    wid = client.post("/api/workspaces", json={"name": "Empty"}).json()["id"]
    assert client.post(f"/api/workspaces/{wid}/ask", json={"question": "hi"}).status_code == 400
    assert client.get("/api/workspaces/zzz").status_code == 404
    assert client.get("/").status_code == 200 and client.get("/static/app.js").status_code == 200


def test_dashboard_export_and_share(client, monkeypatch):
    from app import share
    from tests.test_agent import Script
    from tests.test_dashboard import CHART
    wid = client.post("/api/workspaces/sample").json()["id"]
    base = f"/api/workspaces/{wid}"
    assert client.post(f"{base}/export", json={"format": "csv"}).status_code == 400  # nothing asked yet
    monkeypatch.setattr(main, "make_chat", lambda *a: Script(Reply("", [CHART]), Reply("Done.")))
    client.post(f"{base}/ask", json={"question": "Which?"})
    turn = client.get(base).json()["chat"][0]
    pins = client.post(f"{base}/dashboard", json={"turn": turn["id"], "step": turn["steps"][0]["id"]}).json()
    card = pins[turn["steps"][0]["id"]]
    client.patch(f"{base}/dashboard/{card}", json={"title": "Renamed"})
    assert client.get(f"{base}/dashboard").json()[0]["title"] == "Renamed" and client.get(base).json()["pins"] == pins
    for source in ("chat", "dashboard"):
        assert client.post(f"{base}/export", json={"format": "xlsx", "source": source}).content[:2] == b"PK"
    assert client.delete(f"{base}/dashboard/{card}").json() == {}

    sent = []

    class Fake:
        def __init__(self, **_): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def post(self, url, json):
            sent.append((url, json))
            return type("R", (), {"status_code": 202})()
    assert client.post("/api/settings", json={"channel": "https://evil.example/hook"}).status_code == 400
    assert client.post("/api/share", json={"title": "t", "text": "x"}).status_code == 400
    monkeypatch.setattr(share.httpx, "AsyncClient", Fake)
    monkeypatch.setitem(main.settings, "channel", "https://contoso.webhook.office.com/abc")
    assert client.post("/api/share", json={"title": "Sales", "text": "Up 5%"}).json() == {"service": "Teams"}
    assert sent[0][1]["attachments"][0]["content"]["body"][1]["text"] == "Up 5%"
    assert [share.service_of(u) for u in ("https://hooks.slack.com/x", "http://hooks.slack.com/x", "https://slack.com.evil.io/x")] == ["Slack", None, None]

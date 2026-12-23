"""The dashboard builder: the charts it picks, the numbers in them, filters, and what the browser may send."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import main
from app.samples import pokemon, sample_store
from app.studio import KINDS, Studio
from app.workspace import DataError, Store

HEADERS = {"X-Analyst": "1"}


def make(tmp_path, frames, **meta):
    ws = Store(tmp_path).create("x")
    with ws.writer() as con:
        for name, frame in frames.items():
            ws._frame_to_table(con, frame, name)
            ws._register(con, name, "test")
    ws.meta.update(meta)
    ws.save()
    return ws


@pytest.fixture
def monsters(tmp_path):
    return Studio(make(tmp_path, pokemon(), overview={"measure": "avg:total_stats", "split": "pokemon.primary_type"}))


def test_pokemon_dashboard_matches_the_data(monsters):
    d = pokemon()["pokemon"]
    spec = monsters.auto()
    page = monsters.data(monsters.clean(spec))
    t = {x["kind"]: x for x in page["tiles"]}
    assert not [x for x in page["tiles"] if x.get("error")] and {"donut", "hist", "bar", "box", "radar", "scatter", "stacked", "heat", "meters", "table"} == set(t)
    kpi = {k["id"]: k["value"] for k in page["kpis"]}
    assert kpi["rows"] == 1025 and kpi["avg:total_stats"] == pytest.approx(d.total_stats.mean()) and kpi["ratio:attack:defense"] == pytest.approx(d.attack.sum() / d.defense.sum())
    assert kpi["share:legendary"] == pytest.approx(d.legendary.mean() * 100)
    assert sum(r[1] for r in t["donut"]["rows"]) == t["donut"]["total"] == 1025 and len(t["donut"]["rows"]) == 7  # six slices and everything else
    assert sum(r[2] for r in t["hist"]["rows"]) == 1025 and t["hist"]["median"] == d.total_stats.median()
    for a, b, n in t["hist"]["rows"]:
        assert n == ((d.total_stats >= (a if a is not None else -1)) & (d.total_stats < (b if b is not None else 1e9))).sum()
    means = d.groupby("primary_type").total_stats.mean().sort_values(ascending=False)
    first = next(x for x in page["tiles"] if x["kind"] == "bar")
    assert [r[0] for r in first["rows"]][:3] == list(means.index[:3]) and first["rows"][0][1] == pytest.approx(means.iloc[0])
    steel = next(r for r in t["box"]["rows"] if r[0] == "Steel")
    assert steel[1:6] == pytest.approx(list(d[d.primary_type == "Steel"].total_stats.quantile([.05, .25, .5, .75, .95])))
    assert [r[0] for r in t["radar"]["rows"]] == ["HP", "Attack", "Defense", "Special attack", "Special defense", "Speed"]  # the parts of total_stats
    assert f"r = {d.attack.corr(d.defense):.2f}" in t["scatter"]["caption"]
    assert sum(r[3] for r in t["stacked"]["rows"] if r[0] == "Gen 1") == pytest.approx(100)
    one = next(r for r in t["heat"]["rows"] if r[:2] == ["Water", "Gen 1"])
    assert one[2] == pytest.approx(d[(d.primary_type == "Water") & (d.generation == "Gen 1")].total_stats.mean())
    assert t["table"]["rows"][0][:2] == ["Arceus", 720]


def test_filters_reach_every_chart(monsters):
    d = pokemon()["pokemon"]
    spec = monsters.clean(monsters.auto())
    page = monsters.data(spec, {"dims": {"pokemon.primary_type": ["Dragon", "Steel"]}, "ranges": {"total_stats": [500, None]}})
    some = d[d.primary_type.isin(["Dragon", "Steel"]) & (d.total_stats >= 500)]
    t = {x["kind"]: x for x in page["tiles"]}
    assert page["shown"] == len(some) == page["kpis"][0]["value"] and page["kpis"][0]["base"] == 1025 and page["kpis"][0]["against"] == "all"
    assert t["donut"]["total"] == len(some) and t["scatter"]["count"] == len(some)
    assert len(next(x for x in page["tiles"] if x["kind"] == "bar")["rows"]) == 18  # keeps its own bars; the page fades those not chosen
    assert sum(r[2] for r in t["hist"]["rows"]) == d.primary_type.isin(["Dragon", "Steel"]).sum()  # ignores only its own range
    none = monsters.data(spec, {"dims": {"pokemon.primary_type": ["x' OR 1=1 --"]}, "ranges": {"nope; DROP": [1, 2], "hp": ["1; DROP", float("inf")]}})
    assert none["shown"] == 0 and not [x for x in none["tiles"] if x.get("error")]


def test_store_dashboard_with_dates_and_lookups(tmp_path):
    frames = sample_store()
    s = Studio(make(tmp_path, frames, sample=True))
    spec = s.clean(s.auto())
    page = s.data(spec, {"period": "all"})
    orders = frames["orders"]
    assert spec["tiles"][0]["kind"] == "trend" and not [x for x in page["tiles"] if x.get("error")]
    assert sum(r[1] for r in page["tiles"][0]["rows"]) == pytest.approx(orders.revenue.sum())
    year = s.data(spec, {})
    assert year["period"] == "12m" and year["kpis"][0]["against"] == "before" and year["kpis"][0]["base"]
    split = s.data({"kpis": [], "tiles": [{"kind": "trend", "measure": "sum:revenue", "by": "customers.country"}]}, {"period": "all"})["tiles"][0]
    assert sum(r[1] for r in split["rows"]) == pytest.approx(orders.revenue.sum()) and None in {r[2] for r in split["rows"]}


def test_every_kind_and_bad_requests(monsters):
    by, by2 = "pokemon.primary_type", "pokemon.generation"
    full = {"measure": "median:hp", "by": by, "by2": by2, "col": "weight_kg", "x": "height_m", "y": "weight_kg", "color": "pokemon.category", "cols": ["hp", "attack", "speed"], "order": "asc"}
    for kind in KINDS:
        tile = {"kind": kind, **full, **({"measure": "rows"} if kind == "donut" else {})}
        out = monsters.data({"kpis": [], "tiles": [tile]})["tiles"][0]
        assert out.get("error") == ("This data has no date column." if kind == "trend" else None), (kind, out)
    long_tail = monsters.data({"kpis": [], "tiles": [{"kind": "hist", "col": "weight_kg"}]})["tiles"][0]["rows"]
    assert long_tail[-1][1] is None and sum(r[2] for r in long_tail) == 1025 and max(r[2] for r in long_tail) < 700  # a few giants don't flatten the rest
    for bad in ({"kind": "pie"}, {"kind": "bar", "measure": "sum(hp)", "by": by}, {"kind": "bar", "measure": "rows", "by": "x"}, {"kind": "donut", "measure": "avg:hp", "by": by}, {"kind": "box", "col": "name", "by": by},
                {"kind": "heat", "measure": "rows", "by": by, "by2": by}, {"kind": "scatter", "x": "hp", "y": "hp"}, {"kind": "radar", "cols": ["hp", "hp", "hp"]}, {"kind": "radar", "cols": "hp"}, {"kind": "hist", "col": ["hp"]}, {"kind": ["bar"]}):
        with pytest.raises(DataError):
            monsters.clean_tile(bad)
    with pytest.raises(DataError):
        monsters.clean({"kpis": ["ratio:hp:hp"], "tiles": []})


@pytest.mark.parametrize("frame", [
    pd.DataFrame({"city": ["Rome", "Oslo", "Rome"]}), pd.DataFrame({"n": [1, 2, 3, 4]}), pd.DataFrame({"n": [5, 5], "g": ["a", "b"]}),
    pd.DataFrame({"when": pd.to_datetime(["2024-01-01"] * 3), "n": [1.5, None, 3], "g": ["a", None, "a"]}), pd.DataFrame({"n": [-5, 3, -1, 2], "g": ["a", "b", "a", "c"], "ok": [True, False, None, True]}),
])
def test_small_and_odd_data(tmp_path, frame):
    s = Studio(make(tmp_path, {"things": frame}))
    page = s.data(s.clean(s.auto()), {})
    assert page["shown"] == len(frame) and s.fields()["rows"] == len(frame)


def test_keeping_a_dashboard(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "store", Store(tmp_path))
    with TestClient(main.app, headers=HEADERS, base_url="http://localhost") as client:
        base = f"/api/workspaces/{client.post('/api/workspaces/sample', json={'name': 'pokemon'}).json()['id']}/studio"
        first = client.get(base).json()
        assert first["auto"] and len(first["tiles"]) == 11 and first["fields"]["dims"][0]["values"]
        tile = {"kind": "donut", "measure": "rows", "by": "pokemon.generation", "w": 4, "title": "  Mine ", "sql": "DROP TABLE pokemon"}
        kept = client.put(base, json={"title": "My team", "kpis": ["rows"], "tiles": [tile]}).json()
        assert kept["tiles"][0]["title"] == "Mine" and "sql" not in kept["tiles"][0]
        again = client.get(base).json()
        assert not again["auto"] and again["title"] == "My team" and again["tiles"] == kept["tiles"]
        data = client.post(f"{base}/data", json={"tiles": again["tiles"], "kpis": again["kpis"], "filters": {}}).json()
        assert data["tiles"][0]["title"] == "Mine" and data["tiles"][0]["total"] == 1025
        other = client.get(base, params={"measure": "avg:speed", "by": "pokemon.egg_group"}).json()
        assert other["tiles"][2]["by"] == "pokemon.egg_group" and client.get(base).json()["title"] == "My team"  # planning saves nothing
        assert client.put(base, json={"kpis": [], "tiles": [tile] * 25}).status_code == 400 and client.post(f"{base}/data", json={"tiles": "x", "kpis": []}).status_code == 400
        assert client.delete(base).json()["ok"] and client.get(base).json()["auto"]

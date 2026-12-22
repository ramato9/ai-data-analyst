import json

import pandas as pd
import pytest

from app import dashboard
from app.overview import Overview
from app.workspace import DataError


def load(ws, **frames):
    with ws.writer() as con:
        for name, frame in frames.items():
            ws._frame_to_table(con, frame, name)
            ws._register(con, name, "test")
    return ws


def total(ws, sql):
    return ws.query(sql)["rows"][0][0]


def test_numbers_match_the_data(ws):
    page = Overview(ws).build()
    assert (page["table"], page["measure"], page["period"]) == ("orders", "sum:revenue", "12m")
    year = total(ws, "SELECT sum(revenue) FROM orders WHERE order_date BETWEEN '2025-01-01' AND '2025-12-31'")
    before = total(ws, "SELECT sum(revenue) FROM orders WHERE order_date BETWEEN '2024-01-01' AND '2024-12-31'")
    assert page["kpis"][0]["value"] == pytest.approx(year) and page["kpis"][0]["before"] == pytest.approx(before)
    for card in page["cards"]:  # joining customers and products must not repeat or lose an order
        assert sum(r[1] for r in card["chart"]["rows"]) == pytest.approx(year), card["key"]
    assert {n["kind"] for n in page["notes"]} == {"move", "peak", "share"}


def test_filter_and_periods(ws):
    page = Overview(ws).build(period="all", dim="customers.country", value="Italy")
    italy = total(ws, "SELECT sum(revenue) FROM orders JOIN customers USING (customer_id) WHERE country = 'Italy'")
    assert page["kpis"][0]["value"] == pytest.approx(italy)
    by_country = next(c for c in page["cards"] if c.get("dim") == "customers.country")
    assert len(by_country["chart"]["rows"]) == 5  # the filtered chart keeps the other bars, to switch between them
    for period in ("30d", "3m"):
        page = Overview(ws).build(period=period)
        trend = page["cards"][0]["chart"]["rows"]
        assert sum(r[1] for r in trend) == pytest.approx(page["kpis"][0]["value"])


def test_unknown_choices_fall_back(ws):
    page = Overview(ws).build("sum:x; DROP TABLE orders", "nope", "99y", "orders.nope", "x")
    assert page["measure"] == "sum:revenue" and page["filter"] is None


def test_quotes_and_empty_values(empty):
    load(empty, t=pd.DataFrame({'the "city"': ["L'Aquila", None, "Rome", "L'Aquila"], "amount": [1.5, 2.0, 4.0, 8.0]}))
    page = Overview(empty).build()
    assert not page["periods"] and page["heat"] is None
    dim = page["split"]
    for value, expected in (("L'Aquila", 9.5), ("empty", 2.0)):
        assert Overview(empty).build(dim=dim, value=value)["kpis"][0]["value"] == expected


def test_only_dates_or_only_text(empty):
    load(empty, visits=pd.DataFrame({"day": pd.date_range("2025-01-01", periods=10), "note": [f"n{i}" for i in range(10)]}))
    page = Overview(empty).build()
    assert page["kpis"][0]["value"] == 10 and page["cards"][0]["key"] == "trend"


def test_repeated_keys_are_not_joined(empty):
    load(empty, sales=pd.DataFrame({"shop_id": [1, 1, 2], "amount": [1.0, 2.0, 3.0]}), shops=pd.DataFrame({"shop_id": [1, 1], "area": ["N", "S"]}))
    o = Overview(empty)
    assert not o.joins and o.build()["kpis"][0]["value"] == 6


def test_no_data(empty):
    with pytest.raises(DataError):
        Overview(empty)


def test_keep_a_chart_from_the_overview(ws, store, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main
    monkeypatch.setattr(main, "store", store)
    with TestClient(main.app, base_url="http://localhost:8765", headers={"X-Analyst": "1"}) as client:
        base = f"/api/workspaces/{ws.id}"
        page = client.get(f"{base}/overview?period=3m").json()
        assert "SELECT" not in json.dumps(page["cards"])
        step = page["cards"][0]["step"]
        pins = client.post(f"{base}/dashboard", json={"overview": {"period": "3m"}, "step": step}).json()
        assert step in pins
        assert client.post(f"{base}/dashboard", json={"overview": {"period": "3m"}, "step": "ov-made-up"}).status_code == 400
        assert dashboard.load(ws)[0]["view"]["chart"]["rows"] == page["cards"][0]["chart"]["rows"]

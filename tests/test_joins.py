import asyncio
import threading

import pandas as pd
import pytest

from app import agent, analysis, dashboard, joins
from app.llm import Call, Reply
from app.tools import execute
from app.workspace import DataError
from tests.test_agent import play

STOP = threading.Event()


def add(ws, **frames):
    with ws.writer() as con:
        for name, frame in frames.items():
            ws._frame_to_table(con, pd.DataFrame(frame), name)
            ws._register(con, name, "test")
    ws.save()
    return ws


@pytest.fixture
def shop(empty):
    """Two sales without a known buyer, one buyer who bought nothing, and codes that differ by capitals."""
    return add(empty, sales={"id": [1, 2, 3, 4, 5], "buyer_id": [10, 10, 11, 99, None], "code": ["a", "B ", "c", "c", "x"], "day": pd.to_datetime(["2024-01-05"] * 3 + ["2024-02-05"] * 2)},
               buyers={"id": [10, 11, 12], "name": ["Ana", "Bo", "Cy"], "day": pd.to_datetime(["2024-01-01"] * 3)}, codes={"code": ["A", "B", "c"], "text": ["one", "two", "three"]},
               staff={"employee_id": [1, 2, 3], "manager_id": [None, 1, 1]})


def join(ws, how="compare", left="sales", right="buyers", **k):
    return execute(ws, "join_tables", {"purpose": "p", "left": left, "right": right, "how": how, **k}, STOP)


@pytest.mark.parametrize("how,rows", [("inner", 3), ("left", 5), ("right", 4), ("full", 6), ("semi", 3), ("anti", 2), ("cross", 15), ("asof", 5), ("union", 8)])
def test_every_type_gives_the_rows_it_promised(shop, how, rows):
    r = join(shop, how)
    assert r.ok, r.text
    assert r.view["total"] == rows == shop.query(f"SELECT count(*) FROM ({r.view['sql']})")["rows"][0][0]
    promised = {o["how"]: o["rows"] for o in join(shop).view["join"]["options"]}
    assert promised[how] == rows


def test_self_join(shop):
    r = join(shop, "self", "staff", "")
    assert r.view["total"] == 2 and r.view["join"]["on"] == "staff.manager_id = staff.employee_id"
    assert join(shop, "inner", "sales", "sales", on=["day"]).view["total"] == 4  # each pair once: 3 on the first day, 1 on the second
    assert not join(shop, "self", "codes", "").ok


def test_unmatched_rows_are_reported(shop):
    text = join(shop, "inner").text
    assert "3 of 5 rows in sales have a match" in text and "1 row in sales has no value" in text and "1 of 3 rows in buyers is not used" in text
    assert "values repeat" in join(shop, "left", "buyers", "sales").text and "values repeat" not in text


def test_capitals_and_spaces(shop):
    assert "2 more would match" in join(shop, "inner", "sales", "codes").text
    assert join(shop, "inner", "sales", "codes", ignore_case=True).view["total"] == 4


def test_columns_can_be_written_in_many_ways(shop):
    for on in (["buyer_id = id"], "buyers.id = sales.buyer_id", ["sales.buyer_id = buyers.id"], ["id = buyer_id"]):
        assert join(shop, "inner", on=on).view["join"]["pairs"] == ["buyer_id = id"], on
    assert join(shop, "inner", "Sale", "buyer").ok  # singular
    assert "sales has id, buyer_id" in join(shop, "inner", on=["nope"]).text and "Tables:" in join(shop, "inner", "nope").text


def test_same_names_do_not_clash(shop):
    cols = join(shop, "left").view["columns"]
    assert len(cols) == len({c.lower() for c in cols}) and "buyer_id_2" in cols and "buyer_day" in cols
    full = join(shop, "full", "sales", "codes")
    assert full.view["columns"].count("code") == 1 and all(r[full.view["columns"].index("code")] for r in full.view["rows"])


def test_links_are_checked_against_the_values(shop):
    k = next(k for k in joins.links(shop) if k["table"] == "sales" and k["to"] == "buyers")
    assert (k["column"], k["to_column"], k["matched"], k["lost"], k["empty"]) == ("buyer_id", "id", 3, 1, 1)
    assert "How the tables connect" in agent.describe_dataset(shop)


def test_a_join_can_be_kept_and_undone(shop):
    r = join(shop, "left", save_as="Sales with buyers")
    assert r.view["saved"] == ["sales_with_buyers"] and shop.tables["sales_with_buyers"]["rows"] == 5 and shop.tables["sales_with_buyers"]["derived"]
    assert shop.forget("sales_with_buyers") == "table" and "sales_with_buyers" not in shop.tables
    assert shop.bring_back("sales_with_buyers") == "sales_with_buyers" and shop.tables["sales_with_buyers"]["rows"] == 5
    assert join(shop, "inner", save_as="sales").view["saved"] == ["sales_2"] and shop.tables["sales"]["rows"] == 5  # never over the user's own table


# ---------------------------------------------------------------- queries by chat
def manage(ws, action, steps=(), **k):
    return execute(ws, "manage_queries", {"purpose": "p", "action": action, **k}, STOP, steps)


def test_queries_are_managed_by_name(shop):
    step = {"ok": True, "tool": "run_sql", "args": {"sql": "SELECT count(*) AS n FROM sales"}, "view": {}}
    assert not manage(shop, "save", name="Sales count").ok  # nothing to save yet
    assert manage(shop, "save", [step], name="Sales count").ok
    assert manage(shop, "run", name="sales_COUNT").view["rows"] == [[5]]
    assert manage(shop, "save", name="Sales count", sql="SELECT 7 AS n").ok and manage(shop, "run", name="Sales count").view["rows"] == [[7]]
    assert manage(shop, "restore", name="Sales count").ok and manage(shop, "run", name="Sales count").view["rows"] == [[5]]
    assert manage(shop, "rename", name="Sales count", new_name="Total").ok and list(shop.queries) == ["Total"]
    assert '"Total"' in agent.describe_dataset(shop) and manage(shop, "list").view["rows"][0][:2] == ["query", "Total"]
    assert manage(shop, "delete", name="total").ok and not shop.queries
    assert not manage(shop, "delete", name="sales").ok and "sales" in shop.tables  # the user's own tables are out of reach


@pytest.mark.parametrize("sql", ["DROP TABLE sales", "SELECT 1; DROP TABLE sales", "SELECT * FROM read_csv('C:/Windows/win.ini')", "SELECT 1) ; DROP TABLE sales; --", "COPY sales TO 'x.csv'"])
def test_saved_sql_can_only_read(shop, sql):
    assert not manage(shop, "save_table", name="x", sql=sql).ok and not manage(shop, "save", name="x", sql=sql).ok
    assert set(shop.tables) == {"sales", "buyers", "codes", "staff"} and shop.query("SELECT count(*) FROM sales")["rows"] == [[5]]


def test_a_cleaned_copy_leaves_the_original(shop):
    assert manage(shop, "save_table", name="clean", sql="SELECT * FROM sales WHERE buyer_id IS NOT NULL -- no gaps").ok
    assert shop.tables["clean"]["rows"] == 4 and shop.tables["sales"]["rows"] == 5
    assert manage(shop, "save_table", name="clean", sql="SELECT * FROM clean WHERE id > 1").ok and shop.tables["clean"]["rows"] == 3
    assert "sql" not in shop.tables["clean"]  # it reads itself, so it can't be made again


def test_a_result_that_cannot_come_back_is_not_replaced(shop):
    manage(shop, "save_table", name="made", sql="SELECT 1 AS n")
    del shop.tables["made"]["sql"]  # like a table that the analyst's Python made
    assert manage(shop, "save_table", name="made", sql="SELECT 2 AS n").view["saved"] == ["made_2"] and shop.query("SELECT n FROM made")["rows"] == [[1]]


def test_saved_results_follow_newer_data(shop, tmp_path):
    manage(shop, "save_table", name="names", sql="SELECT name FROM buyers")
    path = tmp_path / "buyers.csv"
    path.write_text("id,name,day\n10,Ana,2024-01-01\n", encoding="utf-8")
    shop.replace_table("buyers", path, "buyers.csv")
    assert shop.tables["names"]["rows"] == 1


# ---------------------------------------------------------------- the complete analysis
def test_analysis_finds_what_is_wrong(shop):
    add(shop, notes={"id": [1, 1, 2] * 10, "price": ["1.5", "2", "3"] * 10, "city": ["Rome", "rome ", "Oslo"] * 10, "gone": [None] * 30, "same": ["x"] * 30})
    a = analysis.Analysis(shop).build()
    seen = {(i["table"], i["column"]): i["text"] for i in a["issues"]}
    assert any("1 row points to a buyer" in i["text"] for i in a["issues"]) and "stored as text" in seen["notes", "price"] and "capitals or spaces" in seen["notes", "city"]
    assert "empty" in seen["notes", "gone"] and "same value" in seen["notes", "same"] and "does not identify" in seen["notes", "id"]
    assert next(t for t in a["tables"] if t["name"] == "buyers")["key"] == "id"


def test_analysis_of_the_store(ws):
    r = execute(ws, "analyze_data", {"purpose": "p"}, STOP)
    a = r.view["analysis"]
    assert {(k["table"], k["to"]) for k in a["links"]} == {("orders", "customers"), ("orders", "products")} and a["period"] == "last 12 months"
    assert "Espresso Machine" in r.text and "United Kingdom" in r.text and len(r.view["charts"]) == 3


def test_empty_and_tiny_tables(empty):
    with pytest.raises(DataError):
        analysis.Analysis(empty)
    add(empty, a={"x": [1]})
    assert execute(empty, "analyze_data", {"purpose": "p"}, STOP).ok


# ---------------------------------------------------------------- through the chat
def direct(ws, tool, args):
    turn = agent.new_turn("q", "")

    async def go():
        return [e async for e in agent.run_direct(ws, turn, tool, args, threading.Event())]
    return turn, asyncio.run(go())


def test_buttons_answer_without_a_model(ws):
    turn, _ = direct(ws, "analyze_data", {"purpose": "p"})
    assert turn["status"] == "done" and not turn["unmatched"] and [s["tool"] for s in turn["steps"]] == ["analyze_data"] + ["create_chart"] * 3
    turn, events = direct(ws, "join_tables", {"purpose": "p", "left": "orders", "right": "customers", "how": "left", "save_as": "both"})
    assert "7,200 rows" in turn["answer"] and not turn["unmatched"] and any(e["type"] == "tables" for e in events)
    ws.save_chat([turn])
    dashboard.add(ws, turn["id"], turn["steps"][0]["id"])
    assert ws.board()[0]["tool"] == "run_sql" and dashboard.load(ws)[0]["error"] == ""
    assert direct(ws, "join_tables", {"purpose": "p", "left": "nope"})[0]["status"] == "error"


def test_the_model_can_save_what_it_just_ran(ws):
    q = "SELECT country, count(*) AS n FROM customers GROUP BY 1"
    turn, *_ = play(ws, Reply("", [Call("1", "run_sql", {"purpose": "p", "sql": q})]), Reply("", [Call("2", "manage_queries", {"purpose": "Customers", "action": "save", "name": "By country"})]), Reply("Saved."))
    assert turn["status"] == "done" and ws.queries["By country"]["sql"] == q


def test_routes(monkeypatch, ws, store):
    from fastapi.testclient import TestClient

    from app import main
    monkeypatch.setattr(main, "store", store)
    c = TestClient(main.app, base_url="http://localhost", headers={"X-Analyst": "1"})
    path = f"/api/workspaces/{ws.id}"
    assert len(c.post(f"{path}/joins", json={}).json()["links"]) == 2
    assert {o["how"] for o in c.post(f"{path}/joins", json={"left": "orders", "right": "customers"}).json()["options"]} >= {"inner", "left", "right", "full", "semi", "anti", "cross", "asof", "union"}
    ws.save_query("Q", "SELECT 1 AS n")
    assert c.get(path).json()["queries"][0]["name"] == "Q"
    assert '"status": "done"' in c.post(f"{path}/ask", json={"question": "Run Q", "tool": "manage_queries", "args": {"purpose": "p", "action": "run", "name": "Q"}}).text.replace('":"', '": "')
    body = {"left": "orders", "right": "customers", "how": "left"}
    first = c.post(f"{path}/joins/look", json=body).json()
    assert first["total"] == 899 and len(first["groups"]) == 50
    assert c.post(f"{path}/joins/look", json={**body, "key": first["groups"][0]["key"], "state": "both"}).json()["sides"][1]["table"] == "customers"
    assert c.post(f"{path}/joins/look", json={**body, "how": "nope"}).status_code == 400
    for tool, args in (("run_sql", {"sql": "SELECT 1"}), ("manage_queries", {"action": "delete", "name": "Q"})):
        assert c.post(f"{path}/ask", json={"question": "x", "tool": tool, "args": args}).status_code == 400


# ---------------------------------------------------------------- looking inside a join
def look(ws, how, left="sales", right="buyers", on=(), **k):
    return joins.Join(ws, left, right, how, list(on)).look(**k)


@pytest.mark.parametrize("how", ["inner", "left", "right", "full", "semi", "anti"])
def test_groups_add_up_to_the_join(shop, how):
    r = look(shop, how)
    j = joins.Join(shop, "sales", "buyers", how, [])
    assert sum(g["rows"] for g in r["groups"]) == sum(s["rows"] for s in r["states"].values()) == j.rows(how) and r["total"] == len(r["groups"])


def test_a_match_shows_the_rows_on_both_sides(shop):
    r = look(shop, "full")
    assert {(g["key"][0], g["state"], g["left"], g["right"], g["about"]) for g in r["groups"]} == {
        ("10", "both", 2, 1, "Ana"), ("11", "both", 1, 1, "Bo"), ("12", "right", 0, 1, "Cy"), ("99", "left", 1, 0, ""), (None, "left", 1, 0, "")}
    j = joins.Join(shop, "sales", "buyers", "full", [])
    ana = j.one(["10"], "both")["sides"]
    assert [s["table"] for s in ana] == ["sales", "buyers"] and [len(s["rows"]) for s in ana] == [2, 1]
    assert [len(s["rows"]) for s in j.one([None], "left")["sides"]] == [1] and j.one(["12"], "right")["sides"][0]["rows"][0][1] == "Cy"
    assert [g["key"] for g in look(shop, "full", show="right")["groups"]] == [["12"]]


def test_search_finds_a_match_by_any_column(shop):
    assert [g["key"] for g in look(shop, "left", search="ana")["groups"]] == [["10"]]  # a name in the other table
    assert [g["key"] for g in look(shop, "left", search="X")["groups"]] == [[None]] and look(shop, "left", search="zzz")["total"] == 0
    for odd in ("O'Neil", "%", "'); DROP TABLE sales; --", "\\"):
        assert look(shop, "full", search=odd)["total"] == 0 and look(shop, "cross", search=odd)["total"] == 0
    for how, n in (("cross", 5), ("union", 1), ("asof", 2)):
        assert look(shop, how, search="Ana")["total"] == n, how
    r = look(shop, "cross", limit=4)
    assert len(r["rows"]) == 4 and r["total"] == 15
    assert look(shop, "self", "staff", "")["total"] == 2


def test_loose_and_two_column_joins_can_be_opened(shop):
    j = joins.Join(shop, "sales", "codes", "inner", [], ignore_case=True)
    assert {g["key"][0] for g in j.look()["groups"]} == {"a", "b", "c"} and len(j.one(["b"], "both")["sides"][0]["rows"]) == 1
    two = joins.Join(shop, "sales", "buyers", "left", ["buyer_id = id", "day"])
    assert len(two.look()["groups"][0]["key"]) == 2
    with pytest.raises(DataError):
        two.one(["10"], "both")

import pytest

from app import dashboard
from app.llm import Call, Reply
from app.workspace import DataError
from tests.test_agent import TOTAL, play, sql

CHART = Call("c2", "create_chart", {"purpose": "p", "title": "By category", "chart_type": "bar", "x": "category", "y": ["n"],
                                    "sql": "SELECT category, count(*) AS n FROM products GROUP BY 1 ORDER BY 2 DESC"})


@pytest.fixture
def board(ws):
    turn, *_ = play(ws, Reply("", [sql(TOTAL), CHART, Call("c3", "run_sql", {"purpose": "bad", "sql": "SELECT nope"})]), Reply("Done."), Reply("Done."))
    ws.save_chat([turn])
    for step in turn["steps"][:2]:
        dashboard.add(ws, turn["id"], step["id"])
    return ws, turn


def test_save_arrange_and_remove(board):
    ws, turn = board
    dashboard.add(ws, turn["id"], turn["steps"][0]["id"])  # already there
    a, b = dashboard.load(ws)
    assert (a["tool"], b["title"]) == ("run_sql", "By category")
    dashboard.change(ws, b["id"], {"position": 0, "wide": True, "title": "Products"})
    assert [(c["title"], c["wide"]) for c in ws.board()] == [("Products", True), ("p", False)]
    dashboard.remove(ws, a["id"])
    assert [c["id"] for c in ws.board()] == [b["id"]]
    for step in ("nope", turn["steps"][2]["id"]):  # unknown, and a failed query
        with pytest.raises(DataError):
            dashboard.add(ws, turn["id"], step)


def test_cards_follow_the_data(board, tmp_path):
    ws, _ = board
    p = tmp_path / "p.csv"
    p.write_text("product_id,product_name,category,list_price,unit_cost\nP1,Tea,Drinks,3,1\n")
    ws.replace_table("products", p, "p.csv")
    assert dashboard.load(ws)[1]["view"]["chart"]["rows"] == [["Drinks", 1]]
    ws.drop_table("products")
    card = dashboard.load(ws)[1]
    assert card["error"] and card["view"]["chart"]["rows"] == [["Drinks", 1]]  # last good result stays

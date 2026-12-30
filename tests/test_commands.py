import time

import pytest

from app.commands import also_save, understand
from app.llm import Call, Reply
from tests.test_agent import play
from tests.test_joins import direct, manage


@pytest.mark.parametrize("text,how,right,on,save", [
    ("Left join orders with customers", "left", "customers", [], ""),
    ("can you do an inner join between the orders table and the products table please", "inner", "products", [], ""),
    ("full outer join orders and customers on customer_id", "full", "customers", ["customer_id"], ""),
    ("left join orders with products and keep it as a table called order_details", "left", "products", [], "order_details"),
    ("Right join orders with customers on orders.customer_id = customers.customer_id, and save it as Both", "right", "customers", ["orders.customer_id = customers.customer_id"], "Both"),
    ("anti join order to customer.", "anti", "customers", [], ""), ("as-of join orders and customers", "asof", "customers", [], ""), ("Union orders with customers", "union", "customers", [], ""),
    ("show me all the types of joins for orders and customers", "compare", "customers", [], ""), ("compare joins between orders and products", "compare", "products", [], ""),
    ("join orders with customers", "compare", "customers", [], ""), ("Self join orders on customer_id", "self", "", ["customer_id"], ""), ("join orders with itself", "self", "", [], "")])
def test_joins_are_understood(ws, text, how, right, on, save):
    tool, args = understand(ws, text)
    assert (tool, args["left"], args["how"], args["right"], args["on"], args["save_as"]) == ("join_tables", "orders", how, right, on, save)


@pytest.mark.parametrize("text", [
    "left join orders with customers and show revenue by country", "join orders with suppliers", "left join orders with customers on city_name", "which category earns the most?",
    "join orders with customers for 2025 only", "analyze why revenue fell in August", "delete orders", "delete the rows without a rating", "run a query that counts orders", "rename orders to sales",
    "save the orders from Italy as italy", "show me the queries customers ask", "what is an inner join", "left join orders with customers and products", "union"])
def test_anything_else_goes_to_the_model(ws, text):
    assert understand(ws, text) is None


@pytest.mark.parametrize("text", ["give me a complete analysis of my data", "Complete analysis", "analyze my data", "Please do a full analysis of all my SQL data!", "Give me a complete analysis of all my data"])
def test_analysis_is_understood(ws, text):
    assert understand(ws, text)[0] == "analyze_data"


@pytest.mark.parametrize("ending,where", [("Save the query as Top", "queries"), ("and save it as a table called top", "tables")])
def test_the_second_half_of_a_request_is_not_forgotten(ws, ending, where):
    q = "SELECT country, count(*) AS n FROM customers GROUP BY 1"
    turn, *_ = play(ws, Reply("", [Call("1", "run_sql", {"purpose": "p", "sql": q})]), Reply("Most are in Italy."), question=f"Where do customers live? {ending}")
    assert turn["status"] == "done" and "Saved as" in turn["answer"] and {n.lower() for n in getattr(ws, where)} >= {"top"}
    assert also_save("how do I save money as a customer?") is None and also_save("which is best?") is None


def test_queries_by_typing_only(ws):
    def say(text):
        found = understand(ws, text)
        assert found, text
        turn, _ = direct(ws, *found)
        ws.save_chat([*ws.chat(), turn])
        return turn
    assert "error" == say("save that as Top")["status"]  # nothing to save yet
    say("left join orders with products")
    assert "Saved as **Top sales**" in say("Save that query as Top sales")["answer"]
    assert "7,200 rows" in say("run top sales")["answer"] and "1 saved item" in say("show all my saved queries")["answer"]
    say("rename Top sales to “Best”")
    assert list(ws.queries) == ["Best"]
    say("delete the query best")
    assert not ws.queries and understand(ws, "run best") is None
    assert say("bring back best")["status"] == "done" and list(ws.queries) == ["Best"]
    say("save it as a table called best_rows")
    assert ws.tables["best_rows"]["rows"] == 7200 and say("delete the best_rows table")["status"] == "done" and "best_rows" not in ws.tables
    assert manage(ws, "run", name="Best").ok


@pytest.mark.parametrize("text", ["left join " + "a b " * 60, "left join a with b on " + "x and " * 40, "join a with b on " + "x and " * 40 + "!", "analyze " + "all " * 60 + "x", "inner join " + "a and " * 45,
                                  "please " * 40, "save that as " + " a" * 120, "rename " + "a to " * 55, "run " + "again " * 45, "delete " + "table " * 45, "union , , " * 28])
def test_no_sentence_takes_long(ws, text):
    began = time.perf_counter()
    understand(ws, text)
    assert time.perf_counter() - began < 0.5

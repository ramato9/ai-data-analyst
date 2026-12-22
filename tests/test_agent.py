import asyncio
import threading

import pytest

from app import agent, checks
from app.llm import Call, Reply
from app.tools import execute

STOP = threading.Event()


class Script:
    """A stand-in model that plays back fixed replies."""
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    async def reply(self):
        r = self.replies.pop(0)
        if r.text:
            yield "text", r.text
        yield "reply", r

    def add_results(self, results, note=""):
        self.seen.append((results, note))

    def add_user(self, text):
        self.seen.append(text)


def play(ws, *replies, question="How much revenue?"):
    turn, chat = agent.new_turn(question, "script"), Script(*replies)

    async def go():
        return [e async for e in agent.run(ws, chat, turn, threading.Event())]
    return turn, chat, asyncio.run(go())


def sql(q):
    return Call("c1", "run_sql", {"purpose": "p", "sql": q})


TOTAL = "SELECT round(sum(revenue), 2) AS revenue FROM orders"


def test_answer_with_traced_figure(ws):
    total = ws.query(TOTAL)["rows"][0][0]
    turn, _, events = play(ws, Reply("Let me look", [sql(TOTAL)]), Reply(f"Revenue was **${total:,.0f}**."))
    assert turn["status"] == "done" and not turn["unmatched"]
    assert turn["figures"] == [{"text": f"{total:,.0f}", "step": turn["steps"][0]["id"]}]
    assert "Let me look" not in turn["answer"] and events[-1]["type"] == "done"


def test_invented_figure_is_sent_back_once(ws):
    turn, chat, events = play(ws, Reply("", [sql(TOTAL)]), Reply("It was 987,654,321."), Reply("I still say 987,654,321."))
    assert turn["rechecked"] == ["987,654,321"] and turn["unmatched"] == ["987,654,321"]
    assert "987,654,321" in chat.seen[-1] and [e["type"] for e in events].count("recheck") == 1


def test_errors_go_back_to_the_model(ws):
    turn, chat, _ = play(ws, Reply("", [sql("SELECT nope FROM orders")]), Reply("", [Call("c", "teleport", {})]),
                         Reply("", [Call("c", "run_sql", {"sql": 5})]), Reply("I could not find that."), Reply("It is not in the data."))
    assert [s["ok"] for s in turn["steps"]] == [False] * 3 and turn["status"] == "done" and turn["answer"] == "It is not in the data."
    assert "nope" in chat.seen[0][0][0][1]


def test_runaway_loop_ends(ws):
    turn, chat, _ = play(ws, *[Reply("", [sql("SELECT 1")]) for _ in range(agent.MAX_ROUNDS + 2)])
    assert turn["status"] == "error" and "too many steps" in turn["error"]
    assert chat.seen[-1][1] == agent.LAST_ROUND


def test_history_is_plain_text(ws):
    turn, *_ = play(ws, Reply("", [sql(TOTAL)]), Reply("Done."))
    m = agent.build_messages(ws, [turn], "And by country?")
    assert [x["role"] for x in m] == ["user", "assistant", "user"] and TOTAL in m[0]["content"]


def chart(ws, **k):
    return execute(ws, "create_chart", {"purpose": "p", "title": "t", "chart_type": "bar", "x": "country", "y": "n",
                                        "sql": "SELECT country, count(*) AS n FROM customers GROUP BY 1", **k}, STOP)


def test_charts(ws):
    good = chart(ws)
    assert good.ok and len(good.view["chart"]["rows"]) == 5 and good.view["chart"]["y"] == ["n"]
    for bad in [{"x": "nope"}, {"sql": "SELECT country, customer_id AS n FROM customers"},
                {"sql": "SELECT country, 1 AS n FROM customers"}, {"sql": "SELECT country, 1 AS n FROM customers WHERE false"},
                {"sql": "SELECT customer_id AS country, 1 AS n FROM customers"}, {"chart_type": "pie"},
                {"chart_type": "line", "x": "signup_date", "series": "customer_id", "sql": "SELECT signup_date, customer_id, 1 AS n FROM customers"},
                {"chart_type": "scatter"}]:
        assert not chart(ws, **bad).ok, bad


@pytest.mark.parametrize("answer,value,ok", [
    ("It grew 12.4%", 0.1238, True), ("It grew 12.4%", 12.38, True), ("It grew 12.4%", 0.13, False),
    ("$3.2M", 3_215_000, True), ("$3.2M", 3_300_000, False), ("1.234,50 €", 1234.5, True), ("45.3K", 45_312.9, True),
    ("down 8.1%", -8.12, True), ("1,234", 1234.4, True), ("1,234", 1240, False), ("2,3 milioni", 2_310_000, True),
])
def test_number_matching(answer, value, ok):
    matched, missing = checks.trace(answer, [("s", checks.numbers_in(str(value)))])
    assert bool(matched) == ok and bool(missing) != ok


def test_numbers_that_are_not_claims():
    assert checks.figures("The top 5 in 2024 (Q3, 2024-05-01) for C1002 and `99.5`\n1. First") == []


def test_stop_does_not_call_the_model_again(ws):
    turn, cancel = agent.new_turn("q", "script"), threading.Event()
    chat = Script(Reply("", [sql(TOTAL)]), Reply("Should never be asked for."))

    async def go():
        async for event in agent.run(ws, chat, turn, cancel):
            if event["type"] == "step":
                cancel.set()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(go())
    assert turn["status"] == "stopped" and len(chat.replies) == 1


def test_results_name_their_lowest_and_highest_row(ws):
    from app.tools import execute
    text = execute(ws, "run_sql", {"purpose": "p", "sql": "SELECT * FROM (VALUES ('a', 5), ('b', 2), ('c', 9), ('d', 2)) t(name, n)"}, threading.Event()).text
    assert text.endswith("Extremes: n: lowest 2 (b, and 1 more), highest 9 (c)")
    assert "Extremes" not in execute(ws, "run_sql", {"purpose": "p", "sql": "SELECT count(*) AS n FROM orders"}, threading.Event()).text


def test_giving_up_after_a_failed_step_is_not_an_answer(ws):
    bad, good = Call("1", "run_sql", {"purpose": "p", "sql": "SELECT nope FROM orders"}), Call("2", "run_sql", {"purpose": "p", "sql": "SELECT count(*) AS n FROM orders"})
    turn, *_ = play(ws, Reply("", [bad]), Reply("Let me fix that."), Reply("", [good]), Reply("There are 7,200 orders."))
    assert turn["answer"] == "There are 7,200 orders." and [s["ok"] for s in turn["steps"]] == [False, True]


def test_a_chart_is_added_when_the_model_forgets_one(ws):
    def ask(sql):
        turn, *_ = play(ws, Reply("", [Call("1", "run_sql", {"purpose": "p", "sql": sql})]), Reply("Here it is."))
        return [s["view"]["chart"] for s in turn["steps"] if s["tool"] == "create_chart"]
    monthly = ask("SELECT date_trunc('month', order_date)::DATE AS month, sum(revenue) AS revenue FROM orders GROUP BY 1 ORDER BY 1")[0]
    assert (monthly["type"], monthly["title"], len(monthly["rows"])) == ("line", "Revenue by month", 24)
    assert ask("SELECT product_name, count(*) AS n FROM orders JOIN products USING (product_id) GROUP BY 1 ORDER BY 2 DESC")[0]["type"] == "horizontal_bar"
    pair = ask("SELECT country, category, sum(revenue) AS r FROM orders JOIN customers USING (customer_id) JOIN products USING (product_id) GROUP BY 1, 2 ORDER BY 1")[0]
    assert (pair["type"], pair["x"], pair["series"]) == ("bar", "country", "category")
    for sql in ("SELECT count(*) AS n FROM orders", "SELECT list_price, unit_cost FROM products", "SELECT * FROM customers LIMIT 5",
                "SELECT category, list_price FROM products"):  # one number, only numbers, a raw listing, repeated labels
        assert ask(sql) == []

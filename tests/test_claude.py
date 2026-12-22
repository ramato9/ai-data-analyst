"""Runs the real Anthropic SDK against a local stand-in for the API."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import agent
from app.llm import ClaudeChat, ModelError


def sse(blocks, stop):
    ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [],
                                                 "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}}]
    for i, (block, deltas) in enumerate(blocks):
        ev.append({"type": "content_block_start", "index": i, "content_block": block})
        ev += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        ev.append({"type": "content_block_stop", "index": i})
    ev += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}}, {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev)


def tool(args):
    raw = args if isinstance(args, str) else json.dumps(args)
    return ({"type": "tool_use", "id": "toolu_1", "name": "run_sql", "input": {}},
            [{"type": "input_json_delta", "partial_json": raw[i:i + 9]} for i in range(0, len(raw), 9)])


def text(t):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": t}])


THINK = ({"type": "thinking", "thinking": "", "signature": ""},
         [{"type": "thinking_delta", "thinking": "Hmm"}, {"type": "signature_delta", "signature": "sig=="}])


@pytest.fixture
def api(monkeypatch):
    replies, seen = [], []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append((dict(self.headers), body))
            status, out = replies.pop(0)
            self.send_response(status)
            self.send_header("content-type", "text/event-stream" if status == 200 else "application/json")
            self.send_header("content-length", str(len(out.encode())))
            self.end_headers()
            self.wfile.write(out.encode())

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    yield replies, seen
    server.shutdown()


def play(ws, model="claude-opus-5-6"):
    turn = agent.new_turn("How many orders?", model)
    chat = ClaudeChat(model, agent.SYSTEM, agent.TOOL_SCHEMAS, agent.build_messages(ws, [], turn["question"]), "test-key")

    async def go():
        return [e async for e in agent.run(ws, chat, turn, threading.Event())]
    return turn, asyncio.run(go())


def test_full_turn(ws, api):
    replies, seen = api
    replies += [(200, sse([THINK, tool({"purpose": "Count", "sql": "SELECT count(*) AS n FROM orders"})], "tool_use")),
                (200, sse([text("There are **7,200** orders.")], "end_turn"))]
    turn, events = play(ws)
    assert turn["status"] == "done", turn["error"]
    assert turn["figures"][0]["text"] == "7,200" and turn["steps"][0]["view"]["rows"] == [[7200]]
    assert any(e["type"] == "thinking" for e in events)
    headers, first = seen[0]
    assert first["model"] == "claude-opus-5-6" and first["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in {k.lower(): v for k, v in headers.items()}["anthropic-beta"]
    second = seen[1][1]["messages"]
    assert second[0] == first["messages"][0]  # history is only appended to
    assert second[1]["content"][0]["signature"] == "sig==" and second[2]["content"][0]["tool_use_id"] == "toolu_1"


def test_haiku_sends_no_fallback(ws, api):
    api[0].append((200, sse([text("Hello.")], "end_turn")))
    assert play(ws, "claude-haiku-5-5")[0]["status"] == "done" and "fallbacks" not in api[1][0][1]


@pytest.mark.parametrize("status,body,words", [
    (401, '{"type":"error","error":{"type":"authentication_error","message":"bad"}}', "API key"),
    (404, '{"type":"error","error":{"type":"not_found_error","message":"no"}}', "not available"),
    (400, '{"type":"error","error":{"type":"invalid_request_error","message":"credit balance is too low"}}', "credit balance"),
    (200, sse([text("no")], "refusal"), "declined"), (200, sse([tool('{"purpose": "x", "sql": "SEL')], "max_tokens"), "cut off"),
])
def test_failures_are_explained(ws, api, status, body, words):
    api[0].append((status, body))
    turn, _ = play(ws)
    assert turn["status"] == "error" and words in turn["error"] and not turn["steps"]

"""Model clients. Each one runs a single conversation and streams one reply at a time."""
from __future__ import annotations

import asyncio
import functools
import json
import os
import ssl
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx

CLAUDE_MODELS = [
    {"id": "claude-opus-5-6", "label": "Claude Opus 5.6", "note": "Best analysis"},
    {"id": "claude-sonnet-5-6", "label": "Claude Sonnet 5.6", "note": "Half the price of Opus"},
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "note": "Fastest and cheapest"},
]


class ModelError(Exception):
    """Something the user can act on."""


@dataclass
class Call:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    text: str
    calls: list[Call] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0


# ---------------------------------------------------------------- Claude
def claude_ready(key: str | None) -> bool:
    if key or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    # `ant auth login` keeps its sign-in here, and the SDK reads it by itself.
    return (Path.home() / ".config" / "anthropic" / "credentials").exists()


class ClaudeChat:
    def __init__(self, model: str, system: str, tools: list[dict], messages: list[dict], key: str | None = None):
        import anthropic  # large and slow to load, so only when Claude is used
        self.client = anthropic.AsyncAnthropic(api_key=key) if key else anthropic.AsyncAnthropic()
        self.model, self.system = model, system
        self.tools = [{**t, "eager_input_streaming": True} for t in tools]
        self.messages = list(messages)  # only ever appended to: thinking blocks depend on it
        self.extra = {}
        if "haiku" not in model:
            # If a safety classifier wrongly declines, another model answers in the same request.
            self.extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

    async def reply(self):
        import anthropic
        for attempt in range(3):
            try:
                async with self.client.beta.messages.stream(
                    model=self.model, max_tokens=64000, system=self.system, tools=self.tools,
                    messages=self.messages, cache_control={"type": "ephemeral"},
                    thinking={"type": "adaptive", "display": "summarized"},
                    output_config={"effort": "medium"}, **self.extra,
                ) as stream:
                    async for event in stream:
                        if event.type == "content_block_start" and event.content_block.type == "tool_use":
                            yield "writing", event.content_block.name
                        elif event.type == "content_block_delta":
                            if event.delta.type == "text_delta":
                                yield "text", event.delta.text
                            elif event.delta.type == "thinking_delta":
                                yield "thinking", event.delta.thinking
                    message = await stream.get_final_message()
                break
            except ValueError as e:  # tool input that was not valid JSON: ask again
                if attempt == 2:
                    raise ModelError("The model kept sending a request that could not be read. Try again.") from e
                yield "reset", ""
            except anthropic.AuthenticationError:
                raise ModelError("Claude did not accept the API key. Check it in Settings.") from None
            except anthropic.PermissionDeniedError:
                raise ModelError(f"This API key cannot use {self.model}. Pick another model in Settings.") from None
            except anthropic.NotFoundError:
                raise ModelError(f"{self.model} is not available to this account.") from None
            except anthropic.RateLimitError:
                raise ModelError("Claude's rate limit was reached. Wait a minute and try again.") from None
            except anthropic.APIStatusError as e:
                raise ModelError(f"Claude returned an error: {e.message}") from None
            except anthropic.APIConnectionError:
                raise ModelError("Could not reach Claude. Check your internet connection.") from None
            except anthropic.AnthropicError as e:
                raise ModelError(f"Claude is not set up: {e}") from None

        if message.stop_reason == "refusal":
            raise ModelError("Claude declined to answer this request.")
        if message.stop_reason == "max_tokens":
            raise ModelError("The answer was too long and got cut off. Ask something narrower.")
        if message.stop_reason not in ("end_turn", "tool_use", "stop_sequence"):
            raise ModelError(f"Claude stopped early ({message.stop_reason}). Try again.")

        self.messages.append({"role": "assistant", "content": message.content})
        u = message.usage
        yield "reply", Reply(
            text="".join(b.text for b in message.content if b.type == "text"),
            calls=[Call(b.id, b.name, b.input if isinstance(b.input, dict) else {})
                   for b in message.content if b.type == "tool_use"],
            tokens_in=u.input_tokens + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0),
            tokens_out=u.output_tokens)

    def add_results(self, results: list[tuple[Call, str, bool]], note: str = "") -> None:
        content = [{"type": "tool_result", "tool_use_id": c.id, "content": text, "is_error": not ok}
                   for c, text, ok in results]
        if note:
            content.append({"type": "text", "text": note})
        self.messages.append({"role": "user", "content": content})

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})


# ---------------------------------------------------------------- Ollama
def ollama_host() -> str:
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
    host = host if "://" in host else f"http://{host}"
    return host.replace("0.0.0.0", "127.0.0.1").rstrip("/")


_thinkers: set[str] = set()  # local models that would think at length unless told not to
_can_call_tools: dict[str, bool] = {}  # by model digest, which never changes meaning


@functools.lru_cache(maxsize=1)
def certificates() -> ssl.SSLContext:
    """Loaded once: it takes most of a second, and everything else would wait each time."""
    return httpx.create_ssl_context()


async def ollama_models() -> list[dict]:
    """Installed models that can call tools."""
    out = []
    try:
        async with httpx.AsyncClient(verify=await asyncio.to_thread(certificates), timeout=httpx.Timeout(45, connect=3)) as client:
            tags = (await client.get(f"{ollama_host()}/api/tags")).json().get("models", [])
            for tag in tags:
                digest = tag.get("digest") or tag["name"]
                if digest not in _can_call_tools:
                    info = (await client.post(f"{ollama_host()}/api/show", json={"model": tag["name"]})).json()
                    if "thinking" in info.get("capabilities", []):
                        _thinkers.add(tag["name"])
                    _can_call_tools[digest] = "tools" in info.get("capabilities", [])
                if _can_call_tools[digest]:
                    out.append({"id": tag["name"], "label": tag["name"], "size": tag.get("size", 0),
                                "note": f"Runs on this computer, {tag.get('size', 0) / 1e9:.1f} GB"})
    except (httpx.HTTPError, ValueError):
        return []
    return sorted(out, key=lambda m: -m["size"])


class OllamaChat:
    def __init__(self, model: str, system: str, tools: list[dict], messages: list[dict], key: str | None = None):
        self.model = model
        self.tools = [{"type": "function", "function": {
            "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
        self.messages = [{"role": "system", "content": system}, *messages]

    async def reply(self):
        text, thinking, calls, usage = "", "", [], {}
        body = {"model": self.model, "messages": self.messages, "tools": self.tools, "stream": True,
                "keep_alive": "15m", "options": {"num_ctx": 16384, "temperature": 0.2}}
        if self.model in _thinkers:
            body["think"] = False  # on an ordinary laptop, thinking adds minutes per step
        try:
            async with httpx.AsyncClient(verify=await asyncio.to_thread(certificates), timeout=httpx.Timeout(600, connect=5)) as client:
                async with client.stream("POST", f"{ollama_host()}/api/chat", json=body) as r:
                    if r.status_code != 200:
                        detail = (await r.aread()).decode(errors="replace")[:300]
                        raise ModelError(f"Ollama returned an error: {detail}")
                    async for line in r.aiter_lines():
                        if not line.strip():
                            continue
                        part = json.loads(line)
                        if part.get("error"):
                            raise ModelError(f"Ollama returned an error: {part['error']}")
                        msg = part.get("message", {})
                        if msg.get("thinking"):
                            thinking += msg["thinking"]
                            yield "thinking", msg["thinking"]
                        if msg.get("content"):
                            text += msg["content"]
                            yield "text", msg["content"]
                        for c in msg.get("tool_calls") or []:
                            fn = c.get("function", {})
                            args = fn.get("arguments") or {}
                            if isinstance(args, str):
                                try:
                                    args = json.loads(args)
                                except ValueError:
                                    args = {}
                            calls.append(Call("call_" + uuid.uuid4().hex[:8], fn.get("name", ""), args))
                            yield "writing", fn.get("name", "")
                        if part.get("done"):
                            usage = part
        except httpx.ConnectError:
            raise ModelError("Ollama is not running. Start it, or choose Claude in Settings.") from None
        except httpx.HTTPError as e:
            raise ModelError(f"Lost the connection to Ollama ({type(e).__name__}).") from None
        if usage.get("done_reason") == "length":
            raise ModelError("The local model ran out of room for this question. Ask something narrower or use Claude.")
        message = {"role": "assistant", "content": text}
        if thinking:
            message["thinking"] = thinking
        if calls:
            message["tool_calls"] = [{"function": {"name": c.name, "arguments": c.args}} for c in calls]
        self.messages.append(message)
        yield "reply", Reply(text, calls, usage.get("prompt_eval_count", 0), usage.get("eval_count", 0))

    def add_results(self, results: list[tuple[Call, str, bool]], note: str = "") -> None:
        for c, text, _ok in results:
            self.messages.append({"role": "tool", "tool_name": c.name, "content": text})
        if note:
            self.add_user(note)

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

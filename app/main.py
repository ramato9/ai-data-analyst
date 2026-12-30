"""HTTP API and static files. Runs on your own computer, or as a website with ANALYST_PUBLIC=1 (see public.py)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import agent, commands, dashboard, exports, joins, public, share, studio, studio_export, transform
from .llm import CLAUDE_MODELS, ClaudeChat, OllamaChat, claude_ready, ollama_models
from .samples import DEMO, pokemon, sample_store
from .overview import Overview
from .suggest import suggestions
from .workspace import MAX_UPLOAD_BYTES, ROOT, DataError, Store, Workspace, quote

load_dotenv(ROOT / ".env")
log = logging.getLogger("analyst")
STATIC = ROOT / "static"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}

app = FastAPI(title="AI Data Analyst", docs_url=None, redoc_url=None)
store = Store()
settings: dict = {"provider": None, "model": None, "key": None, "channel": None}
stops: dict[str, threading.Event] = {}


@app.middleware("http")
async def local_only(request: Request, call_next):
    """Other websites open in the same browser must not be able to use this API."""
    host = request.headers.get("host", "")
    if public.on():
        return await website(request, call_next, host)
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    origin = request.headers.get("origin")
    if name not in LOCAL_HOSTS or (origin and origin.split("://", 1)[-1] != host):
        return JSONResponse({"detail": "Only available from this computer."}, 403)
    if request.method != "GET" and request.headers.get("x-analyst") != "1":
        return JSONResponse({"detail": "Missing request header."}, 403)
    return finish(request, await call_next(request))


async def website(request: Request, call_next, host: str):
    """Anyone may visit, but each browser only ever sees what it added itself."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD"):
        if request.headers.get("x-analyst") != "1" or (origin and origin.split("://", 1)[-1] != host):
            return JSONResponse({"detail": "This request did not come from the site."}, 403)
        size = request.headers.get("content-length", "0" if request.method == "DELETE" else "")
        if not size.isdigit():
            return JSONResponse({"detail": "The size of the request is missing."}, 411)
        if int(size) > public.MAX_REQUEST_BYTES:  # checked before anything is stored
            return JSONResponse({"detail": f"Files can be up to {public.MAX_UPLOAD_BYTES >> 20} MB each here."}, 413)
    known = request.cookies.get(public.COOKIE, "")
    known = known if re.fullmatch(r"[A-Za-z0-9_-]{32}", known) else ""
    who = known or public.new_visitor()
    token = public.visitor.set(who)
    try:
        response = await call_next(request)
    finally:
        public.visitor.reset(token)
    if not known and request.url.path == "/":
        response.set_cookie(public.COOKIE, who, max_age=7 * 86400, httponly=True, samesite="lax",
                            secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https")
    return finish(request, response)


def finish(request: Request, response):
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api") or request.url.path == "/":
        response.headers["Cache-Control"] = "no-store"
    else:
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(DataError)
async def data_error(_request, e: DataError):
    return JSONResponse({"detail": str(e)}, 400)


@app.exception_handler(public.Refused)
async def refused(_request, e: public.Refused):
    return JSONResponse({"detail": str(e)}, 429)


def workspace(wid: str) -> Workspace:
    try:
        return store.get(wid)
    except KeyError:
        raise HTTPException(404, "This dataset no longer exists.") from None


def idle(ws: Workspace) -> Workspace:
    if ws.busy:
        raise HTTPException(409, "Wait for the current answer to finish, or stop it.")
    return ws


# ---------------------------------------------------------------- settings
def site_model() -> str:
    """The model paid for by the owner of a website, if there is one."""
    wanted = os.environ.get("ANALYST_MODEL", "")
    return next((m["id"] for m in CLAUDE_MODELS if m["id"] == wanted), CLAUDE_MODELS[0]["id"]) if claude_ready(None) else ""


def website_status() -> dict:
    mine = public.prefs(settings)
    models = [m for m in CLAUDE_MODELS if mine["key"] or m["id"] == site_model()]
    model = mine["model"] if any(m["id"] == mine["model"] for m in models) else models[0]["id"] if models else None
    return {"provider": "claude" if model else None, "model": model, "claude_ready": bool(models), "claude_models": models or CLAUDE_MODELS,
            "ollama_models": [], "channel": None, "own_key": bool(mine["key"]), "left": public.questions_left() if site_model() else 0}


async def model_status() -> dict:
    if public.on():
        return website_status()
    local, claude = await ollama_models(), claude_ready(settings["key"])
    ids = {"claude": [m["id"] for m in CLAUDE_MODELS] if claude else [], "ollama": [m["id"] for m in local]}
    provider, model = settings["provider"], settings["model"]
    if provider and model not in ids[provider]:
        provider = model = None
    if not provider:
        provider = "claude" if claude else "ollama" if local else None
        model = ids[provider][0] if provider else None
    return {"provider": provider, "model": model, "claude_ready": claude, "claude_models": CLAUDE_MODELS, "ollama_models": local,
            "channel": share.service_of(share.channel_url(settings))}


@app.get("/api/status")
async def status():
    return await model_status()


@app.post("/api/settings")
async def save_settings(body: dict = Body(...)):
    settings = public.prefs(globals()["settings"])
    if "key" in body:
        settings["key"] = str(body["key"]).strip() or None  # memory only, never written to disk
    if "channel" in body:
        public.not_here("Posting to a channel")
    if "channel" in body:  # a webhook address lets anyone post, so it is treated like a key
        url = str(body["channel"]).strip()
        if url and not share.service_of(url):
            raise DataError("Use the https webhook address of a Teams, Slack or Discord channel.")
        settings["channel"] = url or None
    if body.get("provider") in ("claude", "ollama"):
        settings["provider"], settings["model"] = body["provider"], str(body.get("model", ""))
    return await model_status()


# ---------------------------------------------------------------- workspaces
def detail(ws: Workspace) -> dict:
    return {**ws.summary(), "tables": ws.tables, "formulas": ws.meta.get("formulas", []), "chat": ws.chat(), "busy": ws.busy,
            "pins": {c["step"]: c["id"] for c in ws.board()}, "suggestions": suggestions(ws),
            "queries": [{"name": n, "purpose": q["purpose"], "sql": q["sql"]} for n, q in ws.queries.items()]}


@app.get("/api/workspaces")
def list_workspaces():
    return store.list()


@app.post("/api/workspaces")
def create_workspace(body: dict = Body(...)):
    return detail(store.create(str(body.get("name", ""))))


@app.post("/api/workspaces/sample")
def create_sample(body: dict = Body(default={})):
    monsters = body.get("name") == "pokemon"
    ws = store.create("Pokémon (sample)" if monsters else "Coffee store (sample)")
    with ws.writer() as con:
        for name, frame in (pokemon() if monsters else sample_store()).items():
            ws._frame_to_table(con, frame, name)
            ws._register(con, name, "Kaggle: Pokemon Stats (1025 Pokemons)" if monsters else "Sample data")
    ws.meta["sample"] = "pokemon" if monsters else True
    if monsters:
        ws.meta["overview"] = {"measure": "avg:total_stats", "split": "pokemon.primary_type"}
        if (DEMO / "pokemon_chat.json").exists():  # answers made earlier by the app itself, so there is something to read at once
            shutil.copy(DEMO / "pokemon_chat.json", ws.folder / "chat.json")
    ws.save()
    return detail(ws)


@app.get("/api/workspaces/{wid}")
def get_workspace(wid: str):
    return detail(workspace(wid))


@app.patch("/api/workspaces/{wid}")
def rename_workspace(wid: str, body: dict = Body(...)):
    ws, name = workspace(wid), str(body.get("name", "")).strip()[:80]
    if not name:
        raise DataError("Enter a name.")
    ws.meta["name"] = name
    ws.save()
    return ws.summary()


@app.delete("/api/workspaces/{wid}")
def delete_workspace(wid: str):
    idle(workspace(wid))
    store.delete(wid)
    return {"ok": True}


@asynccontextmanager
async def received(ws: Workspace, f: UploadFile):
    """An uploaded file on disk, removed again afterwards."""
    name = Path((f.filename or "file").replace("\\", "/")).name
    target = ws.folder / f"upload_{os.urandom(4).hex()}{Path(name).suffix.lower()}"
    try:
        size = 0
        with target.open("wb") as out:
            while chunk := await f.read(1 << 20):
                size += len(chunk)
                limit = public.MAX_UPLOAD_BYTES if public.on() else MAX_UPLOAD_BYTES
                if size > limit:
                    raise DataError(f"{name} is larger than {limit >> 20} MB.")
                await asyncio.to_thread(out.write, chunk)
        if not size:
            raise DataError(f"{name} is empty.")
        yield target, name
    finally:
        target.unlink(missing_ok=True)


@app.post("/api/workspaces/{wid}/files")
async def upload(wid: str, files: list[UploadFile] = File(...)):
    ws, added, errors = idle(workspace(wid)), [], []
    with public.slot():
        for f in files:
            try:
                async with received(ws, f) as (target, name):
                    added += await asyncio.to_thread(ws.add_file, target, name)
            except DataError as e:
                errors.append(str(e))
    if errors and not added:
        raise DataError(" ".join(errors))
    return {"added": added, "errors": errors, "workspace": detail(ws)}


@app.post("/api/workspaces/{wid}/connect")
def connect(wid: str, body: dict = Body(...)):
    public.not_here("Connecting a database")
    ws = idle(workspace(wid))
    return {"added": ws.add_database(str(body.get("url", ""))), "errors": [], "workspace": detail(ws)}


@app.get("/api/workspaces/{wid}/tables/{table}")
def table_preview(wid: str, table: str):
    ws = workspace(wid)
    if table not in ws.tables:
        raise HTTPException(404, "That table does not exist.")
    return {"name": table, **ws.tables[table], "preview": ws.query(f"SELECT * FROM {quote(table)}", 100)}


@app.put("/api/workspaces/{wid}/tables/{table}")
async def replace_table(wid: str, table: str, file: UploadFile = File(...)):
    ws = idle(workspace(wid))
    with public.slot():
        async with received(ws, file) as (target, name):
            await asyncio.to_thread(ws.replace_table, table, target, name)
    return detail(ws)


@app.delete("/api/workspaces/{wid}/tables/{table}")
def remove_table(wid: str, table: str):
    ws = idle(workspace(wid))
    ws.drop_table(table)
    return detail(ws)


@app.delete("/api/workspaces/{wid}/chat")
def clear_chat(wid: str):
    ws = idle(workspace(wid))
    ws.save_chat([])
    return detail(ws)


# ---------------------------------------------------------------- transforming files
def draft(wid: str) -> Workspace:
    ws = workspace(wid)
    if not ws.meta.get("draft"):
        raise HTTPException(404, "This file is no longer open. Add it again.")
    return ws


def chosen(ws: Workspace, names) -> list[str]:
    picked = [t for t in ws.tables if not names or t in names]
    if not picked:
        raise DataError("Choose at least one table.")
    return picked


@app.post("/api/transform")
async def transform_files(files: list[UploadFile] = File(...)):
    with public.slot():
        return await transform_all(files)


async def transform_all(files: list[UploadFile]) -> dict:
    await asyncio.to_thread(transform.forget_old_drafts, store, time.time() - 86400)
    ws = store.create(Path((files[0].filename or "File").replace("\\", "/")).stem)
    ws.meta["draft"] = True
    work, errors = transform.Transformer(ws), []
    try:
        for f in files:
            try:
                async with received(ws, f) as (target, name):
                    await asyncio.to_thread(work.add, target, name)
            except DataError as e:
                errors.append(str(e))
        if not ws.tables:
            raise DataError(" ".join(errors) or "No data was found.")
        ws.save()
        tables = [{"name": t, "rows": i["rows"], "columns": i["columns"], "source": i["source"], "preview": ws.query(f"SELECT * FROM {quote(t)}", 30)}
                  for t, i in ws.tables.items()]
    except BaseException:
        store.delete(ws.id)
        raise
    return {"id": ws.id, "name": ws.meta["name"], "tables": tables, "notes": work.notes, "warnings": [*errors, *work.warnings]}


@app.post("/api/transform/{wid}/keep")
def keep_transformed(wid: str, body: dict = Body(...)):
    ws = draft(wid)
    names = chosen(ws, body.get("tables"))
    if into := body.get("into"):
        target = idle(workspace(str(into)))
        added = transform.keep(ws, names, target)
        store.delete(wid)
        return {"added": added, "errors": [], "workspace": detail(target)}
    for t in [t for t in ws.tables if t not in names]:
        ws.drop_table(t)
    del ws.meta["draft"]
    ws.save()
    return {"added": names, "errors": [], "workspace": detail(ws)}


@app.post("/api/transform/{wid}/download")
def download_transformed(wid: str, body: dict = Body(...)):
    ws, kind = draft(wid), str(body.get("kind", ""))
    if kind not in transform.KINDS:
        raise DataError("Choose a file type.")
    data, media, ext = transform.download(ws, chosen(ws, body.get("tables")), kind)
    return Response(data, media_type=media, headers={"X-Extension": ext})


# ---------------------------------------------------------------- overview and dashboard
@app.get("/api/workspaces/{wid}/overview")
def get_overview(wid: str, measure: str = "", split: str = "", period: str = "", dim: str = "", value: str = ""):
    page = Overview(workspace(wid)).build(measure, split, period, dim, value)
    page["cards"] = [{k: v for k, v in c.items() if k not in ("args", "view")} for c in page["cards"]]
    return page


@app.get("/api/workspaces/{wid}/studio")
def get_studio(wid: str, measure: str = "", by: str = ""):
    """The built dashboard. With a measure or a split it is planned again around those, without saving."""
    ws = workspace(wid)
    s = studio.Studio(ws)
    spec, auto = (s.auto(measure, by), True) if measure or by else studio.load(ws, s)
    return {**spec, "auto": auto, "fields": s.fields()}


@app.post("/api/workspaces/{wid}/studio/data")
def studio_data(wid: str, body: dict = Body(default={})):
    """The numbers for a set of charts. Only names of columns and values come in: the queries are written in studio.py."""
    ws = workspace(wid)
    s = studio.Studio(ws)
    tiles, kpis = body.get("tiles"), body.get("kpis")
    if not isinstance(tiles, list) or not isinstance(kpis, list) or len(tiles) > studio.MAX_TILES or not all(isinstance(t, dict) for t in tiles):
        raise DataError("This dashboard can't be read.")
    return s.data({"tiles": tiles, "kpis": kpis[:studio.MAX_KPIS]}, body.get("filters"))


@app.put("/api/workspaces/{wid}/studio")
def save_studio(wid: str, body: dict = Body(...)):
    return studio.save(workspace(wid), body)


@app.post("/api/workspaces/{wid}/studio/export")
def export_studio(wid: str, body: dict = Body(...)):
    ws, kind = workspace(wid), str(body.get("format", ""))
    if kind not in exports.TYPES or kind == "png":  # the browser draws the picture itself
        raise DataError("Choose a file type.")
    if kind in public.BLOCKED_EXPORTS:
        public.not_here("This file type")
    data = exports.to_pdf(str(body.get("html", ""))) if kind == "pdf" else studio_export.write(ws, kind, body)
    return Response(data, media_type=exports.TYPES[kind])


@app.delete("/api/workspaces/{wid}/studio")
def reset_studio(wid: str):
    studio.reset(workspace(wid))
    return {"ok": True}


@app.get("/api/workspaces/{wid}/dashboard")
def get_dashboard(wid: str, saved: bool = False):
    ws = workspace(wid)
    return ws.board() if saved else dashboard.load(ws)  # saved: the last results, without running anything


@app.post("/api/workspaces/{wid}/dashboard")
def add_card(wid: str, body: dict = Body(...)):
    ws = workspace(wid)
    step = str(body.get("step", ""))
    if isinstance(state := body.get("overview"), dict):  # built again here, so the browser never sends SQL to run
        page = Overview(ws).build(**{k: str(state.get(k) or "") for k in ("measure", "split", "period", "dim", "value")})
        card = next((c for c in page["cards"] if c["step"] == step), None)
        if not card:
            raise DataError("The data has changed. Open the overview again and retry.")
        dashboard.keep(ws, step, "create_chart", card["args"], card["view"], card["wide"])
    else:
        dashboard.add(ws, str(body.get("turn", "")), step)
    return {c["step"]: c["id"] for c in ws.board()}


@app.patch("/api/workspaces/{wid}/dashboard/{card}")
def change_card(wid: str, card: str, body: dict = Body(...)):
    dashboard.change(workspace(wid), card, body)
    return {"ok": True}


@app.delete("/api/workspaces/{wid}/dashboard/{card}")
def remove_card(wid: str, card: str):
    ws = workspace(wid)
    dashboard.remove(ws, card)
    return {c["step"]: c["id"] for c in ws.board()}


# ---------------------------------------------------------------- export and share
@app.post("/api/workspaces/{wid}/export")
def export(wid: str, body: dict = Body(...)):
    ws, kind = workspace(wid), str(body.get("format", ""))
    if kind not in exports.TYPES:
        raise DataError("Choose a file type.")
    if kind in public.BLOCKED_EXPORTS:
        public.not_here("This file type")
    title = str(body.get("title", "")).strip()[:120] or ws.meta["name"]
    if kind == "pdf":
        data = exports.to_pdf(str(body.get("html", "")))
    else:
        images = body["images"] if isinstance(body.get("images"), dict) else {}
        sections = exports.collect(ws, str(body.get("source", "chat")), [str(i) for i in body.get("ids") or []])
        if not sections:
            raise DataError("There is nothing to export yet.")
        if kind in ("pbip", "twbx"):
            from . import bi_export
            data = getattr(bi_export, "to_" + kind)(title, sections, ws)
        else:
            data = getattr(exports, "to_" + kind)(title, sections, bool(body.get("code")), images)
    return Response(data, media_type=exports.TYPES[kind])


@app.post("/api/share")
async def share_message(body: dict = Body(...)):
    public.not_here("Posting to a channel")
    url = share.channel_url(settings)
    return {"service": await share.post(url, str(body.get("title", "")), str(body.get("text", "")))}


# ---------------------------------------------------------------- joining tables
@app.post("/api/workspaces/{wid}/joins")
def check_join(wid: str, body: dict = Body(default={})):
    """How two tables fit together, for the join picker. Without tables: every link in the dataset."""
    ws = idle(workspace(wid))
    if not body.get("left"):
        return {"links": joins.links(ws)}
    on = [str(p) for p in body.get("on") or []][:8] if isinstance(body.get("on"), list) else []
    j = joins.Join(ws, str(body["left"]), str(body.get("right", "")), "compare", on, ignore_case=bool(body.get("ignore_case")))
    return {"left": j.left, "right": j.right, "on": j.keys_text(), "pairs": [f"{a} = {b}" for a, b in j.pairs], "how": j.how, "options": j.options(), "notes": j.notes(), "counts": j.counts}


@app.post("/api/workspaces/{wid}/joins/look")
def look_into_join(wid: str, body: dict = Body(...)):
    """Where the rows of a join meet, with search. It only reads, so it also works while an answer is being made."""
    ws = workspace(wid)
    on = [str(p) for p in body.get("on") or []][:8] if isinstance(body.get("on"), list) else []
    how = str(body.get("how", ""))
    if how not in joins.TYPES:
        raise DataError("There is no such type of join.")
    j = joins.Join(ws, str(body.get("left", "")), str(body.get("right", "")), how, on, ignore_case=bool(body.get("ignore_case")))
    if isinstance(body.get("key"), list):
        return j.one([None if k is None else str(k) for k in body["key"]], str(body.get("state", "")))
    limit = body.get("limit")
    return j.look(str(body.get("search", "")), str(body.get("show", "")), limit if isinstance(limit, int) else 50)


# ---------------------------------------------------------------- asking
def make_chat(provider: str, model: str, messages: list[dict]):
    kind = ClaudeChat if provider == "claude" else OllamaChat
    return kind(model, agent.instructions(), agent.tool_schemas(), messages, public.prefs(settings)["key"])


@app.post("/api/workspaces/{wid}/ask")
async def ask(wid: str, request: Request, body: dict = Body(...)):
    ws = idle(workspace(wid))
    question = str(body.get("question", "")).strip()
    if not question:
        raise DataError("Type a question first.")
    if len(question) > 8000:
        raise DataError("That question is too long.")
    if not ws.tables:
        raise DataError("Add some data first.")
    tool, args = str(body.get("tool") or ""), body.get("args") if isinstance(body.get("args"), dict) else {}
    if tool and (tool not in agent.DIRECT or tool == "manage_queries" and args.get("action") != "run"):
        raise DataError("That can't be run directly.")
    if not tool and (command := commands.understand(ws, question)):
        tool, args = command
    public.take_slot()
    ws.busy = True  # claimed before the first await, so two requests cannot both pass
    cancel = stops[wid] = threading.Event()  # finding the model can take a while, and Stop must already work then
    try:
        turns = ws.chat()
        if tool:
            turn = agent.new_turn(question, "")
        else:
            choice = await model_status()
            if not choice["provider"]:
                raise DataError("Choose a model in Settings first.")
            if public.on() and not public.prefs(settings)["key"]:
                public.count_question()
            turn = agent.new_turn(question, choice["model"])
            chat = await asyncio.to_thread(make_chat, choice["provider"], choice["model"], await asyncio.to_thread(agent.build_messages, ws, turns, question))
        if await request.is_disconnected():
            cancel.set()
    except BaseException:
        ws.busy = False
        stops.pop(wid, None)
        public.free_slot()
        raise
    queue: asyncio.Queue = asyncio.Queue()

    async def work():
        try:
            if cancel.is_set():
                turn["status"] = "stopped"
                queue.put_nowait({"type": "done", "turn": turn})
                return
            async for event in agent.run_direct(ws, turn, tool, args, cancel) if tool else agent.run(ws, chat, turn, cancel):
                queue.put_nowait(event)
        except asyncio.CancelledError:
            queue.put_nowait({"type": "done", "turn": turn})
        except Exception:
            log.exception("Answer failed")
            queue.put_nowait({"type": "done", "turn": turn})
        finally:
            try:
                ws.save_chat([*turns, turn])
            finally:
                ws.busy = False
                stops.pop(wid, None)
                public.free_slot()
                queue.put_nowait(None)

    task = asyncio.create_task(work())

    async def watch_stop():
        while not task.done():
            if cancel.is_set():
                task.cancel()
                return
            await asyncio.sleep(0.1)

    watcher = asyncio.create_task(watch_stop())

    async def stream():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), 10)
                except TimeoutError:
                    yield ": still working\n\n"
                    continue
                if event is None:
                    return
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        finally:  # the browser tab was closed or reloaded: stop spending
            cancel.set()
            await asyncio.gather(watcher, return_exceptions=True)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@app.post("/api/workspaces/{wid}/stop")
async def stop(wid: str):
    workspace(wid)
    if event := stops.get(wid):
        event.set()
    return {"ok": True}


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def home():
    if public.on():
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(page.replace("<html ", f'<html data-site="{public.MAX_UPLOAD_BYTES >> 20}" ', 1))
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")

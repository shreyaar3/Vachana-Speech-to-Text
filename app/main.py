"""Real-time multilingual Speech-to-Text service (Starlette + WebSocket + SQL).

HTTP  : CRUD API for stored transcriptions (+ static dashboard)
WS    : /ws/transcribe  - browser streams 16 kHz mono PCM16, server streams back
        partial transcripts and finally stores the full transcript in the DB.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from .db import Database
from .stt import SAMPLE_RATE, get_engine

STATIC_DIR = Path(__file__).parent / "static"

# Browsers ignore a stylesheet that isn't served as text/css. Python normally asks the OS
# for file types, and on Windows another program can register ".css" as "text/plain",
# which leaves the page unstyled. So our own static files get explicit types.
_ASSET_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Assets(StaticFiles):
    def file_response(self, full_path, *args, **kwargs):
        response = super().file_response(full_path, *args, **kwargs)
        content_type = _ASSET_TYPES.get(Path(str(full_path)).suffix.lower())
        if content_type:
            response.headers["content-type"] = content_type
        return response

# Tunables (read at call time so tests can override them).
STEP_SECONDS = float(os.getenv("STT_STEP_SECONDS", "2"))          # how often a partial is produced
MAX_SEGMENT_SECONDS = float(os.getenv("STT_MAX_SEGMENT_SECONDS", "15"))  # commit a segment after this long
SILENCE_RMS = float(os.getenv("STT_SILENCE_RMS", "0.01"))
MAX_SESSION_SECONDS = float(os.getenv("STT_MAX_SESSION_SECONDS", "600"))
MAX_TEXT_CHARS = 100_000
LANGUAGES = {"auto": None, "kn": "kn", "hi": "hi", "en": "en"}


# --------------------------------------------------------------------------
# CRUD API
# --------------------------------------------------------------------------
def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _validate(data, *, require_text: bool) -> dict:
    if not isinstance(data, dict):
        raise ValueError("JSON body must be an object")
    out: dict = {}
    if "title" in data:
        if not isinstance(data["title"], str) or len(data["title"]) > 200:
            raise ValueError("'title' must be a string of at most 200 characters")
        out["title"] = data["title"].strip()
    if "text" in data:
        if not isinstance(data["text"], str) or not data["text"].strip():
            raise ValueError("'text' must be a non-empty string")
        if len(data["text"]) > MAX_TEXT_CHARS:
            raise ValueError(f"'text' must be at most {MAX_TEXT_CHARS} characters")
        out["text"] = data["text"].strip()
    if "language" in data:
        if not isinstance(data["language"], str) or not data["language"].strip() or len(data["language"]) > 20:
            raise ValueError("'language' must be a short non-empty string")
        out["language"] = data["language"].strip()
    if require_text and "text" not in out:
        raise ValueError("'text' is required")
    return out


async def _json_body(request: Request):
    try:
        return await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("Request body must be valid JSON")


async def health(request: Request):
    return JSONResponse({"status": "ok", "engine": request.app.state.engine.name})


async def stats(request: Request):
    return JSONResponse(await run_in_threadpool(request.app.state.db.stats))


async def list_items(request: Request):
    try:
        limit = int(request.query_params.get("limit", "20"))
        offset = int(request.query_params.get("offset", "0"))
    except ValueError:
        return _error("'limit' and 'offset' must be integers")
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    q = request.query_params.get("q", "").strip()[:200]
    items, total = await run_in_threadpool(request.app.state.db.list, q, limit, offset)
    return JSONResponse({"items": items, "total": total, "limit": limit, "offset": offset})


async def create_item(request: Request):
    try:
        data = _validate(await _json_body(request), require_text=True)
    except ValueError as exc:
        return _error(str(exc))
    row = await run_in_threadpool(
        lambda: request.app.state.db.create(
            text=data["text"],
            title=data.get("title", "") or _default_title(),
            language=data.get("language", "unknown"),
            engine="manual",
        )
    )
    return JSONResponse(row, status_code=201)


async def get_item(request: Request):
    row = await run_in_threadpool(request.app.state.db.get, request.path_params["item_id"])
    return JSONResponse(row) if row else _error("Not found", 404)


async def update_item(request: Request):
    try:
        data = _validate(await _json_body(request), require_text=False)
    except ValueError as exc:
        return _error(str(exc))
    if not data:
        return _error("Provide at least one of: title, text, language")
    row = await run_in_threadpool(
        lambda: request.app.state.db.update(request.path_params["item_id"], **data)
    )
    return JSONResponse(row) if row else _error("Not found", 404)


async def delete_item(request: Request):
    ok = await run_in_threadpool(request.app.state.db.delete, request.path_params["item_id"])
    return JSONResponse({"deleted": True}) if ok else _error("Not found", 404)


async def index(request: Request):
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


def _default_title() -> str:
    return "Recording " + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# --------------------------------------------------------------------------
# Real-time transcription over WebSocket
# --------------------------------------------------------------------------
class Session:
    """Holds the audio of one recording and the text decided so far.

    Audio is kept as a rolling buffer. Every STEP_SECONDS the whole buffer is
    re-transcribed (so words get corrected as more context arrives) and sent as
    a partial. Once the buffer is long enough, or the speaker pauses, the text
    is "committed" and the buffer is cleared so cost stays bounded.
    """

    def __init__(self, language: str | None) -> None:
        self.language = language
        self.detected: str | None = None
        self.buffer = np.zeros(0, dtype=np.float32)
        self.total_samples = 0
        self.new_samples = 0
        self.committed: list[str] = []
        self.partial = ""

    def add_pcm(self, data: bytes) -> None:
        if len(data) % 2:
            data = data[:-1]
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
        self.buffer = np.concatenate([self.buffer, samples])
        self.total_samples += len(samples)
        self.new_samples += len(samples)

    @property
    def duration(self) -> float:
        return self.total_samples / SAMPLE_RATE

    def snapshot(self) -> np.ndarray:
        self.new_samples = 0
        return self.buffer.copy()

    def _should_commit(self, snap: np.ndarray) -> bool:
        seconds = len(snap) / SAMPLE_RATE
        if seconds >= MAX_SEGMENT_SECONDS:
            return True
        tail = snap[-int(0.7 * SAMPLE_RATE):]
        return seconds >= 3.0 and float(np.sqrt(np.mean(tail**2))) < SILENCE_RMS

    def apply(self, snap: np.ndarray, text: str, language: str, *, force_commit: bool) -> None:
        if language:
            self.detected = language
        if force_commit or self._should_commit(snap):
            if text:
                self.committed.append(text)
            self.buffer = self.buffer[len(snap):]  # keep audio that arrived meanwhile
            self.partial = ""
        else:
            self.partial = text

    @property
    def live_text(self) -> str:
        return " ".join(self.committed + ([self.partial] if self.partial else [])).strip()

    @property
    def final_text(self) -> str:
        return " ".join(self.committed).strip()


def make_ws_handler():
    async def ws_transcribe(ws: WebSocket) -> None:
        await ws.accept()
        engine = ws.app.state.engine
        db: Database = ws.app.state.db
        session = Session(language=None)
        title = ""
        step_task: asyncio.Task | None = None

        async def safe_send(payload: dict) -> None:
            try:
                await ws.send_json(payload)
            except Exception:  # client already gone
                pass

        async def run_step(final: bool = False) -> None:
            snap = session.snapshot()
            if len(snap) < 0.3 * SAMPLE_RATE:
                if final:
                    session.buffer = session.buffer[len(snap):]
                return
            try:
                text, lang = await run_in_threadpool(engine.transcribe, snap, session.language)
            except Exception as exc:  # model missing, OOM, ...
                await safe_send({"type": "error", "message": f"Transcription failed: {exc}"})
                return
            session.apply(snap, text, lang, force_commit=final)
            if not final:
                await safe_send({"type": "partial", "text": session.live_text, "language": session.detected})

        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    session.add_pcm(msg["bytes"])
                    if session.duration > MAX_SESSION_SECONDS:
                        await safe_send({"type": "error", "message": "Maximum recording length reached"})
                        break
                    if session.new_samples >= STEP_SECONDS * SAMPLE_RATE and (step_task is None or step_task.done()):
                        step_task = asyncio.create_task(run_step())
                elif msg.get("text") is not None:
                    try:
                        data = json.loads(msg["text"])
                    except json.JSONDecodeError:
                        continue
                    if data.get("type") == "start":
                        session.language = LANGUAGES.get(data.get("language", "auto"))
                        title = str(data.get("title", ""))[:200].strip()
                    elif data.get("type") == "stop":
                        break

            if step_task is not None:
                await step_task
            await run_step(final=True)

            saved = None
            text = session.final_text
            if text:
                saved = await run_in_threadpool(
                    lambda: db.create(
                        text=text,
                        title=title or _default_title(),
                        language=session.detected or "unknown",
                        duration_seconds=round(session.duration, 2),
                        engine=engine.name,
                    )
                )
            await safe_send({"type": "final", "text": text, "saved": saved})
            try:
                await ws.close()
            except Exception:
                pass
        except WebSocketDisconnect:
            return
        finally:
            if step_task is not None and not step_task.done():
                step_task.cancel()

    return ws_transcribe


# --------------------------------------------------------------------------
# App factory
# --------------------------------------------------------------------------
def create_app(db: Database | None = None, engine=None) -> Starlette:
    app = Starlette(
        routes=[
            Route("/", index),
            Route("/api/health", health),
            Route("/api/stats", stats),
            Route("/api/transcriptions", list_items, methods=["GET"]),
            Route("/api/transcriptions", create_item, methods=["POST"]),
            Route("/api/transcriptions/{item_id:int}", get_item, methods=["GET"]),
            Route("/api/transcriptions/{item_id:int}", update_item, methods=["PUT", "PATCH"]),
            Route("/api/transcriptions/{item_id:int}", delete_item, methods=["DELETE"]),
            WebSocketRoute("/ws/transcribe", make_ws_handler()),
            Mount("/static", Assets(directory=STATIC_DIR), name="static"),
        ]
    )
    app.state.db = db or Database()
    app.state.engine = engine or get_engine()
    if os.getenv("STT_PRELOAD") == "1" and hasattr(app.state.engine, "preload"):
        threading.Thread(target=app.state.engine.preload, daemon=True).start()
    return app


app = create_app()
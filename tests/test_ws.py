import asyncio
import json

import numpy as np

from app import main
from app.stt import SAMPLE_RATE


class WSClient:
    """Minimal ASGI WebSocket client (no websockets dependency)."""

    def __init__(self, app, path="/ws/transcribe"):
        self.inbox, self.outbox = asyncio.Queue(), asyncio.Queue()
        scope = {
            "type": "websocket", "asgi": {"version": "3.0"}, "path": path, "raw_path": path.encode(),
            "query_string": b"", "headers": [], "subprotocols": [], "scheme": "ws",
            "server": ("test", 80), "client": ("test", 1), "root_path": "",
        }
        self.task = asyncio.create_task(app(scope, self.inbox.get, self.outbox.put))

    async def connect(self):
        await self.inbox.put({"type": "websocket.connect"})
        assert (await self.outbox.get())["type"] == "websocket.accept"

    async def send_json(self, data):
        await self.inbox.put({"type": "websocket.receive", "text": json.dumps(data)})

    async def send_pcm(self, samples):
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        await self.inbox.put({"type": "websocket.receive", "bytes": pcm})

    async def recv_json(self, timeout=5):
        while True:
            msg = await asyncio.wait_for(self.outbox.get(), timeout)
            if msg["type"] == "websocket.send":
                return json.loads(msg["text"])
            if msg["type"] == "websocket.close":
                return None


def tone(seconds):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return 0.3 * np.sin(2 * np.pi * 220 * t)


def test_stream_saves_transcript(app, db, monkeypatch):
    monkeypatch.setattr(main, "STEP_SECONDS", 1.0)

    async def scenario():
        ws = WSClient(app)
        await ws.connect()
        await ws.send_json({"type": "start", "language": "hi", "title": "My talk"})
        for _ in range(3):  # three 1-second chunks -> at least one partial
            await ws.send_pcm(tone(1.0))
        partial = await ws.recv_json()
        assert partial["type"] == "partial" and partial["text"].startswith("mock transcript")
        await ws.send_json({"type": "stop"})
        while True:
            msg = await ws.recv_json()
            if msg and msg["type"] == "final":
                return msg

    final = asyncio.run(scenario())
    assert final["text"].startswith("mock transcript")
    saved = final["saved"]
    assert saved["title"] == "My talk" and saved["engine"] == "mock"
    assert 2.9 <= saved["duration_seconds"] <= 3.1
    assert db.get(saved["id"])["text"] == final["text"]


def test_language_choice_reaches_engine(db):
    seen = []

    class SpyEngine:
        name = "spy"

        def transcribe(self, audio, language):
            seen.append(language)
            return "ನಮಸ್ಕಾರ", language or "en"

    app = main.create_app(db=db, engine=SpyEngine())

    async def run(choice):
        ws = WSClient(app)
        await ws.connect()
        await ws.send_json({"type": "start", "language": choice})
        await ws.send_pcm(tone(1.0))
        await ws.send_json({"type": "stop"})
        while True:
            msg = await ws.recv_json()
            if msg and msg["type"] == "final":
                return msg

    final = asyncio.run(run("kn"))
    asyncio.run(run("auto"))
    asyncio.run(run("bogus"))  # unknown values fall back to auto-detect
    assert seen == ["kn", None, None]
    assert final["saved"]["language"] == "kn" and final["text"] == "ನಮಸ್ಕಾರ"


def test_silence_only_is_not_saved(app, db):
    async def scenario():
        ws = WSClient(app)
        await ws.connect()
        await ws.send_json({"type": "start", "language": "auto"})
        await ws.send_pcm(np.zeros(1000))  # < 0.3 s: too short to transcribe
        await ws.send_json({"type": "stop"})
        while True:
            msg = await ws.recv_json()
            if msg and msg["type"] == "final":
                return msg

    final = asyncio.run(scenario())
    assert final["text"] == "" and final["saved"] is None
    assert db.list()[1] == 0


def test_session_commits_long_segments():
    session = main.Session(language=None)
    snap = tone(main.MAX_SEGMENT_SECONDS + 1).astype("float32")
    session.buffer = snap.copy()
    session.apply(snap, "first segment", "en", force_commit=False)
    assert session.committed == ["first segment"] and session.buffer.size == 0
    session.buffer = tone(1.0).astype("float32")
    session.apply(session.buffer.copy(), "second part", "en", force_commit=False)
    assert session.live_text == "first segment second part"

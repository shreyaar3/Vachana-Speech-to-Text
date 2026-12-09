import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Importing app.main builds a module-level app; point it at a throwaway DB + mock engine.
os.environ.setdefault("DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'test-import.db'}")
os.environ["STT_ENGINE"] = "mock"

from app import main  # noqa: E402
from app.db import Database  # noqa: E402
from app.stt import MockEngine  # noqa: E402


class HttpClient:
    """Minimal ASGI HTTP client (no httpx dependency)."""

    def __init__(self, app):
        self.app = app

    def request(self, method, path, json_body=None, raw_body=None):
        return asyncio.run(self._request(method, path, json_body, raw_body))

    async def _request(self, method, path, json_body, raw_body):
        path, _, query = path.partition("?")
        body = raw_body if raw_body is not None else (json.dumps(json_body).encode() if json_body is not None else b"")
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
            "path": path, "raw_path": path.encode(), "query_string": query.encode(), "headers": headers,
            "scheme": "http", "server": ("test", 80), "client": ("test", 1), "root_path": "",
        }
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(3600)

        out = {"status": None, "body": b""}

        async def send(message):
            if message["type"] == "http.response.start":
                out["status"] = message["status"]
            elif message["type"] == "http.response.body":
                out["body"] += message.get("body", b"")

        await self.app(scope, receive, send)
        data = json.loads(out["body"]) if out["body"][:1] in (b"{", b"[") else out["body"]
        return out["status"], data

    get = lambda self, p: self.request("GET", p)
    post = lambda self, p, j=None, raw=None: self.request("POST", p, j, raw)
    put = lambda self, p, j=None: self.request("PUT", p, j)
    delete = lambda self, p: self.request("DELETE", p)


@pytest.fixture
def db(tmp_path):
    return Database(f"sqlite:///{tmp_path / 'test.db'}")


@pytest.fixture
def app(db):
    return main.create_app(db=db, engine=MockEngine())


@pytest.fixture
def client(app):
    return HttpClient(app)

"""Small relational data layer.

SQLite is the default (zero setup). Set DATABASE_URL to a PostgreSQL URL
(postgresql://user:pass@host:5432/dbname) to use PostgreSQL instead; the same
SQL runs on both, only the connection and the id column type differ.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS transcriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'unknown',
    duration_seconds REAL NOT NULL DEFAULT 0,
    engine TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_SCHEMA_PG = """
CREATE TABLE IF NOT EXISTS transcriptions (
    id SERIAL PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'unknown',
    duration_seconds DOUBLE PRECISION NOT NULL DEFAULT 0,
    engine TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_INDEX = "CREATE INDEX IF NOT EXISTS idx_transcriptions_created ON transcriptions (created_at)"

UPDATABLE_FIELDS = ("title", "text", "language")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Database:
    def __init__(self, url: str | None = None) -> None:
        self.url = url or os.getenv("DATABASE_URL", "sqlite:///data/app.db")
        self.is_pg = self.url.startswith(("postgres://", "postgresql://"))
        if not self.is_pg:
            if not self.url.startswith("sqlite:///"):
                raise ValueError("DATABASE_URL must start with sqlite:/// or postgresql://")
            self.path = self.url[len("sqlite:///"):]
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    # -- plumbing -----------------------------------------------------------
    def _connect(self):
        if self.is_pg:
            import psycopg  # imported lazily so SQLite users don't need it
            from psycopg.rows import dict_row

            return psycopg.connect(self.url, row_factory=dict_row)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _exec(self, sql: str, params: tuple = (), fetch: str = "none") -> Any:
        if self.is_pg:
            sql = sql.replace("?", "%s")
        conn = self._connect()
        try:
            cur = conn.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            conn.commit()
        finally:
            conn.close()
        rows = [dict(r) for r in rows]
        if fetch == "one":
            return rows[0] if rows else None
        if fetch == "all":
            return rows
        return None

    def init_schema(self) -> None:
        self._exec(_SCHEMA_PG if self.is_pg else _SCHEMA_SQLITE)
        self._exec(_INDEX)

    # -- CRUD ---------------------------------------------------------------
    def create(
        self,
        text: str,
        title: str = "",
        language: str = "unknown",
        duration_seconds: float = 0.0,
        engine: str = "",
    ) -> dict:
        now = _now()
        return self._exec(
            "INSERT INTO transcriptions (title, text, language, duration_seconds, engine, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING *",
            (title, text, language, float(duration_seconds), engine, now, now),
            fetch="one",
        )

    def get(self, item_id: int) -> dict | None:
        return self._exec("SELECT * FROM transcriptions WHERE id = ?", (item_id,), fetch="one")

    def list(self, q: str = "", limit: int = 20, offset: int = 0) -> tuple[list[dict], int]:
        where, params = "", ()
        if q:
            pattern = f"%{_escape_like(q.lower())}%"
            where = " WHERE LOWER(text) LIKE ? ESCAPE '\\' OR LOWER(title) LIKE ? ESCAPE '\\'"
            params = (pattern, pattern)
        total = self._exec(f"SELECT COUNT(*) AS n FROM transcriptions{where}", params, fetch="one")["n"]
        items = self._exec(
            f"SELECT * FROM transcriptions{where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            params + (limit, offset),
            fetch="all",
        )
        return items, int(total)

    def stats(self) -> dict:
        totals = self._exec(
            "SELECT COUNT(*) AS n, COALESCE(SUM(duration_seconds), 0) AS secs FROM transcriptions", fetch="one"
        )
        langs = self._exec(
            "SELECT language, COUNT(*) AS n FROM transcriptions GROUP BY language ORDER BY n DESC", fetch="all"
        )
        return {
            "total": int(totals["n"]),
            "total_seconds": float(totals["secs"]),
            "languages": {r["language"]: int(r["n"]) for r in langs},
        }

    def update(self, item_id: int, **fields: Any) -> dict | None:
        fields = {k: v for k, v in fields.items() if k in UPDATABLE_FIELDS}
        sets = ", ".join(f"{k} = ?" for k in fields) + (", " if fields else "") + "updated_at = ?"
        return self._exec(
            f"UPDATE transcriptions SET {sets} WHERE id = ? RETURNING *",
            tuple(fields.values()) + (_now(), item_id),
            fetch="one",
        )

    def delete(self, item_id: int) -> bool:
        row = self._exec("DELETE FROM transcriptions WHERE id = ? RETURNING id", (item_id,), fetch="one")
        return row is not None

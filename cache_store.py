"""
Shared SQLite cache and .env loader for DataWorld Hybrid.
Uses Python stdlib sqlite3 with WAL mode and thread-safe writes.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DATAWORLD_DIR = Path(__file__).resolve().parent
HACKATHON_ROOT = DATAWORLD_DIR.parent
DEFAULT_DB_PATH = DATAWORLD_DIR / "cache.db"
ASSETS_DIR = DATAWORLD_DIR / "assets"

_ENV_LOADED = False
_ENV_LOCK = threading.Lock()


def load_dotenv() -> None:
    global _ENV_LOADED
    with _ENV_LOCK:
        if _ENV_LOADED:
            return
        for candidate in (DATAWORLD_DIR / ".env", HACKATHON_ROOT / ".env"):
            if not candidate.exists():
                continue
            for raw in candidate.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v and k not in os.environ:
                    os.environ[k] = v
        _ENV_LOADED = True


class CacheStore:
    """SQLite-backed cache.

    One shared connection per store, serialized by a lock (acquired with a timeout so a
    wedged writer can never hang request threads forever), with busy_timeout set so
    cross-process contention waits instead of failing. WAL is enabled once at open time.
    """

    LOCK_TIMEOUT_S = 40.0
    BUSY_TIMEOUT_MS = 15000

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=self.BUSY_TIMEOUT_MS / 1000.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={self.BUSY_TIMEOUT_MS};")
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
        except sqlite3.DatabaseError:
            pass  # read-only media etc.: keep default journal mode
        return conn

    @contextmanager
    def _cx(self) -> Iterator[sqlite3.Connection]:
        if not self._lock.acquire(timeout=self.LOCK_TIMEOUT_S):
            raise TimeoutError("cache database is busy")
        try:
            if self._conn is None:
                self._conn = self._open()
            yield self._conn
        finally:
            self._lock.release()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def checkpoint(self) -> None:
        """Fold the WAL into the main file (call before committing cache.db)."""
        with self._cx() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    def _init_db(self) -> None:
        with self._cx() as conn:
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS clickhouse_cache (
                        cache_key TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        sql_text TEXT NOT NULL,
                        elapsed_ms REAL NOT NULL,
                        server_ms REAL NOT NULL DEFAULT 0.0,
                        rows_read INTEGER NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS espresso_cache (
                        prompt_hash TEXT PRIMARY KEY,
                        prompt TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        photo INTEGER NOT NULL,
                        svg_file TEXT NOT NULL,
                        png_file TEXT,
                        semantic_json TEXT NOT NULL,
                        latency_ms REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS tavily_cache (
                        cache_key TEXT PRIMARY KEY,
                        query TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    """
                )
                # Seamlessly migrate existing cache.db created before server_ms / rows_read columns existed
                cols = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(clickhouse_cache)").fetchall()
                }
                if "server_ms" not in cols:
                    conn.execute("ALTER TABLE clickhouse_cache ADD COLUMN server_ms REAL NOT NULL DEFAULT 0.0")
                if "rows_read" not in cols:
                    conn.execute("ALTER TABLE clickhouse_cache ADD COLUMN rows_read INTEGER NOT NULL DEFAULT 0")

    # --- ClickHouse cache ---
    def get_clickhouse(self, cache_key: str) -> dict[str, Any] | None:
        t0 = time.monotonic()
        with self._cx() as conn:
            row = conn.execute(
                "SELECT payload_json, sql_text, elapsed_ms, server_ms, rows_read, updated_at "
                "FROM clickhouse_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        cache_read_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return {
            "data": json.loads(row["payload_json"]),
            "sql": row["sql_text"],
            "elapsed_ms": cache_read_ms,
            "network_ms": float(row["elapsed_ms"]),
            "server_ms": float(row["server_ms"] or 0.0),
            "rows_read": int(row["rows_read"] or 0),
            "updated_at": float(row["updated_at"]),
        }

    def set_clickhouse(
        self,
        cache_key: str,
        data: Any,
        sql_text: str,
        elapsed_ms: float,
        server_ms: float = 0.0,
        rows_read: int = 0,
    ) -> None:
        with self._cx() as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO clickhouse_cache (
                        cache_key, payload_json, sql_text, elapsed_ms, server_ms, rows_read, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        sql_text = excluded.sql_text,
                        elapsed_ms = excluded.elapsed_ms,
                        server_ms = excluded.server_ms,
                        rows_read = excluded.rows_read,
                        updated_at = excluded.updated_at
                    """,
                    (
                        cache_key,
                        json.dumps(data, ensure_ascii=False),
                        sql_text,
                        float(elapsed_ms),
                        float(server_ms),
                        int(rows_read),
                        time.time(),
                    ),
                )

    # --- Espresso cache ---
    def get_espresso(self, p_hash: str) -> dict[str, Any] | None:
        with self._cx() as conn:
            row = conn.execute(
                """
                SELECT prompt_hash, prompt, kind, photo, svg_file, png_file, semantic_json, latency_ms, updated_at
                FROM espresso_cache WHERE prompt_hash = ?
                """,
                (p_hash,),
            ).fetchone()
        if not row:
            return None
        return {
            "prompt_hash": row["prompt_hash"],
            "prompt": row["prompt"],
            "kind": row["kind"],
            "photo": bool(row["photo"]),
            "svg_file": row["svg_file"],
            "png_file": row["png_file"],
            "semantic": json.loads(row["semantic_json"]),
            "latency_ms": float(row["latency_ms"]),
            "updated_at": float(row["updated_at"]),
        }

    def set_espresso(
        self,
        p_hash: str,
        prompt: str,
        kind: str,
        photo: bool,
        svg_file: str,
        png_file: str | None,
        semantic: dict[str, Any],
        latency_ms: float,
    ) -> None:
        with self._cx() as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO espresso_cache (
                        prompt_hash, prompt, kind, photo, svg_file, png_file, semantic_json, latency_ms, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(prompt_hash) DO UPDATE SET
                        prompt = excluded.prompt,
                        kind = excluded.kind,
                        photo = excluded.photo,
                        svg_file = excluded.svg_file,
                        png_file = excluded.png_file,
                        semantic_json = excluded.semantic_json,
                        latency_ms = excluded.latency_ms,
                        updated_at = excluded.updated_at
                    """,
                    (
                        p_hash,
                        prompt,
                        kind,
                        int(photo),
                        svg_file,
                        png_file,
                        json.dumps(semantic, ensure_ascii=False),
                        float(latency_ms),
                        time.time(),
                    ),
                )

    # --- Tavily cache ---
    def get_tavily(self, cache_key: str) -> dict[str, Any] | None:
        with self._cx() as conn:
            row = conn.execute(
                "SELECT query, payload_json, updated_at FROM tavily_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        payload = json.loads(row["payload_json"])
        payload["cached_at"] = float(row["updated_at"])
        return payload

    def set_tavily(self, cache_key: str, query: str, payload: dict[str, Any]) -> None:
        with self._cx() as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO tavily_cache (cache_key, query, payload_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        query = excluded.query,
                        payload_json = excluded.payload_json,
                        updated_at = excluded.updated_at
                    """,
                    (cache_key, query, json.dumps(payload, ensure_ascii=False), time.time()),
                )

    def stats(self) -> dict[str, int]:
        with self._cx() as conn:
            ch = conn.execute("SELECT COUNT(*) FROM clickhouse_cache").fetchone()[0]
            es = conn.execute("SELECT COUNT(*) FROM espresso_cache").fetchone()[0]
            tv = conn.execute("SELECT COUNT(*) FROM tavily_cache").fetchone()[0]
        return {"clickhouse_entries": ch, "espresso_entries": es, "tavily_entries": tv}

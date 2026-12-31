"""Lightweight monitoring event store for Muichiro HQ.

Disabled by default (MONITOR_DB_ENABLED=0) to eliminate continuous SQLite
writes, WAL shared memory, and stdout/stderr mirroring overhead on Render's
512 MB free tier. All event helpers become instant zero-cost no-ops unless
explicitly enabled via MONITOR_DB_ENABLED=1.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

MONITOR_DB_ENABLED = os.environ.get("MONITOR_DB_ENABLED", "0").strip().lower() in {
    "1", "true", "yes", "on",
}
MAX_ENTRIES = max(50, min(int(os.environ.get("MONITOR_MAX_ENTRIES", "200")), 5000))
DB_PATH = os.environ.get("MONITOR_DB_PATH", "monitor_logs.sqlite3")
_MAX_MESSAGE_CHARS = 400
_PRUNE_EVERY = 50
_lock = threading.RLock()
_local = threading.local()
_write_count = 0


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def _connect():
    path = Path(DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA synchronous=NORMAL")
    # Cap SQLite page cache to ~1 MB per connection to keep RSS low.
    conn.execute("PRAGMA cache_size=-1024")
    conn.execute("PRAGMA temp_store=FILE")
    return conn


def _get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    conn_path = getattr(_local, "path", None)
    if conn is None or conn_path != DB_PATH:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        conn = _connect()
        _local.conn = conn
        _local.path = DB_PATH
    return conn


def _init_db() -> None:
    if not MONITOR_DB_ENABLED:
        return
    with _lock:
        conn = _get_conn()
        conn.execute("""CREATE TABLE IF NOT EXISTS monitor_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL CHECK(category IN ('music','activity','render')),
            time TEXT NOT NULL,
            level TEXT NOT NULL,
            message TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_monitor_category_id ON monitor_events(category, id DESC)")
        conn.commit()


_init_db()


def _push(category: str, message: str, level: str = "INFO") -> None:
    if not MONITOR_DB_ENABLED:
        return
    global _write_count
    safe_message = str(message)[:_MAX_MESSAGE_CHARS]
    with _lock:
        try:
            conn = _get_conn()
            conn.execute(
                "INSERT INTO monitor_events(category,time,level,message) VALUES(?,?,?,?)",
                (category, _now(), str(level).upper()[:16], safe_message),
            )
            _write_count += 1
            if _write_count >= _PRUNE_EVERY:
                _write_count = 0
                conn.execute(
                    "DELETE FROM monitor_events WHERE id NOT IN (SELECT id FROM monitor_events ORDER BY id DESC LIMIT ?)",
                    (MAX_ENTRIES * 3,),
                )
            conn.commit()
        except Exception:
            pass


def music_event(message: str, level: str = "INFO") -> None:
    if not MONITOR_DB_ENABLED:
        return
    _push("music", message, level)


def activity_event(message: str, level: str = "INFO") -> None:
    if not MONITOR_DB_ENABLED:
        return
    _push("activity", message, level)


def render_event(message: str, level: str = "INFO") -> None:
    if not MONITOR_DB_ENABLED:
        return
    _push("render", message, level)


def snapshot(limit: int = 50) -> dict:
    if not MONITOR_DB_ENABLED:
        return {
            "music": [],
            "activity": [],
            "render": [],
            "counts": {},
            "database": "disabled",
        }
    limit = max(10, min(int(limit), 100))
    with _lock:
        conn = _get_conn()
        result = {}
        for category in ("music", "activity", "render"):
            rows = conn.execute(
                "SELECT time,level,message FROM monitor_events WHERE category=? ORDER BY id DESC LIMIT ?",
                (category, limit),
            ).fetchall()
            result[category] = [dict(row) for row in rows]
        counts = conn.execute(
            "SELECT category,COUNT(*) AS count FROM monitor_events GROUP BY category"
        ).fetchall()
        result["counts"] = {row["category"]: row["count"] for row in counts}
        result["database"] = "sqlite"
        return result


def clear_logs() -> int:
    if not MONITOR_DB_ENABLED:
        return 0
    with _lock:
        conn = _get_conn()
        cur = conn.execute("DELETE FROM monitor_events")
        conn.commit()
        return cur.rowcount


def close_connection() -> None:
    """Close thread-local SQLite handle to free page cache memory."""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        _local.conn = None
        _local.path = None


class _RenderLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.WARNING:
            return
        try:
            render_event(f"{record.name}: {record.getMessage()}", record.levelname)
        except Exception:
            pass


class _TeeStream:
    """Mirror stderr/stdout warnings to SQLite when MONITOR_DB_ENABLED=1."""
    def __init__(self, original, stream_name: str):
        self.original = original
        self.stream_name = stream_name
        self._pending = ""

    def write(self, value):
        result = self.original.write(value)
        if not MONITOR_DB_ENABLED:
            return result
        try:
            parts = (self._pending + str(value)).splitlines(keepends=True)
            self._pending = ""
            for part in parts:
                if part.endswith(("\n", "\r")):
                    line = part.strip()
                    if line:
                        render_event(
                            f"{self.stream_name}: {line}",
                            "INFO" if self.stream_name == "stdout" else "WARNING",
                        )
                else:
                    self._pending = (self._pending + part)[:_MAX_MESSAGE_CHARS]
        except Exception:
            pass
        return result

    def flush(self):
        return self.original.flush()

    def isatty(self):
        return getattr(self.original, "isatty", lambda: False)()

    def fileno(self):
        return self.original.fileno()

    @property
    def encoding(self):
        return getattr(self.original, "encoding", "utf-8")


def install_render_capture() -> None:
    if not MONITOR_DB_ENABLED:
        return
    if not isinstance(sys.stderr, _TeeStream):
        sys.stderr = _TeeStream(sys.stderr, "stderr")
    root = logging.getLogger()
    if not any(isinstance(handler, _RenderLogHandler) for handler in root.handlers):
        root.addHandler(_RenderLogHandler())
    activity_event(f"Monitoring capture started; SQLite database: {DB_PATH}")


def describe_update(update) -> str | None:
    """Summarize Telegram activity without storing arbitrary message contents."""
    if not MONITOR_DB_ENABLED:
        return None
    user = getattr(update, "effective_user", None)
    chat = getattr(update, "effective_chat", None)
    message = getattr(update, "effective_message", None)
    if not any((user, chat, message)):
        return None
    who = (getattr(user, "full_name", None) or "Unknown user") if user else "Unknown user"
    username = f" (@{user.username})" if user and getattr(user, "username", None) else ""
    user_id = getattr(user, "id", "?") if user else "?"
    chat_id = getattr(chat, "id", "?") if chat else "?"
    chat_name = (getattr(chat, "title", None) or getattr(chat, "full_name", None) or "Private chat") if chat else "Unknown chat"
    chat_type = getattr(chat, "type", "unknown") if chat else "unknown"
    text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    command = text.strip().split(maxsplit=1)[0] if text.strip().startswith("/") else None
    if getattr(update, "inline_query", None):
        action = "inline query"
    elif getattr(update, "chosen_inline_result", None):
        action = "chosen inline result"
    elif getattr(update, "callback_query", None):
        action = "pressed an inline control"
    elif command:
        action = f"command {command[:60]}"
    elif getattr(message, "voice", None) or getattr(message, "audio", None) or getattr(message, "video", None) or getattr(message, "document", None):
        action = "sent media/file"
    else:
        action = "message"
    return f"{action} · user={who}{username} [{user_id}] · chat={chat_name} ({chat_type}, {chat_id})"

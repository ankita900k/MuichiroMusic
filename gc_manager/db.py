"""RAM-optimized PostgreSQL storage and bounded caches for Muichiro GC Manager."""
from __future__ import annotations

import copy
import json
import logging
import time
from typing import Any

from core.database import cursor, db
from core.ram_manager import BoundedTTLCache

log = logging.getLogger("muichiro.gc.db")

# Strictly bounded caches tuned for Render's 512 MB free tier.
_settings_cache = BoundedTTLCache(max_size=128, ttl_seconds=180)
_filters_cache = BoundedTTLCache(max_size=64, ttl_seconds=180)
_blocklist_cache = BoundedTTLCache(max_size=64, ttl_seconds=180)
_allowlist_cache = BoundedTTLCache(max_size=64, ttl_seconds=180)
_approvals_cache = BoundedTTLCache(max_size=128, ttl_seconds=180)
_admin_cache = BoundedTTLCache(max_size=128, ttl_seconds=300)

_tables_ready = False

DEFAULT_SETTINGS: dict[str, Any] = {
    "lang": "en",
    # Anti-raid
    "antiraid": False,
    "antiraid_until": 0,
    "raidmode": "kick",          # kick | ban | mute | tban | tmute
    "raidtime": 21600,           # 6h default raid duration
    "raidactiontime": 3600,      # 1h mute/tban duration
    "autoantiraid": False,
    "autoantiraid_threshold": 15,
    # Federation
    "fed_id": None,
    "quietfed": False,
    # Locks
    "locks": {},                 # {lock_type: True}
    "lockwarns": False,
    # Blocklist
    "blocklistmode": "delete",   # nothing | delete | warn | mute | kick | ban | tmute | tban
    "blocklistdelete": True,
    "blocklistreason": "Message matched a blocklisted word.",
    # Anti-flood
    "flood_limit": 0,            # 0 = off
    "flood_clear": True,
    "flood_mode": "mute",        # ban | kick | mute | tban | tmute
    "flood_action_time": 600,
    "flood_timer_count": 0,      # timed flood (X msgs in Y secs)
    "flood_timer_secs": 0,
    # Greetings & Captcha (default welcome uses Muichiro Pillow card!)
    "welcome_enabled": True,
    "goodbye_enabled": False,
    "goodbye_text": None,
    "goodbye_file_id": None,
    "goodbye_media_type": "text",
    "cleanwelcome": False,
    "last_welcome_msg_id": None,
    "captcha_enabled": False,
    "captcha_mode": "button",    # button | math | text
    "captcha_time": 120,
    "captcha_mute_time": 0,
    "captcha_kick": False,
    "captcha_kick_time": 300,
    "captcha_text": None,
    "captcha_rules": False,
    # Reports & Logs
    "reports": True,
    "antichannelpin": False,
    "cleanlinked": False,
    "log_channel": None,
    "log_enabled": True,
    # Service / Command / Bot cleaning
    "cleanservice": False,
    "cleancommand": [],          # list of categories: all, admin, user, other
    "bottobot": False,
    "bottobotskipreview": False,
    # Notes / Rules
    "privatenotes": False,
    "rules": None,
    "rules_button": "Read Rules",
    "privaterules": False,
    # Admin / UX
    "legacyadmin": False,
    "anonadmin": True,
    "adminerror": True,
    "silentactions": False,
    "actiontopic": None,
    # Warnings
    "warnmode": "ban",           # ban | kick | mute | tban | tmute
    "warnlimit": 3,
    "warntime": 0,               # 0 = never expire (seconds otherwise)
    # Disable commands
    "disabled_cmds": [],
    "disabledel": False,
    "disableadmin": False,
}


def clear_caches() -> None:
    """Clear all GC manager caches (called by RAM watchdog on pressure)."""
    _settings_cache.clear()
    _filters_cache.clear()
    _blocklist_cache.clear()
    _allowlist_cache.clear()
    _approvals_cache.clear()
    _admin_cache.clear()


def _rollback() -> None:
    try:
        db.rollback()
    except Exception:
        pass


def ensure_gc_tables() -> None:
    """Create compact indexed PostgreSQL tables for GC management (idempotent)."""
    global _tables_ready
    if _tables_ready:
        return
    statements = [
        """
        CREATE TABLE IF NOT EXISTS gc_chat_settings (
            chat_id BIGINT PRIMARY KEY,
            settings TEXT NOT NULL DEFAULT '{}',
            updated_at DOUBLE PRECISION NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_warns (
            id BIGSERIAL PRIMARY KEY,
            chat_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            reason TEXT,
            by_user BIGINT,
            created_at DOUBLE PRECISION NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL DEFAULT 0
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_gc_warns_chat_user ON gc_warns(chat_id, user_id)",
        """
        CREATE TABLE IF NOT EXISTS gc_filters (
            chat_id BIGINT NOT NULL,
            keyword TEXT NOT NULL,
            reply_text TEXT,
            file_id TEXT,
            media_type TEXT NOT NULL DEFAULT 'text',
            buttons TEXT,
            PRIMARY KEY (chat_id, keyword)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_notes (
            chat_id BIGINT NOT NULL,
            name TEXT NOT NULL,
            content TEXT,
            file_id TEXT,
            media_type TEXT NOT NULL DEFAULT 'text',
            buttons TEXT,
            is_private BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (chat_id, name)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_blocklist (
            chat_id BIGINT NOT NULL,
            trigger TEXT NOT NULL,
            reason TEXT,
            PRIMARY KEY (chat_id, trigger)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_allowlist (
            chat_id BIGINT NOT NULL,
            trigger TEXT NOT NULL,
            PRIMARY KEY (chat_id, trigger)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_approvals (
            chat_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            approved_by BIGINT,
            created_at DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (chat_id, user_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_feds (
            fed_id TEXT PRIMARY KEY,
            fed_name TEXT NOT NULL,
            owner_id BIGINT NOT NULL,
            admins_json TEXT NOT NULL DEFAULT '[]',
            log_channel BIGINT,
            created_at DOUBLE PRECISION NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_fed_bans (
            fed_id TEXT NOT NULL,
            user_id BIGINT NOT NULL,
            reason TEXT,
            by_user BIGINT,
            created_at DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (fed_id, user_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS gc_pending_captcha (
            chat_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            answer TEXT NOT NULL,
            msg_id BIGINT,
            expires_at DOUBLE PRECISION NOT NULL,
            mode TEXT NOT NULL DEFAULT 'button',
            PRIMARY KEY (chat_id, user_id)
        )
        """,
    ]
    try:
        for stmt in statements:
            cursor.execute(stmt)
        db.commit()
        _tables_ready = True
        log.info("GC Manager PostgreSQL tables ready.")
    except Exception as exc:
        _rollback()
        log.warning("ensure_gc_tables failed: %s", exc)


# ── Chat Settings (single JSON row per chat, cached) ───────────────────────

def get_settings(chat_id: int) -> dict[str, Any]:
    cid = int(chat_id)
    cached = _settings_cache.get(str(cid))
    if cached is not None:
        return copy.deepcopy(cached)
    ensure_gc_tables()
    merged = copy.deepcopy(DEFAULT_SETTINGS)
    try:
        cursor.execute("SELECT settings FROM gc_chat_settings WHERE chat_id = %s", (cid,))
        row = cursor.fetchone()
        if row and row[0]:
            data = json.loads(row[0])
            if isinstance(data, dict):
                for k, v in data.items():
                    if k in merged:
                        merged[k] = v
    except Exception as exc:
        _rollback()
        log.debug("get_settings(%s) failed: %s", cid, exc)
    _settings_cache.set(str(cid), merged)
    return copy.deepcopy(merged)


def save_settings(chat_id: int, settings: dict[str, Any]) -> None:
    cid = int(chat_id)
    ensure_gc_tables()
    payload = {k: settings.get(k, DEFAULT_SETTINGS[k]) for k in DEFAULT_SETTINGS}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    try:
        cursor.execute(
            """
            INSERT INTO gc_chat_settings (chat_id, settings, updated_at)
            VALUES (%s, %s, %s)
            ON CONFLICT (chat_id) DO UPDATE
            SET settings = EXCLUDED.settings, updated_at = EXCLUDED.updated_at
            """,
            (cid, encoded, time.time()),
        )
        db.commit()
        _settings_cache.set(str(cid), copy.deepcopy(payload))
    except Exception as exc:
        _rollback()
        log.warning("save_settings(%s) failed: %s", cid, exc)
        raise


def update_settings(chat_id: int, **updates: Any) -> dict[str, Any]:
    cfg = get_settings(chat_id)
    cfg.update(updates)
    save_settings(chat_id, cfg)
    return cfg


def reset_chat_all(chat_id: int) -> None:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        for table in (
            "gc_chat_settings",
            "gc_warns",
            "gc_filters",
            "gc_notes",
            "gc_blocklist",
            "gc_allowlist",
            "gc_approvals",
            "gc_pending_captcha",
        ):
            cursor.execute(f"DELETE FROM {table} WHERE chat_id = %s", (cid,))
        db.commit()
    except Exception:
        _rollback()
        raise
    _settings_cache.set(str(cid), copy.deepcopy(DEFAULT_SETTINGS))
    _filters_cache.set(str(cid), [])
    _blocklist_cache.set(str(cid), [])
    _allowlist_cache.set(str(cid), set())
    _approvals_cache.set(str(cid), set())


# ── Admin Cache ────────────────────────────────────────────────────────────

def get_cached_admins(chat_id: int) -> set[int] | None:
    return _admin_cache.get(str(int(chat_id)))


def set_cached_admins(chat_id: int, admin_ids: set[int]) -> None:
    _admin_cache.set(str(int(chat_id)), set(admin_ids))


def invalidate_admin_cache(chat_id: int) -> None:
    _admin_cache._data.pop(str(int(chat_id)), None)


# ── Approvals ──────────────────────────────────────────────────────────────

def get_approvals(chat_id: int) -> set[int]:
    cid = int(chat_id)
    cached = _approvals_cache.get(str(cid))
    if cached is not None:
        return set(cached)
    ensure_gc_tables()
    ids: set[int] = set()
    try:
        cursor.execute("SELECT user_id FROM gc_approvals WHERE chat_id = %s", (cid,))
        ids = {int(r[0]) for r in cursor.fetchall()}
    except Exception:
        _rollback()
    _approvals_cache.set(str(cid), set(ids))
    return ids


def set_approval(chat_id: int, user_id: int, approved: bool, by_user: int = 0) -> None:
    cid, uid = int(chat_id), int(user_id)
    ensure_gc_tables()
    try:
        if approved:
            cursor.execute(
                """
                INSERT INTO gc_approvals (chat_id, user_id, approved_by, created_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (chat_id, user_id) DO NOTHING
                """,
                (cid, uid, int(by_user), time.time()),
            )
        else:
            cursor.execute("DELETE FROM gc_approvals WHERE chat_id = %s AND user_id = %s", (cid, uid))
        db.commit()
        ids = get_approvals(cid)
        if approved:
            ids.add(uid)
        else:
            ids.discard(uid)
        _approvals_cache.set(str(cid), ids)
    except Exception:
        _rollback()
        raise


def clear_approvals(chat_id: int) -> int:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute("DELETE FROM gc_approvals WHERE chat_id = %s", (cid,))
        count = cursor.rowcount
        db.commit()
        _approvals_cache.set(str(cid), set())
        return max(0, count)
    except Exception:
        _rollback()
        raise


# ── Blocklist & Allowlist ──────────────────────────────────────────────────

def get_blocklist(chat_id: int) -> list[tuple[str, str | None]]:
    cid = int(chat_id)
    cached = _blocklist_cache.get(str(cid))
    if cached is not None:
        return list(cached)
    ensure_gc_tables()
    rows: list[tuple[str, str | None]] = []
    try:
        cursor.execute(
            "SELECT trigger, reason FROM gc_blocklist WHERE chat_id = %s ORDER BY trigger ASC",
            (cid,),
        )
        rows = [(str(r[0]), r[1]) for r in cursor.fetchall()]
    except Exception:
        _rollback()
    _blocklist_cache.set(str(cid), rows)
    return list(rows)


def add_blocklist(chat_id: int, trigger: str, reason: str | None = None) -> None:
    cid = int(chat_id)
    trig = trigger.strip().lower()
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            INSERT INTO gc_blocklist (chat_id, trigger, reason)
            VALUES (%s, %s, %s)
            ON CONFLICT (chat_id, trigger) DO UPDATE SET reason = EXCLUDED.reason
            """,
            (cid, trig, reason),
        )
        db.commit()
        _blocklist_cache._data.pop(str(cid), None)
    except Exception:
        _rollback()
        raise


def remove_blocklist(chat_id: int, trigger: str) -> bool:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            "DELETE FROM gc_blocklist WHERE chat_id = %s AND trigger = %s",
            (cid, trigger.strip().lower()),
        )
        deleted = cursor.rowcount > 0
        db.commit()
        _blocklist_cache._data.pop(str(cid), None)
        return deleted
    except Exception:
        _rollback()
        raise


def clear_blocklist(chat_id: int) -> int:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute("DELETE FROM gc_blocklist WHERE chat_id = %s", (cid,))
        count = cursor.rowcount
        db.commit()
        _blocklist_cache.set(str(cid), [])
        return max(0, count)
    except Exception:
        _rollback()
        raise


def get_allowlist(chat_id: int) -> set[str]:
    cid = int(chat_id)
    cached = _allowlist_cache.get(str(cid))
    if cached is not None:
        return set(cached)
    ensure_gc_tables()
    items: set[str] = set()
    try:
        cursor.execute("SELECT trigger FROM gc_allowlist WHERE chat_id = %s", (cid,))
        items = {str(r[0]).lower() for r in cursor.fetchall()}
    except Exception:
        _rollback()
    _allowlist_cache.set(str(cid), items)
    return set(items)


def add_allowlist(chat_id: int, trigger: str) -> None:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            INSERT INTO gc_allowlist (chat_id, trigger) VALUES (%s, %s)
            ON CONFLICT (chat_id, trigger) DO NOTHING
            """,
            (cid, trigger.strip().lower()),
        )
        db.commit()
        _allowlist_cache._data.pop(str(cid), None)
    except Exception:
        _rollback()
        raise


def remove_allowlist(chat_id: int, trigger: str) -> bool:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            "DELETE FROM gc_allowlist WHERE chat_id = %s AND trigger = %s",
            (cid, trigger.strip().lower()),
        )
        deleted = cursor.rowcount > 0
        db.commit()
        _allowlist_cache._data.pop(str(cid), None)
        return deleted
    except Exception:
        _rollback()
        raise


# ── Filters ────────────────────────────────────────────────────────────────

def get_filters(chat_id: int) -> list[dict[str, Any]]:
    cid = int(chat_id)
    cached = _filters_cache.get(str(cid))
    if cached is not None:
        return list(cached)
    ensure_gc_tables()
    items: list[dict[str, Any]] = []
    try:
        cursor.execute(
            """
            SELECT keyword, reply_text, file_id, media_type, buttons
            FROM gc_filters WHERE chat_id = %s ORDER BY keyword ASC
            """,
            (cid,),
        )
        for kw, text, fid, mtype, btns in cursor.fetchall():
            items.append(
                {
                    "keyword": str(kw),
                    "reply_text": text,
                    "file_id": fid,
                    "media_type": mtype or "text",
                    "buttons": json.loads(btns) if btns else [],
                }
            )
    except Exception:
        _rollback()
    _filters_cache.set(str(cid), items)
    return list(items)


def set_filter(
    chat_id: int,
    keyword: str,
    reply_text: str | None = None,
    file_id: str | None = None,
    media_type: str = "text",
    buttons: list[Any] | None = None,
) -> None:
    cid = int(chat_id)
    kw = keyword.strip().lower()
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            INSERT INTO gc_filters (chat_id, keyword, reply_text, file_id, media_type, buttons)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (chat_id, keyword) DO UPDATE SET
                reply_text = EXCLUDED.reply_text,
                file_id = EXCLUDED.file_id,
                media_type = EXCLUDED.media_type,
                buttons = EXCLUDED.buttons
            """,
            (cid, kw, reply_text, file_id, media_type, json.dumps(buttons or [])),
        )
        db.commit()
        _filters_cache._data.pop(str(cid), None)
    except Exception:
        _rollback()
        raise


def delete_filter(chat_id: int, keyword: str) -> bool:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            "DELETE FROM gc_filters WHERE chat_id = %s AND keyword = %s",
            (cid, keyword.strip().lower()),
        )
        deleted = cursor.rowcount > 0
        db.commit()
        _filters_cache._data.pop(str(cid), None)
        return deleted
    except Exception:
        _rollback()
        raise


def clear_filters(chat_id: int) -> int:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute("DELETE FROM gc_filters WHERE chat_id = %s", (cid,))
        count = cursor.rowcount
        db.commit()
        _filters_cache.set(str(cid), [])
        return max(0, count)
    except Exception:
        _rollback()
        raise


# ── Notes ──────────────────────────────────────────────────────────────────

def get_note(chat_id: int, name: str) -> dict[str, Any] | None:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            SELECT name, content, file_id, media_type, buttons, is_private
            FROM gc_notes WHERE chat_id = %s AND name = %s
            """,
            (cid, name.strip().lower()),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return {
            "name": str(row[0]),
            "content": row[1],
            "file_id": row[2],
            "media_type": row[3] or "text",
            "buttons": json.loads(row[4]) if row[4] else [],
            "is_private": bool(row[5]),
        }
    except Exception:
        _rollback()
        return None


def list_notes(chat_id: int) -> list[str]:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute("SELECT name FROM gc_notes WHERE chat_id = %s ORDER BY name ASC", (cid,))
        return [str(r[0]) for r in cursor.fetchall()]
    except Exception:
        _rollback()
        return []


def save_note(
    chat_id: int,
    name: str,
    content: str | None = None,
    file_id: str | None = None,
    media_type: str = "text",
    buttons: list[Any] | None = None,
    is_private: bool = False,
) -> None:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            INSERT INTO gc_notes (chat_id, name, content, file_id, media_type, buttons, is_private)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (chat_id, name) DO UPDATE SET
                content = EXCLUDED.content,
                file_id = EXCLUDED.file_id,
                media_type = EXCLUDED.media_type,
                buttons = EXCLUDED.buttons,
                is_private = EXCLUDED.is_private
            """,
            (cid, name.strip().lower(), content, file_id, media_type, json.dumps(buttons or []), bool(is_private)),
        )
        db.commit()
    except Exception:
        _rollback()
        raise


def delete_note(chat_id: int, name: str) -> bool:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            "DELETE FROM gc_notes WHERE chat_id = %s AND name = %s",
            (cid, name.strip().lower()),
        )
        deleted = cursor.rowcount > 0
        db.commit()
        return deleted
    except Exception:
        _rollback()
        raise


def clear_notes(chat_id: int) -> int:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute("DELETE FROM gc_notes WHERE chat_id = %s", (cid,))
        count = cursor.rowcount
        db.commit()
        return max(0, count)
    except Exception:
        _rollback()
        raise


# ── Warnings ───────────────────────────────────────────────────────────────

def _prune_expired_warns(chat_id: int, user_id: int | None = None) -> None:
    now = time.time()
    if user_id is None:
        cursor.execute(
            "DELETE FROM gc_warns WHERE chat_id = %s AND expires_at > 0 AND expires_at <= %s",
            (int(chat_id), now),
        )
    else:
        cursor.execute(
            "DELETE FROM gc_warns WHERE chat_id = %s AND user_id = %s AND expires_at > 0 AND expires_at <= %s",
            (int(chat_id), int(user_id), now),
        )


def add_warn(chat_id: int, user_id: int, reason: str, by_user: int, warntime: int = 0) -> int:
    cid, uid = int(chat_id), int(user_id)
    ensure_gc_tables()
    now = time.time()
    expires = now + warntime if warntime > 0 else 0
    try:
        _prune_expired_warns(cid, uid)
        cursor.execute(
            """
            INSERT INTO gc_warns (chat_id, user_id, reason, by_user, created_at, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (cid, uid, (reason or "")[:300], int(by_user), now, expires),
        )
        cursor.execute("SELECT COUNT(*) FROM gc_warns WHERE chat_id = %s AND user_id = %s", (cid, uid))
        count = int(cursor.fetchone()[0])
        db.commit()
        return count
    except Exception:
        _rollback()
        raise


def get_warns(chat_id: int, user_id: int) -> list[tuple[int, str, int, float]]:
    cid, uid = int(chat_id), int(user_id)
    ensure_gc_tables()
    try:
        _prune_expired_warns(cid, uid)
        db.commit()
        cursor.execute(
            """
            SELECT id, COALESCE(reason, ''), COALESCE(by_user, 0), created_at
            FROM gc_warns WHERE chat_id = %s AND user_id = %s ORDER BY id ASC
            """,
            (cid, uid),
        )
        return [(int(r[0]), str(r[1]), int(r[2]), float(r[3])) for r in cursor.fetchall()]
    except Exception:
        _rollback()
        return []


def remove_last_warn(chat_id: int, user_id: int) -> bool:
    cid, uid = int(chat_id), int(user_id)
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            DELETE FROM gc_warns WHERE id = (
                SELECT id FROM gc_warns WHERE chat_id = %s AND user_id = %s
                ORDER BY id DESC LIMIT 1
            )
            """,
            (cid, uid),
        )
        deleted = cursor.rowcount > 0
        db.commit()
        return deleted
    except Exception:
        _rollback()
        raise


def reset_user_warns(chat_id: int, user_id: int) -> int:
    cid, uid = int(chat_id), int(user_id)
    ensure_gc_tables()
    try:
        cursor.execute("DELETE FROM gc_warns WHERE chat_id = %s AND user_id = %s", (cid, uid))
        count = cursor.rowcount
        db.commit()
        return max(0, count)
    except Exception:
        _rollback()
        raise


def reset_all_warns(chat_id: int) -> int:
    cid = int(chat_id)
    ensure_gc_tables()
    try:
        cursor.execute("DELETE FROM gc_warns WHERE chat_id = %s", (cid,))
        count = cursor.rowcount
        db.commit()
        return max(0, count)
    except Exception:
        _rollback()
        raise


# ── Federations ────────────────────────────────────────────────────────────

def create_fed(fed_id: str, fed_name: str, owner_id: int) -> None:
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            INSERT INTO gc_feds (fed_id, fed_name, owner_id, admins_json, created_at)
            VALUES (%s, %s, %s, '[]', %s)
            """,
            (fed_id, fed_name[:120], int(owner_id), time.time()),
        )
        db.commit()
    except Exception:
        _rollback()
        raise


def get_fed(fed_id: str) -> dict[str, Any] | None:
    ensure_gc_tables()
    try:
        cursor.execute(
            "SELECT fed_id, fed_name, owner_id, admins_json, log_channel FROM gc_feds WHERE fed_id = %s",
            (fed_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return {
            "fed_id": str(row[0]),
            "fed_name": str(row[1]),
            "owner_id": int(row[2]),
            "admins": [int(x) for x in json.loads(row[3] or "[]")],
            "log_channel": int(row[4]) if row[4] is not None else None,
        }
    except Exception:
        _rollback()
        return None


def delete_fed(fed_id: str) -> bool:
    ensure_gc_tables()
    try:
        cursor.execute("DELETE FROM gc_fed_bans WHERE fed_id = %s", (fed_id,))
        cursor.execute("DELETE FROM gc_feds WHERE fed_id = %s", (fed_id,))
        deleted = cursor.rowcount > 0
        db.commit()
        return deleted
    except Exception:
        _rollback()
        raise


def set_fed_admins(fed_id: str, admins: list[int]) -> None:
    ensure_gc_tables()
    try:
        cursor.execute(
            "UPDATE gc_feds SET admins_json = %s WHERE fed_id = %s",
            (json.dumps(sorted({int(x) for x in admins})), fed_id),
        )
        db.commit()
    except Exception:
        _rollback()
        raise


def fban_user(fed_id: str, user_id: int, reason: str, by_user: int) -> None:
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            INSERT INTO gc_fed_bans (fed_id, user_id, reason, by_user, created_at)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (fed_id, user_id) DO UPDATE SET
                reason = EXCLUDED.reason,
                by_user = EXCLUDED.by_user,
                created_at = EXCLUDED.created_at
            """,
            (fed_id, int(user_id), (reason or "No reason")[:300], int(by_user), time.time()),
        )
        db.commit()
    except Exception:
        _rollback()
        raise


def unfban_user(fed_id: str, user_id: int) -> bool:
    ensure_gc_tables()
    try:
        cursor.execute(
            "DELETE FROM gc_fed_bans WHERE fed_id = %s AND user_id = %s",
            (fed_id, int(user_id)),
        )
        deleted = cursor.rowcount > 0
        db.commit()
        return deleted
    except Exception:
        _rollback()
        raise


def get_fban(fed_id: str, user_id: int) -> dict[str, Any] | None:
    ensure_gc_tables()
    try:
        cursor.execute(
            "SELECT reason, by_user, created_at FROM gc_fed_bans WHERE fed_id = %s AND user_id = %s",
            (fed_id, int(user_id)),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return {"reason": str(row[0] or ""), "by_user": int(row[1] or 0), "created_at": float(row[2] or 0)}
    except Exception:
        _rollback()
        return None


# ── Pending Captcha ────────────────────────────────────────────────────────

def set_pending_captcha(chat_id: int, user_id: int, answer: str, msg_id: int | None, expires_at: float, mode: str) -> None:
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            INSERT INTO gc_pending_captcha (chat_id, user_id, answer, msg_id, expires_at, mode)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (chat_id, user_id) DO UPDATE SET
                answer = EXCLUDED.answer,
                msg_id = EXCLUDED.msg_id,
                expires_at = EXCLUDED.expires_at,
                mode = EXCLUDED.mode
            """,
            (int(chat_id), int(user_id), str(answer), msg_id, float(expires_at), mode),
        )
        db.commit()
    except Exception:
        _rollback()


def get_pending_captcha(chat_id: int, user_id: int) -> dict[str, Any] | None:
    ensure_gc_tables()
    try:
        cursor.execute(
            """
            SELECT answer, msg_id, expires_at, mode
            FROM gc_pending_captcha WHERE chat_id = %s AND user_id = %s
            """,
            (int(chat_id), int(user_id)),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return {"answer": str(row[0]), "msg_id": row[1], "expires_at": float(row[2]), "mode": str(row[3])}
    except Exception:
        _rollback()
        return None


def pop_pending_captcha(chat_id: int, user_id: int) -> dict[str, Any] | None:
    item = get_pending_captcha(chat_id, user_id)
    try:
        cursor.execute(
            "DELETE FROM gc_pending_captcha WHERE chat_id = %s AND user_id = %s",
            (int(chat_id), int(user_id)),
        )
        db.commit()
    except Exception:
        _rollback()
    return item


def prune_expired_warns(now: float | None = None) -> int:
    ensure_gc_tables()
    ts = time.time() if now is None else now
    try:
        cursor.execute("DELETE FROM gc_warns WHERE expires_at > 0 AND expires_at <= %s", (ts,))
        count = cursor.rowcount
        db.commit()
        return max(0, count)
    except Exception:
        _rollback()
        return 0


def prune_expired_captchas(now: float | None = None) -> int:
    ensure_gc_tables()
    ts = time.time() if now is None else now
    try:
        cursor.execute("DELETE FROM gc_pending_captcha WHERE expires_at <= %s", (ts,))
        count = cursor.rowcount
        db.commit()
        return max(0, count)
    except Exception:
        _rollback()
        return 0

"""Persistent owner-configurable runtime settings with a short TTL cache."""
from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger("muichiro.settings")

_CACHE_TTL_SECONDS = 20.0
_cache: dict[str, tuple[float, Any]] = {}

DEFAULTS: dict[str, bool] = {
    "maintenance_mode": False,
    "command_reactions": True,
    "chat_reactions": True,
    "autoplay_default": False,
}


def _parse_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on", "enabled"}:
        return True
    if raw in {"0", "false", "no", "off", "disabled"}:
        return False
    return default


def get_setting(key: str, default: bool | None = None) -> bool:
    """Fetch a boolean runtime setting from PostgreSQL with bounded caching."""
    fallback = DEFAULTS.get(key, False) if default is None else default
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and now < cached[0]:
        return bool(cached[1])

    try:
        from core.database import cursor

        cursor.execute(
            "SELECT value FROM bot_runtime_settings WHERE key = %s",
            (key,),
        )
        row = cursor.fetchone()
        value = _parse_bool(row[0], fallback) if row else fallback
    except Exception as exc:
        log.debug("Runtime setting lookup failed for %s: %s", key, type(exc).__name__)
        value = fallback

    _cache[key] = (now + _CACHE_TTL_SECONDS, value)
    return value


def set_setting(key: str, value: bool) -> bool:
    """Persist a boolean runtime setting in PostgreSQL and refresh cache."""
    clean_value = bool(value)
    from core.database import cursor, db

    try:
        cursor.execute(
            """
            INSERT INTO bot_runtime_settings (key, value, updated_at)
            VALUES (%s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (key) DO UPDATE
            SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP
            """,
            (key, "true" if clean_value else "false"),
        )
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        raise

    _cache[key] = (time.monotonic() + _CACHE_TTL_SECONDS, clean_value)
    return clean_value


def toggle_setting(key: str) -> bool:
    """Flip a boolean runtime setting and return its new state."""
    return set_setting(key, not get_setting(key))


def get_all_settings() -> dict[str, bool]:
    return {key: get_setting(key, default) for key, default in DEFAULTS.items()}


def clear_settings_cache() -> None:
    _cache.clear()

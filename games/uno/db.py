"""PostgreSQL-backed UNO settings and stats using Muichiro's core database.

Lazily imports `core.database` so pure game logic stays importable without a
live database connection, and degrades gracefully to in-memory state if the
database is temporarily unavailable.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import asdict, dataclass
from typing import Any

from games.uno.cards import DEFAULT_THEME, resolve_theme_name

log = logging.getLogger("muichiro.uno.db")

_db_lock = threading.RLock()
_tables_ready = False

_mem_chats: dict[int, dict[str, Any]] = {}
_mem_users: dict[int, dict[str, Any]] = {}

_ALLOWED_CHAT_FIELDS = {
    "theme",
    "bluff",
    "seven_zero",
    "one_win",
    "say_uno",
    "auto_pin",
    "stack_draw",
    "draw_one",
}


@dataclass
class ChatSettings:
    chat_id: int
    theme: str = DEFAULT_THEME
    bluff: bool = True
    seven_zero: bool = False
    one_win: bool = False
    say_uno: bool = False
    auto_pin: bool = False
    stack_draw: bool = True
    draw_one: bool = True


@dataclass
class UserStats:
    user_id: int
    track_stats: bool = True
    wins: int = 0
    matches: int = 0
    cards_played: int = 0


def _get_db():
    from core.database import cursor, db

    return cursor, db


def _ensure_tables() -> bool:
    global _tables_ready
    if _tables_ready:
        return True
    try:
        with _db_lock:
            if _tables_ready:
                return True
            cursor, db = _get_db()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS uno_chat_settings(
                    chat_id BIGINT PRIMARY KEY,
                    theme TEXT NOT NULL DEFAULT 'classic',
                    bluff BOOLEAN NOT NULL DEFAULT TRUE,
                    seven_zero BOOLEAN NOT NULL DEFAULT FALSE,
                    one_win BOOLEAN NOT NULL DEFAULT FALSE,
                    say_uno BOOLEAN NOT NULL DEFAULT FALSE,
                    auto_pin BOOLEAN NOT NULL DEFAULT FALSE,
                    stack_draw BOOLEAN NOT NULL DEFAULT TRUE,
                    draw_one BOOLEAN NOT NULL DEFAULT TRUE
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS uno_user_stats(
                    user_id BIGINT PRIMARY KEY,
                    track_stats BOOLEAN NOT NULL DEFAULT TRUE,
                    wins INTEGER NOT NULL DEFAULT 0,
                    matches INTEGER NOT NULL DEFAULT 0,
                    cards_played INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            db.commit()
            _tables_ready = True
            return True
    except Exception as exc:
        log.warning("UNO DB unavailable; using in-memory fallback: %s", exc)
        try:
            _, db = _get_db()
            db.rollback()
        except Exception:
            pass
        return False


def get_chat_settings(chat_id: int) -> ChatSettings:
    """Fetch per-group UNO settings, creating defaults if missing."""
    chat_id = int(chat_id)
    if _ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    SELECT theme, bluff, seven_zero, one_win, say_uno,
                           auto_pin, stack_draw, draw_one
                    FROM uno_chat_settings
                    WHERE chat_id = %s
                    """,
                    (chat_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    cursor.execute(
                        """
                        INSERT INTO uno_chat_settings (chat_id)
                        VALUES (%s)
                        ON CONFLICT (chat_id) DO NOTHING
                        """,
                        (chat_id,),
                    )
                    db.commit()
                    settings = ChatSettings(chat_id=chat_id)
                else:
                    settings = ChatSettings(
                        chat_id=chat_id,
                        theme=resolve_theme_name(row[0]),
                        bluff=bool(row[1]),
                        seven_zero=bool(row[2]),
                        one_win=bool(row[3]),
                        say_uno=bool(row[4]),
                        auto_pin=bool(row[5]),
                        stack_draw=bool(row[6]),
                        draw_one=bool(row[7]),
                    )
                _mem_chats[chat_id] = asdict(settings)
                return settings
        except Exception as exc:
            log.warning("Failed to read uno_chat_settings(%s): %s", chat_id, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    cached = _mem_chats.get(chat_id)
    if cached:
        return ChatSettings(**cached)
    settings = ChatSettings(chat_id=chat_id)
    _mem_chats[chat_id] = asdict(settings)
    return settings


def update_chat_setting(chat_id: int, field: str, value: Any) -> ChatSettings:
    """Update a single whitelisted setting for a group."""
    if field not in _ALLOWED_CHAT_FIELDS:
        raise ValueError(f"Unsupported UNO chat setting: {field}")

    chat_id = int(chat_id)
    if field == "theme":
        value = resolve_theme_name(str(value))
    else:
        value = bool(value)

    current = get_chat_settings(chat_id)
    setattr(current, field, value)
    _mem_chats[chat_id] = asdict(current)

    if _ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    f"""
                    INSERT INTO uno_chat_settings (chat_id, {field})
                    VALUES (%s, %s)
                    ON CONFLICT (chat_id) DO UPDATE SET {field} = EXCLUDED.{field}
                    """,
                    (chat_id, value),
                )
                db.commit()
        except Exception as exc:
            log.warning("Failed to update uno_chat_settings(%s.%s): %s", chat_id, field, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    return current


def get_user_stats(user_id: int) -> UserStats:
    user_id = int(user_id)
    if _ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    SELECT track_stats, wins, matches, cards_played
                    FROM uno_user_stats
                    WHERE user_id = %s
                    """,
                    (user_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    cursor.execute(
                        """
                        INSERT INTO uno_user_stats (user_id)
                        VALUES (%s)
                        ON CONFLICT (user_id) DO NOTHING
                        """,
                        (user_id,),
                    )
                    db.commit()
                    stats = UserStats(user_id=user_id)
                else:
                    stats = UserStats(
                        user_id=user_id,
                        track_stats=bool(row[0]),
                        wins=int(row[1]),
                        matches=int(row[2]),
                        cards_played=int(row[3]),
                    )
                _mem_users[user_id] = asdict(stats)
                return stats
        except Exception as exc:
            log.warning("Failed to read uno_user_stats(%s): %s", user_id, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    cached = _mem_users.get(user_id)
    if cached:
        return UserStats(**cached)
    stats = UserStats(user_id=user_id)
    _mem_users[user_id] = asdict(stats)
    return stats


def toggle_user_stats(user_id: int) -> UserStats:
    stats = get_user_stats(user_id)
    stats.track_stats = not stats.track_stats
    _mem_users[int(user_id)] = asdict(stats)

    if _ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO uno_user_stats (user_id, track_stats)
                    VALUES (%s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET track_stats = EXCLUDED.track_stats
                    """,
                    (int(user_id), stats.track_stats),
                )
                db.commit()
        except Exception as exc:
            log.warning("Failed to toggle uno_user_stats(%s): %s", user_id, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    return stats


def record_match_result(
    user_id: int,
    *,
    won: bool = False,
    cards_played: int = 0,
    count_match: bool = True,
) -> None:
    """Increment user UNO statistics if tracking is enabled."""
    stats = get_user_stats(user_id)
    if not stats.track_stats:
        return

    win_inc = 1 if won else 0
    match_inc = 1 if count_match else 0
    cards_inc = max(0, int(cards_played))

    stats.wins += win_inc
    stats.matches += match_inc
    stats.cards_played += cards_inc
    _mem_users[int(user_id)] = asdict(stats)

    if _ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO uno_user_stats (user_id, wins, matches, cards_played)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET
                        wins = uno_user_stats.wins + EXCLUDED.wins,
                        matches = uno_user_stats.matches + EXCLUDED.matches,
                        cards_played = uno_user_stats.cards_played + EXCLUDED.cards_played
                    """,
                    (int(user_id), win_inc, match_inc, cards_inc),
                )
                db.commit()
        except Exception as exc:
            log.warning("Failed to record uno_user_stats(%s): %s", user_id, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

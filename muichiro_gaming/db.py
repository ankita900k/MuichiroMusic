"""PostgreSQL persistence layer for Muichiro Gaming & Economy.

All tables use the ``mg_`` prefix so they remain completely isolated from
Demon Slayer Hunt, UNO/C4/TTT points, and GC management tables.
Includes lazy initialization and an in-memory safety fallback so imports
never crash when the database is temporarily unavailable.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

log = logging.getLogger("muichiro.gaming.db")

_db_lock = threading.RLock()
_tables_ready = False

IST = timezone(timedelta(hours=5, minutes=30))

# Default starter balance so players can explore right away
STARTER_COINS = 500

# In-memory cache/fallback stores (used if DB is unreachable)
_mem_users: dict[int, dict[str, Any]] = {}
_mem_group_stats: dict[tuple[int, int], dict[str, Any]] = {}
_mem_group_settings: dict[int, dict[str, Any]] = {}
_mem_items: dict[tuple[int, str], int] = {}
_mem_powers: dict[tuple[int, str], float] = {}
_mem_game_stats: dict[tuple[int, str], dict[str, Any]] = {}
_mem_jobs: dict[int, dict[str, Any]] = {}
_mem_rob_holds: dict[int, dict[str, Any]] = {}
_mem_rob_seq = 1
_mem_intros: dict[int, str] = {}
_mem_friends: dict[tuple[int, str], list[dict[str, Any]]] = {}
_mem_coupons: dict[int, dict[str, Any]] = {}
_mem_valentines: dict[int, list[int]] = {}
_mem_word_tasks: dict[tuple[int, str], dict[str, Any]] = {}
_mem_name_history: dict[int, list[tuple[str | None, str | None, float]]] = {}


def now_ts() -> float:
    return time.time()


def today_ist_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def current_week_key() -> str:
    dt = datetime.now(IST)
    iso = dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _get_db():
    from core.database import cursor, db

    return cursor, db


def ensure_tables() -> bool:
    """Create all ``mg_*`` PostgreSQL tables lazily on first database access."""
    global _tables_ready
    if _tables_ready:
        return True
    try:
        with _db_lock:
            if _tables_ready:
                return True
            cursor, db = _get_db()
            stmts = [
                """
                CREATE TABLE IF NOT EXISTS mg_users (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    full_name TEXT,
                    coins BIGINT NOT NULL DEFAULT 500,
                    wallet BIGINT NOT NULL DEFAULT 0,
                    gems INTEGER NOT NULL DEFAULT 0,
                    xp BIGINT NOT NULL DEFAULT 0,
                    kills INTEGER NOT NULL DEFAULT 0,
                    robs INTEGER NOT NULL DEFAULT 0,
                    total_robbed BIGINT NOT NULL DEFAULT 0,
                    alive BOOLEAN NOT NULL DEFAULT TRUE,
                    dead_at DOUBLE PRECISION,
                    protected_until DOUBLE PRECISION,
                    last_daily DOUBLE PRECISION,
                    daily_kills INTEGER NOT NULL DEFAULT 0,
                    daily_robs INTEGER NOT NULL DEFAULT 0,
                    daily_reset_date TEXT,
                    gems_used_today INTEGER NOT NULL DEFAULT 0,
                    gems_reset_date TEXT,
                    is_premium BOOLEAN NOT NULL DEFAULT FALSE,
                    premium_until DOUBLE PRECISION,
                    custom_emoji TEXT,
                    last_kill_at DOUBLE PRECISION,
                    password_hash TEXT,
                    password_plain_hint TEXT,
                    prev_season_rank INTEGER,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_group_stats (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    username TEXT,
                    full_name TEXT,
                    kills INTEGER NOT NULL DEFAULT 0,
                    robs INTEGER NOT NULL DEFAULT 0,
                    coins_won BIGINT NOT NULL DEFAULT 0,
                    games_won INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (chat_id, user_id)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_group_settings (
                    chat_id BIGINT PRIMARY KEY,
                    games_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    auto_delete_secs INTEGER NOT NULL DEFAULT 0,
                    claim_claimed BOOLEAN NOT NULL DEFAULT FALSE
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_rob_holds (
                    id BIGSERIAL PRIMARY KEY,
                    robber_id BIGINT NOT NULL,
                    victim_id BIGINT NOT NULL,
                    chat_id BIGINT NOT NULL,
                    total_amount BIGINT NOT NULL,
                    held_amount BIGINT NOT NULL,
                    created_at DOUBLE PRECISION NOT NULL,
                    expires_at DOUBLE PRECISION NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    arrested_officers TEXT NOT NULL DEFAULT '[]'
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_jobs (
                    user_id BIGINT PRIMARY KEY,
                    job_type TEXT NOT NULL DEFAULT 'police',
                    cases_solved INTEGER NOT NULL DEFAULT 0,
                    earned BIGINT NOT NULL DEFAULT 0,
                    hired_at DOUBLE PRECISION NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_items (
                    user_id BIGINT NOT NULL,
                    item_key TEXT NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, item_key)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_powers (
                    user_id BIGINT NOT NULL,
                    power_key TEXT NOT NULL,
                    expires_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY (user_id, power_key)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_game_stats (
                    user_id BIGINT NOT NULL,
                    game_key TEXT NOT NULL,
                    wins INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0,
                    played INTEGER NOT NULL DEFAULT 0,
                    net_coins BIGINT NOT NULL DEFAULT 0,
                    net_gems INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, game_key)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_lottery_draws (
                    id BIGSERIAL PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'open',
                    pool_coins BIGINT NOT NULL DEFAULT 0,
                    starts_at DOUBLE PRECISION NOT NULL,
                    ends_at DOUBLE PRECISION NOT NULL,
                    winners_json TEXT NOT NULL DEFAULT '[]',
                    drawn_at DOUBLE PRECISION
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_lottery_tickets (
                    draw_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    username TEXT,
                    full_name TEXT,
                    ticket_count INTEGER NOT NULL DEFAULT 0,
                    spent BIGINT NOT NULL DEFAULT 0,
                    PRIMARY KEY (draw_id, user_id)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_coupons (
                    chat_id BIGINT PRIMARY KEY,
                    code TEXT UNIQUE NOT NULL,
                    creator_id BIGINT NOT NULL,
                    amount_per_user BIGINT NOT NULL,
                    max_uses INTEGER NOT NULL,
                    used_count INTEGER NOT NULL DEFAULT 0,
                    redeemed_json TEXT NOT NULL DEFAULT '[]',
                    created_at DOUBLE PRECISION NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_name_history (
                    id BIGSERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    username TEXT,
                    full_name TEXT,
                    recorded_at DOUBLE PRECISION NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_seasons (
                    season_num INTEGER PRIMARY KEY,
                    label TEXT NOT NULL,
                    started_at DOUBLE PRECISION NOT NULL,
                    ended_at DOUBLE PRECISION,
                    legends_json TEXT NOT NULL DEFAULT '{}'
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_weekly_tasks (
                    user_id BIGINT NOT NULL,
                    week_key TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    target INTEGER NOT NULL,
                    progress INTEGER NOT NULL DEFAULT 0,
                    completed BOOLEAN NOT NULL DEFAULT FALSE,
                    missed_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, week_key)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_intros (
                    user_id BIGINT PRIMARY KEY,
                    intro_text TEXT NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_friends (
                    user_id BIGINT NOT NULL,
                    tag_name TEXT NOT NULL,
                    members_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (user_id, tag_name)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_valentines (
                    user_id BIGINT PRIMARY KEY,
                    picks_json TEXT NOT NULL DEFAULT '[]',
                    created_at DOUBLE PRECISION NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS mg_daily_tasks (
                    user_id BIGINT NOT NULL,
                    task_date TEXT NOT NULL,
                    word_target TEXT NOT NULL,
                    letters_json TEXT NOT NULL DEFAULT '[]',
                    completed BOOLEAN NOT NULL DEFAULT FALSE,
                    PRIMARY KEY (user_id, task_date)
                )
                """,
            ]
            for s in stmts:
                cursor.execute(s)
            db.commit()
            _tables_ready = True
            return True
    except Exception as exc:
        log.warning("Muichiro gaming DB unavailable; using in-memory fallback: %s", exc)
        try:
            _, db = _get_db()
            db.rollback()
        except Exception:
            pass
        return False


def _default_user(user_id: int, username: str | None = None, full_name: str | None = None) -> dict[str, Any]:
    today = today_ist_str()
    return {
        "user_id": int(user_id),
        "username": username,
        "full_name": full_name,
        "coins": STARTER_COINS,
        "wallet": 0,
        "gems": 0,
        "xp": 0,
        "kills": 0,
        "robs": 0,
        "total_robbed": 0,
        "alive": True,
        "dead_at": None,
        "protected_until": None,
        "last_daily": None,
        "daily_kills": 0,
        "daily_robs": 0,
        "daily_reset_date": today,
        "gems_used_today": 0,
        "gems_reset_date": today,
        "is_premium": False,
        "premium_until": None,
        "custom_emoji": None,
        "last_kill_at": None,
        "password_hash": None,
        "prev_season_rank": None,
    }


def _row_to_user(row: tuple) -> dict[str, Any]:
    return {
        "user_id": int(row[0]),
        "username": row[1],
        "full_name": row[2],
        "coins": int(row[3] or 0),
        "wallet": int(row[4] or 0),
        "gems": int(row[5] or 0),
        "xp": int(row[6] or 0),
        "kills": int(row[7] or 0),
        "robs": int(row[8] or 0),
        "total_robbed": int(row[9] or 0),
        "alive": bool(row[10]),
        "dead_at": float(row[11]) if row[11] is not None else None,
        "protected_until": float(row[12]) if row[12] is not None else None,
        "last_daily": float(row[13]) if row[13] is not None else None,
        "daily_kills": int(row[14] or 0),
        "daily_robs": int(row[15] or 0),
        "daily_reset_date": row[16],
        "gems_used_today": int(row[17] or 0),
        "gems_reset_date": row[18],
        "is_premium": bool(row[19]),
        "premium_until": float(row[20]) if row[20] is not None else None,
        "custom_emoji": row[21],
        "last_kill_at": float(row[22]) if row[22] is not None else None,
        "password_hash": row[23],
        "prev_season_rank": int(row[24]) if row[24] is not None else None,
    }


_USER_COLS = (
    "user_id, username, full_name, coins, wallet, gems, xp, kills, robs, "
    "total_robbed, alive, dead_at, protected_until, last_daily, daily_kills, "
    "daily_robs, daily_reset_date, gems_used_today, gems_reset_date, "
    "is_premium, premium_until, custom_emoji, last_kill_at, password_hash, "
    "prev_season_rank"
)


def _normalize_user_daily(user: dict[str, Any]) -> dict[str, Any]:
    today = today_ist_str()
    if user.get("daily_reset_date") != today:
        user["daily_kills"] = 0
        user["daily_robs"] = 0
        user["daily_reset_date"] = today
    if user.get("gems_reset_date") != today:
        user["gems_used_today"] = 0
        user["gems_reset_date"] = today
    prem_until = user.get("premium_until")
    if user.get("is_premium") and prem_until is not None and now_ts() > prem_until:
        user["is_premium"] = False
    return user


def _record_name_history(user_id: int, username: str | None, full_name: str | None) -> None:
    if not username and not full_name:
        return
    clean_u = f"@{username.lstrip('@')}" if username else None
    hist = _mem_name_history.setdefault(user_id, [])
    if hist and hist[-1][0] == clean_u and hist[-1][1] == full_name:
        return
    hist.append((clean_u, full_name, now_ts()))
    if len(hist) > 25:
        del hist[:-25]
    if not ensure_tables():
        return
    try:
        with _db_lock:
            cursor, db = _get_db()
            cursor.execute(
                "SELECT username, full_name FROM mg_name_history "
                "WHERE user_id = %s ORDER BY id DESC LIMIT 1",
                (user_id,),
            )
            last = cursor.fetchone()
            if last and last[0] == clean_u and last[1] == full_name:
                return
            cursor.execute(
                "INSERT INTO mg_name_history (user_id, username, full_name, recorded_at) "
                "VALUES (%s, %s, %s, %s)",
                (user_id, clean_u, full_name, now_ts()),
            )
            db.commit()
    except Exception:
        try:
            _, db = _get_db()
            db.rollback()
        except Exception:
            pass


def get_name_history(user_id: int, limit: int = 10) -> list[tuple[str | None, str | None, float]]:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT username, full_name, recorded_at FROM mg_name_history "
                    "WHERE user_id = %s ORDER BY id DESC LIMIT %s",
                    (int(user_id), max(1, min(25, limit))),
                )
                rows = cursor.fetchall()
            if rows:
                return [(r[0], r[1], float(r[2])) for r in rows]
        except Exception:
            pass
    return list(reversed(_mem_name_history.get(int(user_id), [])[-limit:]))


def get_or_create_user(
    user_id: int,
    username: str | None = None,
    full_name: str | None = None,
) -> dict[str, Any]:
    uid = int(user_id)
    clean_u = f"@{username.lstrip('@')}" if username else None
    clean_n = (str(full_name).strip() or None) if full_name else None
    today = today_ist_str()

    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    f"""
                    INSERT INTO mg_users (user_id, username, full_name, coins, daily_reset_date, gems_reset_date)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET
                        username = COALESCE(EXCLUDED.username, mg_users.username),
                        full_name = COALESCE(EXCLUDED.full_name, mg_users.full_name),
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING {_USER_COLS}
                    """,
                    (uid, clean_u, clean_n, STARTER_COINS, today, today),
                )
                row = cursor.fetchone()
                if row:
                    raw = _row_to_user(row)
                    u = _normalize_user_daily(dict(raw))
                    if (
                        u["daily_reset_date"] != raw["daily_reset_date"]
                        or u["gems_reset_date"] != raw["gems_reset_date"]
                        or u["is_premium"] != raw["is_premium"]
                    ):
                        cursor.execute(
                            "UPDATE mg_users SET daily_kills = %s, daily_robs = %s, "
                            "daily_reset_date = %s, gems_used_today = %s, "
                            "gems_reset_date = %s, is_premium = %s WHERE user_id = %s",
                            (
                                u["daily_kills"],
                                u["daily_robs"],
                                u["daily_reset_date"],
                                u["gems_used_today"],
                                u["gems_reset_date"],
                                u["is_premium"],
                                uid,
                            ),
                        )
                    db.commit()
                    _mem_users[uid] = dict(u)
                    if clean_u or clean_n:
                        _record_name_history(uid, clean_u, clean_n)
                    return u
                db.commit()
        except Exception as exc:
            log.warning("get_or_create_user fallback for %s: %s", uid, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    u = _mem_users.get(uid)
    if u is None:
        u = _default_user(uid, clean_u, clean_n)
        _mem_users[uid] = u
    else:
        if clean_u:
            u["username"] = clean_u
        if clean_n:
            u["full_name"] = clean_n
    return dict(_normalize_user_daily(u))


def get_user_by_username(username: str) -> dict[str, Any] | None:
    target = f"@{username.lstrip('@')}".lower()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    f"SELECT {_USER_COLS} FROM mg_users WHERE LOWER(username) = %s LIMIT 1",
                    (target,),
                )
                row = cursor.fetchone()
                if row:
                    return _normalize_user_daily(_row_to_user(row))
        except Exception:
            pass
    for u in _mem_users.values():
        if (u.get("username") or "").lower() == target:
            return dict(_normalize_user_daily(u))
    return None


def update_user_fields(user_id: int, **fields: Any) -> dict[str, Any]:
    """Update explicit fields on ``mg_users`` safely."""
    allowed = {
        "username", "full_name", "coins", "wallet", "gems", "xp", "kills",
        "robs", "total_robbed", "alive", "dead_at", "protected_until",
        "last_daily", "daily_kills", "daily_robs", "daily_reset_date",
        "gems_used_today", "gems_reset_date", "is_premium", "premium_until",
        "custom_emoji", "last_kill_at", "password_hash", "prev_season_rank",
    }
    clean = {k: v for k, v in fields.items() if k in allowed}
    uid = int(user_id)
    if not clean:
        return get_or_create_user(uid)

    mem = _mem_users.setdefault(uid, _default_user(uid))
    mem.update(clean)

    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                sets = ", ".join(f"{k} = %s" for k in clean)
                vals = list(clean.values()) + [uid]
                cursor.execute(
                    f"UPDATE mg_users SET {sets}, updated_at = CURRENT_TIMESTAMP "
                    f"WHERE user_id = %s RETURNING {_USER_COLS}",
                    vals,
                )
                row = cursor.fetchone()
                db.commit()
                if row:
                    u = _normalize_user_daily(_row_to_user(row))
                    _mem_users[uid] = dict(u)
                    return u
        except Exception as exc:
            log.warning("update_user_fields failed for %s: %s", uid, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return dict(mem)


def add_coins(user_id: int, delta: int) -> int:
    u = get_or_create_user(user_id)
    new_bal = max(0, int(u["coins"]) + int(delta))
    update_user_fields(user_id, coins=new_bal)
    return new_bal


def add_gems(user_id: int, delta: int) -> int:
    u = get_or_create_user(user_id)
    new_gems = max(0, int(u["gems"]) + int(delta))
    update_user_fields(user_id, gems=new_gems)
    return new_gems


def is_premium_active(user: dict[str, Any]) -> bool:
    if not user.get("is_premium"):
        return False
    pu = user.get("premium_until")
    if pu is None:
        return True
    return now_ts() <= float(pu)


def has_power(user_id: int, power_key: str) -> bool:
    pk = power_key.lower().strip()
    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT expires_at FROM mg_powers WHERE user_id = %s AND power_key = %s",
                    (int(user_id), pk),
                )
                row = cursor.fetchone()
                if row:
                    exp = float(row[0])
                    _mem_powers[(int(user_id), pk)] = exp
                    return exp > now
                return False
        except Exception:
            pass
    exp = _mem_powers.get((int(user_id), pk), 0.0)
    return exp > now


def get_active_powers(user_id: int) -> list[tuple[str, float]]:
    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT power_key, expires_at FROM mg_powers "
                    "WHERE user_id = %s AND expires_at > %s ORDER BY expires_at DESC",
                    (int(user_id), now),
                )
                rows = cursor.fetchall()
                return [(str(r[0]), float(r[1])) for r in rows]
        except Exception:
            pass
    return [
        (pk, exp)
        for (uid, pk), exp in _mem_powers.items()
        if uid == int(user_id) and exp > now
    ]


def activate_power(user_id: int, power_key: str, days: int) -> float:
    pk = power_key.lower().strip()
    uid = int(user_id)
    now = now_ts()
    cur_exp = 0.0
    for k, exp in get_active_powers(uid):
        if k == pk:
            cur_exp = exp
            break
    base = max(now, cur_exp)
    new_exp = base + (days * 86400)
    _mem_powers[(uid, pk)] = new_exp
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_powers (user_id, power_key, expires_at)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (user_id, power_key)
                    DO UPDATE SET expires_at = EXCLUDED.expires_at
                    """,
                    (uid, pk, new_exp),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return new_exp


def add_xp(user_id: int, base_xp: int) -> int:
    """Award XP, automatically doubling when the ``ascend`` power is active."""
    if base_xp <= 0:
        return 0
    mult = 2 if has_power(user_id, "ascend") else 1
    gained = int(base_xp) * mult
    u = get_or_create_user(user_id)
    update_user_fields(user_id, xp=int(u["xp"]) + gained)
    return gained


def xp_to_level(xp: int) -> tuple[int, int, int]:
    """Return ``(level, current_xp_in_level, next_level_target)``."""
    lvl = 1
    rem = max(0, int(xp))
    target = 100
    while rem >= target:
        rem -= target
        lvl += 1
        target = int(100 * (lvl ** 1.35))
    return lvl, rem, target


def get_global_rank(user_id: int, by: str = "rich") -> int | None:
    """Rank by ``rich`` (coins+wallet), ``xp``, ``kills``, or ``robs``."""
    uid = int(user_id)
    u = get_or_create_user(uid)
    if by == "rich":
        score_expr = "(coins + wallet)"
        val = int(u["coins"]) + int(u["wallet"])
    elif by == "xp":
        score_expr = "xp"
        val = int(u["xp"])
    elif by == "kills":
        score_expr = "kills"
        val = int(u["kills"])
    elif by == "robs":
        score_expr = "total_robbed"
        val = int(u["total_robbed"])
    else:
        score_expr = "(coins + wallet)"
        val = int(u["coins"]) + int(u["wallet"])

    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    f"SELECT COUNT(*) + 1 FROM mg_users WHERE {score_expr} > %s",
                    (val,),
                )
                row = cursor.fetchone()
                return int(row[0]) if row else None
        except Exception:
            pass
    return None


def get_top_users(by: str = "rich", limit: int = 10) -> list[dict[str, Any]]:
    order_col = {
        "rich": "(coins + wallet)",
        "rank": "xp",
        "xp": "xp",
        "kill": "kills",
        "kills": "kills",
        "rob": "total_robbed",
        "robs": "total_robbed",
    }.get(by, "(coins + wallet)")
    lim = max(1, min(25, int(limit)))
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    f"SELECT {_USER_COLS} FROM mg_users "
                    f"ORDER BY {order_col} DESC, user_id ASC LIMIT %s",
                    (lim,),
                )
                rows = cursor.fetchall()
                return [_normalize_user_daily(_row_to_user(r)) for r in rows]
        except Exception:
            pass
    items = list(_mem_users.values())
    key_fn = {
        "rich": lambda x: int(x["coins"]) + int(x["wallet"]),
        "rank": lambda x: int(x["xp"]),
        "xp": lambda x: int(x["xp"]),
        "kill": lambda x: int(x["kills"]),
        "kills": lambda x: int(x["kills"]),
        "rob": lambda x: int(x["total_robbed"]),
        "robs": lambda x: int(x["total_robbed"]),
    }.get(by, lambda x: int(x["coins"]) + int(x["wallet"]))
    items.sort(key=key_fn, reverse=True)
    return [dict(x) for x in items[:lim]]


# ── Group Stats & Settings ───────────────────────────────────────────────

def bump_group_stat(
    chat_id: int,
    user_id: int,
    username: str | None = None,
    full_name: str | None = None,
    *,
    kills: int = 0,
    robs: int = 0,
    coins_won: int = 0,
    games_won: int = 0,
) -> None:
    if not chat_id or chat_id >= 0:
        return
    cid, uid = int(chat_id), int(user_id)
    row = _mem_group_stats.setdefault(
        (cid, uid),
        {"username": username, "full_name": full_name, "kills": 0, "robs": 0, "coins_won": 0, "games_won": 0},
    )
    if username:
        row["username"] = username
    if full_name:
        row["full_name"] = full_name
    row["kills"] += kills
    row["robs"] += robs
    row["coins_won"] += coins_won
    row["games_won"] += games_won

    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_group_stats (chat_id, user_id, username, full_name, kills, robs, coins_won, games_won)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (chat_id, user_id) DO UPDATE SET
                        username = COALESCE(EXCLUDED.username, mg_group_stats.username),
                        full_name = COALESCE(EXCLUDED.full_name, mg_group_stats.full_name),
                        kills = mg_group_stats.kills + EXCLUDED.kills,
                        robs = mg_group_stats.robs + EXCLUDED.robs,
                        coins_won = mg_group_stats.coins_won + EXCLUDED.coins_won,
                        games_won = mg_group_stats.games_won + EXCLUDED.games_won
                    """,
                    (cid, uid, username, full_name, kills, robs, coins_won, games_won),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_top_group(chat_id: int, limit: int = 10) -> list[dict[str, Any]]:
    cid = int(chat_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    """
                    SELECT g.user_id, COALESCE(u.username, g.username), COALESCE(u.full_name, g.full_name),
                           COALESCE(u.coins + u.wallet, 0), g.kills, g.robs, g.games_won
                    FROM mg_group_stats g
                    LEFT JOIN mg_users u ON u.user_id = g.user_id
                    WHERE g.chat_id = %s
                    ORDER BY COALESCE(u.coins + u.wallet, 0) DESC, g.kills DESC
                    LIMIT %s
                    """,
                    (cid, limit),
                )
                rows = cursor.fetchall()
                return [
                    {
                        "user_id": int(r[0]),
                        "username": r[1],
                        "full_name": r[2],
                        "total": int(r[3] or 0),
                        "kills": int(r[4] or 0),
                        "robs": int(r[5] or 0),
                        "games_won": int(r[6] or 0),
                    }
                    for r in rows
                ]
        except Exception:
            pass
    entries = []
    for (c, u), d in _mem_group_stats.items():
        if c == cid:
            user = _mem_users.get(u, {})
            entries.append({
                "user_id": u,
                "username": user.get("username") or d.get("username"),
                "full_name": user.get("full_name") or d.get("full_name"),
                "total": int(user.get("coins", 0)) + int(user.get("wallet", 0)),
                "kills": d["kills"],
                "robs": d["robs"],
                "games_won": d["games_won"],
            })
    entries.sort(key=lambda r: (r["total"], r["kills"]), reverse=True)
    return entries[:limit]


def get_group_settings(chat_id: int) -> dict[str, Any]:
    cid = int(chat_id)
    default = {"chat_id": cid, "games_enabled": True, "auto_delete_secs": 0, "claim_claimed": False}
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT games_enabled, auto_delete_secs, claim_claimed "
                    "FROM mg_group_settings WHERE chat_id = %s",
                    (cid,),
                )
                row = cursor.fetchone()
                if row:
                    cfg = {
                        "chat_id": cid,
                        "games_enabled": bool(row[0]),
                        "auto_delete_secs": int(row[1] or 0),
                        "claim_claimed": bool(row[2]),
                    }
                    _mem_group_settings[cid] = dict(cfg)
                    return cfg
        except Exception:
            pass
    return dict(_mem_group_settings.get(cid, default))


def set_group_setting(chat_id: int, **fields: Any) -> dict[str, Any]:
    cfg = get_group_settings(chat_id)
    for k in ("games_enabled", "auto_delete_secs", "claim_claimed"):
        if k in fields:
            cfg[k] = fields[k]
    _mem_group_settings[int(chat_id)] = dict(cfg)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_group_settings (chat_id, games_enabled, auto_delete_secs, claim_claimed)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (chat_id) DO UPDATE SET
                        games_enabled = EXCLUDED.games_enabled,
                        auto_delete_secs = EXCLUDED.auto_delete_secs,
                        claim_claimed = EXCLUDED.claim_claimed
                    """,
                    (cfg["chat_id"], cfg["games_enabled"], cfg["auto_delete_secs"], cfg["claim_claimed"]),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return cfg


# ── Police / Robbery Holds ───────────────────────────────────────────────

HOLD_DURATION_SECONDS = 6 * 3600
HOLD_THRESHOLD_COINS = 10_000
OFFICERS_NEEDED = 5


def settle_expired_rob_holds(user_id: int | None = None) -> int:
    """Release expired 6h robbery holds back to robbers."""
    now = now_ts()
    released_total = 0
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                if user_id is not None:
                    cursor.execute(
                        "SELECT id, robber_id, held_amount FROM mg_rob_holds "
                        "WHERE status = 'open' AND expires_at <= %s AND robber_id = %s",
                        (now, int(user_id)),
                    )
                else:
                    cursor.execute(
                        "SELECT id, robber_id, held_amount FROM mg_rob_holds "
                        "WHERE status = 'open' AND expires_at <= %s",
                        (now,),
                    )
                rows = cursor.fetchall()
                for hid, rid, amt in rows:
                    cursor.execute(
                        "UPDATE mg_rob_holds SET status = 'released' WHERE id = %s AND status = 'open'",
                        (hid,),
                    )
                    if cursor.rowcount:
                        cursor.execute(
                            "UPDATE mg_users SET coins = coins + %s WHERE user_id = %s",
                            (int(amt), int(rid)),
                        )
                        released_total += int(amt)
                db.commit()
                return released_total
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return released_total


def get_held_coins_for_robber(robber_id: int) -> int:
    settle_expired_rob_holds(robber_id)
    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT COALESCE(SUM(held_amount), 0) FROM mg_rob_holds "
                    "WHERE robber_id = %s AND status = 'open' AND expires_at > %s",
                    (int(robber_id), now),
                )
                row = cursor.fetchone()
                return int(row[0] or 0) if row else 0
        except Exception:
            pass
    return sum(
        h["held_amount"]
        for h in _mem_rob_holds.values()
        if h["robber_id"] == int(robber_id) and h["status"] == "open" and h["expires_at"] > now
    )


def get_recent_rob_total(robber_id: int, victim_id: int, window_secs: int = HOLD_DURATION_SECONDS) -> int:
    cutoff = now_ts() - window_secs
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT COALESCE(SUM(total_amount), 0) FROM mg_rob_holds "
                    "WHERE robber_id = %s AND victim_id = %s AND created_at >= %s",
                    (int(robber_id), int(victim_id), cutoff),
                )
                row = cursor.fetchone()
                return int(row[0] or 0) if row else 0
        except Exception:
            pass
    return 0


def create_rob_hold(robber_id: int, victim_id: int, chat_id: int, total_amount: int, held_amount: int) -> int:
    global _mem_rob_seq
    now = now_ts()
    exp = now + HOLD_DURATION_SECONDS
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_rob_holds (robber_id, victim_id, chat_id, total_amount, held_amount, created_at, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (int(robber_id), int(victim_id), int(chat_id), int(total_amount), int(held_amount), now, exp),
                )
                hid = int(cursor.fetchone()[0])
                db.commit()
                return hid
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    hid = _mem_rob_seq
    _mem_rob_seq += 1
    _mem_rob_holds[hid] = {
        "id": hid, "robber_id": int(robber_id), "victim_id": int(victim_id),
        "chat_id": int(chat_id), "total_amount": int(total_amount),
        "held_amount": int(held_amount), "created_at": now, "expires_at": exp,
        "status": "open", "arrested_officers": [],
    }
    return hid


def get_open_case_for_victim(victim_id: int, case_id: int | None = None) -> dict[str, Any] | None:
    settle_expired_rob_holds()
    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                if case_id is not None:
                    cursor.execute(
                        "SELECT id, robber_id, victim_id, chat_id, total_amount, held_amount, created_at, expires_at, status, arrested_officers "
                        "FROM mg_rob_holds WHERE id = %s AND victim_id = %s AND status = 'open' AND expires_at > %s",
                        (int(case_id), int(victim_id), now),
                    )
                else:
                    cursor.execute(
                        "SELECT id, robber_id, victim_id, chat_id, total_amount, held_amount, created_at, expires_at, status, arrested_officers "
                        "FROM mg_rob_holds WHERE victim_id = %s AND status = 'open' AND expires_at > %s "
                        "ORDER BY created_at DESC LIMIT 1",
                        (int(victim_id), now),
                    )
                r = cursor.fetchone()
                if r:
                    return {
                        "id": int(r[0]), "robber_id": int(r[1]), "victim_id": int(r[2]),
                        "chat_id": int(r[3]), "total_amount": int(r[4]), "held_amount": int(r[5]),
                        "created_at": float(r[6]), "expires_at": float(r[7]), "status": r[8],
                        "arrested_officers": json.loads(r[9] or "[]"),
                    }
        except Exception:
            pass
    return None


def get_open_case_for_robber(robber_id: int) -> dict[str, Any] | None:
    settle_expired_rob_holds(robber_id)
    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT id, robber_id, victim_id, chat_id, total_amount, held_amount, created_at, expires_at, status, arrested_officers "
                    "FROM mg_rob_holds WHERE robber_id = %s AND status = 'open' AND expires_at > %s "
                    "ORDER BY created_at DESC LIMIT 1",
                    (int(robber_id), now),
                )
                r = cursor.fetchone()
                if r:
                    return {
                        "id": int(r[0]), "robber_id": int(r[1]), "victim_id": int(r[2]),
                        "chat_id": int(r[3]), "total_amount": int(r[4]), "held_amount": int(r[5]),
                        "created_at": float(r[6]), "expires_at": float(r[7]), "status": r[8],
                        "arrested_officers": json.loads(r[9] or "[]"),
                    }
        except Exception:
            pass
    return None


def add_officer_to_case(case_id: int, officer_id: int) -> tuple[str, dict[str, Any] | None]:
    """Record a police officer accepting a case.

    Returns ``(status, case_dict)`` where status is one of:
    ``not_found``, ``already``, ``accepted``, ``solved``.
    """
    settle_expired_rob_holds()
    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    "SELECT id, robber_id, victim_id, chat_id, total_amount, held_amount, created_at, expires_at, status, arrested_officers "
                    "FROM mg_rob_holds WHERE id = %s AND status = 'open' AND expires_at > %s",
                    (int(case_id), now),
                )
                r = cursor.fetchone()
                if not r:
                    return "not_found", None
                officers: list[int] = json.loads(r[9] or "[]")
                oid = int(officer_id)
                if oid in officers:
                    return "already", None
                officers.append(oid)
                total = int(r[4])
                victim_id = int(r[2])
                new_status = "arrested" if len(officers) >= OFFICERS_NEEDED else "open"
                cursor.execute(
                    "UPDATE mg_rob_holds SET arrested_officers = %s, status = %s WHERE id = %s",
                    (json.dumps(officers), new_status, int(case_id)),
                )
                case = {
                    "id": int(r[0]), "robber_id": int(r[1]), "victim_id": victim_id,
                    "chat_id": int(r[3]), "total_amount": total, "held_amount": int(r[5]),
                    "created_at": float(r[6]), "expires_at": float(r[7]), "status": new_status,
                    "arrested_officers": officers,
                }
                if new_status == "arrested":
                    # Victim recovers 40% of total stolen; 5 officers split 20%
                    victim_share = int(total * 0.40)
                    officer_share = int((total * 0.20) / len(officers))
                    cursor.execute(
                        "UPDATE mg_users SET coins = coins + %s WHERE user_id = %s",
                        (victim_share, victim_id),
                    )
                    for o in officers:
                        cursor.execute(
                            "UPDATE mg_users SET coins = coins + %s WHERE user_id = %s",
                            (officer_share, int(o)),
                        )
                        cursor.execute(
                            "UPDATE mg_jobs SET cases_solved = cases_solved + 1, earned = earned + %s WHERE user_id = %s",
                            (officer_share, int(o)),
                        )
                    case["victim_share"] = victim_share
                    case["officer_share"] = officer_share
                db.commit()
                return ("solved" if new_status == "arrested" else "accepted"), case
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return "not_found", None


# ── Jobs ─────────────────────────────────────────────────────────────────

def get_job(user_id: int) -> dict[str, Any] | None:
    uid = int(user_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT job_type, cases_solved, earned, hired_at FROM mg_jobs WHERE user_id = %s",
                    (uid,),
                )
                r = cursor.fetchone()
                if r:
                    return {"user_id": uid, "job_type": r[0], "cases_solved": int(r[1]), "earned": int(r[2]), "hired_at": float(r[3])}
                return None
        except Exception:
            pass
    return _mem_jobs.get(uid)


def set_job(user_id: int, job_type: str = "police") -> dict[str, Any]:
    uid = int(user_id)
    now = now_ts()
    j = {"user_id": uid, "job_type": job_type, "cases_solved": 0, "earned": 0, "hired_at": now}
    _mem_jobs[uid] = j
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_jobs (user_id, job_type, cases_solved, earned, hired_at)
                    VALUES (%s, %s, 0, 0, %s)
                    ON CONFLICT (user_id) DO NOTHING
                    """,
                    (uid, job_type, now),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return get_job(uid) or j


# ── Items ────────────────────────────────────────────────────────────────

def add_item(user_id: int, item_key: str, qty: int = 1) -> int:
    uid = int(user_id)
    ik = item_key.lower().strip()
    new_qty = _mem_items.get((uid, ik), 0) + qty
    _mem_items[(uid, ik)] = max(0, new_qty)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_items (user_id, item_key, qty)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (user_id, item_key)
                    DO UPDATE SET qty = GREATEST(0, mg_items.qty + EXCLUDED.qty)
                    RETURNING qty
                    """,
                    (uid, ik, qty),
                )
                row = cursor.fetchone()
                db.commit()
                if row:
                    _mem_items[(uid, ik)] = int(row[0])
                    return int(row[0])
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return _mem_items[(uid, ik)]


def get_user_items(user_id: int) -> list[tuple[str, int]]:
    uid = int(user_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT item_key, qty FROM mg_items WHERE user_id = %s AND qty > 0 ORDER BY item_key",
                    (uid,),
                )
                rows = cursor.fetchall()
                return [(str(r[0]), int(r[1])) for r in rows]
        except Exception:
            pass
    return [(k, q) for (u, k), q in _mem_items.items() if u == uid and q > 0]


# ── Mini-Game Stats ──────────────────────────────────────────────────────

def record_minigame_result(
    user_id: int,
    game_key: str,
    *,
    won: bool,
    net_coins: int = 0,
    net_gems: int = 0,
) -> None:
    uid = int(user_id)
    gk = game_key.lower().strip()
    stat = _mem_game_stats.setdefault(
        (uid, gk),
        {"wins": 0, "losses": 0, "played": 0, "net_coins": 0, "net_gems": 0},
    )
    stat["played"] += 1
    if won:
        stat["wins"] += 1
    else:
        stat["losses"] += 1
    stat["net_coins"] += int(net_coins)
    stat["net_gems"] += int(net_gems)

    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_game_stats (user_id, game_key, wins, losses, played, net_coins, net_gems)
                    VALUES (%s, %s, %s, %s, 1, %s, %s)
                    ON CONFLICT (user_id, game_key) DO UPDATE SET
                        wins = mg_game_stats.wins + EXCLUDED.wins,
                        losses = mg_game_stats.losses + EXCLUDED.losses,
                        played = mg_game_stats.played + 1,
                        net_coins = mg_game_stats.net_coins + EXCLUDED.net_coins,
                        net_gems = mg_game_stats.net_gems + EXCLUDED.net_gems
                    """,
                    (uid, gk, 1 if won else 0, 0 if won else 1, int(net_coins), int(net_gems)),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_minigame_stats(user_id: int, game_key: str | None = None) -> dict[str, dict[str, Any]]:
    uid = int(user_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                if game_key:
                    cursor.execute(
                        "SELECT game_key, wins, losses, played, net_coins, net_gems "
                        "FROM mg_game_stats WHERE user_id = %s AND game_key = %s",
                        (uid, game_key.lower()),
                    )
                else:
                    cursor.execute(
                        "SELECT game_key, wins, losses, played, net_coins, net_gems "
                        "FROM mg_game_stats WHERE user_id = %s",
                        (uid,),
                    )
                rows = cursor.fetchall()
                return {
                    str(r[0]): {
                        "wins": int(r[1]), "losses": int(r[2]), "played": int(r[3]),
                        "net_coins": int(r[4]), "net_gems": int(r[5]),
                    }
                    for r in rows
                }
        except Exception:
            pass
    out = {}
    for (u, gk), st in _mem_game_stats.items():
        if u == uid and (not game_key or gk == game_key.lower()):
            out[gk] = dict(st)
    return out


def get_minigame_leaders(game_key: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                if game_key:
                    cursor.execute(
                        """
                        SELECT s.user_id, u.username, u.full_name, s.wins, s.played, s.net_coins
                        FROM mg_game_stats s
                        LEFT JOIN mg_users u ON u.user_id = s.user_id
                        WHERE s.game_key = %s AND (s.wins > 0 OR s.net_coins > 0)
                        ORDER BY s.wins DESC, s.net_coins DESC
                        LIMIT %s
                        """,
                        (game_key.lower(), limit),
                    )
                else:
                    cursor.execute(
                        """
                        SELECT s.user_id, u.username, u.full_name, SUM(s.wins), SUM(s.played), SUM(s.net_coins)
                        FROM mg_game_stats s
                        LEFT JOIN mg_users u ON u.user_id = s.user_id
                        GROUP BY s.user_id, u.username, u.full_name
                        HAVING SUM(s.wins) > 0 OR SUM(s.net_coins) > 0
                        ORDER BY SUM(s.wins) DESC, SUM(s.net_coins) DESC
                        LIMIT %s
                        """,
                        (limit,),
                    )
                rows = cursor.fetchall()
                return [
                    {
                        "user_id": int(r[0]), "username": r[1], "full_name": r[2],
                        "wins": int(r[3] or 0), "played": int(r[4] or 0), "net_coins": int(r[5] or 0),
                    }
                    for r in rows
                ]
        except Exception:
            pass
    return []


# ── Password Hashing for Account Recovery (/setpass & /merge) ────────────

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    salt, expected = stored_hash.split("$", 1)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return hmac.compare_digest(dk.hex(), expected)


# ── Seasons & Legends ────────────────────────────────────────────────────

def get_current_season() -> dict[str, Any]:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT season_num, label, started_at, ended_at, legends_json "
                    "FROM mg_seasons ORDER BY season_num DESC LIMIT 1"
                )
                r = cursor.fetchone()
                if r:
                    return {
                        "season_num": int(r[0]), "label": r[1],
                        "started_at": float(r[2]), "ended_at": r[3],
                        "legends": json.loads(r[4] or "{}"),
                    }
        except Exception:
            pass
    return {"season_num": 1, "label": "Season 1", "started_at": now_ts(), "ended_at": None, "legends": {}}


def get_last_season_legends() -> dict[str, Any]:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT season_num, label, legends_json FROM mg_seasons "
                    "WHERE ended_at IS NOT NULL ORDER BY season_num DESC LIMIT 1"
                )
                r = cursor.fetchone()
                if r:
                    return {"season_num": int(r[0]), "label": r[1], "legends": json.loads(r[2] or "{}")}
        except Exception:
            pass
    return {}


def start_new_season() -> dict[str, Any]:
    """Archive current season legends and reset seasonal stats (keeps Premium, Powers, Gems)."""
    cur = get_current_season()
    next_num = cur["season_num"] + 1
    legends: dict[str, list[dict[str, Any]]] = {
        "richest": [
            {"name": u.get("username") or u.get("full_name") or str(u["user_id"]), "value": int(u["coins"]) + int(u["wallet"])}
            for u in get_top_users("rich", 10)
        ],
        "killers": [
            {"name": u.get("username") or u.get("full_name") or str(u["user_id"]), "value": int(u["kills"])}
            for u in get_top_users("kills", 10)
        ],
    }
    for gk in ("card", "bomb", "hack", "bluff", "roulette", "trio"):
        legends[gk] = [
            {"name": r.get("username") or r.get("full_name") or str(r["user_id"]), "value": r["wins"]}
            for r in get_minigame_leaders(gk, 10)
        ]

    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_seasons (season_num, label, started_at, ended_at, legends_json)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (season_num) DO UPDATE SET
                        ended_at = EXCLUDED.ended_at, legends_json = EXCLUDED.legends_json
                    """,
                    (cur["season_num"], cur["label"], cur["started_at"], now, json.dumps(legends)),
                )
                cursor.execute(
                    "INSERT INTO mg_seasons (season_num, label, started_at) VALUES (%s, %s, %s)",
                    (next_num, f"Season {next_num}", now),
                )
                # Reset seasonal stats while keeping Gems, Premium, and Powers intact
                cursor.execute(
                    "UPDATE mg_users SET coins = %s, wallet = 0, xp = 0, kills = 0, robs = 0, "
                    "total_robbed = 0, alive = TRUE, daily_kills = 0, daily_robs = 0",
                    (STARTER_COINS,),
                )
                cursor.execute("DELETE FROM mg_game_stats")
                cursor.execute("DELETE FROM mg_items")
                cursor.execute("DELETE FROM mg_coupons")
                cursor.execute("DELETE FROM mg_jobs")
                cursor.execute("DELETE FROM mg_rob_holds")
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return {"archived": cur["label"], "new_season": f"Season {next_num}", "legends": legends}


# ── Weekly Top 10 Tasks ──────────────────────────────────────────────────

def get_or_assign_weekly_task(user_id: int) -> dict[str, Any]:
    uid = int(user_id)
    wk = current_week_key()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    "SELECT task_type, target, progress, completed, missed_count "
                    "FROM mg_weekly_tasks WHERE user_id = %s AND week_key = %s",
                    (uid, wk),
                )
                r = cursor.fetchone()
                if r:
                    return {
                        "week_key": wk, "task_type": r[0], "target": int(r[1]),
                        "progress": int(r[2]), "completed": bool(r[3]), "missed_count": int(r[4]),
                    }
                cursor.execute(
                    "INSERT INTO mg_weekly_tasks (user_id, week_key, task_type, target) "
                    "VALUES (%s, %s, 'kills', 80)",
                    (uid, wk),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return {"week_key": wk, "task_type": "kills", "target": 80, "progress": 0, "completed": False, "missed_count": 0}


def bump_weekly_task_progress(user_id: int, task_type: str, amount: int = 1) -> None:
    uid = int(user_id)
    wk = current_week_key()
    if not ensure_tables():
        return
    try:
        with _db_lock:
            cursor, db = _get_db()
            cursor.execute(
                "UPDATE mg_weekly_tasks "
                "SET progress = progress + %s, completed = (progress + %s >= target) "
                "WHERE user_id = %s AND week_key = %s AND task_type = %s",
                (int(amount), int(amount), uid, wk, task_type),
            )
            db.commit()
    except Exception:
        try:
            _, db = _get_db()
            db.rollback()
        except Exception:
            pass


# ── Intros / Friends / Valentines / Daily Word Tasks ─────────────────────

def set_intro(user_id: int, text: str) -> None:
    uid = int(user_id)
    _mem_intros[uid] = text
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_intros (user_id, intro_text, updated_at)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET intro_text = EXCLUDED.intro_text, updated_at = EXCLUDED.updated_at
                    """,
                    (uid, text, now_ts()),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_intro(user_id: int) -> str | None:
    uid = int(user_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute("SELECT intro_text FROM mg_intros WHERE user_id = %s", (uid,))
                r = cursor.fetchone()
                return str(r[0]) if r else None
        except Exception:
            pass
    return _mem_intros.get(uid)


def add_friend_to_tag(user_id: int, tag: str, target: dict[str, Any]) -> list[dict[str, Any]]:
    uid = int(user_id)
    t = tag.lower().strip()[:24]
    existing = get_friends_for_tag(uid, t)
    if not any(m["id"] == target["id"] for m in existing):
        existing.append(target)
    _mem_friends[(uid, t)] = existing
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_friends (user_id, tag_name, members_json)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (user_id, tag_name) DO UPDATE SET members_json = EXCLUDED.members_json
                    """,
                    (uid, t, json.dumps(existing)),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return existing


def get_friends_for_tag(user_id: int, tag: str) -> list[dict[str, Any]]:
    uid = int(user_id)
    t = tag.lower().strip()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT members_json FROM mg_friends WHERE user_id = %s AND tag_name = %s",
                    (uid, t),
                )
                r = cursor.fetchone()
                if r:
                    return json.loads(r[0] or "[]")
        except Exception:
            pass
    return list(_mem_friends.get((uid, t), []))


def get_all_friend_tags(user_id: int) -> dict[str, list[dict[str, Any]]]:
    uid = int(user_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT tag_name, members_json FROM mg_friends WHERE user_id = %s ORDER BY tag_name",
                    (uid,),
                )
                return {str(r[0]): json.loads(r[1] or "[]") for r in cursor.fetchall()}
        except Exception:
            pass
    return {t: list(m) for (u, t), m in _mem_friends.items() if u == uid}


def delete_friend_tag(user_id: int, tag: str | None = None) -> bool:
    uid = int(user_id)
    if tag:
        t = tag.lower().strip()
        _mem_friends.pop((uid, t), None)
    else:
        for k in [k for k in _mem_friends if k[0] == uid]:
            _mem_friends.pop(k, None)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                if tag:
                    cursor.execute("DELETE FROM mg_friends WHERE user_id = %s AND tag_name = %s", (uid, tag.lower().strip()))
                else:
                    cursor.execute("DELETE FROM mg_friends WHERE user_id = %s", (uid,))
                changed = cursor.rowcount > 0
                db.commit()
                return changed
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return True


def set_valentine_picks(user_id: int, picks: list[int]) -> None:
    uid = int(user_id)
    clean = list(dict.fromkeys(int(x) for x in picks))[:3]
    _mem_valentines[uid] = clean
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_valentines (user_id, picks_json, created_at)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET picks_json = EXCLUDED.picks_json, created_at = EXCLUDED.created_at
                    """,
                    (uid, json.dumps(clean), now_ts()),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_valentine_picks(user_id: int) -> list[int]:
    uid = int(user_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute("SELECT picks_json FROM mg_valentines WHERE user_id = %s", (uid,))
                r = cursor.fetchone()
                return json.loads(r[0] or "[]") if r else []
        except Exception:
            pass
    return list(_mem_valentines.get(uid, []))


def delete_valentine(user_id: int) -> None:
    uid = int(user_id)
    _mem_valentines.pop(uid, None)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute("DELETE FROM mg_valentines WHERE user_id = %s", (uid,))
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_valentine_stats() -> dict[str, Any]:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute("SELECT user_id, picks_json FROM mg_valentines")
                rows = cursor.fetchall()
                all_picks = {int(r[0]): set(json.loads(r[1] or "[]")) for r in rows}
                mutual = 0
                for u, pset in all_picks.items():
                    for target in pset:
                        if u < target and u in all_picks.get(target, set()):
                            mutual += 1
                return {"participants": len(all_picks), "mutual_matches": mutual}
        except Exception:
            pass
    return {"participants": len(_mem_valentines), "mutual_matches": 0}


def save_daily_word_task(user_id: int, task_date: str, word_target: str, letters: list[str], completed: bool = False) -> None:
    uid = int(user_id)
    _mem_word_tasks[(uid, task_date)] = {"word_target": word_target, "letters": list(letters), "completed": completed}
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_daily_tasks (user_id, task_date, word_target, letters_json, completed)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (user_id, task_date) DO UPDATE SET
                        word_target = EXCLUDED.word_target,
                        letters_json = EXCLUDED.letters_json,
                        completed = EXCLUDED.completed
                    """,
                    (uid, task_date, word_target, json.dumps(letters), completed),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_daily_word_task(user_id: int, task_date: str) -> dict[str, Any] | None:
    uid = int(user_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT word_target, letters_json, completed FROM mg_daily_tasks "
                    "WHERE user_id = %s AND task_date = %s",
                    (uid, task_date),
                )
                r = cursor.fetchone()
                if r:
                    return {"word_target": r[0], "letters": json.loads(r[1] or "[]"), "completed": bool(r[2])}
        except Exception:
            pass
    return _mem_word_tasks.get((uid, task_date))


# ── Coupons ──────────────────────────────────────────────────────────────

def get_coupon_for_chat(chat_id: int) -> dict[str, Any] | None:
    cid = int(chat_id)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT code, creator_id, amount_per_user, max_uses, used_count, redeemed_json, created_at "
                    "FROM mg_coupons WHERE chat_id = %s",
                    (cid,),
                )
                r = cursor.fetchone()
                if r:
                    return {
                        "chat_id": cid, "code": r[0], "creator_id": int(r[1]),
                        "amount_per_user": int(r[2]), "max_uses": int(r[3]),
                        "used_count": int(r[4]), "redeemed": json.loads(r[5] or "[]"),
                        "created_at": float(r[6]),
                    }
        except Exception:
            pass
    return _mem_coupons.get(cid)


def get_coupon_by_code(code: str) -> dict[str, Any] | None:
    c = code.lower().strip()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT chat_id, code, creator_id, amount_per_user, max_uses, used_count, redeemed_json, created_at "
                    "FROM mg_coupons WHERE LOWER(code) = %s",
                    (c,),
                )
                r = cursor.fetchone()
                if r:
                    return {
                        "chat_id": int(r[0]), "code": r[1], "creator_id": int(r[2]),
                        "amount_per_user": int(r[3]), "max_uses": int(r[4]),
                        "used_count": int(r[5]), "redeemed": json.loads(r[6] or "[]"),
                        "created_at": float(r[7]),
                    }
        except Exception:
            pass
    for cp in _mem_coupons.values():
        if cp["code"].lower() == c:
            return cp
    return None


def save_coupon(coupon: dict[str, Any]) -> None:
    _mem_coupons[int(coupon["chat_id"])] = dict(coupon)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_coupons (chat_id, code, creator_id, amount_per_user, max_uses, used_count, redeemed_json, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (chat_id) DO UPDATE SET
                        code = EXCLUDED.code,
                        creator_id = EXCLUDED.creator_id,
                        amount_per_user = EXCLUDED.amount_per_user,
                        max_uses = EXCLUDED.max_uses,
                        used_count = EXCLUDED.used_count,
                        redeemed_json = EXCLUDED.redeemed_json
                    """,
                    (
                        int(coupon["chat_id"]), coupon["code"], int(coupon["creator_id"]),
                        int(coupon["amount_per_user"]), int(coupon["max_uses"]),
                        int(coupon["used_count"]), json.dumps(coupon.get("redeemed", [])),
                        float(coupon.get("created_at", now_ts())),
                    ),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def delete_coupon(chat_id: int) -> bool:
    cid = int(chat_id)
    _mem_coupons.pop(cid, None)
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute("DELETE FROM mg_coupons WHERE chat_id = %s", (cid,))
                changed = cursor.rowcount > 0
                db.commit()
                return changed
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return True


def list_all_coupons(limit: int = 15) -> list[dict[str, Any]]:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT chat_id, code, creator_id, amount_per_user, max_uses, used_count "
                    "FROM mg_coupons WHERE used_count < max_uses ORDER BY created_at DESC LIMIT %s",
                    (limit,),
                )
                return [
                    {
                        "chat_id": int(r[0]), "code": r[1], "creator_id": int(r[2]),
                        "amount_per_user": int(r[3]), "max_uses": int(r[4]), "used_count": int(r[5]),
                    }
                    for r in cursor.fetchall()
                ]
        except Exception:
            pass
    return [c for c in _mem_coupons.values() if c["used_count"] < c["max_uses"]][:limit]


# ── Lottery ──────────────────────────────────────────────────────────────

def _next_draw_timestamp() -> float:
    """Next 6:00 PM IST draw (2-day cycle)."""
    now_ist = datetime.now(IST)
    target = now_ist.replace(hour=18, minute=0, second=0, microsecond=0)
    if now_ist >= target:
        target += timedelta(days=2)
    else:
        target += timedelta(days=1)
    return target.timestamp()


def get_or_create_open_lottery() -> dict[str, Any]:
    now = now_ts()
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    "SELECT id, status, pool_coins, starts_at, ends_at "
                    "FROM mg_lottery_draws WHERE status = 'open' ORDER BY id DESC LIMIT 1"
                )
                r = cursor.fetchone()
                if r:
                    return {
                        "id": int(r[0]), "status": r[1], "pool_coins": int(r[2]),
                        "starts_at": float(r[3]), "ends_at": float(r[4]),
                    }
                ends = _next_draw_timestamp()
                cursor.execute(
                    "INSERT INTO mg_lottery_draws (status, pool_coins, starts_at, ends_at) "
                    "VALUES ('open', 0, %s, %s) RETURNING id",
                    (now, ends),
                )
                lid = int(cursor.fetchone()[0])
                db.commit()
                return {"id": lid, "status": "open", "pool_coins": 0, "starts_at": now, "ends_at": ends}
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass
    return {"id": 1, "status": "open", "pool_coins": 0, "starts_at": now, "ends_at": _next_draw_timestamp()}


def get_lottery_ticket_count(draw_id: int, user_id: int) -> int:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT ticket_count FROM mg_lottery_tickets WHERE draw_id = %s AND user_id = %s",
                    (int(draw_id), int(user_id)),
                )
                r = cursor.fetchone()
                return int(r[0]) if r else 0
        except Exception:
            pass
    return 0


def buy_lottery_tickets(draw_id: int, user_id: int, username: str | None, full_name: str | None, count: int, cost: int) -> None:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    """
                    INSERT INTO mg_lottery_tickets (draw_id, user_id, username, full_name, ticket_count, spent)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (draw_id, user_id) DO UPDATE SET
                        username = COALESCE(EXCLUDED.username, mg_lottery_tickets.username),
                        full_name = COALESCE(EXCLUDED.full_name, mg_lottery_tickets.full_name),
                        ticket_count = mg_lottery_tickets.ticket_count + EXCLUDED.ticket_count,
                        spent = mg_lottery_tickets.spent + EXCLUDED.spent
                    """,
                    (int(draw_id), int(user_id), username, full_name, int(count), int(cost)),
                )
                cursor.execute(
                    "UPDATE mg_lottery_draws SET pool_coins = pool_coins + %s WHERE id = %s",
                    (int(cost), int(draw_id)),
                )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_lottery_entries(draw_id: int) -> list[dict[str, Any]]:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT user_id, username, full_name, ticket_count, spent "
                    "FROM mg_lottery_tickets WHERE draw_id = %s ORDER BY ticket_count DESC",
                    (int(draw_id),),
                )
                return [
                    {
                        "user_id": int(r[0]), "username": r[1], "full_name": r[2],
                        "ticket_count": int(r[3]), "spent": int(r[4]),
                    }
                    for r in cursor.fetchall()
                ]
        except Exception:
            pass
    return []


def finalize_lottery_draw(draw_id: int, winners: list[dict[str, Any]]) -> None:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    "UPDATE mg_lottery_draws SET status = 'drawn', winners_json = %s, drawn_at = %s WHERE id = %s",
                    (json.dumps(winners), now_ts(), int(draw_id)),
                )
                for w in winners:
                    cursor.execute(
                        "UPDATE mg_users SET coins = coins + %s WHERE user_id = %s",
                        (int(w["prize"]), int(w["user_id"])),
                    )
                db.commit()
        except Exception:
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass


def get_last_lottery_winners() -> dict[str, Any] | None:
    if ensure_tables():
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    "SELECT id, pool_coins, winners_json, drawn_at FROM mg_lottery_draws "
                    "WHERE status = 'drawn' ORDER BY id DESC LIMIT 1"
                )
                r = cursor.fetchone()
                if r:
                    return {
                        "id": int(r[0]), "pool_coins": int(r[1]),
                        "winners": json.loads(r[2] or "[]"),
                        "drawn_at": float(r[3]) if r[3] else None,
                    }
        except Exception:
            pass
    return None

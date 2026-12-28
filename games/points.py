"""Dedicated points system for UNO, Connect 4, and Tic-Tac-Toe.

Each game maintains its own isolated PostgreSQL table and leaderboard —
completely separate from Demon Slayer Hunt's ``slayer_points`` economy:

- UNO:          ``uno_points``  (1 win = 10 UNO Points)
- Connect 4:    ``c4_points``   (1 win = 5 C4 Points)
- Tic-Tac-Toe:  ``ttt_points``  (1 win = 1 TTT Point)

Tables are created lazily on first use with a graceful in-memory fallback
if the database is temporarily unavailable.
"""

from __future__ import annotations

import html
import logging
import threading
from typing import Any

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

log = logging.getLogger("muichiro.game_points")

_db_lock = threading.RLock()
_tables_ready = False

GAME_CONFIGS: dict[str, dict[str, Any]] = {
    "uno": {
        "table": "uno_points",
        "label": "UNO Points",
        "unit_singular": "UNO Point",
        "unit_plural": "UNO Points",
        "short_name": "UNO",
        "emoji": "🃏",
        "win_points": 10,
        "points_cmds": ["unopoints", "unobal"],
        "top_cmds": ["unotop", "unotop5"],
    },
    "c4": {
        "table": "c4_points",
        "label": "C4 Points",
        "unit_singular": "C4 Point",
        "unit_plural": "C4 Points",
        "short_name": "Connect 4",
        "emoji": "🔴",
        "win_points": 5,
        "points_cmds": ["c4points", "c4bal"],
        "top_cmds": ["c4top", "c4top5"],
    },
    "ttt": {
        "table": "ttt_points",
        "label": "TTT Points",
        "unit_singular": "TTT Point",
        "unit_plural": "TTT Points",
        "short_name": "Tic-Tac-Toe",
        "emoji": "❌",
        "win_points": 1,
        "points_cmds": ["tttpoints", "tttbal"],
        "top_cmds": ["ttttop", "ttttop5"],
    },
}

# In-memory fallback keyed by game_key -> user_id -> row dict
_mem_store: dict[str, dict[int, dict[str, Any]]] = {k: {} for k in GAME_CONFIGS}


def _get_config(game_key: str) -> dict[str, Any]:
    cfg = GAME_CONFIGS.get(game_key)
    if cfg is None:
        raise ValueError(f"Unsupported game key: {game_key!r}")
    return cfg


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
            for cfg in GAME_CONFIGS.values():
                table = cfg["table"]
                cursor.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS {table} (
                        user_id BIGINT PRIMARY KEY,
                        username TEXT,
                        full_name TEXT,
                        points BIGINT NOT NULL DEFAULT 0,
                        wins INTEGER NOT NULL DEFAULT 0,
                        losses INTEGER NOT NULL DEFAULT 0,
                        draws INTEGER NOT NULL DEFAULT 0,
                        matches INTEGER NOT NULL DEFAULT 0,
                        win_streak INTEGER NOT NULL DEFAULT 0,
                        best_streak INTEGER NOT NULL DEFAULT 0,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            db.commit()
            _tables_ready = True
            return True
    except Exception as exc:
        log.warning("Game points DB unavailable; using in-memory fallback: %s", exc)
        try:
            _, db = _get_db()
            db.rollback()
        except Exception:
            pass
        return False


def setup_game_points_tables() -> bool:
    """Explicitly initialize the dedicated UNO, C4, and TTT points tables."""
    return _ensure_tables()


def _unit_for(game_key: str, amount: int) -> str:
    cfg = _get_config(game_key)
    return cfg["unit_singular"] if abs(int(amount)) == 1 else cfg["unit_plural"]


def format_win_bonus(game_key: str, points_earned: int | None = None) -> str:
    """Return a clean HTML reward line for a game victory message."""
    cfg = _get_config(game_key)
    amount = cfg["win_points"] if points_earned is None else int(points_earned)
    if amount <= 0:
        return ""
    unit = _unit_for(game_key, amount)
    return f"💰 <b>+{amount} {unit}</b>"


def _normalize_username(username: str | None) -> str | None:
    if not username:
        return None
    clean = str(username).strip()
    if not clean:
        return None
    return clean if clean.startswith("@") else f"@{clean}"


def _extract_user_fields(user: Any) -> tuple[int, str | None, str | None, bool]:
    """Extract (user_id, username, full_name, is_bot) from a Telegram or UNO user."""
    if user is None:
        return 0, None, None, True
    if isinstance(user, int):
        return int(user), None, None, False
    uid = int(getattr(user, "id", 0) or 0)
    username = _normalize_username(getattr(user, "username", None))
    full_name = (
        getattr(user, "full_name", None)
        or getattr(user, "name", None)
        or getattr(user, "first_name", None)
    )
    if full_name is not None:
        full_name = str(full_name).strip() or None
    is_bot = bool(getattr(user, "is_bot", False))
    return uid, username, full_name, is_bot


def _update_mem(
    game_key: str,
    user_id: int,
    username: str | None,
    full_name: str | None,
    *,
    points_inc: int,
    win_inc: int,
    loss_inc: int,
    draw_inc: int,
) -> dict[str, Any]:
    bucket = _mem_store[game_key]
    row = bucket.setdefault(
        user_id,
        {
            "user_id": user_id,
            "username": None,
            "full_name": None,
            "points": 0,
            "wins": 0,
            "losses": 0,
            "draws": 0,
            "matches": 0,
            "win_streak": 0,
            "best_streak": 0,
        },
    )
    if username:
        row["username"] = username
    if full_name:
        row["full_name"] = full_name
    row["points"] += points_inc
    row["wins"] += win_inc
    row["losses"] += loss_inc
    row["draws"] += draw_inc
    row["matches"] += 1
    if win_inc:
        row["win_streak"] += 1
        row["best_streak"] = max(row["best_streak"], row["win_streak"])
    elif loss_inc:
        row["win_streak"] = 0
    return dict(row)


def record_game_result(
    game_key: str,
    user_id: int,
    username: str | None = None,
    full_name: str | None = None,
    *,
    outcome: str = "win",
    is_bot: bool = False,
) -> int:
    """Record a match outcome in the game's dedicated points table.

    ``outcome`` must be one of ``"win"``, ``"loss"``, or ``"draw"``.
    Returns the points awarded (``> 0`` only on ``"win"``).
    """
    cfg = _get_config(game_key)
    if outcome not in {"win", "loss", "draw"}:
        raise ValueError(f"Unsupported outcome: {outcome!r}")
    if is_bot or not user_id or int(user_id) <= 0:
        return 0

    uid = int(user_id)
    norm_username = _normalize_username(username)
    clean_name = (str(full_name).strip() or None) if full_name else None

    win_inc = 1 if outcome == "win" else 0
    loss_inc = 1 if outcome == "loss" else 0
    draw_inc = 1 if outcome == "draw" else 0
    points_inc = int(cfg["win_points"]) if win_inc else 0

    _update_mem(
        game_key,
        uid,
        norm_username,
        clean_name,
        points_inc=points_inc,
        win_inc=win_inc,
        loss_inc=loss_inc,
        draw_inc=draw_inc,
    )

    if _ensure_tables():
        table = cfg["table"]
        try:
            with _db_lock:
                cursor, db = _get_db()
                if win_inc:
                    streak_expr = f"{table}.win_streak + 1"
                    best_expr = f"GREATEST({table}.best_streak, {table}.win_streak + 1)"
                    init_streak = 1
                elif loss_inc:
                    streak_expr = "0"
                    best_expr = f"{table}.best_streak"
                    init_streak = 0
                else:
                    streak_expr = f"{table}.win_streak"
                    best_expr = f"{table}.best_streak"
                    init_streak = 0

                cursor.execute(
                    f"""
                    INSERT INTO {table} (
                        user_id, username, full_name,
                        points, wins, losses, draws, matches,
                        win_streak, best_streak, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, %s, CURRENT_TIMESTAMP)
                    ON CONFLICT (user_id) DO UPDATE SET
                        username = COALESCE(EXCLUDED.username, {table}.username),
                        full_name = COALESCE(EXCLUDED.full_name, {table}.full_name),
                        points = {table}.points + EXCLUDED.points,
                        wins = {table}.wins + EXCLUDED.wins,
                        losses = {table}.losses + EXCLUDED.losses,
                        draws = {table}.draws + EXCLUDED.draws,
                        matches = {table}.matches + 1,
                        win_streak = {streak_expr},
                        best_streak = {best_expr},
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        uid,
                        norm_username,
                        clean_name,
                        points_inc,
                        win_inc,
                        loss_inc,
                        draw_inc,
                        init_streak,
                        init_streak,
                    ),
                )
                db.commit()
        except Exception as exc:
            log.warning("Failed to record %s result for user %s: %s", game_key, uid, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    return points_inc


def award_game_win(
    game_key: str,
    user: Any,
    *,
    full_name: str | None = None,
    username: str | None = None,
) -> int:
    """Award win points for ``game_key`` to ``user``. Returns points awarded."""
    uid, u_name, f_name, is_bot = _extract_user_fields(user)
    return record_game_result(
        game_key,
        uid,
        username=username or u_name,
        full_name=full_name or f_name,
        outcome="win",
        is_bot=is_bot,
    )


def record_game_loss(
    game_key: str,
    user: Any,
    *,
    full_name: str | None = None,
    username: str | None = None,
) -> None:
    """Record a loss for ``user`` in ``game_key`` (resets streak)."""
    uid, u_name, f_name, is_bot = _extract_user_fields(user)
    record_game_result(
        game_key,
        uid,
        username=username or u_name,
        full_name=full_name or f_name,
        outcome="loss",
        is_bot=is_bot,
    )


def record_game_draw(
    game_key: str,
    user: Any,
    *,
    full_name: str | None = None,
    username: str | None = None,
) -> None:
    """Record a draw for ``user`` in ``game_key`` (keeps streak intact)."""
    uid, u_name, f_name, is_bot = _extract_user_fields(user)
    record_game_result(
        game_key,
        uid,
        username=username or u_name,
        full_name=full_name or f_name,
        outcome="draw",
        is_bot=is_bot,
    )


def get_game_points_profile(game_key: str, user_id: int) -> dict[str, Any]:
    """Fetch a player's dedicated points & stats profile for ``game_key``."""
    cfg = _get_config(game_key)
    uid = int(user_id)
    default = {
        "user_id": uid,
        "username": None,
        "full_name": None,
        "points": 0,
        "wins": 0,
        "losses": 0,
        "draws": 0,
        "matches": 0,
        "win_streak": 0,
        "best_streak": 0,
        "rank": None,
    }

    if _ensure_tables():
        table = cfg["table"]
        try:
            with _db_lock:
                cursor, db = _get_db()
                cursor.execute(
                    f"""
                    SELECT username, full_name, points, wins, losses, draws,
                           matches, win_streak, best_streak
                    FROM {table}
                    WHERE user_id = %s
                    """,
                    (uid,),
                )
                row = cursor.fetchone()
                if not row:
                    return default
                pts = int(row[2] or 0)
                wins = int(row[3] or 0)
                cursor.execute(
                    f"""
                    SELECT COUNT(*) + 1
                    FROM {table}
                    WHERE points > %s OR (points = %s AND wins > %s)
                    """,
                    (pts, pts, wins),
                )
                rank_row = cursor.fetchone()
                rank = int(rank_row[0]) if rank_row and rank_row[0] else None
                profile = {
                    "user_id": uid,
                    "username": row[0],
                    "full_name": row[1],
                    "points": pts,
                    "wins": wins,
                    "losses": int(row[4] or 0),
                    "draws": int(row[5] or 0),
                    "matches": int(row[6] or 0),
                    "win_streak": int(row[7] or 0),
                    "best_streak": int(row[8] or 0),
                    "rank": rank,
                }
                _mem_store[game_key][uid] = {k: v for k, v in profile.items() if k != "rank"}
                return profile
        except Exception as exc:
            log.warning("Failed to fetch %s profile for %s: %s", game_key, uid, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    mem = _mem_store[game_key].get(uid)
    if not mem:
        return default
    profile = dict(mem)
    higher = sum(
        1
        for other in _mem_store[game_key].values()
        if (other["points"], other["wins"]) > (profile["points"], profile["wins"])
    )
    profile["rank"] = higher + 1
    return profile


def get_game_top(game_key: str, limit: int = 5) -> list[dict[str, Any]]:
    """Fetch top players for a single game's dedicated leaderboard."""
    cfg = _get_config(game_key)
    lim = max(1, min(25, int(limit)))

    if _ensure_tables():
        table = cfg["table"]
        try:
            with _db_lock:
                cursor, _ = _get_db()
                cursor.execute(
                    f"""
                    SELECT user_id, username, full_name, points, wins, matches, win_streak
                    FROM {table}
                    WHERE points > 0 OR wins > 0
                    ORDER BY points DESC, wins DESC, updated_at ASC
                    LIMIT %s
                    """,
                    (lim,),
                )
                rows = cursor.fetchall()
            return [
                {
                    "user_id": int(r[0]),
                    "username": r[1],
                    "full_name": r[2],
                    "points": int(r[3] or 0),
                    "wins": int(r[4] or 0),
                    "matches": int(r[5] or 0),
                    "win_streak": int(r[6] or 0),
                }
                for r in rows
            ]
        except Exception as exc:
            log.warning("Failed to fetch %s leaderboard: %s", game_key, exc)
            try:
                _, db = _get_db()
                db.rollback()
            except Exception:
                pass

    entries = [
        dict(v)
        for v in _mem_store[game_key].values()
        if v["points"] > 0 or v["wins"] > 0
    ]
    entries.sort(key=lambda r: (r["points"], r["wins"]), reverse=True)
    return entries[:lim]


def get_user_all_game_points(user_id: int) -> dict[str, dict[str, Any]]:
    """Return all three separate game point profiles (never merged with Slayer Points)."""
    return {key: get_game_points_profile(key, user_id) for key in ("uno", "c4", "ttt")}


# ── Telegram command helpers ────────────────────────────────────────────────

def _user_mention_html(user_id: int, full_name: str | None, username: str | None = None) -> str:
    label = (full_name or username or "Player").strip() or "Player"
    return f'<a href="tg://user?id={int(user_id)}">{html.escape(label)}</a>'


def _leaderboard_name(row: dict[str, Any]) -> str:
    raw = row.get("username") or row.get("full_name") or "Unknown Player"
    return html.escape(str(raw))


async def _resolve_target_user(update: Update):
    msg = update.effective_message
    if not msg:
        return None
    if getattr(msg, "sender_chat", None):
        await msg.reply_text(
            "⚠️ <b>Game points are only available to real Telegram users.</b>",
            parse_mode=ParseMode.HTML,
        )
        return None

    user = update.effective_user
    if not user or user.is_bot:
        return None

    if msg.reply_to_message and msg.reply_to_message.from_user:
        replied = msg.reply_to_message.from_user
        if replied.is_bot:
            await msg.reply_text(
                "🤖 <i>Muichiro ignores bots.</i>",
                parse_mode=ParseMode.HTML,
            )
            return None
        return replied
    return user


def _build_points_card(game_key: str, user: Any, profile: dict[str, Any]) -> str:
    cfg = _get_config(game_key)
    emoji = cfg["emoji"]
    label = cfg["label"]
    short_name = cfg["short_name"]
    win_pts = cfg["win_points"]
    unit = _unit_for(game_key, profile["points"])
    win_unit = _unit_for(game_key, win_pts)

    matches = profile["matches"]
    wins = profile["wins"]
    losses = profile["losses"]
    draws = profile["draws"]
    win_rate = (wins / matches * 100.0) if matches > 0 else 0.0
    rank_text = f"#{profile['rank']:,}" if profile.get("rank") else "—"
    mention = _user_mention_html(user.id, getattr(user, "full_name", None), getattr(user, "username", None))
    top_cmd = cfg["top_cmds"][0]

    draw_line = f"• <b>Draws:</b> {draws:,}\n" if game_key in {"ttt", "c4"} else ""

    return (
        f"{emoji} <b>{label.upper()}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>Player:</b> {mention}\n"
        f"💰 <b>{label}:</b> <b>{profile['points']:,}</b> {unit}\n"
        f"🌍 <b>Global Rank:</b> {rank_text}\n\n"
        f"📊 <b>{short_name} Record:</b>\n"
        f"• <b>Matches:</b> {matches:,}\n"
        f"• <b>Wins:</b> {wins:,} ({win_rate:.1f}%)\n"
        f"• <b>Losses:</b> {losses:,}\n"
        f"{draw_line}"
        f"• <b>Win Streak:</b> {profile['win_streak']:,} (Best: {profile['best_streak']:,})\n\n"
        f"🏅 <i>1 {short_name} win = +{win_pts} {win_unit}</i>\n"
        f"🏆 <i>Leaderboard:</i> <code>/{top_cmd}</code>"
    )


def _build_top_card(game_key: str, rows: list[dict[str, Any]]) -> str:
    cfg = _get_config(game_key)
    emoji = cfg["emoji"]
    label = cfg["label"]
    short_name = cfg["short_name"]
    win_pts = cfg["win_points"]
    win_unit = _unit_for(game_key, win_pts)

    if not rows:
        return (
            f"{emoji} <b>TOP 5 • {label.upper()}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"<i>No {short_name} points have been earned yet!</i>\n"
            f"Win a match to earn <b>+{win_pts} {win_unit}</b>."
        )

    medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
    lines = []
    for idx, row in enumerate(rows[:5]):
        medal = medals[idx] if idx < len(medals) else f"{idx + 1}."
        name = _leaderboard_name(row)
        pts = row["points"]
        unit = _unit_for(game_key, pts)
        wins = row["wins"]
        lines.append(
            f"{medal} <b>{name}</b>\n"
            f"    💰 {pts:,} {unit} • 🏆 {wins:,} wins"
        )

    return (
        f"{emoji} <b>TOP 5 • {label.upper()}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        + "\n\n".join(lines)
        + f"\n\n<i>1 {short_name} win = +{win_pts} {win_unit}</i>"
    )


def _make_points_handler(game_key: str):
    async def _handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        if not msg:
            return
        target = await _resolve_target_user(update)
        if not target:
            return
        profile = get_game_points_profile(game_key, target.id)
        await msg.reply_text(
            _build_points_card(game_key, target, profile),
            parse_mode=ParseMode.HTML,
        )

    return _handler


def _make_top_handler(game_key: str):
    async def _handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        if not msg:
            return
        rows = get_game_top(game_key, limit=5)
        await msg.reply_text(
            _build_top_card(game_key, rows),
            parse_mode=ParseMode.HTML,
        )

    return _handler


async def gamepoints_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display all three dedicated game balances separately (not merged with Slayer Points)."""
    msg = update.effective_message
    if not msg:
        return
    target = await _resolve_target_user(update)
    if not target:
        return
    profiles = get_user_all_game_points(target.id)
    mention = _user_mention_html(target.id, getattr(target, "full_name", None), getattr(target, "username", None))

    sections = []
    for key in ("uno", "c4", "ttt"):
        cfg = GAME_CONFIGS[key]
        prof = profiles[key]
        rank_text = f"#{prof['rank']:,}" if prof.get("rank") else "—"
        win_unit = _unit_for(key, cfg["win_points"])
        sections.append(
            f"{cfg['emoji']} <b>{cfg['label']}:</b> <b>{prof['points']:,}</b>\n"
            f"   🏆 {prof['wins']:,} wins • Rank {rank_text} <i>(+{cfg['win_points']} {win_unit}/win)</i>"
        )

    await msg.reply_text(
        "🎮 <b>DEDICATED GAME POINTS</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>Player:</b> {mention}\n\n"
        + "\n\n".join(sections)
        + "\n\n"
        "<i>Each game has its own separate points &amp; leaderboard — "
        "completely independent from Demon Hunt's Slayer Points.</i>\n"
        "📌 <code>/unopoints</code> • <code>/c4points</code> • <code>/tttpoints</code>\n"
        "🏆 <code>/unotop</code> • <code>/c4top</code> • <code>/ttttop</code>",
        parse_mode=ParseMode.HTML,
    )


def get_game_points_handlers() -> list:
    """Return all PTB CommandHandlers for UNO, Connect 4, and TTT points."""
    handlers = [
        CommandHandler(["gamepoints", "gpoints"], gamepoints_command),
    ]
    for key, cfg in GAME_CONFIGS.items():
        handlers.append(CommandHandler(cfg["points_cmds"], _make_points_handler(key)))
        handlers.append(CommandHandler(cfg["top_cmds"], _make_top_handler(key)))
    return handlers

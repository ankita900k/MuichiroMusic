"""Rose-style protection suite: antiraid, locks, allowlist, blocklist, antiflood, service/channel/command cleaners."""
from __future__ import annotations

from collections import deque
import html
import re
import time
from typing import Any

from telegram import Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import CommandHandler, ContextTypes, MessageHandler, filters

from core.error_handler import safe_handler
from gc_manager import db as gcdb
from gc_manager.helpers import (
    execute_action,
    format_duration,
    is_exempt,
    is_update_admin,
    parse_bool,
    parse_duration,
    require_group_admin,
    send_action_notice,
    send_log,
    user_mention,
)

# Bounded in-memory runtime trackers (pruned by core/ram_manager.py).
_flood_state: dict[int, tuple[int, int, float]] = {}          # chat_id -> (user_id, count, window_start)
_flood_timed: dict[tuple[int, int], deque[float]] = {}        # (chat_id, user_id) -> timestamps
_join_history: dict[int, deque[float]] = {}                   # chat_id -> join timestamps (60s window)

_URL_RE = re.compile(r"(?:https?://|t\.me/|www\.)\S+", re.IGNORECASE)
_INVITE_RE = re.compile(r"(?:https?://)?t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]+", re.IGNORECASE)
_RTL_RE = re.compile(r"[\u0590-\u05FF\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s\-()]{7,}\d)(?!\d)")

LOCK_TYPES: tuple[str, ...] = (
    "all", "text", "url", "invite", "sticker", "gif", "media", "photo", "video",
    "audio", "voice", "document", "forward", "forwardchannel", "forwarduser",
    "contact", "location", "poll", "game", "inline", "bots", "anonchannel",
    "rtl", "command", "button", "email", "phone", "spoiler", "story", "emoji",
)

_RAID_MODES = {"kick", "ban", "mute", "tban", "tmute"}
_BLOCKLIST_MODES = {"nothing", "delete", "warn", "mute", "kick", "ban", "tmute", "tban"}
_CLEAN_CMD_CATS = {"all", "admin", "user", "other"}


def prune_runtime_state() -> int:
    """Drop stale antiflood and join-rate entries to keep RAM flat."""
    now = time.monotonic()
    removed = 0
    for cid, (_, _, ts) in list(_flood_state.items()):
        if now - ts > 600:
            _flood_state.pop(cid, None)
            removed += 1
    for key, dq in list(_flood_timed.items()):
        while dq and now - dq[0] > 300:
            dq.popleft()
        if not dq:
            _flood_timed.pop(key, None)
            removed += 1
    for cid, dq in list(_join_history.items()):
        while dq and now - dq[0] > 120:
            dq.popleft()
        if not dq:
            _join_history.pop(cid, None)
            removed += 1
    return removed


def clear_runtime_state() -> None:
    _flood_state.clear()
    _flood_timed.clear()
    _join_history.clear()


def record_join_and_check_autoantiraid(chat_id: int) -> bool:
    """Track join bursts and auto-enable antiraid when threshold is hit."""
    cfg = gcdb.get_settings(chat_id)
    if not cfg.get("autoantiraid"):
        return False
    now = time.monotonic()
    dq = _join_history.setdefault(int(chat_id), deque(maxlen=100))
    while dq and now - dq[0] > 60:
        dq.popleft()
    dq.append(now)
    threshold = max(3, int(cfg.get("autoantiraid_threshold") or 15))
    if len(dq) >= threshold:
        raid_secs = max(60, int(cfg.get("raidtime") or 21600))
        gcdb.update_settings(chat_id, antiraid=True, antiraid_until=time.time() + raid_secs)
        dq.clear()
        return True
    return False


def is_antiraid_active(chat_id: int) -> bool:
    cfg = gcdb.get_settings(chat_id)
    if not cfg.get("antiraid"):
        return False
    until = float(cfg.get("antiraid_until") or 0)
    if until > 0 and time.time() >= until:
        gcdb.update_settings(chat_id, antiraid=False, antiraid_until=0)
        return False
    return True


def _match_lock(msg: Any, lock_type: str) -> bool:
    text = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "")
    entities = list(getattr(msg, "entities", None) or []) + list(getattr(msg, "caption_entities", None) or [])
    if lock_type == "all":
        return True
    if lock_type == "text":
        return bool(getattr(msg, "text", None))
    if lock_type == "url":
        return bool(_URL_RE.search(text)) or any(getattr(e, "type", "") in ("url", "text_link") for e in entities)
    if lock_type == "invite":
        return bool(_INVITE_RE.search(text))
    if lock_type == "sticker":
        return bool(getattr(msg, "sticker", None))
    if lock_type == "gif":
        return bool(getattr(msg, "animation", None))
    if lock_type == "photo":
        return bool(getattr(msg, "photo", None))
    if lock_type == "video":
        return bool(getattr(msg, "video", None) or getattr(msg, "video_note", None))
    if lock_type == "audio":
        return bool(getattr(msg, "audio", None))
    if lock_type == "voice":
        return bool(getattr(msg, "voice", None))
    if lock_type == "document":
        return bool(getattr(msg, "document", None))
    if lock_type == "media":
        return any(getattr(msg, a, None) for a in ("photo", "video", "video_note", "audio", "voice", "document", "animation", "sticker"))
    if lock_type == "forward":
        return bool(getattr(msg, "forward_origin", None))
    if lock_type == "forwardchannel":
        origin = getattr(msg, "forward_origin", None)
        return bool(origin and getattr(origin, "type", "") == "channel")
    if lock_type == "forwarduser":
        origin = getattr(msg, "forward_origin", None)
        return bool(origin and getattr(origin, "type", "") in ("user", "hidden_user"))
    if lock_type == "contact":
        return bool(getattr(msg, "contact", None))
    if lock_type == "location":
        return bool(getattr(msg, "location", None) or getattr(msg, "venue", None))
    if lock_type == "poll":
        return bool(getattr(msg, "poll", None))
    if lock_type == "game":
        return bool(getattr(msg, "game", None))
    if lock_type == "inline":
        return bool(getattr(msg, "via_bot", None))
    if lock_type == "anonchannel":
        sc = getattr(msg, "sender_chat", None)
        return bool(sc and getattr(sc, "type", "") == "channel" and int(sc.id) != int(msg.chat.id))
    if lock_type == "rtl":
        return bool(_RTL_RE.search(text))
    if lock_type == "command":
        return text.lstrip().startswith("/")
    if lock_type == "button":
        return bool(getattr(msg, "reply_markup", None))
    if lock_type == "email":
        return bool(_EMAIL_RE.search(text))
    if lock_type == "phone":
        return bool(_PHONE_RE.search(text))
    if lock_type == "spoiler":
        return any(getattr(e, "type", "") == "spoiler" for e in entities)
    if lock_type == "story":
        return bool(getattr(msg, "story", None))
    if lock_type == "emoji":
        return any(getattr(e, "type", "") == "custom_emoji" for e in entities)
    return False


# ── Anti-raid commands ─────────────────────────────────────────────────────

@safe_handler("antiraid")
async def antiraid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    cfg = gcdb.get_settings(chat.id)
    if not context.args:
        active = is_antiraid_active(chat.id)
        until = float(cfg.get("antiraid_until") or 0)
        rem = format_duration(int(until - time.time())) if active and until > time.time() else "∞"
        await update.effective_message.reply_text(
            f"🛡 <b>Anti-Raid:</b> {'ON' if active else 'OFF'}\n"
            f"• Mode: <code>{cfg.get('raidmode')}</code>\n"
            f"• Duration: <code>{format_duration(int(cfg.get('raidtime') or 21600))}</code> (remaining: {rem})\n"
            f"• Action time: <code>{format_duration(int(cfg.get('raidactiontime') or 3600))}</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    arg = context.args[0].lower()
    flag = parse_bool(arg)
    if flag is None:
        secs = parse_duration(arg)
        if secs is None:
            await update.effective_message.reply_text("Usage: /antiraid <on|off|duration>")
            return
        gcdb.update_settings(chat.id, antiraid=True, antiraid_until=time.time() + secs)
        await update.effective_message.reply_text(f"🛡 Anti-raid enabled for <b>{format_duration(secs)}</b>.", parse_mode=ParseMode.HTML)
        return
    until = time.time() + int(cfg.get("raidtime") or 21600) if flag else 0
    gcdb.update_settings(chat.id, antiraid=flag, antiraid_until=until)
    await update.effective_message.reply_text(f"🛡 Anti-raid turned <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("raidmode")
async def raidmode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text(f"Current raid mode: <code>{gcdb.get_settings(chat.id).get('raidmode')}</code>", parse_mode=ParseMode.HTML)
        return
    mode = context.args[0].lower()
    if mode not in _RAID_MODES:
        await update.effective_message.reply_text(f"Choose one of: {', '.join(sorted(_RAID_MODES))}")
        return
    gcdb.update_settings(chat.id, raidmode=mode)
    await update.effective_message.reply_text(f"✅ Raid mode set to <b>{mode}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("raidtime")
async def raidtime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text(f"Raid time: <code>{format_duration(int(gcdb.get_settings(chat.id).get('raidtime') or 21600))}</code>", parse_mode=ParseMode.HTML)
        return
    secs = parse_duration(context.args[0])
    if not secs or secs < 60:
        await update.effective_message.reply_text("Usage: /raidtime <duration> (e.g. 1h, 6h, 1d)")
        return
    gcdb.update_settings(chat.id, raidtime=secs)
    await update.effective_message.reply_text(f"✅ Raid time set to <b>{format_duration(secs)}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("raidactiontime")
async def raidactiontime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text(f"Raid action time: <code>{format_duration(int(gcdb.get_settings(chat.id).get('raidactiontime') or 3600))}</code>", parse_mode=ParseMode.HTML)
        return
    secs = parse_duration(context.args[0])
    if not secs or secs < 60:
        await update.effective_message.reply_text("Usage: /raidactiontime <duration> (e.g. 30m, 1h, 1d)")
        return
    gcdb.update_settings(chat.id, raidactiontime=secs)
    await update.effective_message.reply_text(f"✅ Raid action time set to <b>{format_duration(secs)}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("autoantiraid")
async def autoantiraid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    cfg = gcdb.get_settings(chat.id)
    if not context.args:
        await update.effective_message.reply_text(
            f"Auto anti-raid: <b>{'ON' if cfg.get('autoantiraid') else 'OFF'}</b> (threshold: {cfg.get('autoantiraid_threshold')} joins/min)",
            parse_mode=ParseMode.HTML,
        )
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        if context.args[0].isdigit():
            thr = max(3, min(int(context.args[0]), 100))
            gcdb.update_settings(chat.id, autoantiraid=True, autoantiraid_threshold=thr)
            await update.effective_message.reply_text(f"✅ Auto anti-raid enabled at <b>{thr} joins/min</b>.", parse_mode=ParseMode.HTML)
            return
        await update.effective_message.reply_text("Usage: /autoantiraid <on|off|threshold>")
        return
    gcdb.update_settings(chat.id, autoantiraid=flag)
    await update.effective_message.reply_text(f"✅ Auto anti-raid turned <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("setautoantiraid")
async def setautoantiraid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /setautoantiraid <joins_per_minute> (3-100)")
        return
    thr = max(3, min(int(context.args[0]), 100))
    gcdb.update_settings(update.effective_chat.id, autoantiraid=True, autoantiraid_threshold=thr)
    await update.effective_message.reply_text(f"✅ Auto anti-raid threshold set to <b>{thr} joins/min</b>.", parse_mode=ParseMode.HTML)


# ── Locks ──────────────────────────────────────────────────────────────────

@safe_handler("lock")
async def lock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text(f"Usage: /lock <type>\nTypes: {', '.join(LOCK_TYPES)}")
        return
    cfg = gcdb.get_settings(chat.id)
    locks = dict(cfg.get("locks") or {})
    added = []
    for raw in context.args:
        lt = raw.strip().lower()
        if lt in LOCK_TYPES:
            locks[lt] = True
            added.append(lt)
    if not added:
        await update.effective_message.reply_text(f"Unknown lock type(s). Valid: {', '.join(LOCK_TYPES)}")
        return
    gcdb.update_settings(chat.id, locks=locks)
    await update.effective_message.reply_text(f"🔒 Locked: <code>{', '.join(added)}</code>", parse_mode=ParseMode.HTML)


@safe_handler("unlock")
async def unlock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text("Usage: /unlock <type|all>")
        return
    cfg = gcdb.get_settings(chat.id)
    locks = dict(cfg.get("locks") or {})
    removed = []
    for raw in context.args:
        lt = raw.strip().lower()
        if lt == "all":
            locks.clear()
            removed = ["all"]
            break
        if locks.pop(lt, None):
            removed.append(lt)
    gcdb.update_settings(chat.id, locks=locks)
    await update.effective_message.reply_text(
        f"🔓 Unlocked: <code>{', '.join(removed) if removed else 'none'}</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("lockwarns")
async def lockwarns_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text(f"Lock warns: <b>{'ON' if gcdb.get_settings(chat.id).get('lockwarns') else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /lockwarns <on|off>")
        return
    gcdb.update_settings(chat.id, lockwarns=flag)
    await update.effective_message.reply_text(f"✅ Lock warns set to <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("locks")
async def locks_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    cfg = gcdb.get_settings(update.effective_chat.id)
    locks = cfg.get("locks") or {}
    active = sorted(k for k, v in locks.items() if v)
    body = ", ".join(active) if active else "None"
    await update.effective_message.reply_text(
        f"🔒 <b>Active Locks</b> ({len(active)}):\n<code>{html.escape(body)}</code>\n\n"
        f"• Lock warns: <b>{'ON' if cfg.get('lockwarns') else 'OFF'}</b>\n"
        f"• Available: <code>{', '.join(LOCK_TYPES)}</code>",
        parse_mode=ParseMode.HTML,
    )


# ── Allowlist & Blocklist ──────────────────────────────────────────────────

@safe_handler("allowlist")
async def allowlist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        items = sorted(gcdb.get_allowlist(chat.id))
        txt = "\n".join(f"• <code>{html.escape(x)}</code>" for x in items) if items else "None"
        await update.effective_message.reply_text(f"✅ <b>Allowlist</b>:\n{txt}", parse_mode=ParseMode.HTML)
        return
    for item in context.args:
        gcdb.add_allowlist(chat.id, item)
    await update.effective_message.reply_text(f"✅ Added {len(context.args)} item(s) to allowlist.")


@safe_handler("rmallowlist")
async def rmallowlist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /rmallowlist <word|domain>")
        return
    removed = sum(1 for item in context.args if gcdb.remove_allowlist(update.effective_chat.id, item))
    await update.effective_message.reply_text(f"✅ Removed {removed} item(s) from allowlist.")


@safe_handler("addblocklist")
async def addblocklist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /addblocklist <word or phrase> [; reason]")
        return
    raw = " ".join(context.args)
    reason = None
    if ";" in raw:
        raw, reason = raw.split(";", 1)
        reason = reason.strip() or None
    triggers = [t.strip() for t in raw.split(",") if t.strip()]
    for trig in triggers:
        gcdb.add_blocklist(update.effective_chat.id, trig, reason)
    await update.effective_message.reply_text(f"🚫 Added {len(triggers)} blocklist trigger(s).")


@safe_handler("unblocklist")
async def unblocklist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /unblocklist <word or phrase>")
        return
    trig = " ".join(context.args).strip()
    ok = gcdb.remove_blocklist(update.effective_chat.id, trig)
    await update.effective_message.reply_text("✅ Removed from blocklist." if ok else "Not found in blocklist.")


@safe_handler("unblocklistall")
async def unblocklistall_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    count = gcdb.clear_blocklist(update.effective_chat.id)
    await update.effective_message.reply_text(f"✅ Cleared <b>{count}</b> blocklist trigger(s).", parse_mode=ParseMode.HTML)


@safe_handler("blocklist")
async def blocklist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    rows = gcdb.get_blocklist(update.effective_chat.id)
    if not rows:
        await update.effective_message.reply_text("No blocklisted words in this chat.")
        return
    lines = [f"• <code>{html.escape(t)}</code>" + (f" — {html.escape(r)}" if r else "") for t, r in rows[:60]]
    await update.effective_message.reply_text(
        f"🚫 <b>Blocklist</b> ({len(rows)}):\n" + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("blocklistmode")
async def blocklistmode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text(f"Blocklist mode: <code>{gcdb.get_settings(chat.id).get('blocklistmode')}</code>", parse_mode=ParseMode.HTML)
        return
    mode = context.args[0].lower()
    if mode not in _BLOCKLIST_MODES:
        await update.effective_message.reply_text(f"Choose one of: {', '.join(sorted(_BLOCKLIST_MODES))}")
        return
    gcdb.update_settings(chat.id, blocklistmode=mode)
    await update.effective_message.reply_text(f"✅ Blocklist mode set to <b>{mode}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("blocklistdelete")
async def blocklistdelete_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        await update.effective_message.reply_text(f"Blocklist delete: <b>{'ON' if gcdb.get_settings(chat.id).get('blocklistdelete') else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /blocklistdelete <on|off>")
        return
    gcdb.update_settings(chat.id, blocklistdelete=flag)
    await update.effective_message.reply_text(f"✅ Blocklist delete set to <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("blocklistreason")
async def blocklistreason_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    reason = gcdb.get_settings(update.effective_chat.id).get("blocklistreason") or "None"
    await update.effective_message.reply_text(f"🚫 Blocklist default reason:\n<code>{html.escape(reason)}</code>", parse_mode=ParseMode.HTML)


@safe_handler("setblocklistreason")
async def setblocklistreason_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /setblocklistreason <reason>")
        return
    reason = " ".join(context.args)[:300]
    gcdb.update_settings(update.effective_chat.id, blocklistreason=reason)
    await update.effective_message.reply_text("✅ Default blocklist reason updated.")


@safe_handler("resetblocklistreason")
async def resetblocklistreason_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(update.effective_chat.id, blocklistreason=gcdb.DEFAULT_SETTINGS["blocklistreason"])
    await update.effective_message.reply_text("✅ Default blocklist reason reset.")


# ── Anti-flood ─────────────────────────────────────────────────────────────

@safe_handler("flood")
async def flood_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    cfg = gcdb.get_settings(update.effective_chat.id)
    await update.effective_message.reply_text(
        f"🌊 <b>Anti-Flood Settings</b>\n"
        f"• Consecutive limit: <code>{cfg.get('flood_limit') or 'OFF'}</code>\n"
        f"• Timed flood: <code>{cfg.get('flood_timer_count')} msgs / {cfg.get('flood_timer_secs')}s</code>\n"
        f"• Action: <code>{cfg.get('flood_mode')}</code> ({format_duration(int(cfg.get('flood_action_time') or 600))})\n"
        f"• Clear flood msgs: <b>{'ON' if cfg.get('flood_clear') else 'OFF'}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("setflood")
async def setflood_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /setflood <count|off>")
        return
    val = context.args[0].lower()
    if val in {"off", "no", "0"}:
        limit = 0
    elif val.isdigit():
        limit = max(2, min(int(val), 100))
    else:
        await update.effective_message.reply_text("Usage: /setflood <2-100|off>")
        return
    gcdb.update_settings(update.effective_chat.id, flood_limit=limit)
    await update.effective_message.reply_text(
        f"🌊 Anti-flood set to <b>{limit if limit else 'OFF'}</b>.", parse_mode=ParseMode.HTML
    )


@safe_handler("setfloodtimer")
async def setfloodtimer_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /setfloodtimer <count> <duration> OR /setfloodtimer off")
        return
    if context.args[0].lower() in {"off", "no", "0"}:
        gcdb.update_settings(update.effective_chat.id, flood_timer_count=0, flood_timer_secs=0)
        await update.effective_message.reply_text("🌊 Timed anti-flood turned OFF.")
        return
    if len(context.args) < 2 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /setfloodtimer <count> <duration>")
        return
    count = max(2, min(int(context.args[0]), 100))
    secs = parse_duration(context.args[1])
    if not secs or secs < 2 or secs > 300:
        await update.effective_message.reply_text("Duration must be between 2s and 5m.")
        return
    gcdb.update_settings(update.effective_chat.id, flood_timer_count=count, flood_timer_secs=secs)
    await update.effective_message.reply_text(f"🌊 Timed anti-flood set to <b>{count} msgs / {secs}s</b>.", parse_mode=ParseMode.HTML)


@safe_handler("floodmode")
async def floodmode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /floodmode <ban|kick|mute|tban|tmute> [duration]")
        return
    mode = context.args[0].lower()
    if mode not in _RAID_MODES:
        await update.effective_message.reply_text(f"Choose one of: {', '.join(sorted(_RAID_MODES))}")
        return
    secs = parse_duration(context.args[1]) if len(context.args) >= 2 else 600
    gcdb.update_settings(update.effective_chat.id, flood_mode=mode, flood_action_time=secs or 600)
    await update.effective_message.reply_text(f"🌊 Flood mode set to <b>{mode}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("clearflood")
async def clearflood_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /clearflood <on|off>")
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /clearflood <on|off>")
        return
    gcdb.update_settings(update.effective_chat.id, flood_clear=flag)
    await update.effective_message.reply_text(f"✅ Clear flood messages set to <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


# ── Channel, Service, Command & Bot2Bot toggles ────────────────────────────

def _make_bool_toggle(key: str, label: str, forced_value: bool | None = None):
    @safe_handler(key)
    async def _handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not await require_group_admin(update, context):
            return
        chat = update.effective_chat
        if forced_value is not None:
            val = forced_value
        elif context.args:
            val = parse_bool(context.args[0])
            if val is None:
                await update.effective_message.reply_text(f"Usage: /{key} <on|off>")
                return
        else:
            cur = gcdb.get_settings(chat.id).get(key, False)
            await update.effective_message.reply_text(f"{label}: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
            return
        gcdb.update_settings(chat.id, **{key: val})
        await update.effective_message.reply_text(f"✅ {label} turned <b>{'ON' if val else 'OFF'}</b>.", parse_mode=ParseMode.HTML)
    return _handler


antichannelpin_cmd = _make_bool_toggle("antichannelpin", "Anti-channel-pin")
cleanlinked_cmd = _make_bool_toggle("cleanlinked", "Clean linked channel posts")
cleanservice_cmd = _make_bool_toggle("cleanservice", "Clean service messages", True)
keepservice_cmd = _make_bool_toggle("cleanservice", "Clean service messages", False)
bottobot_cmd = _make_bool_toggle("bottobot", "Bot-to-bot")
bottobotskipreview_cmd = _make_bool_toggle("bottobotskipreview", "Bot-to-bot skip review")


@safe_handler("cleancommand")
async def cleancommand_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    cfg = gcdb.get_settings(chat.id)
    cats = set(cfg.get("cleancommand") or [])
    if not context.args:
        txt = ", ".join(sorted(cats)) if cats else "OFF"
        await update.effective_message.reply_text(f"Clean command: <code>{txt}</code>\nCategories: all, admin, user, other", parse_mode=ParseMode.HTML)
        return
    for raw in context.args:
        c = raw.lower()
        if c in _CLEAN_CMD_CATS:
            cats.add(c)
        elif c in {"off", "none", "no"}:
            cats.clear()
    gcdb.update_settings(chat.id, cleancommand=sorted(cats))
    await update.effective_message.reply_text(f"✅ Clean command: <code>{', '.join(sorted(cats)) or 'OFF'}</code>", parse_mode=ParseMode.HTML)


@safe_handler("keepcommand")
async def keepcommand_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    cfg = gcdb.get_settings(chat.id)
    cats = set(cfg.get("cleancommand") or [])
    if not context.args:
        cats.clear()
    else:
        for raw in context.args:
            c = raw.lower()
            if c == "all":
                cats.clear()
            else:
                cats.discard(c)
    gcdb.update_settings(chat.id, cleancommand=sorted(cats))
    await update.effective_message.reply_text(f"✅ Keep command updated. Cleaning: <code>{', '.join(sorted(cats)) or 'OFF'}</code>", parse_mode=ParseMode.HTML)


# ── Unified Enforcement Guards ─────────────────────────────────────────────

async def gc_cleancommand_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    cats = gcdb.get_settings(chat.id).get("cleancommand") or []
    if not cats:
        return
    if "all" in cats or "user" in cats or "other" in cats or "admin" in cats:
        is_adm = await is_update_admin(update, context)
        if "all" in cats or (is_adm and "admin" in cats) or (not is_adm and ("user" in cats or "other" in cats)):
            try:
                await msg.delete()
            except Exception:
                pass


async def gc_enforcement_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Single lightweight pass enforcing service clean, channel clean, locks, blocklist, and antiflood."""
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return

    cfg = gcdb.get_settings(chat.id)

    # 1. Clean service messages
    if cfg.get("cleanservice") and any(
        getattr(msg, attr, None)
        for attr in ("new_chat_members", "left_chat_member", "new_chat_title", "new_chat_photo", "delete_chat_photo", "pinned_message")
    ):
        try:
            await msg.delete()
        except Exception:
            pass
        return

    # 2. Clean linked channel posts & anti-channel-pin
    sc = getattr(msg, "sender_chat", None)
    if sc and getattr(msg, "is_automatic_forward", False):
        if cfg.get("antichannelpin"):
            try:
                await context.bot.unpin_chat_message(chat.id, msg.message_id)
            except Exception:
                pass
        if cfg.get("cleanlinked"):
            try:
                await msg.delete()
            except Exception:
                pass
        return

    # 2b. Enforce anonchannel lock even though Telegram delivers channel posts via Channel_Bot
    locks = cfg.get("locks") or {}
    if sc and getattr(sc, "type", "") == "channel" and int(sc.id) != int(chat.id):
        if locks.get("anonchannel") or locks.get("all"):
            try:
                await msg.delete()
            except Exception:
                pass
            return

    user = update.effective_user
    if not user:
        return
    if user.is_bot and not cfg.get("bottobot"):
        return

    is_adm = await is_update_admin(update, context)
    if is_exempt(chat.id, user.id, is_adm):
        return

    text = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "")
    text_low = text.lower()

    # 3. @admin report trigger
    if cfg.get("reports", True) and text_low.startswith(("@admin", "@admins")):
        try:
            admins = await context.bot.get_chat_administrators(chat.id)
            tags = " ".join(f'<a href="tg://user?id={m.user.id}">\u2063</a>' for m in admins if not m.user.is_bot)
            await msg.reply_text(
                f"🚨 <b>Reported to admins</b> by {user_mention(user)}.{tags}",
                parse_mode=ParseMode.HTML,
            )
            await send_log(context, chat.id, f"🚨 Report in <b>{html.escape(chat.title or '')}</b> by {user_mention(user)}")
        except Exception:
            pass
        return

    # 4. Allowlist bypasses locks & blocklist
    allow = gcdb.get_allowlist(chat.id)
    allowlisted = bool(allow and any(tok in text_low for tok in allow))

    # 5. Locks
    if not allowlisted and locks:
        for lt, enabled in locks.items():
            if enabled and _match_lock(msg, lt):
                action = "warn" if cfg.get("lockwarns") else "delete"
                res = await execute_action(
                    context, chat.id, user, action,
                    reason=f"Locked item: {lt}", message_to_delete=msg,
                )
                if action != "delete":
                    await send_action_notice(context, chat.id, f"🔒 {user_mention(user)} sent locked <code>{lt}</code> ({res}).")
                await send_log(context, chat.id, f"🔒 Lock (<code>{lt}</code>) triggered by {user_mention(user)} → {res}")
                return

    # 6. Blocklist
    if not allowlisted and text_low:
        for trigger, trig_reason in gcdb.get_blocklist(chat.id):
            if trigger and trigger in text_low:
                mode = cfg.get("blocklistmode", "delete")
                reason = trig_reason or cfg.get("blocklistreason") or "Blocklisted content"
                del_msg = msg if cfg.get("blocklistdelete", True) else None
                res = await execute_action(
                    context, chat.id, user, mode,
                    reason=reason, message_to_delete=del_msg,
                )
                if mode not in {"nothing", "delete"}:
                    await send_action_notice(
                        context, chat.id,
                        f"🚫 {user_mention(user)} triggered blocklist ({res}).\nReason: {html.escape(reason)}",
                    )
                await send_log(context, chat.id, f"🚫 Blocklist <code>{html.escape(trigger)}</code> by {user_mention(user)} → {res}")
                return

    # 7. Anti-flood (consecutive + timed)
    f_limit = int(cfg.get("flood_limit") or 0)
    ft_count = int(cfg.get("flood_timer_count") or 0)
    ft_secs = int(cfg.get("flood_timer_secs") or 0)
    triggered = False
    now = time.monotonic()

    if f_limit >= 2:
        prev_uid, prev_cnt, _ = _flood_state.get(chat.id, (0, 0, now))
        if prev_uid == user.id:
            prev_cnt += 1
        else:
            prev_cnt = 1
        _flood_state[chat.id] = (user.id, prev_cnt, now)
        if prev_cnt >= f_limit:
            _flood_state.pop(chat.id, None)
            triggered = True

    if not triggered and ft_count >= 2 and ft_secs >= 2:
        key = (chat.id, user.id)
        dq = _flood_timed.setdefault(key, deque(maxlen=100))
        while dq and now - dq[0] > ft_secs:
            dq.popleft()
        dq.append(now)
        if len(dq) >= ft_count:
            dq.clear()
            triggered = True

    if triggered:
        mode = cfg.get("flood_mode", "mute")
        secs = int(cfg.get("flood_action_time") or 600)
        res = await execute_action(
            context, chat.id, user, mode,
            reason="Flooding", duration_secs=secs,
            message_to_delete=msg if cfg.get("flood_clear", True) else None,
        )
        await send_action_notice(context, chat.id, f"🌊 {user_mention(user)} was {res} for flooding.")
        await send_log(context, chat.id, f"🌊 Flood action on {user_mention(user)} → {res}")


def get_protection_handlers() -> list:
    return [
        CommandHandler("antiraid", antiraid_cmd),
        CommandHandler("raidmode", raidmode_cmd),
        CommandHandler("raidtime", raidtime_cmd),
        CommandHandler("raidactiontime", raidactiontime_cmd),
        CommandHandler("autoantiraid", autoantiraid_cmd),
        CommandHandler("setautoantiraid", setautoantiraid_cmd),
        CommandHandler("lock", lock_cmd),
        CommandHandler("unlock", unlock_cmd),
        CommandHandler("lockwarns", lockwarns_cmd),
        CommandHandler("locks", locks_cmd),
        CommandHandler("allowlist", allowlist_cmd),
        CommandHandler("rmallowlist", rmallowlist_cmd),
        CommandHandler("addblocklist", addblocklist_cmd),
        CommandHandler("unblocklist", unblocklist_cmd),
        CommandHandler("unblocklistall", unblocklistall_cmd),
        CommandHandler("blocklist", blocklist_cmd),
        CommandHandler("blocklistmode", blocklistmode_cmd),
        CommandHandler("blocklistdelete", blocklistdelete_cmd),
        CommandHandler(["blocklistreason", "blacklistreason"], blocklistreason_cmd),
        CommandHandler("setblocklistreason", setblocklistreason_cmd),
        CommandHandler("resetblocklistreason", resetblocklistreason_cmd),
        CommandHandler("flood", flood_cmd),
        CommandHandler("clearflood", clearflood_cmd),
        CommandHandler("floodmode", floodmode_cmd),
        CommandHandler("setflood", setflood_cmd),
        CommandHandler(["setfloodtimer", "setfloodtime"], setfloodtimer_cmd),
        CommandHandler("antichannelpin", antichannelpin_cmd),
        CommandHandler(["cleanlinked", "cleanlinkedchannel"], cleanlinked_cmd),
        CommandHandler("cleanservice", cleanservice_cmd),
        CommandHandler(["keepservice", "nocleanservice"], keepservice_cmd),
        CommandHandler("cleancommand", cleancommand_cmd),
        CommandHandler(["keepcommand", "nocleancommand"], keepcommand_cmd),
        CommandHandler(["bottobot", "bot2bot"], bottobot_cmd),
        CommandHandler(["bottobotskipreview", "bot2botskipreview"], bottobotskipreview_cmd),
    ]


def get_protection_guards() -> list[tuple[int, Any]]:
    return [
        (-140, MessageHandler(filters.ChatType.GROUPS & filters.COMMAND, gc_cleancommand_guard)),
        (-50, MessageHandler(filters.ChatType.GROUPS, gc_enforcement_guard)),
    ]

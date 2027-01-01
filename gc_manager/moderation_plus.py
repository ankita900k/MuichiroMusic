"""Rose-style moderation, warnings, approvals, reports, logs, federations, settings & backups."""
from __future__ import annotations

import html
import io
import json
import time
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from core.error_handler import safe_handler
from gc_manager import db as gcdb
from gc_manager.helpers import (
    FULL_PERMISSIONS,
    SUPPORTED_LANGS,
    execute_action,
    format_duration,
    is_update_admin,
    parse_bool,
    parse_duration,
    refresh_admin_cache,
    require_group_admin,
    send_action_notice,
    send_log,
    user_mention,
)
from handlers.moderation import _resolve_moderation_target

_WARN_MODES = {"ban", "kick", "mute", "tban", "tmute"}


# ── Language, Admin UX & Limits ────────────────────────────────────────────

@safe_handler("setlang")
async def setlang_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        cur = gcdb.get_settings(chat.id).get("lang", "en")
        langs = "\n".join(f"• <code>{code}</code> — {name}" for code, name in SUPPORTED_LANGS.items())
        await update.effective_message.reply_text(
            f"🌐 <b>Current Language:</b> <code>{cur}</code>\n\n<b>Available:</b>\n{langs}\n\nUse: <code>/setlang code</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    code = context.args[0].strip().lower()
    if code not in SUPPORTED_LANGS:
        await update.effective_message.reply_text(f"Unknown language. Available: {', '.join(SUPPORTED_LANGS)}")
        return
    gcdb.update_settings(chat.id, lang=code)
    await update.effective_message.reply_text(f"🌐 Language set to <b>{SUPPORTED_LANGS[code]}</b> (<code>{code}</code>).", parse_mode=ParseMode.HTML)


@safe_handler("admincache")
async def admincache_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("❌ This command only works in groups.")
        return
    try:
        ids = await refresh_admin_cache(context, chat.id)
        await update.effective_message.reply_text(f"♻️ Admin cache refreshed (<b>{len(ids)}</b> admins).", parse_mode=ParseMode.HTML)
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ Refresh failed: {html.escape(str(exc))}")


@safe_handler("adminlist")
async def adminlist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("❌ This command only works in groups.")
        return
    try:
        admins = await context.bot.get_chat_administrators(chat.id)
        gcdb.set_cached_admins(chat.id, {int(m.user.id) for m in admins if m.user})
        lines = []
        for m in admins:
            if not m.user:
                continue
            badge = "👑" if m.status == ChatMemberStatus.OWNER else "🛡"
            anon = " (anonymous)" if getattr(m, "is_anonymous", False) else ""
            lines.append(f"{badge} {user_mention(m.user)}{anon}")
        await update.effective_message.reply_text(
            f"👮 <b>Admins in {html.escape(chat.title or 'group')}</b> ({len(lines)}):\n" + "\n".join(lines),
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ Could not list admins: {html.escape(str(exc))}")


def _make_admin_bool_cmd(key: str, label: str):
    @safe_handler(key)
    async def _fn(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not await require_group_admin(update, context):
            return
        chat = update.effective_chat
        if not context.args:
            cur = gcdb.get_settings(chat.id).get(key, False)
            await update.effective_message.reply_text(f"{label}: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
            return
        flag = parse_bool(context.args[0])
        if flag is None:
            await update.effective_message.reply_text(f"Usage: /{key} <on|off>")
            return
        gcdb.update_settings(chat.id, **{key: flag})
        await update.effective_message.reply_text(f"✅ {label} turned <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)
    return _fn


legacyadmin_cmd = _make_admin_bool_cmd("legacyadmin", "Legacy admin mode")
adminerror_cmd = _make_admin_bool_cmd("adminerror", "Admin permission errors")
silentactions_cmd = _make_admin_bool_cmd("silentactions", "Silent actions")
reports_cmd = _make_admin_bool_cmd("reports", "User reports (@admin)")


@safe_handler("anonadmin")
async def anonadmin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await msg.reply_text("❌ This command only works in groups.")
        return
    is_anon_chat = bool(msg and getattr(msg, "sender_chat", None) and int(msg.sender_chat.id) == int(chat.id))
    if not is_anon_chat and not await require_group_admin(update, context):
        return
    if not context.args:
        cur = gcdb.get_settings(chat.id).get("anonadmin", True)
        await msg.reply_text(f"Anonymous admin support: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await msg.reply_text("Usage: /anonadmin <on|off>")
        return
    gcdb.update_settings(chat.id, anonadmin=flag)
    await msg.reply_text(f"✅ Anonymous admin support turned <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("actiontopic")
async def actiontopic_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    msg = update.effective_message
    if context.args and context.args[0].lower() in {"off", "clear", "reset", "none"}:
        gcdb.update_settings(chat.id, actiontopic=None)
        await msg.reply_text("✅ Action topic cleared.")
        return
    topic_id = int(context.args[0]) if context.args and context.args[0].lstrip("-").isdigit() else getattr(msg, "message_thread_id", None)
    if not topic_id:
        cur = gcdb.get_settings(chat.id).get("actiontopic")
        await msg.reply_text(f"Action topic: <code>{cur or 'None'}</code>\nRun inside a forum topic or pass a topic ID.", parse_mode=ParseMode.HTML)
        return
    gcdb.update_settings(chat.id, actiontopic=int(topic_id))
    await msg.reply_text(f"✅ Action topic set to <code>{topic_id}</code>.", parse_mode=ParseMode.HTML)


@safe_handler("limits")
async def limits_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    cfg = gcdb.get_settings(chat.id)
    text = (
        f"📏 <b>Group Limits & Usage</b>\n"
        f"• Notes: <code>{len(gcdb.list_notes(chat.id))}</code>\n"
        f"• Filters: <code>{len(gcdb.get_filters(chat.id))}</code>\n"
        f"• Blocklist: <code>{len(gcdb.get_blocklist(chat.id))}</code>\n"
        f"• Allowlist: <code>{len(gcdb.get_allowlist(chat.id))}</code>\n"
        f"• Approved users: <code>{len(gcdb.get_approvals(chat.id))}</code>\n"
        f"• Active locks: <code>{sum(1 for v in (cfg.get('locks') or {}).values() if v)}</code>\n"
        f"• Warn limit: <code>{cfg.get('warnlimit', 3)}</code>\n"
        f"• Flood limit: <code>{cfg.get('flood_limit') or 'OFF'}</code>"
    )
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


# ── Extra Moderation Actions & /info ───────────────────────────────────────

@safe_handler("info")
async def info_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    msg = update.effective_message
    target, _ = await _resolve_moderation_target(update, context)
    if target is None:
        target = update.effective_user
    if not target:
        await msg.reply_text("❌ Could not identify user.")
        return
    lines = [
        f"👤 <b>User Info</b>",
        f"• ID: <code>{target.id}</code>",
        f"• Name: {html.escape(getattr(target, 'full_name', None) or getattr(target, 'first_name', '') or '')}",
        f"• Username: @{html.escape(target.username)}" if getattr(target, "username", None) else "• Username: None",
        f"• Bot: {'Yes' if getattr(target, 'is_bot', False) else 'No'}",
    ]
    if chat and chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        cfg = gcdb.get_settings(chat.id)
        warns = len(gcdb.get_warns(chat.id, target.id))
        approved = int(target.id) in gcdb.get_approvals(chat.id)
        lines.append(f"• Warnings: <code>{warns}/{cfg.get('warnlimit', 3)}</code>")
        lines.append(f"• Approved: {'✅ Yes' if approved else 'No'}")
        if cfg.get("fed_id"):
            fb = gcdb.get_fban(cfg["fed_id"], target.id)
            if fb:
                lines.append(f"• Fed-banned: 🚫 Yes ({html.escape(fb['reason'])})")
    await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


@safe_handler("kick")
async def kick_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    target, extra = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /kick or /kick @user [reason]")
        return
    res = await execute_action(context, update.effective_chat.id, target, "kick", reason=" ".join(extra))
    await send_action_notice(context, update.effective_chat.id, f"👢 {user_mention(target)} was {res}.")


@safe_handler("tban")
async def tban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    target, extra = await _resolve_moderation_target(update, context)
    if not target or not extra:
        await update.effective_message.reply_text("Usage: reply /tban <duration> [reason]")
        return
    secs = parse_duration(extra[0])
    if not secs or secs < 60:
        await update.effective_message.reply_text("Provide a valid duration (e.g. 10m, 2h, 1d).")
        return
    res = await execute_action(context, update.effective_chat.id, target, "tban", duration_secs=secs, reason=" ".join(extra[1:]))
    await send_action_notice(context, update.effective_chat.id, f"🔨 {user_mention(target)} was {res}.")


@safe_handler("tmute")
async def tmute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    target, extra = await _resolve_moderation_target(update, context)
    if not target or not extra:
        await update.effective_message.reply_text("Usage: reply /tmute <duration> [reason]")
        return
    secs = parse_duration(extra[0])
    if not secs or secs < 30:
        await update.effective_message.reply_text("Provide a valid duration (e.g. 10m, 2h, 1d).")
        return
    res = await execute_action(context, update.effective_chat.id, target, "tmute", duration_secs=secs, reason=" ".join(extra[1:]))
    await send_action_notice(context, update.effective_chat.id, f"🔇 {user_mention(target)} was {res}.")


@safe_handler("del")
async def del_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    msg = update.effective_message
    if not msg.reply_to_message:
        await msg.reply_text("Reply to a message with /del.")
        return
    for m in (msg.reply_to_message, msg):
        try:
            await m.delete()
        except Exception:
            pass


@safe_handler("pin")
async def pin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    msg = update.effective_message
    if not msg.reply_to_message:
        await msg.reply_text("Reply to a message with /pin [loud].")
        return
    loud = bool(context.args and context.args[0].lower() in {"loud", "notify"})
    try:
        await context.bot.pin_chat_message(update.effective_chat.id, msg.reply_to_message.message_id, disable_notification=not loud)
        await msg.reply_text("📌 Message pinned.")
    except Exception as exc:
        await msg.reply_text(f"❌ Pin failed: {html.escape(str(exc))}")


@safe_handler("unpin")
async def unpin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    try:
        if update.effective_message.reply_to_message:
            await context.bot.unpin_chat_message(update.effective_chat.id, update.effective_message.reply_to_message.message_id)
        else:
            await context.bot.unpin_chat_message(update.effective_chat.id)
        await update.effective_message.reply_text("📌 Unpinned.")
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ Unpin failed: {html.escape(str(exc))}")


@safe_handler("purge")
async def purge_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    msg = update.effective_message
    if not msg.reply_to_message:
        await msg.reply_text("Reply to the oldest message to start /purge.")
        return
    chat_id = update.effective_chat.id
    start_id = msg.reply_to_message.message_id
    end_id = msg.message_id
    if end_id - start_id > 100:
        start_id = end_id - 100
    deleted = 0
    for mid in range(start_id, end_id + 1):
        try:
            await context.bot.delete_message(chat_id, mid)
            deleted += 1
        except Exception:
            pass
    notice = await context.bot.send_message(chat_id, f"🧹 Purged <b>{deleted}</b> messages.", parse_mode=ParseMode.HTML)
    try:
        import asyncio
        await asyncio.sleep(4)
        await notice.delete()
    except Exception:
        pass


# ── Warnings ───────────────────────────────────────────────────────────────

@safe_handler("warn")
async def warn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    target, extra = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /warn [reason]")
        return
    reason = " ".join(extra).strip() or "No reason given"
    res = await execute_action(
        context, update.effective_chat.id, target, "warn",
        reason=reason, by_user_id=update.effective_user.id,
    )
    await send_action_notice(
        context, update.effective_chat.id,
        f"⚠️ {user_mention(target)} warned (<b>{res}</b>).\nReason: {html.escape(reason)}",
    )
    await send_log(context, update.effective_chat.id, f"⚠️ Warned {user_mention(target)} ({res}): {html.escape(reason)}")


@safe_handler("warns")
async def warns_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("❌ This command only works in groups.")
        return
    target, _ = await _resolve_moderation_target(update, context)
    target = target or update.effective_user
    cfg = gcdb.get_settings(chat.id)
    rows = gcdb.get_warns(chat.id, target.id)
    limit = cfg.get("warnlimit", 3)
    if not rows:
        await update.effective_message.reply_text(f"✅ {user_mention(target)} has <b>0/{limit}</b> warnings.", parse_mode=ParseMode.HTML)
        return
    lines = [f"{i}. {html.escape(r[1] or 'No reason')}" for i, r in enumerate(rows, 1)]
    await update.effective_message.reply_text(
        f"⚠️ Warnings for {user_mention(target)} (<b>{len(rows)}/{limit}</b>):\n" + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("warnings")
async def warnings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    cfg = gcdb.get_settings(update.effective_chat.id)
    wt = int(cfg.get("warntime") or 0)
    await update.effective_message.reply_text(
        f"⚠️ <b>Warning Settings</b>\n"
        f"• Limit: <code>{cfg.get('warnlimit', 3)}</code>\n"
        f"• Mode: <code>{cfg.get('warnmode', 'ban')}</code>\n"
        f"• Expire time: <code>{format_duration(wt) if wt else 'Never'}</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("rmwarn")
async def rmwarn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /rmwarn or /resetwarn")
        return
    ok = gcdb.remove_last_warn(update.effective_chat.id, target.id)
    await update.effective_message.reply_text("✅ Removed last warning." if ok else "User has no warnings.")


@safe_handler("resetallwarns")
async def resetallwarns_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    count = gcdb.reset_all_warns(update.effective_chat.id)
    await update.effective_message.reply_text(f"✅ Cleared <b>{count}</b> warning(s) in this chat.", parse_mode=ParseMode.HTML)


@safe_handler("warnmode")
async def warnmode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text(f"Warn mode: <code>{gcdb.get_settings(update.effective_chat.id).get('warnmode')}</code>", parse_mode=ParseMode.HTML)
        return
    mode = context.args[0].lower()
    if mode not in _WARN_MODES:
        await update.effective_message.reply_text(f"Choose one of: {', '.join(sorted(_WARN_MODES))}")
        return
    gcdb.update_settings(update.effective_chat.id, warnmode=mode)
    await update.effective_message.reply_text(f"✅ Warn mode set to <b>{mode}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("warnlimit")
async def warnlimit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text(f"Warn limit: <code>{gcdb.get_settings(update.effective_chat.id).get('warnlimit', 3)}</code>", parse_mode=ParseMode.HTML)
        return
    limit = max(1, min(int(context.args[0]), 20))
    gcdb.update_settings(update.effective_chat.id, warnlimit=limit)
    await update.effective_message.reply_text(f"✅ Warn limit set to <b>{limit}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("warntime")
async def warntime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        wt = int(gcdb.get_settings(update.effective_chat.id).get("warntime") or 0)
        await update.effective_message.reply_text(f"Warn expire time: <code>{format_duration(wt) if wt else 'Never'}</code>", parse_mode=ParseMode.HTML)
        return
    if context.args[0].lower() in {"off", "0", "never"}:
        secs = 0
    else:
        secs = parse_duration(context.args[0])
        if secs is None:
            await update.effective_message.reply_text("Usage: /warntime <duration|off> (e.g. 1d, 1w, off)")
            return
    gcdb.update_settings(update.effective_chat.id, warntime=secs)
    await update.effective_message.reply_text(
        f"✅ Warn expire time set to <b>{format_duration(secs) if secs else 'Never'}</b>.",
        parse_mode=ParseMode.HTML,
    )


# ── Approvals ──────────────────────────────────────────────────────────────

@safe_handler("approve")
async def approve_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /approve or /approve @user")
        return
    gcdb.set_approval(update.effective_chat.id, target.id, True, update.effective_user.id)
    await update.effective_message.reply_text(f"✅ {user_mention(target)} is now approved (bypasses locks/blocklist/antiflood).", parse_mode=ParseMode.HTML)


@safe_handler("unapprove")
async def unapprove_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /unapprove or /unapprove @user")
        return
    gcdb.set_approval(update.effective_chat.id, target.id, False)
    await update.effective_message.reply_text(f"❌ {user_mention(target)} is no longer approved.", parse_mode=ParseMode.HTML)


@safe_handler("unapproveall")
async def unapproveall_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    count = gcdb.clear_approvals(update.effective_chat.id)
    await update.effective_message.reply_text(f"✅ Unapproved <b>{count}</b> user(s).", parse_mode=ParseMode.HTML)


@safe_handler("approved")
async def approved_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    ids = sorted(gcdb.get_approvals(update.effective_chat.id))
    if not ids:
        await update.effective_message.reply_text("No approved users in this group.")
        return
    lines = "\n".join(f"• <code>{uid}</code>" for uid in ids[:100])
    await update.effective_message.reply_text(f"✅ <b>Approved Users</b> ({len(ids)}):\n{lines}", parse_mode=ParseMode.HTML)


@safe_handler("approval")
async def approval_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("❌ This command only works in groups.")
        return
    target, _ = await _resolve_moderation_target(update, context)
    target = target or update.effective_user
    approved = int(target.id) in gcdb.get_approvals(chat.id)
    await update.effective_message.reply_text(
        f"{user_mention(target)} is <b>{'APPROVED ✅' if approved else 'NOT approved'}</b>.",
        parse_mode=ParseMode.HTML,
    )


# ── Log Channel ────────────────────────────────────────────────────────────

@safe_handler("logchannel")
async def logchannel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    cfg = gcdb.get_settings(update.effective_chat.id)
    lc = cfg.get("log_channel")
    await update.effective_message.reply_text(
        f"📋 Log channel: <code>{lc or 'Not set'}</code>\nLogging enabled: <b>{'ON' if cfg.get('log_enabled', True) else 'OFF'}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("setlog")
async def setlog_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if context.args and context.args[0].lower() in {"off", "clear", "none"}:
        gcdb.update_settings(chat.id, log_channel=None)
        await update.effective_message.reply_text("✅ Log channel cleared.")
        return
    target_id = None
    if context.args and context.args[0].lstrip("-").isdigit():
        target_id = int(context.args[0])
    elif update.effective_message.reply_to_message and getattr(update.effective_message.reply_to_message, "forward_origin", None):
        origin = update.effective_message.reply_to_message.forward_origin
        origin_chat = getattr(origin, "chat", None)
        if origin_chat:
            target_id = int(origin_chat.id)
    if not target_id:
        await update.effective_message.reply_text("Usage: /setlog <channel_id> or reply to a forwarded channel message.")
        return
    gcdb.update_settings(chat.id, log_channel=target_id, log_enabled=True)
    await update.effective_message.reply_text(f"📋 Log channel set to <code>{target_id}</code>.", parse_mode=ParseMode.HTML)


@safe_handler("log")
async def log_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(update.effective_chat.id, log_enabled=True)
    await update.effective_message.reply_text("📋 Event logging turned <b>ON</b>.", parse_mode=ParseMode.HTML)


@safe_handler("nolog")
async def nolog_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(update.effective_chat.id, log_enabled=False)
    await update.effective_message.reply_text("📋 Event logging turned <b>OFF</b>.", parse_mode=ParseMode.HTML)


# ── Federations ────────────────────────────────────────────────────────────

@safe_handler("newfed")
async def newfed_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = " ".join(context.args or []).strip()
    if not name:
        await update.effective_message.reply_text("Usage: /newfed <Federation Name>")
        return
    fed_id = str(uuid.uuid4())
    gcdb.create_fed(fed_id, name, update.effective_user.id)
    await update.effective_message.reply_text(
        f"🛡 <b>Federation Created!</b>\n• Name: <b>{html.escape(name)}</b>\n• ID: <code>{fed_id}</code>\n\nUse <code>/joinfed {fed_id}</code> in a group.",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("delfed")
async def delfed_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.effective_message.reply_text("Usage: /delfed <fed_id>")
        return
    fed = gcdb.get_fed(context.args[0].strip())
    if not fed or fed["owner_id"] != update.effective_user.id:
        await update.effective_message.reply_text("❌ Federation not found or you are not its owner.")
        return
    gcdb.delete_fed(fed["fed_id"])
    await update.effective_message.reply_text(f"🗑 Deleted federation <b>{html.escape(fed['fed_name'])}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("joinfed")
async def joinfed_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /joinfed <fed_id>")
        return
    fed = gcdb.get_fed(context.args[0].strip())
    if not fed:
        await update.effective_message.reply_text("❌ Federation ID not found.")
        return
    gcdb.update_settings(update.effective_chat.id, fed_id=fed["fed_id"])
    await update.effective_message.reply_text(f"✅ Joined federation <b>{html.escape(fed['fed_name'])}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("leavefed")
async def leavefed_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(update.effective_chat.id, fed_id=None)
    await update.effective_message.reply_text("✅ Left the federation.")


@safe_handler("chatfed")
async def chatfed_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    cfg = gcdb.get_settings(update.effective_chat.id)
    fid = cfg.get("fed_id")
    if not fid:
        await update.effective_message.reply_text("This group is not in any federation.")
        return
    fed = gcdb.get_fed(fid)
    name = fed["fed_name"] if fed else "(deleted)"
    await update.effective_message.reply_text(
        f"🛡 <b>Federation:</b> {html.escape(name)}\n• ID: <code>{fid}</code>\n• Quiet fed: <b>{'ON' if cfg.get('quietfed') else 'OFF'}</b>",
        parse_mode=ParseMode.HTML,
    )


quietfed_cmd = _make_admin_bool_cmd("quietfed", "Quiet federation bans")


@safe_handler("fban")
async def fban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("❌ Use /fban in a federated group.")
        return
    fid = gcdb.get_settings(chat.id).get("fed_id")
    fed = gcdb.get_fed(fid) if fid else None
    if not fed:
        await update.effective_message.reply_text("❌ This chat is not in a federation.")
        return
    uid = update.effective_user.id
    if uid != fed["owner_id"] and uid not in fed["admins"]:
        await update.effective_message.reply_text("❌ Only federation owner/admins can fban.")
        return
    target, extra = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /fban [reason]")
        return
    reason = " ".join(extra).strip() or "No reason"
    gcdb.fban_user(fid, target.id, reason, uid)
    try:
        await context.bot.ban_chat_member(chat.id, target.id)
    except Exception:
        pass
    if not gcdb.get_settings(chat.id).get("quietfed"):
        await update.effective_message.reply_text(
            f"🛡 {user_mention(target)} fed-banned in <b>{html.escape(fed['fed_name'])}</b>.\nReason: {html.escape(reason)}",
            parse_mode=ParseMode.HTML,
        )


@safe_handler("fpromote")
async def fpromote_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    fid = gcdb.get_settings(chat.id).get("fed_id") if chat else None
    fed = gcdb.get_fed(fid) if fid else None
    if not fed or update.effective_user.id != fed["owner_id"]:
        await update.effective_message.reply_text("❌ Only the federation owner can promote fed admins.")
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /fpromote or /fpromote @user")
        return
    admins = list(set(fed["admins"]) | {int(target.id)})
    gcdb.set_fed_admins(fid, admins)
    await update.effective_message.reply_text(f"✅ {user_mention(target)} promoted to fed admin.", parse_mode=ParseMode.HTML)


@safe_handler("fdemote")
async def fdemote_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    fid = gcdb.get_settings(chat.id).get("fed_id") if chat else None
    fed = gcdb.get_fed(fid) if fid else None
    if not fed or update.effective_user.id != fed["owner_id"]:
        await update.effective_message.reply_text("❌ Only the federation owner can demote fed admins.")
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /fdemote or /fdemote @user")
        return
    admins = [a for a in fed["admins"] if a != int(target.id)]
    gcdb.set_fed_admins(fid, admins)
    await update.effective_message.reply_text(f"✅ {user_mention(target)} demoted from fed admin.", parse_mode=ParseMode.HTML)


@safe_handler("fedinfo")
async def fedinfo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    fid = context.args[0].strip() if context.args else (gcdb.get_settings(chat.id).get("fed_id") if chat else None)
    fed = gcdb.get_fed(fid) if fid else None
    if not fed:
        await update.effective_message.reply_text("Federation not found.")
        return
    await update.effective_message.reply_text(
        f"🛡 <b>Federation Info</b>\n"
        f"• Name: <b>{html.escape(fed['fed_name'])}</b>\n"
        f"• ID: <code>{fed['fed_id']}</code>\n"
        f"• Owner: <code>{fed['owner_id']}</code>\n"
        f"• Admins: <code>{len(fed['admins'])}</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("unfban")
async def unfban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    fid = gcdb.get_settings(chat.id).get("fed_id") if chat else None
    fed = gcdb.get_fed(fid) if fid else None
    if not fed:
        await update.effective_message.reply_text("❌ This chat is not in a federation.")
        return
    uid = update.effective_user.id
    if uid != fed["owner_id"] and uid not in fed["admins"]:
        await update.effective_message.reply_text("❌ Only federation owner/admins can unfban.")
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /unfban or /unfban <id>")
        return
    ok = gcdb.unfban_user(fid, target.id)
    await update.effective_message.reply_text("✅ Removed fed-ban." if ok else "User was not fed-banned.")


# ── Export / Import / Reset ────────────────────────────────────────────────

@safe_handler("export")
async def export_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    payload = {
        "version": 1,
        "chat_id": chat.id,
        "settings": gcdb.get_settings(chat.id),
        "blocklist": [{"trigger": t, "reason": r} for t, r in gcdb.get_blocklist(chat.id)],
        "allowlist": sorted(gcdb.get_allowlist(chat.id)),
        "filters": gcdb.get_filters(chat.id),
        "notes": [gcdb.get_note(chat.id, n) for n in gcdb.list_notes(chat.id)],
    }
    buf = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    buf.name = f"gc_backup_{chat.id}.json"
    await update.effective_message.reply_document(document=buf, caption="📦 Group configuration backup JSON.")


@safe_handler("import")
async def import_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    msg = update.effective_message
    doc = msg.reply_to_message.document if (msg.reply_to_message and msg.reply_to_message.document) else None
    if not doc or (doc.file_size and doc.file_size > 2 * 1024 * 1024):
        await msg.reply_text("Reply to a backup .json file (max 2 MB) with /import.")
        return
    chat = update.effective_chat
    tg_file = await context.bot.get_file(doc.file_id)
    raw = await tg_file.download_as_bytearray()
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object")
    except Exception:
        await msg.reply_text("❌ Invalid backup JSON file.")
        return
    if isinstance(data.get("settings"), dict):
        gcdb.save_settings(chat.id, data["settings"])
    for item in data.get("blocklist", []):
        if isinstance(item, dict) and item.get("trigger"):
            gcdb.add_blocklist(chat.id, item["trigger"], item.get("reason"))
    for trig in data.get("allowlist", []):
        if isinstance(trig, str):
            gcdb.add_allowlist(chat.id, trig)
    for f in data.get("filters", []):
        if isinstance(f, dict) and f.get("keyword"):
            gcdb.set_filter(chat.id, f["keyword"], f.get("reply_text"), f.get("file_id"), f.get("media_type", "text"), f.get("buttons"))
    for n in data.get("notes", []):
        if isinstance(n, dict) and n.get("name"):
            gcdb.save_note(chat.id, n["name"], n.get("content"), n.get("file_id"), n.get("media_type", "text"), n.get("buttons"), bool(n.get("is_private")))
    await msg.reply_text("✅ Backup imported successfully.")


@safe_handler("reset")
async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚠️ Yes, reset everything", callback_data="gc:reset_confirm"),
                InlineKeyboardButton("Cancel", callback_data="gc:reset_cancel"),
            ]
        ]
    )
    await update.effective_message.reply_text(
        "⚠️ This will reset ALL GC settings, filters, notes, blocklist, allowlist, approvals, and warnings for this group.",
        reply_markup=kb,
    )


@safe_handler("reset_callback")
async def gc_reset_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cq = update.callback_query
    if not cq or not cq.data:
        return
    if not await is_update_admin(update, context):
        await cq.answer("Only admins can confirm this.", show_alert=True)
        return
    if cq.data == "gc:reset_cancel":
        await cq.edit_message_text("Cancelled.")
        return
    if cq.data == "gc:reset_confirm":
        gcdb.reset_chat_all(update.effective_chat.id)
        await cq.edit_message_text("✅ All group management settings have been reset.")


def get_moderation_plus_handlers() -> list:
    return [
        CommandHandler("setlang", setlang_cmd),
        CommandHandler("admincache", admincache_cmd),
        CommandHandler("adminlist", adminlist_cmd),
        CommandHandler("legacyadmin", legacyadmin_cmd),
        CommandHandler("anonadmin", anonadmin_cmd),
        CommandHandler("adminerror", adminerror_cmd),
        CommandHandler("silentactions", silentactions_cmd),
        CommandHandler("reports", reports_cmd),
        CommandHandler("actiontopic", actiontopic_cmd),
        CommandHandler("limits", limits_cmd),
        CommandHandler("info", info_cmd),
        CommandHandler("kick", kick_cmd),
        CommandHandler("tban", tban_cmd),
        CommandHandler("tmute", tmute_cmd),
        CommandHandler("del", del_cmd),
        CommandHandler("pin", pin_cmd),
        CommandHandler("unpin", unpin_cmd),
        CommandHandler("purge", purge_cmd),
        CommandHandler("warn", warn_cmd),
        CommandHandler("warns", warns_cmd),
        CommandHandler("warnings", warnings_cmd),
        CommandHandler(["rmwarn", "resetwarn"], rmwarn_cmd),
        CommandHandler("resetallwarns", resetallwarns_cmd),
        CommandHandler(["warnmode", "setwarnmode"], warnmode_cmd),
        CommandHandler(["warnlimit", "setwarnlimit"], warnlimit_cmd),
        CommandHandler(["warntime", "setwarntime"], warntime_cmd),
        CommandHandler("approve", approve_cmd),
        CommandHandler("unapprove", unapprove_cmd),
        CommandHandler("unapproveall", unapproveall_cmd),
        CommandHandler("approved", approved_cmd),
        CommandHandler("approval", approval_cmd),
        CommandHandler("logchannel", logchannel_cmd),
        CommandHandler("setlog", setlog_cmd),
        CommandHandler("log", log_cmd),
        CommandHandler("nolog", nolog_cmd),
        CommandHandler("newfed", newfed_cmd),
        CommandHandler("delfed", delfed_cmd),
        CommandHandler("joinfed", joinfed_cmd),
        CommandHandler("leavefed", leavefed_cmd),
        CommandHandler("chatfed", chatfed_cmd),
        CommandHandler("quietfed", quietfed_cmd),
        CommandHandler("fban", fban_cmd),
        CommandHandler("unfban", unfban_cmd),
        CommandHandler("fpromote", fpromote_cmd),
        CommandHandler("fdemote", fdemote_cmd),
        CommandHandler("fedinfo", fedinfo_cmd),
        CommandHandler("export", export_cmd),
        CommandHandler("import", import_cmd),
        CommandHandler("reset", reset_cmd),
        CallbackQueryHandler(gc_reset_callback, pattern=r"^gc:reset_"),
    ]

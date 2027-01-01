"""Rose-style filters, notes, rules, and command disable/enable handlers.

NOTE: /stop stays reserved for Music playback; filter removal uses /stopfilter or /delfilter.
"""
from __future__ import annotations

import html
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import ApplicationHandlerStop, CommandHandler, ContextTypes, MessageHandler, filters

from core.error_handler import safe_handler
from gc_manager import db as gcdb
from gc_manager.helpers import (
    extract_reply_content,
    format_template,
    is_update_admin,
    parse_bool,
    parse_buttons,
    require_group_admin,
    send_rich_message,
)

_NOTE_TRIGGER_RE = re.compile(r"^#([A-Za-z0-9_.\-]{1,64})$")


# ── Filters (/stop reserved for Music!) ────────────────────────────────────

@safe_handler("filter")
async def filter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    msg = update.effective_message
    if not context.args:
        await msg.reply_text("Usage: /filter <keyword> <reply> (or reply to a message with /filter <keyword>)")
        return
    keyword = context.args[0].strip().lower()
    if msg.reply_to_message:
        text, fid, mtype, btns = extract_reply_content(msg.reply_to_message)
        if not text and len(context.args) > 1:
            text, btns = parse_buttons(" ".join(context.args[1:]))
    else:
        if len(context.args) < 2:
            await msg.reply_text("Provide reply text or reply to a message.")
            return
        text, btns = parse_buttons(" ".join(context.args[1:]))
        fid, mtype = None, "text"
    gcdb.set_filter(chat.id, keyword, text, fid, mtype, btns)
    await msg.reply_text(
        f"✅ Filter <code>{html.escape(keyword)}</code> saved.\n"
        f"<i>Use /stopfilter {html.escape(keyword)} to remove (/stop is reserved for Music).</i>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("stopfilter")
async def stopfilter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /stopfilter <keyword>")
        return
    kw = " ".join(context.args).strip().lower()
    ok = gcdb.delete_filter(update.effective_chat.id, kw)
    await update.effective_message.reply_text(
        f"✅ Filter <code>{html.escape(kw)}</code> stopped." if ok else "Filter not found.",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("stopall")
async def stopall_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    count = gcdb.clear_filters(update.effective_chat.id)
    await update.effective_message.reply_text(f"✅ Removed <b>{count}</b> filter(s).", parse_mode=ParseMode.HTML)


@safe_handler("filters")
async def filters_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("❌ This command only works in groups.")
        return
    items = gcdb.get_filters(chat.id)
    if not items:
        await update.effective_message.reply_text("No filters active in this chat.")
        return
    lines = "\n".join(f"• <code>{html.escape(f['keyword'])}</code>" for f in items[:80])
    await update.effective_message.reply_text(
        f"🗂 <b>Filters</b> ({len(items)}):\n{lines}",
        parse_mode=ParseMode.HTML,
    )


# ── Notes ──────────────────────────────────────────────────────────────────

@safe_handler("save")
async def save_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    msg = update.effective_message
    if not context.args:
        await msg.reply_text("Usage: /save <name> <content> (or reply to a message)")
        return
    name = context.args[0].strip().lstrip("#").lower()
    if msg.reply_to_message:
        text, fid, mtype, btns = extract_reply_content(msg.reply_to_message)
        if not text and len(context.args) > 1:
            text, btns = parse_buttons(" ".join(context.args[1:]))
    else:
        if len(context.args) < 2:
            await msg.reply_text("Provide note content or reply to a message.")
            return
        text, btns = parse_buttons(" ".join(context.args[1:]))
        fid, mtype = None, "text"
    gcdb.save_note(update.effective_chat.id, name, text, fid, mtype, btns, is_private=False)
    await msg.reply_text(f"✅ Note <code>#{html.escape(name)}</code> saved.", parse_mode=ParseMode.HTML)


@safe_handler("privatenotes")
async def privatenotes_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        cur = gcdb.get_settings(chat.id).get("privatenotes", False)
        await update.effective_message.reply_text(f"Private notes: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /privatenotes <on|off>")
        return
    gcdb.update_settings(chat.id, privatenotes=flag)
    await update.effective_message.reply_text(f"✅ Private notes set to <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("clear")
async def clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /clear <notename>")
        return
    name = context.args[0].strip().lstrip("#").lower()
    ok = gcdb.delete_note(update.effective_chat.id, name)
    await update.effective_message.reply_text(
        f"✅ Note <code>#{html.escape(name)}</code> deleted." if ok else "Note not found.",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("clearall")
async def clearall_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    count = gcdb.clear_notes(update.effective_chat.id)
    await update.effective_message.reply_text(f"✅ Deleted <b>{count}</b> note(s).", parse_mode=ParseMode.HTML)


async def _deliver_note(update: Update, context: ContextTypes.DEFAULT_TYPE, name: str) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    note = gcdb.get_note(chat.id, name)
    if not note:
        await msg.reply_text(f"Note <code>#{html.escape(name)}</code> not found.", parse_mode=ParseMode.HTML)
        return
    cfg = gcdb.get_settings(chat.id)
    rendered = format_template(
        note["content"] or "", user=update.effective_user, chat=chat, rules_text=cfg.get("rules") or ""
    )
    if (cfg.get("privatenotes") or note.get("is_private")) and chat.type != ChatType.PRIVATE:
        try:
            await send_rich_message(
                context.bot, update.effective_user.id,
                text=rendered, file_id=note["file_id"], media_type=note["media_type"], buttons=note["buttons"],
            )
            await msg.reply_text("📩 Sent the note to your PM.")
            return
        except Exception:
            bot_user = await context.bot.get_me()
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("📩 Open in PM", url=f"https://t.me/{bot_user.username}?start=note_{chat.id}_{name}")]]
            )
            await msg.reply_text("Tap below to receive this note in PM:", reply_markup=kb)
            return
    await send_rich_message(
        context.bot, chat.id,
        text=rendered, file_id=note["file_id"], media_type=note["media_type"],
        buttons=note["buttons"], reply_to_message_id=msg.message_id,
    )


@safe_handler("get")
async def get_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.effective_message.reply_text("Usage: /get <notename>")
        return
    await _deliver_note(update, context, context.args[0].strip().lstrip("#").lower())


@safe_handler("notes")
async def notes_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("❌ This command only works in groups.")
        return
    names = gcdb.list_notes(chat.id)
    if not names:
        await update.effective_message.reply_text("No notes saved in this chat.")
        return
    lines = "\n".join(f"• <code>#{html.escape(n)}</code>" for n in names[:100])
    await update.effective_message.reply_text(
        f"📝 <b>Saved Notes</b> ({len(names)}):\n{lines}\n\n<i>Use /get name or #name to view.</i>",
        parse_mode=ParseMode.HTML,
    )


# ── Rules ──────────────────────────────────────────────────────────────────

@safe_handler("setrules")
async def setrules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    msg = update.effective_message
    if msg.reply_to_message and (msg.reply_to_message.text or msg.reply_to_message.caption):
        rules = msg.reply_to_message.text_html if msg.reply_to_message.text else msg.reply_to_message.caption_html
    elif context.args:
        rules = " ".join(context.args)
    else:
        await msg.reply_text("Usage: /setrules <rules text> (or reply to a message)")
        return
    gcdb.update_settings(update.effective_chat.id, rules=rules[:3500])
    await msg.reply_text("✅ Group rules saved.")


@safe_handler("resetrules")
async def resetrules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(update.effective_chat.id, rules=None)
    await update.effective_message.reply_text("✅ Group rules cleared.")


@safe_handler("setrulesbutton")
async def setrulesbutton_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /setrulesbutton <label>")
        return
    label = " ".join(context.args)[:64]
    gcdb.update_settings(update.effective_chat.id, rules_button=label)
    await update.effective_message.reply_text(f"✅ Rules button set to: <b>{html.escape(label)}</b>", parse_mode=ParseMode.HTML)


@safe_handler("resetrulesbutton")
async def resetrulesbutton_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(update.effective_chat.id, rules_button=gcdb.DEFAULT_SETTINGS["rules_button"])
    await update.effective_message.reply_text("✅ Rules button reset to default.")


@safe_handler("privaterules")
async def privaterules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        cur = gcdb.get_settings(chat.id).get("privaterules", False)
        await update.effective_message.reply_text(f"Private rules: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /privaterules <on|off>")
        return
    gcdb.update_settings(chat.id, privaterules=flag)
    await update.effective_message.reply_text(f"✅ Private rules set to <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("rules")
async def rules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await msg.reply_text("❌ This command only works in groups.")
        return
    cfg = gcdb.get_settings(chat.id)
    rules = cfg.get("rules")
    if not rules:
        await msg.reply_text("No rules have been set for this group yet.")
        return
    if cfg.get("privaterules"):
        btn_text = cfg.get("rules_button") or "Read Rules"
        try:
            await context.bot.send_message(
                update.effective_user.id,
                f"📜 <b>Rules for {html.escape(chat.title or 'group')}</b>\n\n{rules}",
                parse_mode=ParseMode.HTML,
            )
            await msg.reply_text("📩 I sent the group rules to your PM.")
        except Exception:
            bot_user = await context.bot.get_me()
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton(btn_text, url=f"https://t.me/{bot_user.username}?start=rules_{chat.id}")]]
            )
            await msg.reply_text("Click below to read the group rules in PM:", reply_markup=kb)
        return
    await msg.reply_text(
        f"📜 <b>Rules for {html.escape(chat.title or 'group')}</b>\n\n{rules}",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


# ── Disable / Enable commands ──────────────────────────────────────────────

_PROTECTED_CMDS = {"enable", "disable", "disabled", "start", "help", "control", "controlroom"}


@safe_handler("disable")
async def disable_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /disable <command>")
        return
    cfg = gcdb.get_settings(update.effective_chat.id)
    disabled = set(cfg.get("disabled_cmds") or [])
    added = []
    for raw in context.args:
        c = raw.strip().lstrip("/").lower()
        if c and c not in _PROTECTED_CMDS:
            disabled.add(c)
            added.append(c)
    gcdb.update_settings(update.effective_chat.id, disabled_cmds=sorted(disabled))
    await update.effective_message.reply_text(f"⛔ Disabled: <code>{', '.join(added) or 'none'}</code>", parse_mode=ParseMode.HTML)


@safe_handler("enable")
async def enable_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /enable <command>")
        return
    cfg = gcdb.get_settings(update.effective_chat.id)
    disabled = set(cfg.get("disabled_cmds") or [])
    removed = []
    for raw in context.args:
        c = raw.strip().lstrip("/").lower()
        if c in disabled:
            disabled.discard(c)
            removed.append(c)
    gcdb.update_settings(update.effective_chat.id, disabled_cmds=sorted(disabled))
    await update.effective_message.reply_text(f"✅ Enabled: <code>{', '.join(removed) or 'none'}</code>", parse_mode=ParseMode.HTML)


@safe_handler("disabled")
async def disabled_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    items = gcdb.get_settings(update.effective_chat.id).get("disabled_cmds") or []
    txt = ", ".join(items) if items else "None"
    await update.effective_message.reply_text(f"⛔ <b>Disabled commands:</b>\n<code>{html.escape(txt)}</code>", parse_mode=ParseMode.HTML)


@safe_handler("disabledel")
async def disabledel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        cur = gcdb.get_settings(update.effective_chat.id).get("disabledel", False)
        await update.effective_message.reply_text(f"Delete disabled commands: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /disabledel <on|off>")
        return
    gcdb.update_settings(update.effective_chat.id, disabledel=flag)
    await update.effective_message.reply_text(f"✅ Delete disabled commands: <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("disableadmin")
async def disableadmin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        cur = gcdb.get_settings(update.effective_chat.id).get("disableadmin", False)
        await update.effective_message.reply_text(f"Disable affects admins: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /disableadmin <on|off>")
        return
    gcdb.update_settings(update.effective_chat.id, disableadmin=flag)
    await update.effective_message.reply_text(f"✅ Disable affects admins: <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


# ── Disable gate & trigger listener ────────────────────────────────────────

async def gc_disable_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    text = (msg.text or "").strip()
    if not text.startswith("/"):
        return
    cmd = text.split(maxsplit=1)[0].lstrip("/").split("@", 1)[0].lower()
    if cmd in _PROTECTED_CMDS:
        return
    cfg = gcdb.get_settings(chat.id)
    if cmd not in (cfg.get("disabled_cmds") or []):
        return
    if not cfg.get("disableadmin", False) and await is_update_admin(update, context):
        return
    if cfg.get("disabledel", False):
        try:
            await msg.delete()
        except Exception:
            pass
    raise ApplicationHandlerStop


async def gc_content_trigger_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle #notename lookups and custom keyword filters in groups."""
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    text = (msg.text or "").strip()
    if not text or text.startswith("/"):
        return
    user = update.effective_user
    cfg = gcdb.get_settings(chat.id)
    if user and user.is_bot and not cfg.get("bottobot"):
        return
    # #notename quick trigger
    m = _NOTE_TRIGGER_RE.match(text)
    if m:
        name = m.group(1).lower()
        if gcdb.get_note(chat.id, name):
            await _deliver_note(update, context, name)
            return
    # Keyword filters (word-boundary match)
    text_low = text.lower()
    for f in gcdb.get_filters(chat.id):
        kw = f["keyword"]
        if kw and re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", text_low):
            rendered = format_template(
                f["reply_text"] or "", user=update.effective_user, chat=chat,
                rules_text=gcdb.get_settings(chat.id).get("rules") or "",
            )
            await send_rich_message(
                context.bot, chat.id,
                text=rendered, file_id=f["file_id"], media_type=f["media_type"],
                buttons=f["buttons"], reply_to_message_id=msg.message_id,
            )
            return


def get_content_handlers() -> list:
    return [
        CommandHandler("filter", filter_cmd),
        CommandHandler(["stopfilter", "delfilter"], stopfilter_cmd),
        CommandHandler("stopall", stopall_cmd),
        CommandHandler("filters", filters_cmd),
        CommandHandler("save", save_cmd),
        CommandHandler("privatenotes", privatenotes_cmd),
        CommandHandler("clear", clear_cmd),
        CommandHandler("clearall", clearall_cmd),
        CommandHandler("get", get_cmd),
        CommandHandler(["notes", "saved"], notes_cmd),
        CommandHandler("setrules", setrules_cmd),
        CommandHandler(["resetrules", "clearrules"], resetrules_cmd),
        CommandHandler("setrulesbutton", setrulesbutton_cmd),
        CommandHandler("resetrulesbutton", resetrulesbutton_cmd),
        CommandHandler("privaterules", privaterules_cmd),
        CommandHandler("rules", rules_cmd),
        CommandHandler("disable", disable_cmd),
        CommandHandler("enable", enable_cmd),
        CommandHandler("disabled", disabled_cmd),
        CommandHandler("disabledel", disabledel_cmd),
        CommandHandler("disableadmin", disableadmin_cmd),
    ]


def get_content_guards() -> list[tuple[int, object]]:
    return [
        (-150, MessageHandler(filters.ChatType.GROUPS & filters.COMMAND, gc_disable_guard)),
        (1, MessageHandler(filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND, gc_content_trigger_handler)),
    ]

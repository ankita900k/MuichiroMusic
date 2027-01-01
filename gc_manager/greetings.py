"""Rose-style greetings & captcha layered ON TOP of Muichiro's Pillow welcome cards.

Keeps event_handlers/welcome.py as the default welcome card renderer while adding:
- /goodbye, /setgoodbye, /resetgoodbye, /resetwelcome, /cleanwelcome
- /captcha, /captchatime, /captchamutetime, /captchamode, /captchakick,
  /captchakicktime, /setcaptchatext, /resetcaptchatext, /captcharules
- Anti-raid + Auto-anti-raid + Fed-ban enforcement on new joins.
"""
from __future__ import annotations

import asyncio
import html
import random
import string
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from core.database import cursor, db
from core.error_handler import safe_handler
from event_handlers.welcome import welcome_new_members as muichiro_welcome_new_members
from gc_manager import db as gcdb
from gc_manager.helpers import (
    FULL_PERMISSIONS,
    MUTED_PERMISSIONS,
    execute_action,
    extract_reply_content,
    format_duration,
    format_template,
    parse_bool,
    parse_duration,
    require_group_admin,
    send_log,
    send_rich_message,
    user_mention,
)
from gc_manager.protection import is_antiraid_active, record_join_and_check_autoantiraid

_CAPTCHA_MODES = {"button", "math", "text"}
_captcha_tasks: dict[tuple[int, int], asyncio.Task] = {}


def prune_captcha_tasks() -> int:
    done_keys = [k for k, t in list(_captcha_tasks.items()) if t is None or t.done()]
    for k in done_keys:
        _captcha_tasks.pop(k, None)
    return len(done_keys)


# ── Welcome / Goodbye extension commands ───────────────────────────────────

@safe_handler("resetwelcome")
async def resetwelcome_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat_id = update.effective_chat.id
    try:
        cursor.execute(
            "UPDATE welcome_settings SET text = NULL, file_id = NULL, media_type = 'text' WHERE chat_id = %s",
            (chat_id,),
        )
        db.commit()
    except Exception:
        db.rollback()
    await update.effective_message.reply_text("✅ Welcome reset to Muichiro's default Pillow card.")


@safe_handler("goodbye")
async def goodbye_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        cur = gcdb.get_settings(chat.id).get("goodbye_enabled", False)
        await update.effective_message.reply_text(f"👋 Goodbye messages: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /goodbye <on|off>")
        return
    gcdb.update_settings(chat.id, goodbye_enabled=flag)
    await update.effective_message.reply_text(f"👋 Goodbye messages turned <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("setgoodbye")
async def setgoodbye_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    msg = update.effective_message
    if msg.reply_to_message:
        text, fid, mtype, _ = extract_reply_content(msg.reply_to_message)
    elif context.args:
        text, fid, mtype = " ".join(context.args), None, "text"
    else:
        await msg.reply_text("Usage: /setgoodbye <text> (or reply to a message/media)")
        return
    gcdb.update_settings(
        update.effective_chat.id,
        goodbye_enabled=True,
        goodbye_text=text,
        goodbye_file_id=fid,
        goodbye_media_type=mtype,
    )
    await msg.reply_text("✅ Custom goodbye message saved.")


@safe_handler("resetgoodbye")
async def resetgoodbye_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(
        update.effective_chat.id,
        goodbye_text=None,
        goodbye_file_id=None,
        goodbye_media_type="text",
    )
    await update.effective_message.reply_text("✅ Goodbye message reset to default.")


@safe_handler("cleanwelcome")
async def cleanwelcome_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    if not context.args:
        cur = gcdb.get_settings(chat.id).get("cleanwelcome", False)
        await update.effective_message.reply_text(f"🧹 Clean welcome: <b>{'ON' if cur else 'OFF'}</b>", parse_mode=ParseMode.HTML)
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /cleanwelcome <on|off>")
        return
    gcdb.update_settings(chat.id, cleanwelcome=flag)
    await update.effective_message.reply_text(f"🧹 Clean welcome turned <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


# ── Captcha commands ───────────────────────────────────────────────────────

@safe_handler("captcha")
async def captcha_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    chat = update.effective_chat
    cfg = gcdb.get_settings(chat.id)
    if not context.args:
        await update.effective_message.reply_text(
            f"🔐 <b>Captcha Settings</b>\n"
            f"• Enabled: <b>{'ON' if cfg.get('captcha_enabled') else 'OFF'}</b>\n"
            f"• Mode: <code>{cfg.get('captcha_mode')}</code>\n"
            f"• Time: <code>{format_duration(int(cfg.get('captcha_time') or 120))}</code>\n"
            f"• Kick on fail: <b>{'ON' if cfg.get('captcha_kick') else 'OFF'}</b> ({format_duration(int(cfg.get('captcha_kick_time') or 300))})\n"
            f"• Show rules: <b>{'ON' if cfg.get('captcha_rules') else 'OFF'}</b>",
            parse_mode=ParseMode.HTML,
        )
        return
    flag = parse_bool(context.args[0])
    if flag is None:
        await update.effective_message.reply_text("Usage: /captcha <on|off>")
        return
    gcdb.update_settings(chat.id, captcha_enabled=flag)
    await update.effective_message.reply_text(f"🔐 Captcha turned <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("captchamode")
async def captchamode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args or context.args[0].lower() not in _CAPTCHA_MODES:
        await update.effective_message.reply_text("Usage: /captchamode <button|math|text>")
        return
    mode = context.args[0].lower()
    gcdb.update_settings(update.effective_chat.id, captcha_mode=mode)
    await update.effective_message.reply_text(f"🔐 Captcha mode set to <b>{mode}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("captchatime")
async def captchatime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    secs = parse_duration(context.args[0]) if context.args else None
    if not secs or secs < 30 or secs > 3600:
        await update.effective_message.reply_text("Usage: /captchatime <30s-1h>")
        return
    gcdb.update_settings(update.effective_chat.id, captcha_time=secs)
    await update.effective_message.reply_text(f"🔐 Captcha timeout set to <b>{format_duration(secs)}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("captchamutetime")
async def captchamutetime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if context.args and context.args[0].lower() in {"off", "0"}:
        secs = 0
    else:
        secs = parse_duration(context.args[0]) if context.args else None
        if secs is None:
            await update.effective_message.reply_text("Usage: /captchamutetime <duration|off>")
            return
    gcdb.update_settings(update.effective_chat.id, captcha_mute_time=secs)
    await update.effective_message.reply_text(f"🔐 Captcha mute time set to <b>{format_duration(secs) if secs else 'Until solved'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("captchakick")
async def captchakick_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    flag = parse_bool(context.args[0]) if context.args else None
    if flag is None:
        await update.effective_message.reply_text("Usage: /captchakick <on|off>")
        return
    gcdb.update_settings(update.effective_chat.id, captcha_kick=flag)
    await update.effective_message.reply_text(f"🔐 Captcha kick set to <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("captchakicktime")
async def captchakicktime_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    secs = parse_duration(context.args[0]) if context.args else None
    if not secs or secs < 30:
        await update.effective_message.reply_text("Usage: /captchakicktime <duration> (min 30s)")
        return
    gcdb.update_settings(update.effective_chat.id, captcha_kick_time=secs)
    await update.effective_message.reply_text(f"🔐 Captcha kick time set to <b>{format_duration(secs)}</b>.", parse_mode=ParseMode.HTML)


@safe_handler("setcaptchatext")
async def setcaptchatext_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /setcaptchatext <text>")
        return
    gcdb.update_settings(update.effective_chat.id, captcha_text=" ".join(context.args)[:500])
    await update.effective_message.reply_text("✅ Custom captcha prompt saved.")


@safe_handler("resetcaptchatext")
async def resetcaptchatext_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    gcdb.update_settings(update.effective_chat.id, captcha_text=None)
    await update.effective_message.reply_text("✅ Captcha prompt reset to default.")


@safe_handler("captcharules")
async def captcharules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context):
        return
    flag = parse_bool(context.args[0]) if context.args else None
    if flag is None:
        await update.effective_message.reply_text("Usage: /captcharules <on|off>")
        return
    gcdb.update_settings(update.effective_chat.id, captcha_rules=flag)
    await update.effective_message.reply_text(f"🔐 Captcha rules toggle set to <b>{'ON' if flag else 'OFF'}</b>.", parse_mode=ParseMode.HTML)


# ── Captcha Verification Callback & Timeout ────────────────────────────────

async def _captcha_timeout_worker(bot, chat_id: int, user_id: int, kick_time: int) -> None:
    try:
        await asyncio.sleep(max(30, kick_time))
        pending = gcdb.pop_pending_captcha(chat_id, user_id)
        if not pending:
            return
        if pending.get("msg_id"):
            try:
                await bot.delete_message(chat_id, int(pending["msg_id"]))
            except Exception:
                pass
        await bot.ban_chat_member(chat_id, user_id)
        await bot.unban_chat_member(chat_id, user_id)
    except asyncio.CancelledError:
        return
    except Exception:
        pass
    finally:
        _captcha_tasks.pop((chat_id, user_id), None)


def _cancel_captcha_task(chat_id: int, user_id: int) -> None:
    task = _captcha_tasks.pop((int(chat_id), int(user_id)), None)
    if task and not task.done():
        task.cancel()


@safe_handler("captcha_callback")
async def captcha_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cq = update.callback_query
    if not cq or not cq.data:
        return
    parts = cq.data.split(":")
    if len(parts) < 3:
        return
    target_uid = int(parts[1])
    choice = parts[2]
    if cq.from_user.id != target_uid:
        await cq.answer("This verification button is not for you!", show_alert=True)
        return
    chat_id = update.effective_chat.id
    pending = gcdb.get_pending_captcha(chat_id, target_uid)
    if not pending:
        await cq.answer("Captcha expired or already completed.", show_alert=True)
        return
    if choice != pending["answer"]:
        await cq.answer("Wrong answer! Try again.", show_alert=True)
        return
    gcdb.pop_pending_captcha(chat_id, target_uid)
    _cancel_captcha_task(chat_id, target_uid)
    try:
        await context.bot.restrict_chat_member(chat_id, target_uid, permissions=FULL_PERMISSIONS)
    except Exception:
        pass
    await cq.answer("✅ Verified! Welcome to the group.", show_alert=True)
    try:
        await cq.message.delete()
    except Exception:
        pass


@safe_handler("captcha_text")
async def captcha_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Verify typed text captcha codes when captchamode is 'text'."""
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    pending = gcdb.get_pending_captcha(chat.id, user.id)
    if not pending or pending.get("mode") != "text":
        return
    attempt = (msg.text or "").strip().upper()
    if attempt != pending["answer"].upper():
        return
    gcdb.pop_pending_captcha(chat.id, user.id)
    _cancel_captcha_task(chat.id, user.id)
    try:
        await context.bot.restrict_chat_member(chat.id, user.id, permissions=FULL_PERMISSIONS)
    except Exception:
        pass
    for mid in (pending.get("msg_id"), msg.message_id):
        if mid:
            try:
                await context.bot.delete_message(chat.id, int(mid))
            except Exception:
                pass
    note = await context.bot.send_message(
        chat.id, f"✅ {user_mention(user)} verified!", parse_mode=ParseMode.HTML
    )
    await asyncio.sleep(4)
    try:
        await note.delete()
    except Exception:
        pass


# ── Unified New-Member & Goodbye Handlers ──────────────────────────────────

async def rose_welcome_wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs fed-ban, antiraid, autoantiraid, captcha, cleanwelcome, and Muichiro's Pillow card."""
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg or not msg.new_chat_members:
        return

    cfg = gcdb.get_settings(chat.id)
    fed_id = cfg.get("fed_id")
    triggered_auto = False

    for member in msg.new_chat_members:
        if member.is_bot:
            continue
        # 1. Federation ban enforcement
        if fed_id:
            fb = gcdb.get_fban(fed_id, member.id)
            if fb:
                try:
                    await context.bot.ban_chat_member(chat.id, member.id)
                except Exception:
                    pass
                await send_log(context, chat.id, f"🛡 Fed-banned user {user_mention(member)} auto-banned on join.")
                continue

        # 2. Auto anti-raid burst detection + active anti-raid
        if not triggered_auto and record_join_and_check_autoantiraid(chat.id):
            triggered_auto = True
            await send_log(context, chat.id, "🚨 Auto anti-raid triggered due to join burst!")

        if is_antiraid_active(chat.id):
            mode = cfg.get("raidmode", "kick")
            dur = int(cfg.get("raidactiontime") or 3600)
            await execute_action(context, chat.id, member, mode, reason="Anti-raid active", duration_secs=dur)
            await send_log(context, chat.id, f"🛡 Anti-raid ({mode}) applied to {user_mention(member)}")
            continue

        # 3. Captcha challenge
        if cfg.get("captcha_enabled"):
            mode = cfg.get("captcha_mode", "button")
            mute_time = int(cfg.get("captcha_mute_time") or 0)
            until = int(time.time() + mute_time) if mute_time > 0 else None
            try:
                await context.bot.restrict_chat_member(chat.id, member.id, permissions=MUTED_PERMISSIONS, until_date=until)
            except Exception:
                pass
            prompt = cfg.get("captcha_text") or "Welcome {mention}! Please verify below to unlock chatting."
            rendered = format_template(prompt, user=member, chat=chat, rules_text=cfg.get("rules") or "")
            if cfg.get("captcha_rules") and cfg.get("rules"):
                rendered += f"\n\n📜 <b>Rules:</b>\n{cfg['rules'][:800]}"
            if mode == "math":
                a, b = random.randint(2, 9), random.randint(2, 9)
                answer = str(a + b)
                opts = list({answer, str(a + b + 1), str(max(1, a + b - 1)), str(a + b + 2)})
                random.shuffle(opts)
                kb = InlineKeyboardMarkup(
                    [[InlineKeyboardButton(o, callback_data=f"gccap:{member.id}:{o}") for o in opts]]
                )
                rendered += f"\n\n🧮 What is <b>{a} + {b}</b>?"
            elif mode == "text":
                answer = "".join(random.choices(string.ascii_uppercase + "23456789", k=5))
                kb = None
                rendered += f"\n\n⌨️ Type this code in chat to verify: <code>{answer}</code>"
            else:
                answer = "ok"
                kb = InlineKeyboardMarkup(
                    [[InlineKeyboardButton("✅ I am human", callback_data=f"gccap:{member.id}:ok")]]
                )
            sent = await msg.reply_text(rendered, parse_mode=ParseMode.HTML, reply_markup=kb)
            timeout_secs = int(cfg.get("captcha_time") or 120)
            gcdb.set_pending_captcha(chat.id, member.id, answer, sent.message_id, time.time() + timeout_secs, mode)
            if cfg.get("captcha_kick"):
                kick_t = int(cfg.get("captcha_kick_time") or timeout_secs)
                _cancel_captcha_task(chat.id, member.id)
                _captcha_tasks[(chat.id, member.id)] = asyncio.create_task(
                    _captcha_timeout_worker(context.bot, chat.id, member.id, kick_t)
                )

    # 4. Clean previous welcome message if enabled
    if cfg.get("cleanwelcome") and cfg.get("last_welcome_msg_id"):
        try:
            await context.bot.delete_message(chat.id, int(cfg["last_welcome_msg_id"]))
        except Exception:
            pass

    # 5. Keep Muichiro's existing Pillow welcome card as default!
    new_welcome_id = await muichiro_welcome_new_members(update, context)
    if new_welcome_id and cfg.get("cleanwelcome"):
        gcdb.update_settings(chat.id, last_welcome_msg_id=int(new_welcome_id))


async def rose_goodbye_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg or not msg.left_chat_member:
        return
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    cfg = gcdb.get_settings(chat.id)
    if not cfg.get("goodbye_enabled"):
        return
    user = msg.left_chat_member
    if user.is_bot:
        return
    template = cfg.get("goodbye_text") or "👋 Goodbye {mention}! We'll miss you in <b>{chatname}</b>."
    rendered = format_template(template, user=user, chat=chat)
    await send_rich_message(
        context.bot,
        chat.id,
        text=rendered,
        file_id=cfg.get("goodbye_file_id"),
        media_type=cfg.get("goodbye_media_type") or "text",
    )


def get_greetings_handlers() -> list:
    return [
        CommandHandler("resetwelcome", resetwelcome_cmd),
        CommandHandler("goodbye", goodbye_cmd),
        CommandHandler("setgoodbye", setgoodbye_cmd),
        CommandHandler("resetgoodbye", resetgoodbye_cmd),
        CommandHandler("cleanwelcome", cleanwelcome_cmd),
        CommandHandler("captcha", captcha_cmd),
        CommandHandler("captchamode", captchamode_cmd),
        CommandHandler("captchatime", captchatime_cmd),
        CommandHandler("captchamutetime", captchamutetime_cmd),
        CommandHandler("captchakick", captchakick_cmd),
        CommandHandler("captchakicktime", captchakicktime_cmd),
        CommandHandler("setcaptchatext", setcaptchatext_cmd),
        CommandHandler("resetcaptchatext", resetcaptchatext_cmd),
        CommandHandler("captcharules", captcharules_cmd),
        CallbackQueryHandler(captcha_callback, pattern=r"^gccap:"),
        MessageHandler(filters.StatusUpdate.LEFT_CHAT_MEMBER, rose_goodbye_handler),
    ]


def get_greetings_guards() -> list[tuple[int, object]]:
    return [
        (-60, MessageHandler(filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND, captcha_text_handler)),
    ]

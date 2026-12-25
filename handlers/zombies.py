"""Zombie (deleted account) scanner & cleaner (/zombies).

Ported from VishalMusic's Manager/zombie.py and adapted for python-telegram-bot
while reusing the shared Pyrogram assistant session to save RAM on Render.
"""
from __future__ import annotations

import asyncio
import html
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.error import RetryAfter
from telegram.ext import ContextTypes

from core.clients import get_pyrogram_client
from core.error_handler import safe_handler
from core.ui_polish import premium_card, react_random

log = logging.getLogger("muichiro.zombies")

# Per-chat guard so two cleanups cannot race in the same group.
_active_cleanups: set[int] = set()
_MAX_SCAN_LIMIT = 5000


async def _is_admin(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        return False


async def _bot_can_ban(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> bool:
    try:
        me = await context.bot.get_chat_member(chat_id, context.bot.id)
        if me.status == ChatMemberStatus.OWNER:
            return True
        if me.status != ChatMemberStatus.ADMINISTRATOR:
            return False
        return bool(getattr(me, "can_restrict_members", True))
    except Exception:
        return False


async def _scan_deleted_accounts(chat_id: int) -> list[int]:
    """Use the shared Pyrogram assistant client to collect deleted user IDs."""
    client = get_pyrogram_client()
    if not getattr(client, "is_connected", False):
        await client.start()

    deleted_ids: list[int] = []
    scanned = 0
    async for member in client.get_chat_members(chat_id):
        scanned += 1
        user = getattr(member, "user", None)
        if user and getattr(user, "is_deleted", False):
            deleted_ids.append(int(user.id))
        if scanned >= _MAX_SCAN_LIMIT:
            break
    return deleted_ids


def _confirm_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ ʏᴇꜱ, ᴄʟᴇᴀɴ",
                    callback_data=f"zombies:confirm:{chat_id}",
                    style="success",
                ),
                InlineKeyboardButton(
                    "✖ ᴄᴀɴᴄᴇʟ",
                    callback_data="zombies:cancel",
                    style="danger",
                ),
            ]
        ]
    )


@safe_handler("Zombies scan")
async def zombies_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Scan the current group for deleted (zombie) accounts and prompt cleanup."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user:
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await message.reply_text(
            premium_card(
                "Zombie Cleaner",
                "👥 <b>Use <code>/zombies</code> inside a group or supergroup.</b>",
                icon="🧟",
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    if not await _is_admin(context, chat.id, user.id):
        await message.reply_text(
            "🔒 <b>Only group admins can scan and clean zombie accounts.</b>",
            parse_mode=ParseMode.HTML,
        )
        return

    if not await _bot_can_ban(context, chat.id):
        await message.reply_text(
            "⚠️ <b>I need admin rights with ban permission to clean deleted accounts.</b>",
            parse_mode=ParseMode.HTML,
        )
        return

    if chat.id in _active_cleanups:
        await message.reply_text(
            "⏳ <b>A zombie cleanup is already running in this group.</b>",
            parse_mode=ParseMode.HTML,
        )
        return

    await react_random(message, "zombies")
    status = await message.reply_text(
        "🧟 <b>Scanning group for deleted accounts…</b>\n<i>Please wait a moment.</i>",
        parse_mode=ParseMode.HTML,
    )

    try:
        deleted_ids = await _scan_deleted_accounts(chat.id)
    except Exception as exc:
        log.warning("Zombie scan failed in %s: %s", chat.id, exc)
        await status.edit_text(
            premium_card(
                "Zombie Cleaner",
                "⚠️ <b>Could not scan members right now.</b>\n"
                "Make sure the Muichiro assistant account is in this group and try again.",
                icon="🧟",
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    total = len(deleted_ids)
    title = html.escape(chat.title or "this group")
    if total == 0:
        await status.edit_text(
            premium_card(
                "Zombie Cleaner",
                f"✨ <b>{title} is completely clean!</b>\n"
                "No deleted (zombie) accounts were found.",
                footer="Muichiro Group Shield",
                icon="✅",
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    await status.edit_text(
        premium_card(
            "Zombie Cleaner",
            f"🧟 Found <b><code>{total}</code></b> deleted account(s) in <b>{title}</b>.\n\n"
            "Do you want me to remove all of them?",
            footer="Admins only • Safe batched cleanup",
            icon="🧟",
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=_confirm_keyboard(chat.id),
    )


@safe_handler("Zombie cleanup")
async def zombies_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Confirm or cancel zombie removal with admin verification and progress edits."""
    call = update.callback_query
    if not call or not call.message or not call.from_user:
        return

    data = call.data or ""
    if data == "zombies:cancel":
        await call.answer("Cancelled")
        await call.edit_message_text(
            "✖ <b>Zombie cleanup cancelled.</b>",
            parse_mode=ParseMode.HTML,
        )
        return

    if not data.startswith("zombies:confirm:"):
        await call.answer()
        return

    try:
        chat_id = int(data.split(":", 2)[2])
    except ValueError:
        await call.answer("Invalid request.", show_alert=True)
        return

    if not await _is_admin(context, chat_id, call.from_user.id):
        await call.answer("🔒 Only group admins can confirm this cleanup.", show_alert=True)
        return

    if not await _bot_can_ban(context, chat_id):
        await call.answer("I need ban permission first.", show_alert=True)
        await call.edit_message_text(
            "⚠️ <b>I need admin rights with ban permission to remove deleted accounts.</b>",
            parse_mode=ParseMode.HTML,
        )
        return

    if chat_id in _active_cleanups:
        await call.answer("Cleanup is already running!", show_alert=True)
        return

    _active_cleanups.add(chat_id)
    await call.answer("Starting zombie cleanup…")
    try:
        deleted_ids = await _scan_deleted_accounts(chat_id)
        total = len(deleted_ids)
        if total == 0:
            await call.edit_message_text(
                "✅ <b>No zombie accounts remain in this chat.</b>",
                parse_mode=ParseMode.HTML,
            )
            return

        await call.edit_message_text(
            f"🧭 Found <b><code>{total}</code></b> deleted account(s).\n"
            "♻️ <i>Removing zombies safely…</i>",
            parse_mode=ParseMode.HTML,
        )

        removed = 0
        failed = 0
        batch_size = 10
        for start in range(0, total, batch_size):
            batch = deleted_ids[start : start + batch_size]
            for user_id in batch:
                try:
                    await context.bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
                    removed += 1
                except RetryAfter as exc:
                    await asyncio.sleep(max(1.0, float(exc.retry_after) + 0.5))
                    try:
                        await context.bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
                        removed += 1
                    except Exception:
                        failed += 1
                except Exception:
                    failed += 1
            try:
                await call.edit_message_text(
                    f"♻️ <b>Cleaning zombies…</b>\n"
                    f"Progress: <code>{min(start + len(batch), total)}/{total}</code>\n"
                    f"Removed: <code>{removed}</code> • Failed: <code>{failed}</code>",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
            await asyncio.sleep(1.2)

        await call.edit_message_text(
            premium_card(
                "Zombie Cleanup Done",
                f"✅ Removed <b><code>{removed}</code></b> / <code>{total}</code> deleted account(s).\n"
                + (f"⚠️ Skipped/Failed: <code>{failed}</code>\n" if failed else "")
                + "\n✨ Group is now cleaner and lighter!",
                footer="Muichiro Group Shield",
                icon="🧹",
            ),
            parse_mode=ParseMode.HTML,
        )
    finally:
        _active_cleanups.discard(chat_id)

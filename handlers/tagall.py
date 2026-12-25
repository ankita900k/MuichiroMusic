"""Group mention-all (/tagall, /stoptag) commands and state."""

import asyncio
import html
import random

from telegram import Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import ContextTypes

from core.clients import get_pyrogram_client


TAG_MESSAGES = [
    "📢 <b>Attention everyone!</b>",
    "🔥 <b>Please check the group!</b>",
    "⚡ <b>Everyone gather here!</b>",
    "🚀 <b>Important message for you all!</b>",
]


BATCH_SIZE = 5


BATCH_DELAY = 2


tagall_running: dict[int, bool] = {}


tagall_locks: dict[int, asyncio.Lock] = {}


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    user = update.effective_user

    if not chat or not user:
        return False

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in (
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER,
        )
    except Exception:
        return False


async def tagall(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message:
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await message.reply_text("❌ This command only works in groups.")
        return

    if not await is_admin(update, context):
        await message.reply_text("❌ Only group admins can use /tagall.")
        return

    lock = tagall_locks.setdefault(chat.id, asyncio.Lock())
    if lock.locked() or tagall_running.get(chat.id):
        await message.reply_text(
            "⚠️ TagAll is already running.\nUse /stoptag to stop it."
        )
        return

    tagged = 0
    total = 0

    # Hold the per-chat lock during client startup, participant fetching,
    # and tagging so simultaneous /tagall requests cannot race the session.
    async with lock:
        tagall_running[chat.id] = True
        try:
            await message.reply_text("🔎 Connecting assistant and fetching participants...")

            # This is the existing Pyrogram Client configured with SESSION_STRING.
            # Start it lazily because this bot.py does not start it during app startup.
            pyrogram_client = get_pyrogram_client()
            if not pyrogram_client.is_connected:
                await pyrogram_client.start()
                print("✅ TagAll: Pyrogram assistant client started")

            participants = {}
            async for member in pyrogram_client.get_chat_members(chat.id):
                if not tagall_running.get(chat.id, False):
                    await message.reply_text("🛑 TagAll stopped while fetching participants.")
                    return

                participant = getattr(member, "user", None)
                if not participant or getattr(participant, "is_deleted", False) or getattr(participant, "is_bot", False):
                    continue

                participants[participant.id] = participant

            users = list(participants.values())
            total = len(users)

            if not users:
                await message.reply_text(
                    "❌ Pyrogram returned no participants for this group. "
                    "Telegram may restrict participant access."
                )
                return

            starter = html.escape(user.first_name or "Admin")
            await message.reply_text(
                f"📢 <b>TagAll Started</b>\n\n"
                f'👤 Started by: <a href="tg://user?id={user.id}">{starter}</a>\n'
                f"👥 Participants fetched: {total}\n"
                f"📦 Batch size: {BATCH_SIZE}",
                parse_mode=ParseMode.HTML,
            )

            for start_index in range(0, total, BATCH_SIZE):
                if not tagall_running.get(chat.id, False):
                    await message.reply_text(
                        f"🛑 <b>TagAll stopped.</b>\n👥 Tagged: {tagged}/{total}",
                        parse_mode=ParseMode.HTML,
                    )
                    return

                batch = users[start_index:start_index + BATCH_SIZE]
                mentions = []
                for participant in batch:
                    name = " ".join(
                        part for part in (
                            getattr(participant, "first_name", None),
                            getattr(participant, "last_name", None),
                        ) if part
                    ) or "Member"
                    name = html.escape(name)
                    mentions.append(
                        f'<a href="tg://user?id={participant.id}">{name}</a>'
                    )

                await message.reply_text(
                    f"{html.escape(' '.join(context.args).strip()) if context.args else random.choice(TAG_MESSAGES)}\n\n" + "\n".join(mentions),
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
                tagged += len(batch)

                if start_index + BATCH_SIZE < total:
                    await asyncio.sleep(BATCH_DELAY)

            await message.reply_text(
                f"✅ <b>TagAll Completed!</b>\n👥 Tagged: {tagged}/{total}",
                parse_mode=ParseMode.HTML,
            )

        except Exception as exc:
            print(f"❌ TagAll error in chat {chat.id}: {type(exc).__name__}: {exc}")
            detail = str(exc)
            if "not been started" in detail.lower() or "not connected" in detail.lower():
                user_message = (
                    "❌ The assistant Pyrogram session could not connect. "
                    "Check SESSION_STRING, API_ID and API_HASH in Render."
                )
            elif "peer" in detail.lower() or "chat_id" in detail.lower():
                user_message = (
                    "❌ The assistant cannot access this group. Make sure the "
                    "assistant account is in the group and can view its members."
                )
            else:
                user_message = (
                    "❌ TagAll failed while fetching or mentioning participants. "
                    "Check the Render logs for the exact error."
                )

            try:
                await message.reply_text(
                    f"{user_message}\n👥 Tagged: {tagged}/{total}"
                )
            except Exception:
                pass

        finally:
            tagall_running.pop(chat.id, None)


async def stoptag(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    message = update.effective_message

    if not chat or not message:
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await message.reply_text("❌ This command only works in groups.")
        return

    if not await is_admin(update, context):
        await message.reply_text("❌ Only group admins can use /stoptag.")
        return

    if tagall_running.get(chat.id):
        tagall_running[chat.id] = False
        await message.reply_text("🛑 TagAll stop requested.")
    else:
        await message.reply_text("ℹ️ No TagAll operation is running.")

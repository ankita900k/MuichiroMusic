"""Owner-only administrative commands (/sendall, /users, /groups)."""

import asyncio

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter
from telegram.ext import ContextTypes

from core.config import OWNER_ID
from core.database import cursor, db


async def sendall(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    user = update.effective_user
    message = update.message

    if not message:
        return

    # ==========================================
    # OWNER ONLY
    # ==========================================

    if not user or user.id != OWNER_ID:

        await message.reply_text(
            "❌ You are not authorized to use this command."
        )

        return

    # ==========================================
    # DETERMINE BROADCAST MESSAGE
    # ==========================================

    # If replying to a message, broadcast
    # the replied message.
    reply_message = message.reply_to_message

    # Text after /sendall
    message_text = ""

    if context.args:

        message_text = (
            message.text.partition(" ")[2].strip()
        )

    # ==========================================
    # VALIDATION
    # ==========================================

    if not reply_message and not message_text:

        await message.reply_text(

            "📢 <b>SendAll Usage</b>\n"
            "━━━━━━━━━━━━━━━━━━\n\n"

            "📝 <b>Text Broadcast:</b>\n"
            "<code>/sendall Your message</code>\n\n"

            "📎 <b>Media Broadcast:</b>\n"
            "Reply to any message and use:\n"
            "<code>/sendall</code>\n\n"

            "✨ Supported:\n"
            "🖼 Photos • 🎥 Videos • 🎞 GIFs\n"
            "😂 Stickers • 🎵 Audio • 📁 Files\n"
            "🎧 Voice • 📍 Location and more",

            parse_mode=ParseMode.HTML
        )

        return

    # ==========================================
    # BROADCAST TYPE
    # ==========================================

    if reply_message:

        broadcast_type = "📎 Media / Replied Message"

    else:

        broadcast_type = "📝 Text Message"

    # ==========================================
    # START MESSAGE
    # ==========================================

    status_message = await message.reply_text(

        "📢 <b>BROADCAST STARTED</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"📦 <b>Type:</b> {broadcast_type}\n\n"

        "⏳ Loading recipients...",

        parse_mode=ParseMode.HTML
    )

    # ==========================================
    # GET USERS + GROUPS
    # ==========================================

    try:

        # ------------------------------
        # PRIVATE USERS
        # ------------------------------

        cursor.execute(
            """
            SELECT user_id
            FROM bot_users
            """
        )

        users = [
            row[0]
            for row in cursor.fetchall()
        ]

        # ------------------------------
        # GROUPS
        # ------------------------------

        cursor.execute(
            """
            SELECT chat_id
            FROM bot_chats
            """
        )

        chats = [
            row[0]
            for row in cursor.fetchall()
        ]

    except Exception as e:

        db.rollback()

        print(
            f"❌ SendAll database error: {e}"
        )

        await status_message.edit_text(

            "❌ <b>BROADCAST FAILED</b>\n\n"
            "Could not load users/groups "
            "from the database.",

            parse_mode=ParseMode.HTML
        )

        return

    # ==========================================
    # COUNTERS
    # ==========================================

    sent_users = 0
    failed_users = 0

    sent_groups = 0
    failed_groups = 0

    total = len(users) + len(chats)

    # ==========================================
    # HELPER — SEND/COPY MESSAGE
    # ==========================================

    async def broadcast_to(
        chat_id
    ):

        # ======================================
        # COPY REPLIED MESSAGE
        # ======================================

        if reply_message:

            await context.bot.copy_message(

                chat_id=chat_id,

                from_chat_id=(
                    reply_message.chat_id
                ),

                message_id=(
                    reply_message.message_id
                )
            )

        # ======================================
        # SEND TEXT
        # ======================================

        else:

            await context.bot.send_message(

                chat_id=chat_id,

                text=message_text
            )

    # ==========================================
    # HELPER — RETRY AFTER FLOOD LIMIT
    # ==========================================

    async def safe_broadcast(
        chat_id
    ):

        try:

            await broadcast_to(
                chat_id
            )

            return True

        except RetryAfter as e:

            wait_time = (
                e.retry_after
            )

            print(
                f"⏳ Flood limit. "
                f"Waiting {wait_time}s..."
            )

            await asyncio.sleep(
                wait_time
            )

            try:

                await broadcast_to(
                    chat_id
                )

                return True

            except Exception as retry_error:

                print(
                    f"⚠️ Retry failed "
                    f"{chat_id}: {retry_error}"
                )

                return False

        except Forbidden:

            print(
                f"🚫 Cannot message: {chat_id}"
            )

            return False

        except BadRequest as error:

            print(
                f"⚠️ Bad request "
                f"{chat_id}: {error}"
            )

            return False

        except Exception as error:

            print(
                f"⚠️ Broadcast failed "
                f"{chat_id}: {error}"
            )

            return False

    # ==========================================
    # SEND TO PRIVATE USERS
    # ==========================================

    for user_id in users:

        success = await safe_broadcast(
            user_id
        )

        if success:

            sent_users += 1

        else:

            failed_users += 1

        # Telegram rate protection
        await asyncio.sleep(0.05)

    # ==========================================
    # SEND TO GROUPS
    # ==========================================

    for chat_id in chats:

        success = await safe_broadcast(
            chat_id
        )

        if success:

            sent_groups += 1

        else:

            failed_groups += 1

        # Small protection delay
        await asyncio.sleep(0.1)

    # ==========================================
    # TOTALS
    # ==========================================

    total_sent = (
        sent_users
        + sent_groups
    )

    total_failed = (
        failed_users
        + failed_groups
    )

    # ==========================================
    # FINAL RESULT
    # ==========================================

    await status_message.edit_text(

        "✅ <b>BROADCAST COMPLETED!</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"📦 <b>Type:</b> {broadcast_type}\n\n"

        "👤 <b>PRIVATE USERS</b>\n"
        f"├ Sent: <b>{sent_users}</b>\n"
        f"└ Failed: <b>{failed_users}</b>\n\n"

        "👥 <b>GROUPS</b>\n"
        f"├ Sent: <b>{sent_groups}</b>\n"
        f"└ Failed: <b>{failed_groups}</b>\n\n"

        "━━━━━━━━━━━━━━━━━━\n"

        f"📊 <b>Total Recipients:</b> {total}\n"
        f"✅ <b>Total Sent:</b> {total_sent}\n"
        f"❌ <b>Total Failed:</b> {total_failed}",

        parse_mode=ParseMode.HTML
    )

    print(

        "📢 Broadcast completed | "

        f"users={sent_users}/{len(users)} | "

        f"groups={sent_groups}/{len(chats)} | "

        f"total={total_sent}/{total}"
    )


async def users_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    # ==========================================
    # OWNER ONLY
    # ==========================================

    if not update.effective_user:
        return

    if update.effective_user.id != OWNER_ID:

        await update.message.reply_text(
            "❌ You are not authorized to use this command."
        )

        return

    # ==========================================
    # LOAD USERS
    # ==========================================

    try:

        cursor.execute(
            """
            SELECT user_id, username, full_name
            FROM bot_users
            ORDER BY LOWER(COALESCE(full_name, ''))
            """
        )

        users = cursor.fetchall()

    except Exception as e:

        db.rollback()

        print(
            f"❌ Users database error: {e}"
        )

        await update.message.reply_text(
            "❌ Failed to load users from database."
        )

        return

    # ==========================================
    # NO USERS
    # ==========================================

    if not users:

        await update.message.reply_text(
            "👥 No users have started the bot yet."
        )

        return

    # ==========================================
    # BUILD LIST
    # ==========================================

    lines = [
        f"👥 Users: {len(users)}",
        ""
    ]

    for number, (user_id, username, full_name) in enumerate(
        users,
        1
    ):

        if username:

            display = f"@{username}"

        else:

            display = full_name or "Unknown"

        lines.append(
            f"{number}. {display}\n"
            f"   🆔 {user_id}"
        )

    text = "\n".join(lines)

    # ==========================================
    # TELEGRAM MESSAGE LIMIT
    # ==========================================

    for i in range(0, len(text), 4000):

        await update.message.reply_text(
            text[i:i + 4000]
        )


async def groups_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    # ==========================================
    # OWNER ONLY
    # ==========================================

    if not update.effective_user:
        return

    if update.effective_user.id != OWNER_ID:

        await update.message.reply_text(
            "❌ You are not authorized to use this command."
        )

        return

    # ==========================================
    # LOAD GROUPS
    # ==========================================

    try:

        cursor.execute(
            """
            SELECT chat_id, title
            FROM bot_groups
            ORDER BY LOWER(COALESCE(title, ''))
            """
        )

        groups = cursor.fetchall()

    except Exception as e:

        db.rollback()

        print(
            f"❌ Groups database error: {e}"
        )

        await update.message.reply_text(
            "❌ Failed to load groups from database."
        )

        return

    # ==========================================
    # NO GROUPS
    # ==========================================

    if not groups:

        await update.message.reply_text(
            "👥 The bot hasn't been added to any groups yet."
        )

        return

    # ==========================================
    # BUILD LIST
    # ==========================================

    lines = [
        f"👥 Groups: {len(groups)}",
        ""
    ]

    for number, (chat_id, title) in enumerate(
        groups,
        1
    ):

        lines.append(
            f"{number}. {title or 'Unknown Group'}\n"
            f"   🆔 {chat_id}"
        )

    text = "\n".join(lines)

    # ==========================================
    # TELEGRAM MESSAGE LIMIT
    # ==========================================

    for i in range(0, len(text), 4000):

        await update.message.reply_text(
            text[i:i + 4000]
        )

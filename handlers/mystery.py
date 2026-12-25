"""Mystery character guessing game commands (/mystery, /guess, /reveal)."""

from datetime import datetime, timedelta
import random

from telegram import Update
from telegram.ext import ContextTypes

from core.database import cursor, db


async def mystery_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not update.message:
        return

    chat = update.effective_chat

    # ==========================================
    # GROUP ONLY
    # ==========================================

    if chat.type not in ["group", "supergroup"]:

        await update.message.reply_text(
            "🕵️ This command can only be used in groups."
        )
        return

    try:

        # ======================================
        # GET ALL KNOWN MEMBERS
        # ======================================

        cursor.execute(
            """
            SELECT user_id, full_name
            FROM members
            WHERE chat_id = %s
            """,
            (chat.id,)
        )

        members = cursor.fetchall()

        # ======================================
        # REMOVE OUR OWN BOT
        # ======================================

        bot_id = context.bot.id

        members = [
            member
            for member in members
            if member[0] != bot_id
        ]

        if not members:

            await update.message.reply_text(
                "🕵️ I don't know enough members yet 😭\n"
                "Let some people chat in the group first!"
            )
            return

        # ======================================
        # GET PREVIOUS MYSTERY
        # ======================================

        cursor.execute(
            """
            SELECT user_id
            FROM mystery_member
            WHERE chat_id = %s
            """,
            (chat.id,)
        )

        previous = cursor.fetchone()

        previous_id = (
            previous[0]
            if previous
            else None
        )

        # ======================================
        # AVOID SAME MYSTERY
        # ======================================

        available_members = [
            member
            for member in members
            if member[0] != previous_id
        ]

        # If there is only one eligible member,
        # allow them to be selected again.
        if not available_members:
            available_members = members

        # ======================================
        # RANDOM SELECTION
        # ======================================

        selected = random.choice(
            available_members
        )

        user_id = selected[0]

        full_name = (
            selected[1]
            or "Unknown"
        )

        username = None
        is_bot = False

        # ======================================
        # GET CURRENT TELEGRAM INFORMATION
        # ======================================

        try:

            member_info = await context.bot.get_chat_member(
                chat.id,
                user_id
            )

            telegram_user = member_info.user

            # ----------------------------------
            # CHECK BOT
            # ----------------------------------

            is_bot = telegram_user.is_bot

            # ----------------------------------
            # GET LATEST USERNAME
            # ----------------------------------

            username = telegram_user.username

            # ----------------------------------
            # GET LATEST TELEGRAM NAME
            # ----------------------------------

            full_name = telegram_user.full_name

        except Exception as e:

            print(
                f"⚠️ Could not fetch Telegram info "
                f"for {user_id}: {e}"
            )

        # ======================================
        # DETERMINE MYSTERY TYPE
        # ======================================

        if is_bot:

            mystery_type = "bot"

            display_title = "🤖 MYSTERY BOT"

            selection_message = (
                "🤖 <b>A mystery bot has been selected!</b>"
            )

        else:

            mystery_type = "member"

            display_title = "🕵️ MYSTERY MEMBER"

            selection_message = (
                "🕵️ <b>A new mystery member has been selected!</b>"
            )

        # ======================================
        # SAVE CURRENT MYSTERY
        # ======================================

        cursor.execute(
            """
            INSERT INTO mystery_member
            (
                chat_id,
                user_id,
                username,
                full_name,
                mystery_date
            )
            VALUES (%s, %s, %s, %s, %s)

            ON CONFLICT (chat_id)
            DO UPDATE SET
                user_id = EXCLUDED.user_id,
                username = EXCLUDED.username,
                full_name = EXCLUDED.full_name,
                mystery_date = EXCLUDED.mystery_date
            """,
            (
                chat.id,
                user_id,
                username,
                full_name,
                datetime.now().date()
            )
        )

        db.commit()

        # ======================================
        # SHOW MYSTERY
        # ======================================

        if is_bot:

            await update.message.reply_text(
                "🤖 <b>MYSTERY BOT</b>\n\n"
                "🤖 <b>A mystery bot has been selected!</b>\n\n"
                "🔎 <b>Clue #1:</b> It's a bot in this group.\n"
                "🔎 <b>Clue #2:</b> Its identity is hidden.\n\n"
                "🤔 Think you know which bot it is?\n\n"
                "🎯 Use <b>/guess @username</b>\n"
                "💬 Or reply to its message with <b>/guess</b>",
                parse_mode="HTML"
            )

        else:

            await update.message.reply_text(
                "🕵️ <b>MYSTERY MEMBER</b>\n\n"
                "🎭 <b>A new mystery member has been selected!</b>\n\n"
                "🔎 <b>Clue #1:</b> They're a member of this group.\n"
                "🔎 <b>Clue #2:</b> Their identity is hidden.\n\n"
                "🤔 Think you know who it is?\n\n"
                "🎯 Use <b>/guess @username</b>\n"
                "💬 Or reply to their message with <b>/guess</b>",
                parse_mode="HTML"
            )

        # ======================================
        # LOG
        # ======================================

        print(
            f"🕵️ Mystery selected | "
            f"type={mystery_type} | "
            f"chat={chat.title} | "
            f"user={full_name} ({user_id})"
        )

    except Exception as e:

        db.rollback()

        print(
            f"❌ Mystery Error: {e}"
        )

        await update.message.reply_text(
            "⚠️ I couldn't choose a mystery member right now 😭"
        )


async def guess(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in ["group", "supergroup"]:
        return

    try:
        # ==========================================
        # GET TODAY'S MYSTERY MEMBER
        # ==========================================

        today = datetime.now().strftime("%Y-%m-%d")

        cursor.execute(
            """
            SELECT user_id, username, full_name
            FROM mystery_member
            WHERE chat_id = %s
            AND mystery_date = %s
            """,
            (
                chat.id,
                today
            )
        )

        mystery = cursor.fetchone()

        if not mystery:

            await message.reply_text(
                "🕵️ No mystery member has been selected today."
            )
            return

        (
            mystery_user_id,
            mystery_username,
            mystery_name
        ) = mystery

        # ==========================================
        # FIND GUESS TARGET
        # ==========================================

        guessed_user_id = None
        guessed_username = None

        # /guess @username
        if context.args:

            username = (
                context.args[0]
                .strip()
                .lstrip("@")
                .lower()
            )

            guessed_username = username

        # Reply to a member's message
        elif message.reply_to_message:

            replied_user = (
                message.reply_to_message.from_user
            )

            if replied_user:

                guessed_user_id = replied_user.id

                if replied_user.username:

                    guessed_username = (
                        replied_user.username.lower()
                    )

        else:

            await message.reply_text(
                "🕵️ Make a guess!\n\n"
                "Example:\n"
                "/guess @username\n\n"
                "Or reply to the mystery member's "
                "message with /guess."
            )

            return

        # ==========================================
        # CHECK GUESS
        # ==========================================

        correct = False

        # User ID is most reliable
        if guessed_user_id is not None:

            correct = (
                guessed_user_id == mystery_user_id
            )

        # Username fallback
        elif guessed_username is not None:

            if mystery_username:

                correct = (
                    guessed_username
                    == mystery_username.lower().lstrip("@")
                )

        # ==========================================
        # CORRECT
        # ==========================================

        if correct:

            await message.reply_text(
                f"🎉 Correct!\n\n"
                f"🕵️ The mystery member was "
                f"{mystery_name}!"
            )

            print(
                f"🎯 Mystery guessed correctly in "
                f"{chat.title} by "
                f"{update.effective_user.full_name}"
            )

            return

        # ==========================================
        # WRONG
        # ==========================================

        await message.reply_text(
            "❌ Nope! That's not the mystery member. 😏\n"
            "Try again!"
        )

        print(
            f"❌ Wrong mystery guess by "
            f"{update.effective_user.full_name}"
        )

    except Exception as e:

        db.rollback()

        print(
            f"❌ Guess Error: {e}"
        )

        await message.reply_text(
            "🧠 Something went wrong while checking the guess."
        )


async def reveal(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    # ==========================================
    # GROUP ONLY
    # ==========================================

    if chat.type not in ["group", "supergroup"]:

        await message.reply_text(
            "❌ This command can only be used in groups."
        )
        return

    try:

        today = datetime.now().strftime("%Y-%m-%d")

        cursor.execute(
            """
            SELECT user_id, username, full_name
            FROM mystery_member
            WHERE chat_id = %s
            AND mystery_date = %s
            """,
            (
                chat.id,
                today
            )
        )

        mystery = cursor.fetchone()

        if not mystery:

            await message.reply_text(
                "🕵️ No mystery member has been selected today."
            )
            return

        user_id, username, full_name = mystery

        # ==========================================
        # CREATE DISPLAY NAME
        # ==========================================

        if username:

            name = f"@{username}"

        else:

            name = full_name or "Unknown Member"

        await message.reply_text(
            f"🔎 Mystery Revealed! 🎉\n\n"
            f"🕵️ Today's mystery member was:\n"
            f"👤 {name}\n\n"
            f"Better luck hiding next time 😏"
        )

        print(
            f"🔎 Mystery revealed in "
            f"{chat.title}: "
            f"{full_name} ({user_id})"
        )

    except Exception as e:

        db.rollback()

        print(
            f"❌ Reveal Error: {e}"
        )

        await message.reply_text(
            "🧠 I couldn't reveal the mystery member right now."
        )

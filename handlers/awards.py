"""Group activity awards leaderboard command (/awards)."""

from datetime import datetime, timedelta
import html

from telegram import Update
from telegram.ext import ContextTypes

from core.database import cursor, db


async def awards_command(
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
            "🏆 This command can only be used in groups."
        )
        return

    today = datetime.now().strftime("%Y-%m-%d")

    try:

        # ======================================
        # GET TODAY'S TOP 3
        # ======================================

        cursor.execute(
            """
            SELECT
                user_id,
                username,
                full_name,
                message_count
            FROM daily_group_activity
            WHERE chat_id = %s
            AND activity_date = %s
            ORDER BY message_count DESC
            LIMIT 3
            """,
            (
                chat.id,
                today
            )
        )

        winners = cursor.fetchall()

        if not winners:

            await update.message.reply_text(
                "🏆 <b>NO AWARDS YET!</b>\n\n"
                "💬 Start chatting and become today's champion! 😎",
                parse_mode="HTML"
            )
            return

        # ======================================
        # HEADER
        # ======================================

        text = (
            "🏆 <b>DAILY GROUP AWARDS</b>\n\n"
            f"📅 <b>{datetime.now().strftime('%d %B %Y')}</b>\n\n"
        )

        medals = ["🥇", "🥈", "🥉"]

        award_names = [
            "Most Active",
            "Runner Up",
            "Third Place"
        ]

        # ======================================
        # PROCESS WINNERS
        # ======================================

        for index, winner in enumerate(winners):

            user_id, username, full_name, message_count = winner

            # ----------------------------------
            # CURRENT TELEGRAM INFORMATION
            # ----------------------------------

            current_username = username
            current_full_name = full_name

            try:

                member_info = await context.bot.get_chat_member(
                    chat.id,
                    user_id
                )

                telegram_user = member_info.user

                # Get latest username
                current_username = telegram_user.username

                # Get latest name
                current_full_name = (
                    telegram_user.full_name
                    or full_name
                    or "Unknown"
                )

            except Exception as e:

                print(
                    f"⚠️ Could not refresh award user "
                    f"{user_id}: {e}"
                )

            # ----------------------------------
            # CREATE MENTION
            # ----------------------------------

            if current_username:

                # Username available
                mention = (
                    f"@{html.escape(current_username)}"
                )

            else:

                # No username → clickable name
                safe_name = html.escape(
                    current_full_name
                    or "Unknown Member"
                )

                mention = (
                    f'<a href="tg://user?id={user_id}">'
                    f'{safe_name}'
                    f'</a>'
                )

            # ----------------------------------
            # AWARD
            # ----------------------------------

            text += (
                f"{medals[index]} "
                f"<b>{award_names[index]}</b>\n"
                f"👤 {mention}\n"
                f"💬 <b>{message_count}</b> messages\n\n"
            )

        # ======================================
        # FOOTER
        # ======================================

        text += (
            "🔥 <i>Keep chatting to claim tomorrow's award!</i>"
        )

        # ======================================
        # SEND
        # ======================================

        await update.message.reply_text(
            text,
            parse_mode="HTML",
            disable_web_page_preview=True
        )

    except Exception as e:

        db.rollback()

        print(
            f"❌ Awards Error: {e}"
        )

        await update.message.reply_text(
            "⚠️ I couldn't load today's awards."
        )

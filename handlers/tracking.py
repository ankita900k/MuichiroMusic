"""Member join/leave tracking, bot group registration, and activity counters."""

from datetime import datetime, timedelta

from telegram import Update
from telegram.constants import ChatMemberStatus
from telegram.ext import ContextTypes

from core.database import cursor, db


async def save_member(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.effective_user:
        return

    chat = update.effective_chat

    if not chat or chat.type not in ["group", "supergroup"]:
        return

    user = update.effective_user

    try:
        cursor.execute(
            """
            INSERT INTO members
                (user_id, chat_id, full_name)
            VALUES
                (%s, %s, %s)

            ON CONFLICT (user_id, chat_id)
            DO UPDATE SET
                full_name = EXCLUDED.full_name
            """,
            (
                user.id,
                chat.id,
                user.full_name
            )
        )

        db.commit()

    except Exception as e:

        db.rollback()

        print(f"❌ save_member database error: {e}")


async def new_members(update: Update, context: ContextTypes.DEFAULT_TYPE):

    chat = update.effective_chat

    if not chat or not update.message:
        return

    for user in update.message.new_chat_members:

        try:
            cursor.execute(
                """
                INSERT INTO members
                    (user_id, chat_id, full_name)
                VALUES
                    (%s, %s, %s)

                ON CONFLICT (user_id, chat_id)
                DO UPDATE SET
                    full_name = EXCLUDED.full_name
                """,
                (
                    user.id,
                    chat.id,
                    user.full_name
                )
            )

        except Exception as e:
            db.rollback()
            print(f"❌ new_members database error: {e}")
            return

    db.commit()


async def left_member(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.message:
        return

    user = update.message.left_chat_member

    if not user:
        return

    chat = update.effective_chat

    if not chat:
        return

    try:
        cursor.execute(
            """
            DELETE FROM members
            WHERE user_id = %s
              AND chat_id = %s
            """,
            (
                user.id,
                chat.id
            )
        )

        db.commit()

    except Exception as e:

        db.rollback()

        print(f"❌ left_member database error: {e}")


async def save_bot_chat(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat

    if not chat:
        return

    if chat.type not in ["group", "supergroup"]:
        return

    try:

        cursor.execute(
            """
            INSERT INTO bot_chats
                (chat_id, title, chat_type)
            VALUES
                (%s, %s, %s)

            ON CONFLICT (chat_id)
            DO UPDATE SET
                title = EXCLUDED.title,
                chat_type = EXCLUDED.chat_type
            """,
            (
                chat.id,
                chat.title or "",
                chat.type
            )
        )

        db.commit()

    except Exception as e:

        db.rollback()

        print(
            f"❌ save_bot_chat database error: {e}"
        )


async def register_bot_group(chat):

    if not chat:
        return

    # --------------------------------------------------------
    # Only groups / supergroups
    # --------------------------------------------------------

    if chat.type not in ("group", "supergroup"):
        return

    try:

        cursor.execute(
            """
            INSERT INTO bot_groups
                (
                    chat_id,
                    title,
                    last_seen,
                    created_at
                )
            VALUES
                (
                    %s,
                    %s,
                    CURRENT_TIMESTAMP,
                    CURRENT_TIMESTAMP
                )

            ON CONFLICT (chat_id)
            DO UPDATE SET
                title = EXCLUDED.title,
                last_seen = CURRENT_TIMESTAMP
            """,
            (
                chat.id,
                chat.title or "Unknown Group"
            )
        )

        db.commit()

        print(
            f"📌 Group tracked: "
            f"{chat.title or 'Unknown Group'} | {chat.id}"
        )

    except Exception as e:

        try:
            db.rollback()
        except Exception:
            pass

        print(
            f"❌ Failed to track group "
            f"{chat.id}: {e}"
        )


async def remove_bot_group(chat):

    if not chat:
        return

    try:

        cursor.execute(
            """
            DELETE FROM bot_groups
            WHERE chat_id = %s
            """,
            (chat.id,)
        )

        db.commit()

        print(
            f"➖ Bot removed from: "
            f"{chat.title or 'Unknown Group'} | {chat.id}"
        )

    except Exception as e:

        try:
            db.rollback()
        except Exception:
            pass

        print(
            f"❌ Failed to remove group "
            f"{chat.id}: {e}"
        )


async def track_bot_groups(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    # ========================================================
    # PART 1
    # BOT MEMBERSHIP UPDATE
    # ========================================================

    if update.my_chat_member:

        member_update = update.my_chat_member

        old_status = member_update.old_chat_member.status
        new_status = member_update.new_chat_member.status

        chat = update.effective_chat

        if not chat:
            return

        # ----------------------------------------------------
        # Only groups / supergroups
        # ----------------------------------------------------

        if chat.type not in ("group", "supergroup"):
            return

        # ----------------------------------------------------
        # Statuses where bot is considered active
        # ----------------------------------------------------

        active_statuses = {
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.ADMINISTRATOR,
        }

        # ====================================================
        # BOT ADDED / BECAME ACTIVE
        # ====================================================

        if (
            old_status not in active_statuses
            and new_status in active_statuses
        ):

            await register_bot_group(chat)

            return

        # ====================================================
        # BOT REMOVED / KICKED / LEFT
        # ====================================================

        if (
            old_status in active_statuses
            and new_status not in active_statuses
        ):

            await remove_bot_group(chat)

            return

        # ----------------------------------------------------
        # Any other membership update
        # ----------------------------------------------------

        # Example:
        # ADMINISTRATOR → MEMBER
        #
        # Bot is still inside the group, so keep tracking it.

        if new_status in active_statuses:

            await register_bot_group(chat)

        return

    # ========================================================
    # PART 2
    # NORMAL GROUP ACTIVITY
    #
    # This is what rebuilds the database after a reset.
    # ========================================================

    chat = update.effective_chat

    if not chat:
        return

    if chat.type not in ("group", "supergroup"):
        return

    await register_bot_group(chat)


async def passive_group_tracker(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat

    if not chat:
        return

    if chat.type not in ("group", "supergroup"):
        return

    await register_bot_group(chat)


async def track_group_activity(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message

    if not message:
        return

    chat = update.effective_chat
    user = update.effective_user

    # ==========================================
    # ONLY GROUPS / SUPERGROUPS
    # ==========================================

    if not chat or chat.type not in ["group", "supergroup"]:
        return

    if not user:
        return

    # ==========================================
    # TRACK MEMBER
    # Humans + Bots
    #
    # This is important for /mystery.
    # ==========================================

    username = user.username or None
    full_name = user.full_name or "Unknown"

    try:

        cursor.execute(
            """
            INSERT INTO members
            (
                chat_id,
                user_id,
                username,
                full_name
            )
            VALUES (%s, %s, %s, %s)

            ON CONFLICT (chat_id, user_id)
            DO UPDATE SET
                username = EXCLUDED.username,
                full_name = EXCLUDED.full_name
            """,
            (
                chat.id,
                user.id,
                username,
                full_name
            )
        )

        db.commit()

    except Exception as e:

        db.rollback()

        print(
            f"❌ Member Tracking Error: {e}"
        )

    # ==========================================
    # IGNORE BOTS FOR DAILY ACTIVITY
    # ==========================================

    if user.is_bot:
        return

    # ==========================================
    # TODAY
    # ==========================================

    today = datetime.now().date()

    # ==========================================
    # DAILY HUMAN ACTIVITY
    # ==========================================

    try:

        cursor.execute(
            """
            INSERT INTO daily_group_activity
            (
                chat_id,
                user_id,
                username,
                full_name,
                activity_date,
                message_count
            )
            VALUES (%s, %s, %s, %s, %s, 1)

            ON CONFLICT (chat_id, user_id, activity_date)
            DO UPDATE SET
                username = EXCLUDED.username,
                full_name = EXCLUDED.full_name,
                message_count =
                    daily_group_activity.message_count + 1
            """,
            (
                chat.id,
                user.id,
                username,
                full_name,
                today
            )
        )

        db.commit()

    except Exception as e:

        db.rollback()

        print(
            f"❌ Daily Activity Error: {e}"
        )


async def bot_membership_update(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    membership = update.my_chat_member

    if not membership:
        return

    chat = membership.chat
    old_member = membership.old_chat_member
    new_member = membership.new_chat_member

    # ==========================================
    # GROUP ONLY
    # ==========================================

    if chat.type not in ["group", "supergroup"]:
        return

    old_status = old_member.status
    new_status = new_member.status

    # ==========================================
    # WHO CAUSED THE CHANGE?
    # ==========================================

    changed_by = update.effective_user

    if changed_by:

        if changed_by.username:
            changed_by_name = f"@{changed_by.username}"
        else:
            changed_by_name = changed_by.full_name or "Unknown"

    else:
        changed_by_name = "Unknown"

    # ==========================================
    # STATUS DEFINITIONS
    # ==========================================

    active_statuses = [
        "member",
        "administrator",
        "restricted"
    ]

    # ==========================================
    # BOT ADDED
    # ==========================================

    was_added = (
        old_status in ["left", "kicked"]
        and new_status in active_statuses
    )

    # ==========================================
    # BOT PROMOTED
    # ==========================================

    was_promoted = (
        old_status in ["member", "restricted"]
        and new_status == "administrator"
    )

    # ==========================================
    # BOT DEMOTED
    # ==========================================

    was_demoted = (
        old_status == "administrator"
        and new_status in ["member", "restricted"]
    )

    # ==========================================
    # BOT REMOVED
    # ==========================================

    was_removed = (
        old_status in active_statuses
        and new_status in ["left", "kicked"]
    )

    # ==========================================
    # 🟢 BOT ADDED
    # ==========================================

    if was_added:

        # --------------------------------------
        # SAVE GROUP
        # --------------------------------------

        try:

            cursor.execute(
                """
                INSERT INTO bot_groups
                (
                    chat_id,
                    title
                )
                VALUES (%s, %s)

                ON CONFLICT (chat_id)
                DO UPDATE SET
                    title = EXCLUDED.title
                """,
                (
                    chat.id,
                    chat.title or "Unknown Group"
                )
            )

            db.commit()

        except Exception as e:

            db.rollback()

            print(
                f"❌ Bot Group Save Error: {e}"
            )

        # --------------------------------------
        # CHECK ADMIN
        # --------------------------------------

        bot_is_admin = (
            new_status == "administrator"
        )

        # --------------------------------------
        # MESSAGE
        # --------------------------------------

        if bot_is_admin:

            text = (
                "╭━━━〔 🌸 <b>MUICHIRO</b> 〕━━━╮\n\n"
                "👋 <b>Hello everyone!</b>\n\n"
                f"✨ Thank you for adding "
                f"<b>Muichiro</b> to <b>{chat.title}</b>!\n\n"
                f"👤 <b>Added by:</b> {changed_by_name}\n\n"
                "👑 <b>Administrator access detected!</b>\n"
                "🛡 I'm ready to help manage this group.\n\n"
                "✨ Use /help to explore my commands.\n\n"
                "╰━━━━━━━━━━━━━━━━━━━━╯"
            )

        else:

            text = (
                "╭━━━〔 🌸 <b>MUICHIRO</b> 〕━━━╮\n\n"
                "👋 <b>Hello everyone!</b>\n\n"
                f"✨ Thank you for adding "
                f"<b>Muichiro</b> to <b>{chat.title}</b>!\n\n"
                f"👤 <b>Added by:</b> {changed_by_name}\n\n"
                "⚠️ <b>I'm not an administrator.</b>\n"
                "Some group-management features may "
                "require admin permissions.\n\n"
                "╰━━━━━━━━━━━━━━━━━━━━╯"
            )

        # --------------------------------------
        # BUTTONS
        # --------------------------------------

        await context.bot.send_message(
            chat_id=chat.id,
            text=text,
            parse_mode="HTML"
        )

        print(
            f"🟢 Bot Added | "
            f"chat={chat.title} | "
            f"by={changed_by_name} | "
            f"admin={bot_is_admin}"
        )

        return

    # ==========================================
    # 👑 BOT PROMOTED
    # ==========================================

    if was_promoted:

        text = (
            "╭━━━〔 👑 <b>ADMIN ACCESS</b> 〕━━━╮\n\n"
            "🎉 <b>Thank you for promoting me!</b>\n\n"
            f"🏠 <b>Group:</b> {chat.title}\n"
            f"👤 <b>Promoted by:</b> {changed_by_name}\n\n"
            "🛡 <b>Administrator permissions are now active.</b>\n\n"
            "✨ I'm ready to help manage the group.\n\n"
            "📚 Use /help command to explore "
            "my available features.\n\n"
            "╰━━━━━━━━━━━━━━━━━━━━╯"
        )

        await context.bot.send_message(
            chat_id=chat.id,
            text=text,
            parse_mode="HTML"
        )

        print(
            f"👑 Bot Promoted | "
            f"chat={chat.title} | "
            f"by={changed_by_name}"
        )

        return

    # ==========================================
    # 🔽 BOT DEMOTED
    # ==========================================

    if was_demoted:

        text = (
            "╭━━━〔 🔽 <b>ADMIN ACCESS</b> 〕━━━╮\n\n"
            "⚠️ <b>My administrator permissions "
            "have been removed.</b>\n\n"
            f"🏠 <b>Group:</b> {chat.title}\n"
            f"👤 <b>Changed by:</b> {changed_by_name}\n\n"
            "ℹ️ I can still respond to commands, "
            "but some group-management features "
            "may no longer work.\n\n"
            "👑 Promote me again if administrator "
            "permissions are required.\n"
            "Use /help to explore my commands and features.\n\n"
            "╰━━━━━━━━━━━━━━━━━━━━╯"
        )

        await context.bot.send_message(
            chat_id=chat.id,
            text=text,
            parse_mode="HTML"
        )

        print(
            f"🔽 Bot Demoted | "
            f"chat={chat.title} | "
            f"by={changed_by_name}"
        )

        return

    # ==========================================
    # 🔴 BOT REMOVED
    # ==========================================

    if was_removed:

        try:

            cursor.execute(
                """
                DELETE FROM bot_groups
                WHERE chat_id = %s
                """,
                (chat.id,)
            )

            db.commit()

        except Exception as e:

            db.rollback()

            print(
                f"❌ Bot Group Delete Error: {e}"
            )

        print(
            f"🔴 Bot Removed | "
            f"chat={chat.title} | "
            f"removed_by={changed_by_name}"
        )

        # Don't try to send a message here.
        # The bot may no longer be able to send
        # messages after being removed.

        return

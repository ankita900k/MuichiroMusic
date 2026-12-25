"""Group moderation commands (ban, mute, unmute, unban, admins, promote, demote)."""

from datetime import datetime, timedelta
import html
import re

from telegram import ChatPermissions, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import CommandHandler, ContextTypes

from core.clients import get_pyrogram_client


async def _resolve_moderation_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Resolve a target from a reply, numeric ID, @username or Telegram link.

    Supports text-link entities (including tg://user?id=... HTML mentions),
    t.me profile links, plain @usernames and numeric IDs. Username lookup uses
    the configured Pyrogram assistant because the Bot API cannot resolve every
    ordinary user's username directly.
    """
    message = update.effective_message
    if message and message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user, list(context.args or [])

    args = list(context.args or [])
    if not args:
        return None, []

    raw = args[0].strip()
    remaining = args[1:]

    # If the first argument is a Telegram text-link entity, use its actual URL
    # rather than its visible label (e.g. "Lucifer" linking to a user profile).
    if message:
        for entity in (message.entities or []):
            if getattr(entity, "type", None) == "text_link":
                try:
                    linked_text = message.parse_entity(entity).strip()
                except Exception:
                    linked_text = ""
                if linked_text and (raw == linked_text or raw in linked_text):
                    raw = getattr(entity, "url", None) or raw
                    break

    raw = html.unescape(raw).strip().strip("<>").strip()

    # Accept literal HTML anchors as well as Telegram's tg:// user links.
    tg_match = re.search(r"tg://user\?id=(-?\d+)", raw, flags=re.IGNORECASE)
    if not tg_match:
        tg_match = re.search(r"(?:user\?id=|[?&]id=)(-?\d+)", raw, flags=re.IGNORECASE)
    if tg_match:
        raw = tg_match.group(1)

    if raw.lstrip("-").isdigit():
        target_id = int(raw)
        try:
            member = await context.bot.get_chat_member(update.effective_chat.id, target_id)
            return member.user, remaining
        except Exception:
            from telegram import User
            return User(id=target_id, first_name=f"User {target_id}", is_bot=False), remaining

    # Normalize public Telegram profile URLs to a username.
    link_match = re.search(r"(?:https?://)?(?:www\.)?t\.me/([A-Za-z0-9_]{5,})", raw, flags=re.IGNORECASE)
    if link_match:
        raw = link_match.group(1)
    username = raw.lstrip("@").strip()
    username = re.sub(r"[^A-Za-z0-9_]", "", username)
    if not username:
        return None, remaining

    try:
        pyrogram_client = get_pyrogram_client()
        if not pyrogram_client.is_connected:
            await pyrogram_client.start()
        resolved = await pyrogram_client.get_users(username)
        from telegram import User
        return User(
            id=int(resolved.id),
            first_name=(getattr(resolved, "first_name", None) or username),
            last_name=getattr(resolved, "last_name", None),
            username=getattr(resolved, "username", None),
            is_bot=bool(getattr(resolved, "is_bot", False)),
        ), remaining
    except Exception as exc:
        print(f"⚠️ Could not resolve Telegram username {username!r}: {exc}")
        return None, remaining


async def _moderation_admin_check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    actor = update.effective_user
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP) or not actor:
        await update.effective_message.reply_text("❌ This command only works in groups.")
        return False
    try:
        member = await context.bot.get_chat_member(chat.id, actor.id)
        if member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            await update.effective_message.reply_text("❌ Only group admins can use this command.")
            return False
        return True
    except Exception:
        await update.effective_message.reply_text("❌ I couldn't verify your admin permissions.")
        return False


def _target_mention(target) -> str:
    name = html.escape(getattr(target, 'full_name', None) or getattr(target, 'first_name', None) or str(target.id))
    return f'<a href="tg://user?id={target.id}">{name}</a>'


async def ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _moderation_admin_check(update, context):
        return
    target, extra = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text(
            "Usage: reply /ban, /ban @username, or /ban USER_ID"
        )
        return
    try:
        member = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        if member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            await update.effective_message.reply_text("❌ I can't ban a group admin.")
            return
        await context.bot.ban_chat_member(update.effective_chat.id, target.id)
        reason = " ".join(extra).strip()
        suffix = f"\nReason: {html.escape(reason)}" if reason else ""
        await update.effective_message.reply_text(
            f"🔨 {_target_mention(target)} has been banned.{suffix}",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ Ban failed: {html.escape(str(exc))}")


async def mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _moderation_admin_check(update, context):
        return

    target, extra = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text(
            "Usage: reply /mute, /mute @username [10m], "
            "/mute USER_ID [10m], or /mute t.me/username [10m]"
        )
        return

    try:
        member = await context.bot.get_chat_member(update.effective_chat.id, target.id)
        if member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            await update.effective_message.reply_text("❌ I can't mute a group admin.")
            return

        duration = None
        duration_label = None
        if extra and re.fullmatch(r"\d+[smhd]", extra[0].lower()):
            duration_label = extra.pop(0).lower()
            amount = int(duration_label[:-1])
            unit = duration_label[-1]
            if amount <= 0:
                await update.effective_message.reply_text("❌ Mute duration must be greater than zero.")
                return
            seconds = amount * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
            if seconds < 30 or seconds > 366 * 86400:
                await update.effective_message.reply_text(
                    "❌ Choose a mute duration between 30 seconds and 366 days."
                )
                return
            duration = datetime.now() + timedelta(seconds=seconds)

        await context.bot.restrict_chat_member(
            chat_id=update.effective_chat.id,
            user_id=target.id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=duration,
        )

        reason = " ".join(extra).strip()
        suffix = f"\nDuration: {html.escape(duration_label)}" if duration_label else ""
        if reason:
            suffix += f"\nReason: {html.escape(reason)}"
        await update.effective_message.reply_text(
            f"🔇 {_target_mention(target)} has been muted.{suffix}",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await update.effective_message.reply_text(
            f"❌ Mute failed: {html.escape(str(exc))}"
        )


mute_handler = CommandHandler("mute", mute)


async def unmute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _moderation_admin_check(update, context):
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: reply /unmute, /unmute @username, or /unmute USER_ID")
        return
    try:
        await context.bot.restrict_chat_member(
            chat_id=update.effective_chat.id,
            user_id=target.id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            ),
        )
        await update.effective_message.reply_text(
            f"🔊 {_target_mention(target)} has been unmuted.", parse_mode=ParseMode.HTML
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ Unmute failed: {html.escape(str(exc))}")


unmute_handler = CommandHandler("unmute", unmute)


async def unban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _moderation_admin_check(update, context):
        return
    target, _ = await _resolve_moderation_target(update, context)
    if not target:
        await update.effective_message.reply_text("Usage: /unban @username or /unban USER_ID")
        return
    try:
        await context.bot.unban_chat_member(
            chat_id=update.effective_chat.id,
            user_id=target.id,
            only_if_banned=True,
        )
        await update.effective_message.reply_text(
            f"✅ {_target_mention(target)} has been unbanned.", parse_mode=ParseMode.HTML
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ Unban failed: {html.escape(str(exc))}")


unban_handler = CommandHandler("unban", unban)


async def admins(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = update.message
    chat = update.effective_chat
    if not chat or chat.type not in ["group", "supergroup"]:
        await message.reply_text(
            "❌ This command can only be used in groups."
            )
        return
    try:
        
        members = await context.bot.get_chat_administrators(chat.id)

        text = "👮 Group Admins\n\n"

        for member in members:
            user = member.user

            if member.status == ChatMemberStatus.OWNER:
                rank = "👑 Owner"
            else:
                rank = "🛡 Admin"

            if user.username:
                name = f"@{user.username}"
            else:
                name = user.full_name

            text += f"{rank} • {name}\n"

        await update.message.reply_text(text)

    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")


admins_handler = CommandHandler("admins", admins)


async def promote(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = update.message
    chat = update.effective_chat

    if not chat or chat.type not in ["group", "supergroup"]:
        await message.reply_text(
                "❌ This command can only be used in groups."
                )
        return
    
    # Must reply to a user
    if not update.message.reply_to_message:
        await update.message.reply_text(
            "Reply to a user's message with /promote"
        )
        return

    # Check if command sender is owner/admin
    sender = await context.bot.get_chat_member(
        update.effective_chat.id,
        update.effective_user.id
    )

    if sender.status not in [
        ChatMemberStatus.OWNER,
        ChatMemberStatus.ADMINISTRATOR
    ]:
        await update.message.reply_text("❌ Only admins can use this command.")
        return

    target = update.message.reply_to_message.from_user

    try:
        await context.bot.promote_chat_member(
            chat_id=update.effective_chat.id,
            user_id=target.id,
            can_manage_chat=True,
            can_delete_messages=True,
            can_restrict_members=True,
            can_pin_messages=True,
            can_invite_users=True
        )

        await update.message.reply_text(
            f"✅ {target.mention_html()} has been promoted to admin.",
            parse_mode="HTML"
        )

    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")


promote_handler = CommandHandler("promote", promote)


async def demote(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = update.message
    chat = update.effective_chat

    if not chat or chat.type not in ["group", "supergroup"]:
        await message.reply_text(
            "❌ This command can only be used in groups."
            )
        return
    # Must reply to a user's message
    if not update.message.reply_to_message:
        await update.message.reply_text(
            "Reply to an admin's message with /demote"
        )
        return

    # Check if the sender is an admin
    sender = await context.bot.get_chat_member(
        update.effective_chat.id,
        update.effective_user.id
    )

    if sender.status not in [
        ChatMemberStatus.OWNER,
        ChatMemberStatus.ADMINISTRATOR
    ]:
        await update.message.reply_text("❌ Only admins can use this command.")
        return

    target = update.message.reply_to_message.from_user

    # Don't allow demoting the group owner
    target_member = await context.bot.get_chat_member(
        update.effective_chat.id,
        target.id
    )

    if target_member.status == ChatMemberStatus.OWNER:
        await update.message.reply_text("❌ I can't demote the group owner.")
        return

    try:
        await context.bot.promote_chat_member(
            chat_id=update.effective_chat.id,
            user_id=target.id,
            can_manage_chat=False,
            can_delete_messages=False,
            can_manage_video_chats=False,
            can_restrict_members=False,
            can_promote_members=False,
            can_change_info=False,
            can_invite_users=False,
            can_pin_messages=False,
            can_post_stories=False,
            can_edit_stories=False,
            can_delete_stories=False,
        )

        await update.message.reply_text(
            f"✅ {target.mention_html()} has been demoted.",
            parse_mode="HTML"
        )

    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")


demote_handler = CommandHandler("demote", demote)

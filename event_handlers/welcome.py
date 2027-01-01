# Authorised by NyxLuciferX02
"""Group welcome system with custom media/text support and live status preview."""

from __future__ import annotations

import asyncio
import logging
import os
from html import escape
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from core.database import cursor, db
from core.error_handler import safe_handler
from music.artwork import make_welcome_card

log = logging.getLogger("muichiro.welcome")

CAPTION_LIMIT = 1024

# ==========================================================
# DEFAULT WELCOME
# ==========================================================

DEFAULT_WELCOME = (
    "╭━━━━━━━━━━━━━━━━━━━━╮\n"
    "   🌫️ <b>𝐖𝐞𝐥𝐜𝐨𝐦𝐞 𝐭𝐨 {group}</b>\n"
    "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
    "✨ Glad to have you here, {mention}!\n\n"
    "<blockquote>\n"
    "👤 <b>Member:</b> {first}\n"
    "🔗 <b>Username:</b> {username_display}\n"
    "🆔 <b>User ID:</b> <code>{user_id}</code>\n"
    "👥 <b>Member No.:</b> <code>#{count}</code>\n"
    "</blockquote>\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "<i>Make yourself at home &amp; enjoy your stay.</i>"
)

_MEDIA_LABELS = {
    "photo": "Photo",
    "video": "Video",
    "animation": "GIF",
    "text": "Text Only",
}


# ==========================================================
# HELPERS
# ==========================================================

async def _is_admin(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user_id: int | None,
) -> bool:
    if not user_id:
        return False
    member = await context.bot.get_chat_member(chat_id, user_id)
    return member.status in (
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    )


def _get_welcome_settings(chat_id: int) -> dict[str, Any]:
    """Load and normalize welcome settings for a group."""
    default_state: dict[str, Any] = {
        "exists": False,
        "enabled": True,
        "text": None,
        "file_id": None,
        "media_type": "text",
        "has_custom_media": False,
        "has_custom_text": False,
        "is_custom": False,
    }
    try:
        cursor.execute(
            """
            SELECT enabled, text, file_id, media_type
            FROM welcome_settings
            WHERE chat_id = %s
            """,
            (chat_id,),
        )
        row = cursor.fetchone()
    except Exception as exc:
        db.rollback()
        log.warning("Welcome settings lookup failed for chat=%s: %s", chat_id, exc)
        return default_state

    if not row:
        return default_state

    enabled_raw, saved_text, saved_file_id, saved_media_type = row
    media_type = (saved_media_type or "text").lower()
    clean_text = saved_text if (saved_text and saved_text.strip()) else None
    has_custom_media = bool(
        saved_file_id and media_type in ("photo", "video", "animation")
    )
    has_custom_text = clean_text is not None
    return {
        "exists": True,
        "enabled": enabled_raw != 0,
        "text": clean_text,
        "file_id": saved_file_id if has_custom_media else None,
        "media_type": media_type if has_custom_media else "text",
        "has_custom_media": has_custom_media,
        "has_custom_text": has_custom_text,
        "is_custom": has_custom_media or has_custom_text,
    }


def _render_welcome_text(
    template: str,
    user,
    chat_title: str | None,
    count: int | str,
) -> str:
    """Replace supported welcome template placeholders safely."""
    mention = user.mention_html() if user else "New Member"
    first = escape((getattr(user, "first_name", None) or "").strip() or "Member")
    last = escape((getattr(user, "last_name", None) or "").strip())
    full_name = escape((getattr(user, "full_name", None) or "").strip() or "Member")
    raw_username = (getattr(user, "username", None) or "").strip().lstrip("@")
    username = f"@{escape(raw_username)}" if raw_username else mention
    username_display = (
        f"@{escape(raw_username)}" if raw_username else "<i>Not set</i>"
    )
    user_id = str(getattr(user, "id", "?"))
    group_name = escape(chat_title or "this group")

    replacements = {
        "{mention}": mention,
        "{first}": first,
        "{firstname}": first,
        "{last}": last,
        "{lastname}": last,
        "{fullname}": full_name,
        "{full_name}": full_name,
        "{username}": username,
        "{username_display}": username_display,
        "{userid}": user_id,
        "{user_id}": user_id,
        "{group}": group_name,
        "{count}": str(count),
    }

    rendered = template
    for key, value in replacements.items():
        rendered = rendered.replace(key, value)
    return rendered


def _welcome_buttons(me_username: str | None, user) -> InlineKeyboardMarkup:
    """Build polished welcome action buttons."""
    row: list[InlineKeyboardButton] = []
    if user:
        raw_username = (getattr(user, "username", None) or "").strip().lstrip("@")
        user_id = getattr(user, "id", None)
        if raw_username:
            row.append(
                InlineKeyboardButton(
                    "👤 View Profile",
                    url=f"https://t.me/{raw_username}",
                    style="primary",
                )
            )
        elif user_id:
            row.append(
                InlineKeyboardButton(
                    "👤 View Profile",
                    url=f"tg://openmessage?user_id={user_id}",
                    style="primary",
                )
            )
    if me_username:
        row.append(
            InlineKeyboardButton(
                "➕ Add Me",
                url=f"https://t.me/{me_username}?startgroup=true",
                style="success",
            )
        )
    return InlineKeyboardMarkup([row]) if row else InlineKeyboardMarkup([])


def _status_media_label(settings: dict[str, Any]) -> str:
    if settings["has_custom_media"]:
        return _MEDIA_LABELS.get(settings["media_type"], "Media")
    if settings["has_custom_text"]:
        return "Text Only"
    return "Muichiro Welcome Card"


def _build_status_header(settings: dict[str, Any]) -> str:
    """Render the welcome status block shown by /welcome."""
    status_badge = "🟢 ON" if settings["enabled"] else "🔴 OFF"
    mode_badge = "Custom" if settings["is_custom"] else "Default"
    media_label = _status_media_label(settings)
    text_label = "Custom" if settings["has_custom_text"] else "Default"

    return (
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        "   ⚙️ <b>𝐖𝐞𝐥𝐜𝐨𝐦𝐞 𝐒𝐞𝐭𝐭𝐢𝐧𝐠𝐬</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n"
        "<blockquote>\n"
        f"📡 <b>Status:</b> {status_badge}\n"
        f"🎨 <b>Mode:</b> {mode_badge}\n"
        f"🖼️ <b>Media:</b> {media_label}\n"
        f"📝 <b>Text:</b> {text_label}\n"
        "</blockquote>"
    )


def _status_keyboard(settings: dict[str, Any]) -> InlineKeyboardMarkup:
    """Build inline admin toggle/reset controls for /welcome."""
    if settings["enabled"]:
        toggle_btn = InlineKeyboardButton(
            "🔴 Turn OFF",
            callback_data="wlc:off",
            style="danger",
        )
    else:
        toggle_btn = InlineKeyboardButton(
            "🟢 Turn ON",
            callback_data="wlc:on",
            style="success",
        )

    rows = [[toggle_btn]]
    if settings["is_custom"]:
        rows[0].append(
            InlineKeyboardButton(
                "♻️ Reset Default",
                callback_data="wlc:reset",
                style="primary",
            )
        )
    return InlineKeyboardMarkup(rows)


def _compose_preview_body(header: str, preview_text: str) -> tuple[str, str | None]:
    """Fit status header + preview into Telegram's 1024-char media caption limit."""
    combined = (
        f"{header}\n\n"
        "<b>Preview:</b>\n"
        f"{preview_text}\n\n"
        "<i>Tip: /welcome on | off | reset • /setwelcome</i>"
    )
    if len(combined) <= CAPTION_LIMIT:
        return combined, None

    short_caption = (
        f"{header}\n\n"
        "<i>Preview text is shown in the message below.</i>\n"
        "<i>Tip: /welcome on | off | reset • /setwelcome</i>"
    )
    return short_caption, preview_text


async def _send_media(
    bot,
    chat_id: int,
    media_type: str,
    media_source: str,
    caption: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    *,
    is_file_path: bool = False,
    reply_to_message_id: int | None = None,
):
    """Send photo, video, or animation safely with file closing."""
    common: dict[str, Any] = {
        "chat_id": chat_id,
        "caption": caption,
        "parse_mode": ParseMode.HTML,
        "reply_markup": reply_markup,
    }
    if reply_to_message_id is not None:
        common["reply_to_message_id"] = reply_to_message_id

    if is_file_path:
        with open(media_source, "rb") as media_file:
            if media_type == "video":
                return await bot.send_video(video=media_file, **common)
            if media_type == "animation":
                return await bot.send_animation(animation=media_file, **common)
            return await bot.send_photo(photo=media_file, **common)

    if media_type == "video":
        return await bot.send_video(video=media_source, **common)
    if media_type == "animation":
        return await bot.send_animation(animation=media_source, **common)
    return await bot.send_photo(photo=media_source, **common)


async def _send_welcome_preview(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    settings: dict[str, Any],
) -> None:
    """Send the current welcome status along with a live media/text preview."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not message:
        return

    try:
        count = await context.bot.get_chat_member_count(chat.id)
    except Exception:
        count = "?"

    header = _build_status_header(settings)
    keyboard = _status_keyboard(settings)
    raw_template = settings["text"] or DEFAULT_WELCOME
    preview_text = _render_welcome_text(raw_template, user, chat.title, count)
    caption, overflow_text = _compose_preview_body(header, preview_text)

    sent = None

    # 1) Custom media (photo / video / animation)
    if settings["has_custom_media"] and settings["file_id"]:
        try:
            sent = await _send_media(
                context.bot,
                chat.id,
                settings["media_type"],
                settings["file_id"],
                caption,
                keyboard,
                reply_to_message_id=message.message_id,
            )
        except BadRequest as exc:
            log.warning(
                "Stored welcome media preview failed for chat=%s: %s",
                chat.id,
                exc,
            )
            fallback_text = (
                f"{header}\n\n"
                "⚠️ <i>Saved media could not be loaded (expired or invalid file ID).</i>\n\n"
                f"<b>Preview:</b>\n{preview_text}\n\n"
                "<i>Tip: /setwelcome to replace • /welcome reset to restore default</i>"
            )
            await message.reply_text(
                fallback_text[:4096],
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
            return

        if overflow_text:
            await context.bot.send_message(
                chat_id=chat.id,
                text=overflow_text[:4096],
                parse_mode=ParseMode.HTML,
                reply_to_message_id=sent.message_id if sent else None,
            )
        return

    # 2) Custom text only (no custom media)
    if settings["has_custom_text"]:
        full_text = (
            f"{header}\n\n"
            "<b>Preview:</b>\n"
            f"{preview_text}\n\n"
            "<i>Tip: /welcome on | off | reset • /setwelcome</i>"
        )
        await message.reply_text(
            full_text[:4096],
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return

    # 3) Default Muichiro artwork + default welcome text
    card_path = None
    try:
        card_path = await asyncio.to_thread(
            make_welcome_card,
            getattr(user, "full_name", "Member") if user else "Member",
            getattr(user, "username", None) if user else None,
            getattr(user, "id", 0) if user else 0,
        )
        sent = await _send_media(
            context.bot,
            chat.id,
            "photo",
            card_path,
            caption,
            keyboard,
            is_file_path=True,
            reply_to_message_id=message.message_id,
        )
    finally:
        if card_path:
            try:
                os.remove(card_path)
            except OSError:
                pass

    if overflow_text:
        await context.bot.send_message(
            chat_id=chat.id,
            text=overflow_text[:4096],
            parse_mode=ParseMode.HTML,
            reply_to_message_id=sent.message_id if sent else None,
        )


# ==========================================================
# SET WELCOME
# ==========================================================

@safe_handler("Set welcome")
async def setwelcome(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user
    if not chat or not message or not user:
        return

    if chat.type not in ("group", "supergroup"):
        await message.reply_text("ℹ️ This command can only be used inside a group.")
        return

    if not await _is_admin(context, chat.id, user.id):
        await message.reply_text("🔒 Only group admins can configure welcome messages.")
        return

    replied = message.reply_to_message
    if not replied:
        await message.reply_text(
            "╭━━━━━━━━━━━━━━━━━━━━╮\n"
            "   📝 <b>𝐒𝐞𝐭 𝐂𝐮𝐬𝐭𝐨𝐦 𝐖𝐞𝐥𝐜𝐨𝐦𝐞</b>\n"
            "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
            "Reply to a <b>text, photo, video, or GIF</b> with <code>/setwelcome</code>.\n\n"
            "<blockquote>\n"
            "<b>Variables:</b>\n"
            "<code>{mention}</code> • <code>{first}</code> • <code>{last}</code>\n"
            "<code>{fullname}</code> • <code>{username}</code> • <code>{user_id}</code>\n"
            "<code>{group}</code> • <code>{count}</code>\n"
            "</blockquote>\n\n"
            "<i>Use /welcome to preview • /welcome reset to restore default.</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    media_type = "text"
    file_id: str | None = None
    text = ""

    if replied.photo:
        media_type = "photo"
        file_id = replied.photo[-1].file_id
        text = replied.caption_html or replied.caption or ""
    elif replied.video:
        media_type = "video"
        file_id = replied.video.file_id
        text = replied.caption_html or replied.caption or ""
    elif replied.animation:
        media_type = "animation"
        file_id = replied.animation.file_id
        text = replied.caption_html or replied.caption or ""
    elif replied.text:
        media_type = "text"
        text = replied.text_html or replied.text
    else:
        await message.reply_text(
            "❌ Unsupported message type. Reply to a text, photo, video, or GIF."
        )
        return

    try:
        cursor.execute(
            """
            INSERT INTO welcome_settings
                (chat_id, enabled, text, file_id, media_type)
            VALUES (%s, 1, %s, %s, %s)
            ON CONFLICT (chat_id)
            DO UPDATE SET
                text = EXCLUDED.text,
                file_id = EXCLUDED.file_id,
                media_type = EXCLUDED.media_type
            """,
            (chat.id, text, file_id, media_type),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        log.error("SetWelcome database error for chat=%s: %s", chat.id, exc)
        await message.reply_text("❌ Failed to save the welcome message.")
        return

    media_label = _MEDIA_LABELS.get(media_type, "Text")
    caption_label = "Custom" if text.strip() else "Default Muichiro text"

    await message.reply_text(
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        "   ✅ <b>𝐖𝐞𝐥𝐜𝐨𝐦𝐞 𝐒𝐚𝐯𝐞𝐝</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n"
        "<blockquote>\n"
        f"🖼️ <b>Media:</b> {media_label}\n"
        f"📝 <b>Text:</b> {caption_label}\n"
        "</blockquote>\n"
        "<i>Run <code>/welcome</code> to preview it live.</i>",
        parse_mode=ParseMode.HTML,
    )


# ==========================================================
# WELCOME STATUS / TOGGLE / RESET
# ==========================================================

@safe_handler("Welcome settings")
async def welcome_toggle(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user
    if not chat or not message or not user:
        return

    if chat.type not in ("group", "supergroup"):
        await message.reply_text("ℹ️ This command can only be used inside a group.")
        return

    if not await _is_admin(context, chat.id, user.id):
        await message.reply_text("🔒 Only group admins can manage welcome settings.")
        return

    # No arguments: show current ON/OFF status + live preview of active media & text.
    if not context.args:
        settings = _get_welcome_settings(chat.id)
        await _send_welcome_preview(update, context, settings)
        return

    option = context.args[0].lower()

    if option == "reset":
        try:
            cursor.execute(
                """
                INSERT INTO welcome_settings
                    (chat_id, enabled, text, file_id, media_type)
                VALUES (%s, 1, NULL, NULL, 'text')
                ON CONFLICT (chat_id)
                DO UPDATE SET
                    text = NULL,
                    file_id = NULL,
                    media_type = 'text'
                """,
                (chat.id,),
            )
            db.commit()
        except Exception as exc:
            db.rollback()
            log.error("Welcome reset database error for chat=%s: %s", chat.id, exc)
            await message.reply_text("❌ Failed to reset welcome settings.")
            return

        await message.reply_text(
            "♻️ <b>Welcome reset to default!</b>\n"
            "<i>New members will receive the Muichiro Welcome Card &amp; default message.</i>\n"
            "Use <code>/welcome</code> to preview it.",
            parse_mode=ParseMode.HTML,
        )
        return

    if option not in ("on", "off"):
        await message.reply_text(
            "⚙️ <b>Welcome Usage</b>\n"
            "<blockquote>\n"
            "• <code>/welcome</code> — Status &amp; live preview\n"
            "• <code>/welcome on</code> — Enable welcomes\n"
            "• <code>/welcome off</code> — Disable welcomes\n"
            "• <code>/welcome reset</code> — Restore default card &amp; text\n"
            "• <code>/setwelcome</code> — Reply to set custom welcome\n"
            "</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    enabled = 1 if option == "on" else 0
    try:
        cursor.execute(
            """
            INSERT INTO welcome_settings
                (chat_id, enabled, text, file_id, media_type)
            VALUES (%s, %s, NULL, NULL, 'text')
            ON CONFLICT (chat_id)
            DO UPDATE SET enabled = EXCLUDED.enabled
            """,
            (chat.id, enabled),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        log.error("Welcome toggle database error for chat=%s: %s", chat.id, exc)
        await message.reply_text("❌ Failed to update welcome settings.")
        return

    settings = _get_welcome_settings(chat.id)
    mode_label = "Custom" if settings["is_custom"] else "Default Muichiro Card"
    if enabled:
        await message.reply_text(
            f"🟢 <b>Welcome messages are now ON.</b>\n"
            f"<i>Active template:</i> {mode_label}\n"
            "Use <code>/welcome</code> to preview.",
            parse_mode=ParseMode.HTML,
        )
    else:
        await message.reply_text(
            "🔴 <b>Welcome messages are now OFF.</b>\n"
            "<i>Your saved template is kept safely for when you turn it back ON.</i>",
            parse_mode=ParseMode.HTML,
        )


# ==========================================================
# INLINE STATUS CONTROLS
# ==========================================================

@safe_handler("Welcome callback")
async def welcome_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    chat = update.effective_chat
    user = update.effective_user
    if not query or not chat or not user:
        return

    if not await _is_admin(context, chat.id, user.id):
        await query.answer("Only group admins can change welcome settings.", show_alert=True)
        return

    action = (query.data or "").split(":", 1)[-1]
    if action not in ("on", "off", "reset"):
        await query.answer()
        return

    try:
        if action in ("on", "off"):
            enabled = 1 if action == "on" else 0
            cursor.execute(
                """
                INSERT INTO welcome_settings
                    (chat_id, enabled, text, file_id, media_type)
                VALUES (%s, %s, NULL, NULL, 'text')
                ON CONFLICT (chat_id)
                DO UPDATE SET enabled = EXCLUDED.enabled
                """,
                (chat.id, enabled),
            )
            toast = "🟢 Welcome turned ON" if enabled else "🔴 Welcome turned OFF"
        else:
            cursor.execute(
                """
                INSERT INTO welcome_settings
                    (chat_id, enabled, text, file_id, media_type)
                VALUES (%s, 1, NULL, NULL, 'text')
                ON CONFLICT (chat_id)
                DO UPDATE SET
                    text = NULL,
                    file_id = NULL,
                    media_type = 'text'
                """,
                (chat.id,),
            )
            toast = "♻️ Reset to default Muichiro welcome"
        db.commit()
    except Exception as exc:
        db.rollback()
        log.error("Welcome callback DB error for chat=%s: %s", chat.id, exc)
        await query.answer("Failed to update welcome settings.", show_alert=True)
        return

    await query.answer(toast)

    settings = _get_welcome_settings(chat.id)
    header = _build_status_header(settings)
    keyboard = _status_keyboard(settings)
    msg = query.message
    if not msg:
        return

    if action == "reset":
        updated_body = (
            f"{header}\n\n"
            "♻️ <i>Custom welcome cleared. Run <code>/welcome</code> to preview the default Muichiro card &amp; message.</i>"
        )
    else:
        try:
            count = await context.bot.get_chat_member_count(chat.id)
        except Exception:
            count = "?"
        raw_template = settings["text"] or DEFAULT_WELCOME
        preview_text = _render_welcome_text(raw_template, user, chat.title, count)
        updated_body, _ = _compose_preview_body(header, preview_text)

    is_media = bool(msg.photo or msg.video or msg.animation)
    try:
        if is_media:
            await query.edit_message_caption(
                caption=updated_body[:CAPTION_LIMIT],
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
        else:
            await query.edit_message_text(
                text=updated_body[:4096],
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
    except BadRequest:
        pass


# ==========================================================
# WELCOME NEW MEMBERS
# ==========================================================

@safe_handler("Welcome new members")
async def welcome_new_members(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    message = update.message
    chat = update.effective_chat
    if not message or not chat or chat.type not in ("group", "supergroup"):
        return

    members = message.new_chat_members
    if not members:
        return

    settings = _get_welcome_settings(chat.id)
    if not settings["enabled"]:
        return

    me = await context.bot.get_me()

    try:
        count = await context.bot.get_chat_member_count(chat.id)
    except Exception:
        count = "?"

    last_sent_id: int | None = None

    for user in members:
        if user.id == me.id:
            continue

        keyboard = _welcome_buttons(me.username, user)
        raw_template = settings["text"] or DEFAULT_WELCOME
        welcome_text = _render_welcome_text(raw_template, user, chat.title, count)

        # Default Muichiro artwork + professional welcome message
        if not settings["is_custom"]:
            card_path = None
            try:
                card_path = await asyncio.to_thread(
                    make_welcome_card,
                    user.full_name,
                    user.username,
                    user.id,
                )
                sent = await _send_media(
                    context.bot,
                    chat.id,
                    "photo",
                    card_path,
                    welcome_text[:CAPTION_LIMIT],
                    keyboard,
                    is_file_path=True,
                )
                if sent:
                    last_sent_id = sent.message_id
                continue
            except Exception as exc:
                log.warning(
                    "Default welcome card failed for chat=%s user=%s: %s",
                    chat.id,
                    user.id,
                    exc,
                )
            finally:
                if card_path:
                    try:
                        os.remove(card_path)
                    except OSError:
                        pass

        # Custom media welcome
        if settings["has_custom_media"] and settings["file_id"]:
            try:
                if len(welcome_text) <= CAPTION_LIMIT:
                    sent = await _send_media(
                        context.bot,
                        chat.id,
                        settings["media_type"],
                        settings["file_id"],
                        welcome_text,
                        keyboard,
                    )
                    if sent:
                        last_sent_id = sent.message_id
                else:
                    short_caption = (
                        f"🌫️ <b>Welcome to {escape(chat.title or 'this group')}, "
                        f"{user.mention_html()}!</b>"
                    )
                    sent = await _send_media(
                        context.bot,
                        chat.id,
                        settings["media_type"],
                        settings["file_id"],
                        short_caption[:CAPTION_LIMIT],
                        keyboard,
                    )
                    sent2 = await context.bot.send_message(
                        chat_id=chat.id,
                        text=welcome_text[:4096],
                        parse_mode=ParseMode.HTML,
                        reply_to_message_id=sent.message_id if sent else None,
                    )
                    if sent2:
                        last_sent_id = sent2.message_id
                    elif sent:
                        last_sent_id = sent.message_id
                continue
            except BadRequest as exc:
                log.warning(
                    "Custom welcome media failed for chat=%s: %s",
                    chat.id,
                    exc,
                )

        # Custom text welcome or graceful fallback
        try:
            sent = await context.bot.send_message(
                chat_id=chat.id,
                text=welcome_text[:4096],
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
            if sent:
                last_sent_id = sent.message_id
        except BadRequest as exc:
            log.warning(
                "HTML welcome failed for chat=%s; falling back to plain text: %s",
                chat.id,
                exc,
            )
            sent = await context.bot.send_message(
                chat_id=chat.id,
                text=f"Welcome to {chat.title or 'the group'}, {user.full_name}!",
                reply_markup=keyboard,
            )
            if sent:
                last_sent_id = sent.message_id

    return last_sent_id


# ==========================================================
# DEBUG
# ==========================================================

async def debug_updates(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    print("🔥 UPDATE RECEIVED!")

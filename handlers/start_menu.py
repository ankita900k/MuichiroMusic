"""Start, help, and inline menu navigation callback handlers."""

import asyncio
import contextlib
import random

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import ContextTypes

from core.database import cursor, db
from core.error_handler import safe_handler
from core.ui_polish import react_random
from handlers.menu_pages import MAIN_MENU_BUTTONS, MAIN_MENU_CAPTION, MENU_PAGES


def _build_keyboard(rows: list[list[dict]]) -> InlineKeyboardMarkup:
    """Convert declarative button rows into a Telegram InlineKeyboardMarkup."""
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(**btn) for btn in row] for row in rows]
    )


@safe_handler("Start menu")
async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not update.message:
        return

    user = update.effective_user
    if update.effective_chat and update.effective_chat.type == ChatType.PRIVATE and context.args:
        payload = context.args[0].strip()
        if payload.startswith("rules_"):
            try:
                target_cid = int(payload.split("_", 1)[1])
                from gc_manager import db as gcdb
                rules = gcdb.get_settings(target_cid).get("rules")
                if rules:
                    await update.message.reply_text(
                        f"📜 <b>Group Rules</b>\n\n{rules}",
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
                    return
            except Exception:
                pass
        elif payload.startswith("note_"):
            try:
                _, cid_str, note_name = payload.split("_", 2)
                from gc_manager import db as gcdb
                from gc_manager.helpers import format_template, send_rich_message
                note = gcdb.get_note(int(cid_str), note_name)
                if note:
                    cfg = gcdb.get_settings(int(cid_str))
                    rendered = format_template(
                        note["content"] or "", user=user, rules_text=cfg.get("rules") or ""
                    )
                    await send_rich_message(
                        context.bot, update.effective_chat.id,
                        text=rendered, file_id=note["file_id"],
                        media_type=note["media_type"], buttons=note["buttons"],
                    )
                    return
            except Exception:
                pass

    await react_random(update.message, "start")

    # ------------------------------------------
    # START MENU BUTTONS
    # ------------------------------------------

    keyboard = [
        [
            InlineKeyboardButton(
                "፠ 𝐇𝐞𝐥𝐩 & 𝘾𝙈𝘿𝙨 ፠",
                callback_data="help_menu",
                style="primary"
            )
        ],
        [
            InlineKeyboardButton(
                "➕𝐀𝐝𝐝 𝐌𝐞➕",
                url="https://t.me/MuichiroX02_bot?startgroup=true",
                style="success"
            ),
            InlineKeyboardButton(
                "👤𝐎𝐰𝐧𝐞𝐫👤",
                url="tg://openmessage?user_id=6608396796",
                style="danger"
            )
        ],
        [
            InlineKeyboardButton(
                "📢𝐔𝐩𝐝𝐚𝐭𝐞𝐬📢",
                url="https://t.me/MuichiroUpdates",
                style="primary"
            ),
            InlineKeyboardButton(
                "🌐𝐒𝐮𝐩𝐩𝐨𝐫𝐭🌐",
                url="https://t.me/MuichiroSupport",
                style="success"
            )
        ]
    ]

    text = f"""
╭━━━━━━━━━━━━━━━━━━━━╮
      👋 <b>𝐇𝐞𝐥𝐥𝐨 {user.mention_html()}!</b>
╰━━━━━━━━━━━━━━━━━━━━╯

I'm <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨</b> 😎

<blockquote>
🍭You can add me to your group and use my commands to manage your group, play games, chat with me, and more....!
</blockquote>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Click on Help & Commands to get my full list of features.</i>
"""

    # ------------------------------------------
    # RANDOM START MEDIA
    # ------------------------------------------

    media_type = random.choice(["photo", "video"])

    # ------------------------------------------
    # LOADING MESSAGE
    # ------------------------------------------

    if media_type == "photo":
        base_loading = "🌫️ <b>𝐒𝐮𝐦𝐦𝐨𝐧𝐢𝐧𝐠 𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨</b>"
    else:
        base_loading = "🎬 <b>𝐒𝐮𝐦𝐦𝐨𝐧𝐢𝐧𝐠 𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨</b>"

    loading_message = await update.message.reply_text(
        f"{base_loading} ▱▱▱",
        parse_mode="HTML"
    )

    # ------------------------------------------
    # SMOOTH LOADING ANIMATION
    # ------------------------------------------

    async def animate_loading():

        frames = ["▱▱▱", "▰▱▱", "▰▰▱", "▰▰▰"]
        index = 0

        while True:

            try:

                await loading_message.edit_text(
                    f"{base_loading} <code>{frames[index]}</code>",
                    parse_mode="HTML"
                )

                index = (index + 1) % len(frames)

                await asyncio.sleep(0.45)

            except asyncio.CancelledError:
                raise

            except Exception:
                # Ignore temporary Telegram edit errors
                await asyncio.sleep(0.45)

    loading_task = asyncio.create_task(
        animate_loading()
    )

    # ------------------------------------------
    # SEND START MEDIA
    # ------------------------------------------

    try:

        if media_type == "photo":

            with open("assets/start/start.jpeg", "rb") as photo:

                await update.message.reply_photo(
                    photo=photo,
                    caption=text,
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )

        else:

            with open("assets/start/start.mp4", "rb") as video:

                await update.message.reply_video(
                    video=video,
                    caption=text,
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )

    finally:

        # --------------------------------------
        # STOP LOADING ANIMATION
        # --------------------------------------

        loading_task.cancel()

        with contextlib.suppress(asyncio.CancelledError):
            await loading_task

        # --------------------------------------
        # DELETE LOADING MESSAGE
        # --------------------------------------

        with contextlib.suppress(Exception):
            await loading_message.delete()

    # ------------------------------------------
    # SAVE USER
    # ------------------------------------------

    if user:

        try:

            cursor.execute(
                """
                INSERT INTO bot_users
                    (user_id, username, full_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    username = EXCLUDED.username,
                    full_name = EXCLUDED.full_name
                """,
                (
                    user.id,
                    user.username,
                    user.full_name
                )
            )

            db.commit()

        except Exception as e:

            print(f"Start User Save Error: {e}")

            try:
                db.rollback()
            except Exception:
                pass


@safe_handler("Menu navigation")
async def button_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    if not query:
        return

    await query.answer()

    data = query.data or ""

    page = MENU_PAGES.get(data)
    if page is not None:
        await query.edit_message_caption(
            caption=page["caption"],
            parse_mode="HTML",
            reply_markup=_build_keyboard(page["buttons"]),
        )
        return

    if data == "main_menu":
        user = update.effective_user
        mention = user.mention_html() if user else "there"
        await query.edit_message_caption(
            caption=MAIN_MENU_CAPTION.format(mention=mention),
            parse_mode="HTML",
            reply_markup=_build_keyboard(MAIN_MENU_BUTTONS),
        )
        return


@safe_handler("Help menu")
async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not update.message:
        return

    await react_random(update.message, "help")

    keyboard = [
        [
            InlineKeyboardButton(
                "📚 𝐎𝐩𝐞𝐧 𝐇𝐞𝐥𝐩 & 𝐂𝐨𝐦𝐦𝐚𝐧𝐝𝐬",
                callback_data="help_menu",
                style="primary"
            )
        ],
        [
            InlineKeyboardButton(
                "🎵 𝐌𝐮𝐬𝐢𝐜",
                callback_data="help_music",
                style="success"
            ),
            InlineKeyboardButton(
                "🎨 𝐅𝐨𝐧𝐭𝐬",
                callback_data="help_utility_fonts",
                style="primary"
            ),
        ],
        [
            InlineKeyboardButton(
                "🛡️ 𝐆𝐫𝐨𝐮𝐩 𝐓𝐨𝐨𝐥𝐬",
                callback_data="help_gc",
                style="primary"
            ),
            InlineKeyboardButton(
                "📖 𝐅𝐮𝐥𝐥 𝐆𝐮𝐢𝐝𝐞",
                url="https://t.me/MuichiroUpdates/58",
                style="success"
            ),
        ],
    ]

    text = """
╭━━━━━━━━━━━━━━━━━━━━╮
    📖 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 • 𝐇𝐞𝐥𝐩 𝐂𝐞𝐧𝐭𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

<blockquote>
🎵 <b>𝐌𝐮𝐬𝐢𝐜</b> • <i>VC, AutoPlay, Loop, Favs</i>
🛡️ <b>𝐆𝐂 𝐓𝐨𝐨𝐥𝐬</b> • <i>Moderation, Zombies, Welcome</i>
🎨 <b>𝐔𝐭𝐢𝐥𝐢𝐭𝐲</b> • <i>Fonts, AI Chat, Solver, Translate</i>
🎮 <b>𝐆𝐚𝐦𝐞𝐬</b> • <i>UNO, TTT, RPS, Connect 4</i>
⚔️ <b>𝐇𝐮𝐧𝐭</b> • <i>Demon Slayer Mystery Hunt</i>
👑 <b>𝐎𝐰𝐧𝐞𝐫</b> • <i>Live Control Room</i>
</blockquote>

━━━━━━━━━━━━━━━━━━━━
🌫️ <i>Everything you need, styled &amp; all in one place.</i>
📚 <a href="https://t.me/MuichiroUpdates/58">Open Full Feature Index</a>"""

    with open("assets/start/start.jpeg", "rb") as png:
        await update.message.reply_photo(
            photo=png,
            caption=text,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

"""Start, help, and inline menu navigation callback handlers."""

import asyncio
import contextlib
import random

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from core.database import cursor, db
from handlers.menu_pages import MAIN_MENU_BUTTONS, MAIN_MENU_CAPTION, MENU_PAGES


def _build_keyboard(rows: list[list[dict]]) -> InlineKeyboardMarkup:
    """Convert declarative button rows into a Telegram InlineKeyboardMarkup."""
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(**btn) for btn in row] for row in rows]
    )


async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not update.message:
        return

    user = update.effective_user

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
                url="https://t.me/NyxLuciferX02",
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
        base_loading = "🖼️ <b>Downloading start image</b>"
    else:
        base_loading = "🎬 <b>Downloading start video</b>"

    loading_message = await update.message.reply_text(
        f"{base_loading}.",
        parse_mode="HTML"
    )

    # ------------------------------------------
    # SMOOTH LOADING ANIMATION
    # ------------------------------------------

    async def animate_loading():

        dots = [".", "..", "..."]
        index = 0

        while True:

            try:

                await loading_message.edit_text(
                    f"{base_loading}{dots[index]}",
                    parse_mode="HTML"
                )

                index = (index + 1) % len(dots)

                await asyncio.sleep(0.5)

            except asyncio.CancelledError:
                raise

            except Exception:
                # Ignore temporary Telegram edit errors
                await asyncio.sleep(0.5)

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


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not update.message:
        return

    keyboard = [
        [
            InlineKeyboardButton(
                " 📚 𝐎𝐩𝐞𝐧 𝐇𝐞𝐥𝐩 & 𝐂𝐨𝐦𝐦𝐚𝐧𝐝𝐬",
                callback_data="help_menu",
                style="primary"
            )
        ],
        [
            InlineKeyboardButton(
                " 🎵 𝐌𝐮𝐬𝐢𝐜",
                callback_data="help_music",
                style="success"
            ),
            InlineKeyboardButton(
                " 📖 𝐅𝐮𝐥𝐥 𝐆𝐮𝐢𝐝𝐞",
                url="https://t.me/MuichiroUpdates/24",
                style="primary"
            )
        ]
    ]

    text = """
╭─〔 📖 Hᴇʟᴘ Cᴇɴᴛᴇʀ 〕
│
│ 💫 Cᴏᴍᴍᴀɴᴅs
│ ⚙️ Fᴇᴀᴛᴜʀᴇs
│ 🎮 Gᴀᴍᴇs
│ 🛡️ Gʀᴏᴜᴘ Tᴏᴏʟs
│ 🤖 Uᴛɪʟɪᴛɪᴇs
│
╰──────────────────

🌫️ <i>Everything you need, all in one place.</i>
"""

    with open("assets/start/start.jpeg", "rb") as png:
        await update.message.reply_photo(
            photo=png,
            caption=text,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

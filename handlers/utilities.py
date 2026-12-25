"""General utility commands (ping, time, id, userid, weather) and sticker replies."""

from datetime import datetime, timedelta, timezone
import html
import os
import random
import time

import aiohttp
from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import CommandHandler, ContextTypes

from core.config import API_KEY
from core.error_handler import safe_handler
from core import ram_manager
from core.ui_polish import premium_card, react_random
from handlers.moderation import _resolve_moderation_target

_START_MONO = time.monotonic()
_STICKER_CACHE_TTL = max(60, int(os.getenv("STICKER_CACHE_TTL", "3600")))
_cached_stickers: list[str] = []
_cached_stickers_until: float = 0.0


def _format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    return f"{minutes}m {secs}s"


@safe_handler("Ping")
async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show bot latency, uptime, and RAM health."""
    message = update.effective_message
    if not message:
        return
    await react_random(message, "utility")
    t0 = time.perf_counter()
    sent = await message.reply_text("⚡ <b>Pinging Muichiro…</b>", parse_mode=ParseMode.HTML)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    mem = ram_manager.get_memory_snapshot()
    mem_icon = "🟢" if mem["status"] == "ok" else "🟡" if mem["status"] == "warning" else "🔴"
    body = (
        f"⚡ <b>Latency:</b> <code>{latency_ms} ms</code>\n"
        f"⏱️ <b>Uptime:</b> <code>{_format_uptime(time.monotonic() - _START_MONO)}</code>\n"
        f"{mem_icon} <b>RAM:</b> <code>{mem['rss_mb']} / {mem['limit_mb']} MB</code> ({mem['percent']}%)"
    )
    await sent.edit_text(
        premium_card("Pong!", body, footer="Muichiro • Mist Engine", icon="🏓"),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Time")
async def time_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the current UTC and IST time."""
    message = update.effective_message
    if not message:
        return
    await react_random(message, "utility")
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc + timedelta(hours=5, minutes=30)
    body = (
        f"🇮🇳 <b>IST:</b> <code>{now_ist.strftime('%Y-%m-%d %H:%M:%S')}</code>\n"
        f"🌍 <b>UTC:</b> <code>{now_utc.strftime('%Y-%m-%d %H:%M:%S')}</code>"
    )
    await message.reply_text(
        premium_card("Current Time", body, footer="Live server clock", icon="🕒"),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("User ID")
async def id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the sender's ID, a replied user's ID, or a resolved username/ID."""
    message = update.effective_message
    if not message:
        return
    await react_random(message, "utility")

    if message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user
    elif context.args:
        target, _ = await _resolve_moderation_target(update, context)
        if target is None:
            await message.reply_text(
                "❌ I couldn't resolve that user. Reply to their message, "
                "or use /id @username or /id USER_ID."
            )
            return
    else:
        target = update.effective_user

    if target is None:
        await message.reply_text("❌ I couldn't identify that user.")
        return

    name = html.escape(getattr(target, "full_name", None) or getattr(target, "first_name", None) or str(target.id))
    username = getattr(target, "username", None)
    username_text = f"@{html.escape(username)}" if username else "Not set"
    body = (
        f"👤 <b>Name:</b> {name}\n"
        f"🆔 <b>User ID:</b> <code>{target.id}</code>\n"
        f"📛 <b>Username:</b> {username_text}"
    )
    await message.reply_text(
        premium_card("Identity Card", body, footer="Tap ID to copy", icon="🪪"),
        parse_mode=ParseMode.HTML,
    )


async def user_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Backward-compatible alias; /id and /userid share one implementation."""
    await id(update, context)


user_id_handler = CommandHandler("userid", user_id)


@safe_handler("Weather")
async def weather(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if len(context.args) == 0:
        await update.message.reply_text(
            "🌦️ <b>Usage:</b> <code>/weather &lt;city&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    await react_random(update.message, "utility")
    city = " ".join(context.args).strip()
    if not API_KEY:
        await update.message.reply_text("⚠️ Weather API key is not configured.")
        return

    params = {"q": city, "appid": API_KEY, "units": "metric"}
    timeout = aiohttp.ClientTimeout(total=10, connect=4, sock_read=6)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                "https://api.openweathermap.org/data/2.5/weather",
                params=params,
            ) as response:
                data = await response.json(content_type=None)
    except Exception:
        await update.message.reply_text("⚠️ Weather service is temporarily unavailable.")
        return

    if data.get("cod") != 200:
        await update.message.reply_text("❌ City not found.")
        return

    temp = data["main"]["temp"]
    humidity = data["main"]["humidity"]
    description = html.escape(str(data["weather"][0]["description"]).title())
    body = (
        f"🌍 <b>City:</b> {html.escape(city)}\n"
        f"🌡️ <b>Temperature:</b> <code>{temp}°C</code>\n"
        f"💧 <b>Humidity:</b> <code>{humidity}%</code>\n"
        f"☁️ <b>Condition:</b> {description}"
    )
    await update.message.reply_text(
        premium_card("Weather Report", body, footer="Live OpenWeather data", icon="🌦️"),
        parse_mode=ParseMode.HTML,
    )


STICKER_PACK_NAMES = [
    "Muichiro_acheloiys",
    "Menhera_kun2",
    "Awesome_fun3",
    "SojaoaursonedopilisKeMons",
]


async def sticker_reply(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message

    if not message or not message.sticker:
        return

    chat = update.effective_chat

    # ==========================================
    # CHECK WHETHER BOT SHOULD REPLY
    # ==========================================

    # Private chat → reply to every sticker
    if chat.type == "private":

        should_reply = True

    # Group / Supergroup
    elif chat.type in ["group", "supergroup"]:

        me = await context.bot.get_me()

        # User replied to the bot with a sticker
        replied_to_bot = (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.id == me.id
        )

        # User mentioned the bot in the sticker caption
        mentioned_bot = (
            bool(message.caption)
            and bool(me.username)
            and f"@{me.username.lower()}"
            in message.caption.lower()
        )

        should_reply = (
            replied_to_bot
            or mentioned_bot
        )

    else:
        return

    # Bot was not involved in the group message
    if not should_reply:
        return

    # ==========================================
    # SHOW "CHOOSING A STICKER"
    # ==========================================

    try:

        await context.bot.send_chat_action(
            chat_id=chat.id,
            action=ChatAction.CHOOSE_STICKER
        )

    except Exception as e:

        print(f"⚠️ Sticker action error: {e}")

    # ==========================================
    # LOAD ALL STICKER PACKS (TTL cached)
    # ==========================================

    global _cached_stickers, _cached_stickers_until
    now_ts = time.monotonic()
    if _cached_stickers and now_ts < _cached_stickers_until:
        all_stickers = _cached_stickers
    else:
        loaded: list[str] = []
        for pack_name in STICKER_PACK_NAMES:
            try:
                sticker_set = await context.bot.get_sticker_set(name=pack_name)
                if sticker_set.stickers:
                    loaded.extend(s.file_id for s in sticker_set.stickers)
            except Exception as e:
                print(f"❌ Failed to load sticker pack {pack_name}: {e}")
        if loaded:
            _cached_stickers = loaded
            _cached_stickers_until = now_ts + _STICKER_CACHE_TTL
        all_stickers = loaded

    if not all_stickers:
        print("❌ No stickers available.")
        return

    selected_file_id = random.choice(all_stickers)

    try:
        await message.reply_sticker(sticker=selected_file_id)
    except Exception as e:
        print(f"❌ Sticker send error: {e}")

"""Owner-only Telegram Control Room (/control, /controlroom).

Strictly restricted to OWNER_ID for both commands and inline callbacks.
Provides live system stats, RAM trimming, temp cleanup, music provider switch,
maintenance mode, reaction toggles, and default autoplay controls.
"""
from __future__ import annotations

import asyncio
import os
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from core.config import OWNER_ID, OWNER_NAME
from core.database import cursor
from core.error_handler import safe_handler
import core.monitoring as monitoring
from core.owner_settings import get_all_settings, toggle_setting
from core import ram_manager
from core.ui_polish import premium_card, react_random
from music.autoplay import clear_caches as clear_autoplay_caches
from music.downloader import clear_metadata_cache


def _clear_all_caches() -> None:
    clear_metadata_cache()
    clear_autoplay_caches()
from music.manager import player_manager
from music.provider_settings import get_music_provider, set_music_provider

_BOOT_TIME = time.monotonic()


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


def _db_counts() -> tuple[int, int, int]:
    users = groups = chats = 0
    try:
        cursor.execute("SELECT COUNT(*) FROM bot_users")
        users = int(cursor.fetchone()[0])
    except Exception:
        pass
    try:
        cursor.execute("SELECT COUNT(*) FROM bot_groups")
        groups = int(cursor.fetchone()[0])
    except Exception:
        pass
    try:
        cursor.execute("SELECT COUNT(*) FROM bot_chats")
        chats = int(cursor.fetchone()[0])
    except Exception:
        pass
    return users, groups, chats


def _badge(enabled: bool, on_text: str = "ON", off_text: str = "OFF") -> str:
    return f"🟢 {on_text}" if enabled else f"🔴 {off_text}"


def _build_panel_text() -> str:
    mem = ram_manager.get_memory_snapshot()
    settings = get_all_settings()
    users, groups, chats = _db_counts()
    try:
        provider = get_music_provider().upper()
    except Exception:
        provider = "UNKNOWN"

    active_vcs = sum(1 for st in player_manager.players.values() if st.current)
    mem_icon = "🟢" if mem["status"] == "ok" else "🟡" if mem["status"] == "warning" else "🔴"

    body = (
        f"👑 <b>Owner:</b> @{OWNER_NAME}\n"
        f"⏱️ <b>Uptime:</b> <code>{_format_uptime(time.monotonic() - _BOOT_TIME)}</code>\n\n"
        "<b>📊 Live Telemetry</b>\n"
        f"• {mem_icon} RAM: <code>{mem['rss_mb']} / {mem['limit_mb']} MB</code> (<b>{mem['percent']}%</b>)\n"
        f"• 🗂 Temp Files: <code>{mem['temp_files']}</code> (<code>{mem['temp_mb']} MB</code>)\n"
        f"• 👥 Users: <code>{users}</code> • Groups: <code>{groups}</code> • Chats: <code>{chats}</code>\n"
        f"• 🎧 Active VCs: <code>{active_vcs}</code> • Source: <b>{provider}</b>\n\n"
        "<b>⚙️ Runtime Switches</b>\n"
        f"• 🛠 Maintenance: <b>{_badge(settings['maintenance_mode'])}</b>\n"
        f"• ⚡ Cmd Reactions: <b>{_badge(settings['command_reactions'])}</b>\n"
        f"• 💬 AI Chat Reactions: <b>{_badge(settings['chat_reactions'])}</b>\n"
        f"• 🔁 Default AutoPlay: <b>{_badge(settings['autoplay_default'])}</b>"
    )
    return premium_card(
        "Owner Control Room",
        body,
        footer="Strictly restricted to bot owner • Live Render-safe controls",
        icon="👑",
    )


def _build_panel_keyboard() -> InlineKeyboardMarkup:
    settings = get_all_settings()
    try:
        provider = get_music_provider().lower()
    except Exception:
        provider = "hep"
    next_provider = "annie" if provider == "hep" else "hep"

    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 ʀᴇꜰʀᴇꜱʜ", callback_data="ctrl:refresh", style="primary"),
                InlineKeyboardButton("🧹 ᴛʀɪᴍ ʀᴀᴍ", callback_data="ctrl:trim_ram", style="success"),
            ],
            [
                InlineKeyboardButton("🗂 ᴄʟᴇᴀɴ ᴛᴇᴍᴘ", callback_data="ctrl:clean_temp", style="primary"),
                InlineKeyboardButton(
                    f"🎧 ꜱᴡɪᴛᴄʜ → {next_provider.upper()}",
                    callback_data=f"ctrl:provider:{next_provider}",
                    style="primary",
                ),
            ],
            [
                InlineKeyboardButton(
                    f"🛠 ᴍᴀɪɴᴛ: {'ON' if settings['maintenance_mode'] else 'OFF'}",
                    callback_data="ctrl:toggle:maintenance_mode",
                    style="danger" if settings["maintenance_mode"] else "success",
                ),
                InlineKeyboardButton(
                    f"🔁 ᴀᴜᴛᴏᴘʟᴀʏ: {'ON' if settings['autoplay_default'] else 'OFF'}",
                    callback_data="ctrl:toggle:autoplay_default",
                    style="success" if settings["autoplay_default"] else "primary",
                ),
            ],
            [
                InlineKeyboardButton(
                    f"⚡ ᴄᴍᴅ ʀᴇᴀᴄᴛ: {'ON' if settings['command_reactions'] else 'OFF'}",
                    callback_data="ctrl:toggle:command_reactions",
                    style="success" if settings["command_reactions"] else "primary",
                ),
                InlineKeyboardButton(
                    f"💬 ᴄʜᴀᴛ ʀᴇᴀᴄᴛ: {'ON' if settings['chat_reactions'] else 'OFF'}",
                    callback_data="ctrl:toggle:chat_reactions",
                    style="success" if settings["chat_reactions"] else "primary",
                ),
            ],
            [
                InlineKeyboardButton("📋 ᴏᴡɴᴇʀ ᴄᴍᴅꜱ", callback_data="ctrl:cmds", style="primary"),
                InlineKeyboardButton("✖ ᴄʟᴏꜱᴇ", callback_data="ctrl:close", style="danger"),
            ],
        ]
    )


def _owner_cmds_text() -> str:
    body = (
        "• <code>/control</code> — Open this control room\n"
        "• <code>/sendall &lt;msg&gt;</code> — Broadcast to users &amp; groups\n"
        "• <code>/users</code> — Show total bot users\n"
        "• <code>/groups</code> — List connected groups\n"
        "• <code>/musicconnection annie|hep</code> — Switch music API\n"
        "• <code>/startallhunts</code> — Start Demon Hunt globally\n"
        "• <code>/testhunt</code> — Test Demon Hunt spawn\n"
        "• <code>/ping</code> — Check latency, uptime &amp; RAM"
    )
    return premium_card(
        "Owner Commands",
        body,
        footer="Web HQ is also available at /owner",
        icon="👑",
    )


def _is_owner(user) -> bool:
    return bool(user and int(user.id) == int(OWNER_ID))


@safe_handler("Control room")
async def control_room_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Open the Owner-only Telegram Control Room (/control, /controlroom)."""
    message = update.effective_message
    user = update.effective_user
    if not message:
        return
    if not _is_owner(user):
        await message.reply_text(
            "🔒 <b>Access Denied.</b>\nThis Control Room is strictly for the bot owner.",
            parse_mode=ParseMode.HTML,
        )
        return

    await react_random(message, "control")
    await message.reply_text(
        _build_panel_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=_build_panel_keyboard(),
    )


@safe_handler("Control room action")
async def control_room_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle Owner-only inline control room actions."""
    call = update.callback_query
    if not call or not call.message:
        return

    if not _is_owner(call.from_user):
        await call.answer("🔒 Owner only!", show_alert=True)
        return

    data = call.data or ""
    if data == "ctrl:close":
        await call.answer("Control room closed")
        try:
            await call.message.delete()
        except Exception:
            pass
        return

    if data == "ctrl:refresh":
        await call.answer("Refreshed ✨")
    elif data == "ctrl:trim_ram":
        result = await asyncio.to_thread(
            ram_manager.trim_memory,
            "owner_control_room",
            True,
            _clear_all_caches,
        )
        monitoring.activity_event(
            f"Owner triggered RAM trim via /control: {result['before_mb']} -> {result['after_mb']} MB"
        )
        await call.answer(
            f"RAM: {result['before_mb']} → {result['after_mb']} MB | Temp freed: {result['freed_mb']} MB",
            show_alert=True,
        )
    elif data == "ctrl:clean_temp":
        result = await asyncio.to_thread(ram_manager.cleanup_stale_temp_files, 0)
        await call.answer(
            f"Removed {result['removed_files']} file(s) ({result['freed_mb']} MB)",
            show_alert=True,
        )
    elif data.startswith("ctrl:provider:"):
        target = data.split(":", 2)[2].lower()
        if target == "annie" and not os.getenv("ANNIE_API_KEY", "").strip():
            await call.answer("ANNIE_API_KEY is not configured!", show_alert=True)
            return
        try:
            set_music_provider(target)
            monitoring.activity_event(f"Owner switched global music provider to {target.upper()}")
            await call.answer(f"Music source → {target.upper()}", show_alert=True)
        except Exception:
            await call.answer("Could not update music source.", show_alert=True)
    elif data.startswith("ctrl:toggle:"):
        key = data.split(":", 2)[2]
        if key not in {"maintenance_mode", "command_reactions", "chat_reactions", "autoplay_default"}:
            await call.answer("Unknown switch.", show_alert=True)
            return
        try:
            new_state = toggle_setting(key)
            label = key.replace("_", " ").title()
            monitoring.activity_event(f"Owner toggled {key} -> {new_state}")
            await call.answer(f"{label}: {'ON' if new_state else 'OFF'}", show_alert=True)
        except Exception:
            await call.answer("Failed to save setting in DB.", show_alert=True)
    elif data == "ctrl:cmds":
        await call.answer("Owner Commands")
        await call.edit_message_text(
            _owner_cmds_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("⮜ ʙᴀᴄᴋ", callback_data="ctrl:refresh", style="primary"),
                        InlineKeyboardButton("✖ ᴄʟᴏꜱᴇ", callback_data="ctrl:close", style="danger"),
                    ]
                ]
            ),
        )
        return
    else:
        await call.answer()
        return

    await call.edit_message_text(
        _build_panel_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=_build_panel_keyboard(),
    )

"""Premium UI styling, font themes, emoji reactions, and lightweight animations.

Inspired by VishalMusic's start reactions and styled Unicode themes, keeping
all reaction calls strictly non-fatal so missing permissions never break commands.
"""
from __future__ import annotations

import asyncio
import contextlib
import random
from typing import Iterable

from telegram import Message, ReactionTypeEmoji

# Telegram-supported reaction emojis (safe allowlist matching VishalMusic).
START_REACTIONS: tuple[str, ...] = (
    "🔥", "⚡", "✨", "🌟", "💫", "🎉", "❤️", "💖",
    "🥰", "😍", "😎", "🤩", "👏", "👍", "🎵", "🎶",
)

COMMAND_REACTIONS: dict[str, tuple[str, ...]] = {
    "start": START_REACTIONS,
    "help": ("📚", "✨", "💡", "👍", "⚡"),
    "music": ("🎵", "🎶", "🎧", "🔥", "❤️"),
    "font": ("✨", "🎨", "💫", "🔥", "👍"),
    "zombies": ("🧟", "🧹", "⚡", "🛡️"),
    "control": ("👑", "⚙️", "⚡", "🔥"),
    "utility": ("⚡", "✨", "👍", "👌"),
    "game": ("🎮", "🔥", "🎉", "🏆"),
    "hunt": ("⚔️", "🔥", "⚡", "👀"),
}

CHAT_REACTIONS: tuple[str, ...] = (
    "❤️", "😂", "🔥", "👍", "🥰", "😍", "🤩", "👏",
    "✨", "💯", "🤔", "😎", "😮", "😢", "🎉", "💖",
    "🙏", "⚡", "🌟", "😁", "🤝", "💫", "🤣", "🫶",
)

# Mood-hinted emoji buckets for smarter AI conversation reactions.
_CHAT_KEYWORD_REACTIONS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("haha", "lol", "lmao", "rofl", "funny", "joke", "xd", "😂", "🤣"), ("😂", "🤣", "😆", "😁")),
    (("love", "pyar", "pyaar", "miss", "cute", "sweet", "heart", "❤", "💖"), ("❤️", "💖", "🥰", "😍")),
    (("sad", "cry", "hurt", "alone", "depressed", "dard", "sorry", "😭"), ("😢", "🤗", "🙏", "❤️")),
    (("wow", "omg", "amazing", "awesome", "lit", "op", "fire", "🔥"), ("🔥", "🤯", "🤩", "⚡")),
    (("thanks", "thank you", "thx", "shukriya", "ty"), ("👍", "🙏", "❤️", "✨")),
    (("good", "nice", "cool", "great", "best", "mast", "op"), ("👍", "😎", "🔥", "👏")),
    (("song", "music", "vibe", "sing", "play"), ("🎵", "🎶", "🔥", "❤️")),
    (("why", "how", "what", "question", "kya", "kaise", "kyu"), ("🤔", "👀", "💡")),
)

# Fast translation tables for Muichiro's cohesive font theme.
_SMALL_CAPS_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
)
_BOLD_SERIF_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
    "𝐚𝐛𝐜𝐝𝐞𝐟𝐠𝐡𝐢𝐣𝐤𝐥𝐦𝐧𝐨𝐩𝐪𝐫𝐬𝐭𝐮𝐯𝐰𝐱𝐲𝐳"
    "𝐀𝐁𝐂𝐃𝐄𝐅𝐆𝐇𝐈𝐉𝐊𝐋𝐌𝐍𝐎𝐏𝐐𝐑𝐒𝐓𝐔𝐕𝐖𝐗𝐘𝐙"
    "𝟎𝟏𝟐𝟑𝟒𝟓𝟔𝟕𝟖𝟗",
)


def small_caps(text: str) -> str:
    """Convert ASCII lowercase/letters to sleek small-caps Unicode."""
    return (text or "").lower().translate(_SMALL_CAPS_MAP)


def bold_serif(text: str) -> str:
    """Convert ASCII alphanumerics to bold serif Unicode (for premium headers)."""
    return (text or "").translate(_BOLD_SERIF_MAP)


def premium_card(title: str, body: str, footer: str | None = None, icon: str = "✦") -> str:
    """Wrap content in Muichiro's signature mist-themed frame."""
    header = (
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        f"  {icon} <b>{bold_serif(title)}</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯"
    )
    parts = [header, "", body.strip()]
    if footer:
        parts.extend(["", "━━━━━━━━━━━━━━━━━━━━", f"<i>{footer}</i>"])
    return "\n".join(parts)


def pick_chat_reaction(user_text: str = "", reply_text: str = "") -> str:
    """Pick a context-aware random emoji reaction for AI chat conversations."""
    sample = f"{user_text} {reply_text}".lower()
    for keywords, emojis in _CHAT_KEYWORD_REACTIONS:
        if any(k in sample for k in keywords):
            return random.choice(emojis)
    return random.choice(CHAT_REACTIONS)


def _reactions_allowed(is_chat: bool = False) -> bool:
    try:
        from core.owner_settings import get_setting

        key = "chat_reactions" if is_chat else "command_reactions"
        return get_setting(key, True)
    except Exception:
        return True


async def safe_react(
    message: Message | None,
    emoji: str,
    *,
    is_big: bool = False,
) -> bool:
    """React to a Telegram message safely; never raises on permission/chat limits."""
    if message is None or not emoji:
        return False
    try:
        await message.set_reaction(
            reaction=[ReactionTypeEmoji(emoji=emoji)],
            is_big=is_big,
        )
        return True
    except Exception:
        return False


async def react_random(
    message: Message | None,
    category: str = "utility",
    *,
    is_big: bool = False,
) -> str | None:
    """React with a random emoji from a command category when enabled."""
    if message is None or not _reactions_allowed(is_chat=False):
        return None
    pool = COMMAND_REACTIONS.get(category, START_REACTIONS)
    emoji = random.choice(pool)
    ok = await safe_react(message, emoji, is_big=is_big)
    if ok:
        return emoji
    # Fallback to universally supported heart/thumbs-up if custom emoji fails.
    for fallback in ("❤️", "👍"):
        if fallback != emoji and await safe_react(message, fallback, is_big=False):
            return fallback
    return None


async def react_chat_random(
    message: Message | None,
    user_text: str = "",
    reply_text: str = "",
) -> str | None:
    """React with a random emoji on AI chatbot conversations when enabled."""
    if message is None or not _reactions_allowed(is_chat=True):
        return None
    emoji = pick_chat_reaction(user_text, reply_text)
    if await safe_react(message, emoji):
        return emoji
    for fallback in ("❤️", "👍", "🔥"):
        if fallback != emoji and await safe_react(message, fallback):
            return fallback
    return None


async def animate_frames(
    message: Message | None,
    frames: Iterable[str],
    delay: float = 0.28,
    parse_mode: str = "HTML",
) -> None:
    """Play a brief, non-blocking loading animation by editing a status message."""
    if message is None:
        return
    for frame in frames:
        try:
            await message.edit_text(frame, parse_mode=parse_mode)
        except Exception:
            break
        await asyncio.sleep(delay)


async def send_animated_reply(
    target_message: Message,
    frames: Iterable[str],
    final_text: str,
    *,
    delay: float = 0.25,
    reply_markup=None,
    parse_mode: str = "HTML",
) -> Message | None:
    """Send a quick animated transition message, then replace it with final content."""
    frame_list = list(frames)
    if not frame_list:
        return await target_message.reply_text(
            final_text, parse_mode=parse_mode, reply_markup=reply_markup
        )
    status = None
    try:
        status = await target_message.reply_text(frame_list[0], parse_mode=parse_mode)
        for frame in frame_list[1:]:
            await asyncio.sleep(delay)
            with contextlib.suppress(Exception):
                await status.edit_text(frame, parse_mode=parse_mode)
        await asyncio.sleep(delay)
        return await status.edit_text(
            final_text, parse_mode=parse_mode, reply_markup=reply_markup
        )
    except Exception:
        if status is not None:
            with contextlib.suppress(Exception):
                await status.delete()
        return await target_message.reply_text(
            final_text, parse_mode=parse_mode, reply_markup=reply_markup
        )

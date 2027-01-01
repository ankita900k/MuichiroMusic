import asyncio
import io
import logging
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from html import escape

import aiohttp
from telegram import InputFile, InputMediaPhoto, Update
from telegram.constants import ParseMode
from telegram.error import RetryAfter, TimedOut
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from pytgcalls.types import ChatUpdate

from . import runtime
from .downloader import (
    _get_http_session,
    _youtube_thumbnail_url,
    cleanup_media,
    clear_metadata_cache,
    download_audio,
    get_youtube_api_key,
    normalize_song_query,
    resolve,
    resolve_youtube_metadata,
)
from .annie import AnnieAPIError, annie
from .manager import player_manager
from .models import Track
from .favorites import add_favorite, list_favorites, delete_favorite
from .ui import player_keyboard
from .artwork import make_music_card
from .provider_settings import get_music_provider, set_music_provider
from . import autoplay as music_autoplay
from core import ram_manager
from core.ram_manager import MAX_THUMBNAIL_BYTES, MEDIA_SEM
from core.ui_polish import react_random
import core.monitoring as monitoring

log = logging.getLogger(__name__)

# Serialize auto-join attempts per group to prevent duplicate invites and join races.
_assistant_join_locks: dict[int, asyncio.Lock] = {}

REWIND_SECONDS = 10
FORWARD_SECONDS = 10
TRACKER_INTERVAL = max(3, int(os.getenv("MUSIC_TRACKER_INTERVAL", "5")))
OWNER_ID = 6608396796
PLAYER_TITLE_MAX_CHARS = 28
_OWNER_LINK = f'<a href="tg://openmessage?user_id={OWNER_ID}">NyxLuciferX02</a>'
_MAX_AUTO_SKIP_ATTEMPTS = 3
_MAX_AUTOPLAY_CANDIDATE_ATTEMPTS = 4


def _mention_user(user_id: int | None, name: str | None) -> str:
    display = escape((name or "Unknown").strip() or "Unknown")
    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid > 0:
        return f'<a href="tg://openmessage?user_id={uid}">{display}</a>'
    return display


def _short_title(title: str | None, limit: int = PLAYER_TITLE_MAX_CHARS) -> str:
    clean = " ".join((title or "Unknown Track").split())
    if len(clean) <= limit:
        return clean
    clipped = clean[: max(1, limit - 1)].rstrip()
    if " " in clipped and len(clipped.rsplit(" ", 1)[0]) >= 12:
        clipped = clipped.rsplit(" ", 1)[0].rstrip(" -–—|,.:;")
    return f"{clipped}…"


def _track_http_url(track: Track) -> str | None:
    src = (track.source_url or "").strip()
    if src.startswith(("http://", "https://")):
        return src
    vid = (track.video_id or "").strip()
    if vid and len(vid) == 11 and all(ch.isalnum() or ch in "_-" for ch in vid):
        return f"https://www.youtube.com/watch?v={vid}"
    return None


def _format_time(seconds: float | int | None) -> str:
    if seconds is None:
        return "--:--"
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _message_missing(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(x in text for x in ("message to edit not found", "message not found", "message_id_invalid", "have no access"))


def _friendly_music_error(exc: BaseException, action: str) -> str:
    """Map provider/Telegram failures to distinct, safe chat replies."""
    detail = str(exc).lower()
    markers = (
        "user_banned_in_channel", "user was kicked", "user_banned", "banned from the chat",
        "banned from the channel", "kicked from the supergroup", "kicked from the group",
        "participant_id_invalid", "user_restricted",
    )
    if any(marker in detail for marker in markers):
        return (
            "⚠️ <b>Muichiro assistant is banned in your chat.</b>\n"
            "Please resolve the ban first, then try playback again."
        )
    if any(marker in detail for marker in ("chat_admin_required", "chat_write_forbidden", "channel_private", "user_not_participant", "peer_id_invalid", "not a participant", "not a member")):
        return (
            "⚠️ <b>Muichiro assistant cannot access this chat or voice chat.</b>\n"
            "Please add/unban the assistant and check its group/voice-chat permissions, then try again."
        )
    if isinstance(exc, AnnieAPIError):
        if exc.status_code == 403:
            return "🔑 <b>Annie API rejected the API key.</b> Please check ANNIE_API_KEY."
        if exc.status_code == 429:
            wait = f" Retry after {exc.retry_after} seconds." if exc.retry_after else " Please try again shortly."
            return "⏳ <b>Annie API rate limit reached.</b>" + wait
        return "⚠️ <b>Annie API request failed.</b> Please try again later."
    if "annie_api_key is not configured" in detail:
        return f"⚙️ <b>Annie Music API isn't configured.</b>\nPlease inform the owner {_OWNER_LINK}."
    if "sign in to confirm you're not a bot" in detail or "confirm you're not a bot" in detail:
        return "⚠️ <b>The music source rejected this request.</b>\nTry a supported public link or another track."
    if "unsupported url" in detail:
        return "❌ <b>Unsupported music link.</b>\nTry a supported public link or search by song name."
    if "timed out" in detail or "timeout" in detail:
        return f"⏳ <b>{action} timed out.</b>\nPlease try again later or inform the owner {_OWNER_LINK}."
    if "no active voice chat" in detail or "no active group call" in detail:
        return "🎙 <b>No active voice chat found.</b>\nPlease start a voice chat in this group and try again."
    if "no playable stream" in detail or "empty or corrupted" in detail:
        return "⚠️ <b>The downloaded track looks corrupted or unplayable.</b>\nPlease try another song."
    if "forbidden" in detail or "voice chat" in detail or "group call" in detail or "join the voice chat" in detail:
        return (
            "⚠️ <b>Muichiro assistant couldn't access the voice chat.</b>\n"
            "Please make sure the assistant is in the group and allowed to join the voice chat."
        )
    return f"⚠️ <b>{action} failed.</b>\nPlease try again later or inform the owner {_OWNER_LINK}."


async def _report_failure(message, status_message, text: str):
    """Edit the status reply when possible, otherwise send a fresh reply."""
    if status_message:
        try:
            await status_message.edit_text(text, parse_mode=ParseMode.HTML)
            return
        except Exception:
            pass
    if message:
        try:
            await message.reply_text(text, parse_mode=ParseMode.HTML)
        except Exception:
            log.debug("Could not send user-facing music failure reply", exc_info=True)


def _position(state) -> float:
    if not state.current:
        return 0.0
    if state.paused:
        return max(0.0, state.paused_position)
    if not state.started_at:
        return max(0.0, state.position_offset)
    return max(0.0, state.position_offset + (asyncio.get_running_loop().time() - state.started_at))


def _now_text(state) -> str:
    track = state.current
    if not track:
        return "🎵 <b>Nothing is playing.</b>"
    short = _short_title(track.title, PLAYER_TITLE_MAX_CHARS)
    url = _track_http_url(track)
    if url:
        title_html = f'<a href="{escape(url, quote=True)}">{escape(short)}</a>'
    else:
        title_html = f"<b>{escape(short)}</b>"
    duration_text = f"{_format_time(track.duration)} min" if track.duration else "--:--"
    requester_html = _mention_user(track.requested_by, track.requested_name)
    return (
        "🎵 Started streaming\n"
        f"🎶Title: {title_html}\n"
        f"🕛Duration: {duration_text}\n"
        f"🙍🏻Requested by: {requester_html}"
    )


async def _edit_player_keyboard(bot, chat_id: int, state):
    message_id = state.control_message_id
    if not message_id or not state.current:
        return False
    keyboard = player_keyboard(
        state.paused,
        _position(state),
        state.current.duration,
        state.current.media_type,
        autoplay_on=music_autoplay.is_autoplay_on(chat_id),
    )
    async with player_manager.ui_lock(chat_id):
        if state.control_message_id != message_id:
            return False
        try:
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=keyboard)
            return True
        except Exception as exc:
            if _message_missing(exc):
                state.control_message_id = None
                state.control_is_photo = False
                return False
            if "not modified" not in str(exc).lower():
                log.debug("Player keyboard refresh failed for %s: %s", chat_id, exc)
            return False


async def _tracker_loop(bot, chat_id: int, generation: int):
    try:
        while True:
            await asyncio.sleep(TRACKER_INTERVAL)
            state = player_manager.get(chat_id)
            if state.ui_generation != generation or not state.current:
                return
            try:
                await _edit_player_keyboard(bot, chat_id, state)
            except RetryAfter as exc:
                await asyncio.sleep(max(1.0, float(exc.retry_after) + 0.5))
    except asyncio.CancelledError:
        return
    except Exception:
        log.exception("Music tracker stopped unexpectedly in chat %s", chat_id)


def _start_tracker(bot, chat_id: int, state):
    state.ui_generation += 1
    generation = state.ui_generation
    old = state.ui_task
    if old and not old.done():
        old.cancel()
    state.ui_task = asyncio.create_task(_tracker_loop(bot, chat_id, generation), name=f"music-tracker-{chat_id}")


async def _stop_tracker(state):
    state.ui_generation += 1
    task = state.ui_task
    state.ui_task = None
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def _download_thumbnail(url: str | None):
    if not url:
        return None
    try:
        timeout = aiohttp.ClientTimeout(total=10, connect=4, sock_read=6)
        session = await _get_http_session()
        async with session.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout) as response:
            if response.status != 200:
                return None
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > MAX_THUMBNAIL_BYTES:
                        return None
                except ValueError:
                    pass
            buf = io.BytesIO()
            total = 0
            async for chunk in response.content.iter_chunked(64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_THUMBNAIL_BYTES:
                    return None
                buf.write(chunk)
            if total > 0:
                buf.seek(0)
                return buf
    except Exception:
        pass
    return None


async def _send_now_playing(bot, chat_id, state, replace_message=None, reuse_card: bool = False):
    text = _now_text(state)
    keyboard = player_keyboard(
        state.paused,
        _position(state),
        state.current.duration if state.current else None,
        state.current.media_type if state.current else "audio",
        autoplay_on=music_autoplay.is_autoplay_on(chat_id),
    )
    if reuse_card and state.card_file_id and not replace_message:
        try:
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=state.card_file_id,
                caption=text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
            state.control_is_photo = True
            state.control_message_id = msg.message_id
            _start_tracker(bot, chat_id, state)
            return msg
        except Exception:
            state.card_file_id = None

    thumb_url = (
        (state.current.thumbnail or _youtube_thumbnail_url(state.current.video_id))
        if state.current
        else None
    )
    thumb = await _download_thumbnail(thumb_url)
    thumb_path = None
    card_path = None
    try:
        if thumb:
            fd, thumb_path = tempfile.mkstemp(prefix="muichiro_thumb_", suffix=".jpg")
            os.close(fd)
            with open(thumb_path, "wb") as output:
                output.write(thumb.getvalue())
            thumb.close()
            thumb = None
        await ram_manager.ensure_headroom_async("music_card", clear_caches_cb=clear_metadata_cache)
        async with MEDIA_SEM:
            card_path = await asyncio.to_thread(
                make_music_card,
                state.current.title if state.current else "Unknown Track",
                state.current.artist if state.current else "Unknown Artist",
                state.current.duration if state.current else None,
                thumb_path,
            )
        with open(card_path, "rb") as card:
            if replace_message:
                try:
                    edited = await replace_message.edit_media(
                        media=InputMediaPhoto(
                            media=InputFile(card, filename="muichiro-player.jpg"),
                            caption=text,
                            parse_mode=ParseMode.HTML,
                        ),
                        reply_markup=keyboard,
                    )
                    if getattr(edited, "photo", None):
                        state.card_file_id = edited.photo[-1].file_id
                    state.control_message_id = replace_message.message_id
                    state.control_is_photo = True
                    _start_tracker(bot, chat_id, state)
                    return replace_message
                except Exception:
                    pass
            card.seek(0)
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=InputFile(card, filename="muichiro-player.jpg"),
                caption=text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
            if getattr(msg, "photo", None):
                state.card_file_id = msg.photo[-1].file_id
            state.control_is_photo = True
            state.control_message_id = msg.message_id
            _start_tracker(bot, chat_id, state)
            return msg
    except Exception as exc:
        # Never report a playback failure just because the photo card couldn't render/send.
        log.warning("Player card send failed for %s (%s); falling back to text player", chat_id, exc)
        try:
            if replace_message:
                try:
                    msg = await replace_message.edit_text(
                        text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=keyboard,
                        disable_web_page_preview=True,
                    )
                    state.control_is_photo = False
                    state.control_message_id = msg.message_id
                    _start_tracker(bot, chat_id, state)
                    return msg
                except Exception:
                    pass
            msg = await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
            state.control_is_photo = False
            state.control_message_id = msg.message_id
            _start_tracker(bot, chat_id, state)
            return msg
        except Exception:
            log.debug("Fallback text player message also failed for %s", chat_id, exc_info=True)
            return None
    finally:
        if thumb is not None:
            thumb.close()
        for path in (thumb_path, card_path):
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        ram_manager.release_after_media("music_card", clear_caches_cb=clear_metadata_cache)


async def musicconnection_command(update, context):
    message = update.effective_message
    user = update.effective_user
    if not message:
        return
    if not user or user.id != OWNER_ID:
        await message.reply_text("🔒 Only the bot owner can change the global music connection.")
        return
    if not context.args or context.args[0].lower() != "annie":
        current = get_music_provider()
        key_ok = "✅ Configured" if os.getenv("ANNIE_API_KEY", "").strip() else "❌ Missing"
        yt_ok = "✅ Configured" if get_youtube_api_key() else "⚠️ Missing (yt-dlp/oEmbed fallback)"
        groq_ok = "✅ Configured" if music_autoplay.is_groq_configured() else "⚠️ Missing (YouTube fallback)"
        await message.reply_text(
            "🎧 <b>Global Music Connection</b>\n\n"
            f"Current source: <b>{current.upper()}</b>\n"
            f"• Annie API Key: {key_ok}\n"
            f"• YouTube Data API: {yt_ok}\n"
            f"• Groq AI AutoPlay: {groq_ok}\n\n"
            "Use <code>/musicconnection annie</code> to confirm Annie as the global source.",
            parse_mode=ParseMode.HTML,
        )
        return
    if not os.getenv("ANNIE_API_KEY", "").strip():
        await message.reply_text(
            "⚙️ ANNIE_API_KEY is missing. Add it to your environment variables before enabling Annie."
        )
        return
    try:
        set_music_provider("annie")
    except Exception:
        log.exception("Could not save global music provider")
        await message.reply_text("❌ I couldn't save the global music source. Check the database connection.")
        return
    await message.reply_text(
        "✅ Global music source is set to <b>ANNIE</b>.\n"
        "New music requests across all chats will use Annie with Groq AI AutoPlay suggestions.",
        parse_mode=ParseMode.HTML,
    )


async def _is_chat_admin(bot, chat_id: int, user_id: int) -> bool:
    try:
        chat = await bot.get_chat(chat_id)
        if getattr(chat, "type", "") not in ("group", "supergroup"):
            return True
        member = await bot.get_chat_member(chat_id, user_id)
        return getattr(member, "status", "") in ("administrator", "creator")
    except Exception:
        return False


async def _require_music_admin(update, context) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return False
    if await _is_chat_admin(context.bot, chat.id, user.id):
        return True
    message = update.effective_message
    if message:
        await message.reply_text("🔒 <b>Admin-only music control.</b>\nOnly group admins can control playback.", parse_mode=ParseMode.HTML)
    return False


async def _require_callback_admin(call, context) -> bool:
    if not call.from_user or not call.message:
        return False
    chat_id = call.message.chat.id
    if await _is_chat_admin(context.bot, chat_id, call.from_user.id):
        return True
    await call.answer("🔒 Only group admins can control playback.", show_alert=True)
    return False


async def _make_track(update: Update, query: str) -> Track:
    info = await resolve(query)
    return Track(
        query=query,
        title=info.get("title") or query,
        requested_by=update.effective_user.id if update.effective_user else 0,
        requested_name=update.effective_user.full_name if update.effective_user else "Unknown",
        source_url=info.get("webpage_url") or query,
        artist=info.get("artist") or "Unknown Artist",
        thumbnail=info.get("thumbnail"),
        duration=info.get("duration"),
        source_stream_url=info.get("stream_url"),
        video_id=info.get("id"),
        media_path=info.get("media_path"),
        provider=info.get("provider") or "annie",
        isrc=info.get("isrc"),
        album=info.get("album"),
        media_type="audio",
    )


async def _make_video_track(update: Update, query: str) -> Track:
    info = await resolve_youtube_metadata(query, prefer_official=True)
    user = update.effective_user
    return Track(
        query=query, title=info.get("title") or query,
        requested_by=user.id if user else 0,
        requested_name=user.full_name if user else "Unknown",
        source_url=info.get("webpage_url") or query,
        artist=info.get("artist") or "YouTube",
        thumbnail=info.get("thumbnail"), duration=info.get("duration"),
        video_id=info.get("id"), provider="annie", media_type="video",
    )


async def _prepare_track(track: Track):
    if track.media_path and os.path.exists(track.media_path):
        return track.media_path
    info = {
        "webpage_url": track.source_url,
        "query": track.query,
        "title": track.title,
        "id": track.video_id,
        "isrc": track.isrc,
        "provider": track.provider,
        "media_path": track.media_path,
        "album": track.album,
        "thumbnail": track.thumbnail,
    }
    if track.media_type == "video":
        await ram_manager.ensure_headroom_async("vc_video", clear_caches_cb=clear_metadata_cache)
        downloaded_video = await annie.prepare_video(track.source_url or track.query)
        try:
            track.media_path = await runtime.voice.prepare_video_for_vc(downloaded_video)
        except Exception:
            cleanup_media(downloaded_video)
            raise
        cleanup_media(downloaded_video)
        ram_manager.release_after_media("vc_video", clear_caches_cb=clear_metadata_cache)
    else:
        await ram_manager.ensure_headroom_async("vc_audio", clear_caches_cb=clear_metadata_cache)
        track.media_path = await download_audio(info)
        ram_manager.release_after_media("vc_audio", clear_caches_cb=clear_metadata_cache)
    track.title = info.get("title") or track.title
    track.artist = info.get("artist") or track.artist
    track.duration = info.get("duration") or track.duration
    track.thumbnail = info.get("thumbnail") or track.thumbnail
    track.album = info.get("album") or track.album
    return track.media_path


async def _ensure_assistant_in_group(bot, chat_id: int):
    """Reliably ensure assistant membership using fresh, short-lived invites.

    A per-chat lock prevents parallel /play requests from creating competing
    invite links. Each retry creates a new link because a previous one may have
    expired, been revoked, or been consumed by a concurrent join.
    """
    voice = runtime.voice
    if voice is None:
        raise RuntimeError("Music voice layer is not initialized")

    lock = _assistant_join_locks.setdefault(int(chat_id), asyncio.Lock())
    async with lock:
        # Fast path: don't create an invite if the assistant is already present.
        try:
            member = await voice.client.get_chat_member(chat_id, "me")
            status = str(getattr(member, "status", "")).lower()
            if status not in {"left", "kicked", "banned"}:
                await voice._ensure_peer_cached(chat_id)
                return
        except Exception as exc:
            log.debug("Assistant membership check for %s failed; will attempt recovery: %s", chat_id, exc)

        last_error = None
        for attempt in range(3):
            invite = None
            try:
                invite = await bot.create_chat_invite_link(
                    chat_id=chat_id,
                    name="Muichiro assistant auto-join",
                    expire_date=datetime.now(timezone.utc) + timedelta(minutes=5),
                    member_limit=1,
                )
                await voice.ensure_joined(chat_id, invite.invite_link)
                # Ensure PyTgCalls can resolve the peer before playback starts.
                await voice._ensure_peer_cached(chat_id)
                log.info("Assistant is ready for voice playback in %s", chat_id)
                return
            except Exception as exc:
                last_error = exc
                message = str(exc).lower()
                log.warning(
                    "Assistant auto-join attempt %s/3 failed for chat %s: %s: %s",
                    attempt + 1, chat_id, type(exc).__name__, exc,
                )
                # Don't spin on permissions, bans, or a group that disallows joins.
                permanent = any(term in message for term in (
                    "chat_admin_required", "not enough rights", "administrator rights",
                    "user_banned_in_channel", "kicked", "banned", "invite users",
                    "bot is not a member", "chat not found", "peer_id_invalid"
                ))
                if permanent or attempt == 2:
                    break
                await asyncio.sleep(0.7 * (2 ** attempt))
            finally:
                if invite is not None:
                    try:
                        await bot.revoke_chat_invite_link(chat_id, invite.invite_link)
                    except Exception as revoke_exc:
                        log.debug("Temporary invite cleanup failed for %s: %s", chat_id, revoke_exc)

        raise RuntimeError(
            "Muichiro could not confirm that the music assistant is ready to join this group. "
            "Check the bot's invite-users permission, whether the assistant is banned, and whether "
            "the group allows the assistant account to join. "
            f"Last error: {type(last_error).__name__}: {last_error}"
        ) from last_error


async def _start_track(chat_id: int, track: Track, replacing=False, bot=None):
    state = player_manager.get(chat_id)
    previous = state.current
    state.transition = True
    state.ignore_stream_end_until = asyncio.get_running_loop().time() + 6.0
    state.current = track
    state.paused = False
    state.position_offset = 0.0
    state.paused_position = 0.0
    state.started_at = 0.0
    state.playback_path = None

    try:
        # If a queued track was preloaded, reuse the exact file.
        preload = state.preload_task
        if preload and state.preload_for is track and not preload.done():
            try:
                await preload
            except Exception:
                pass
        state.preload_task = None
        state.preload_for = None
        if bot is not None:
            await _ensure_assistant_in_group(bot, chat_id)
        await _prepare_track(track)
        state.playback_path = track.media_path
        if track.media_type == "video":
            await runtime.voice.play_video(chat_id, track.media_path)
        else:
            await runtime.voice.play(chat_id, track.media_path)
        now = asyncio.get_running_loop().time()
        state.started_at = now
        # Refresh cooldown AFTER play() returns so slow downloads cannot eat it.
        state.ignore_stream_end_until = now + 4.0
        music_autoplay.record_played(chat_id, track.video_id, track.title, track.artist, isrc=track.isrc)
        music_autoplay.schedule_musicapi_event(track.requested_by or chat_id, track.isrc, "play")
        monitoring.music_event(f"PLAY STARTED · chat_id={chat_id} · title={track.title!r} · artist={track.artist or 'Unknown Artist'!r} · requested_by={track.requested_name!r}")
    except Exception:
        cleanup_media(track.media_path)
        track.media_path = None
        state.playback_path = None
        state.current = previous
        raise
    finally:
        state.transition = False
    return state


async def _preload(track: Track):
    if track.media_path and os.path.exists(track.media_path):
        return
    try:
        await _prepare_track(track)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.debug("Preload failed for %s", track.title, exc_info=True)


def _schedule_preload(chat_id: int):
    state = player_manager.get(chat_id)
    if not state.queue:
        return
    if ram_manager.should_skip_preload():
        log.info("Skipping preload for chat %s due to elevated RAM usage", chat_id)
        return
    existing = state.preload_task
    if existing and not existing.done():
        return
    state.preload_for = state.queue[0]
    state.preload_task = asyncio.create_task(_preload(state.preload_for), name=f"music-preload-{chat_id}")


async def _send_audio(update, track: Track):
    path = None
    try:
        path = await _prepare_track(track)
        # Probe the actual media duration for Telegram metadata if missing.
        if not track.duration and path:
            try:
                import subprocess
                probe = await asyncio.to_thread(
                    subprocess.run,
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
                    capture_output=True, text=True, timeout=12, check=True,
                )
                track.duration = max(1, int(round(float(probe.stdout.strip()))))
            except Exception:
                log.debug("Could not probe duration for /audio track", exc_info=True)
        thumb = await _download_thumbnail(track.thumbnail or _youtube_thumbnail_url(track.video_id))
        audio_kwargs = {}
        if thumb:
            thumb.seek(0)
            audio_kwargs["thumbnail"] = InputFile(thumb, filename="cover.jpg")
        await update.get_bot().send_audio(
            chat_id=update.effective_chat.id,
            audio=path,
            title=track.title,
            performer=track.artist or "Unknown Artist",
            duration=track.duration,
            connect_timeout=20,
            write_timeout=180,
            read_timeout=180,
            pool_timeout=20,
            **audio_kwargs,
        )
    except TimedOut:
        await asyncio.sleep(0.5)
        await update.get_bot().send_audio(
            chat_id=update.effective_chat.id,
            audio=path,
            title=track.title,
            performer=track.artist or "Unknown Artist",
            duration=track.duration,
            connect_timeout=20,
            write_timeout=240,
            read_timeout=240,
            pool_timeout=20,
        )
    finally:
        cleanup_media(path)
        track.media_path = None
        ram_manager.release_after_media("send_audio", clear_caches_cb=clear_metadata_cache)


async def _resolve_autoplay_track(chat_id: int, old: Track | None) -> Track | None:
    if not old or not music_autoplay.is_autoplay_on(chat_id):
        return None
    max_dur = music_autoplay.MAX_AUTOPLAY_DURATION_SECONDS
    for attempt in range(1, _MAX_AUTOPLAY_CANDIDATE_ATTEMPTS + 1):
        try:
            candidate = await music_autoplay.find_next_similar(
                chat_id,
                last_title=old.title,
                last_artist=old.artist or "",
                last_video_id=old.video_id,
                last_isrc=old.isrc,
                user_id=old.requested_by or chat_id,
            )
            if not candidate:
                return None

            cand_source = candidate.get("source", "youtube")
            cand_id = candidate.get("id")
            cand_title = (candidate.get("title") or "").strip()
            cand_artist = (candidate.get("artist") or "").strip()
            cand_channel = (candidate.get("channel") or "").strip()
            cand_url = candidate.get("url")
            cand_dur = int(candidate.get("duration") or 0)

            # Pre-download guard: block playlists, compilations, and >15 min tracks BEFORE Annie runs.
            if music_autoplay.is_blocked_autoplay_query(
                cand_title, cand_channel or cand_artist, cand_dur or None, cand_url
            ):
                log.info(
                    "AutoPlay blocked candidate before download (%s/%s): %r (%ss)",
                    attempt, _MAX_AUTOPLAY_CANDIDATE_ATTEMPTS, cand_title, cand_dur,
                )
                music_autoplay.record_skipped(
                    chat_id, isrc=candidate.get("isrc"), video_id=cand_id, title=cand_title
                )
                continue

            search_target = cand_url or (
                normalize_song_query(f"{cand_title} {cand_artist}".strip(), "official")
                if cand_title
                else ""
            )
            if not search_target:
                continue

            # If duration is still unknown, verify metadata first (no media download).
            if not cand_dur:
                pre_meta = await resolve_youtube_metadata(search_target, prefer_official=True)
                pre_dur = int(pre_meta.get("duration") or 0)
                pre_title = (pre_meta.get("title") or cand_title).strip()
                pre_artist = (pre_meta.get("artist") or cand_artist).strip()
                pre_url = pre_meta.get("webpage_url") or cand_url
                if music_autoplay.is_blocked_autoplay_query(
                    pre_title, pre_artist, pre_dur or None, pre_url
                ) or (pre_dur and pre_dur > max_dur):
                    log.info(
                        "AutoPlay blocked candidate via metadata pre-check (%s/%s): %r (%ss)",
                        attempt, _MAX_AUTOPLAY_CANDIDATE_ATTEMPTS, pre_title, pre_dur,
                    )
                    music_autoplay.record_skipped(
                        chat_id, isrc=candidate.get("isrc"), video_id=pre_meta.get("id") or cand_id, title=pre_title
                    )
                    continue
                if pre_url and isinstance(pre_url, str) and pre_url.startswith(("http://", "https://")):
                    search_target = pre_url

            info = await resolve(search_target)
            final_title = info.get("title") or cand_title or "AutoPlay Track"
            final_artist = info.get("artist") or cand_artist or "Unknown Artist"
            final_dur = int(info.get("duration") or cand_dur or 0)
            final_url = info.get("webpage_url") or search_target

            # Post-resolve guard: verify real probed audio duration strictly <= 15 minutes.
            if (
                final_dur > max_dur
                or music_autoplay.is_blocked_autoplay_query(final_title, final_artist, final_dur or None, final_url)
            ):
                log.warning(
                    "AutoPlay rejected resolved long/blocked track (%s/%s): %r (%ss > %ss)",
                    attempt, _MAX_AUTOPLAY_CANDIDATE_ATTEMPTS, final_title, final_dur, max_dur,
                )
                cleanup_media(info.get("media_path"))
                music_autoplay.record_skipped(
                    chat_id, isrc=info.get("isrc") or candidate.get("isrc"),
                    video_id=info.get("id") or cand_id, title=final_title,
                )
                continue

            next_track = Track(
                query=cand_title or search_target,
                title=final_title,
                requested_by=0,
                requested_name="✨ AutoPlay",
                source_url=final_url,
                artist=final_artist,
                thumbnail=info.get("thumbnail") or candidate.get("thumbnail"),
                duration=info.get("duration") or (cand_dur or None),
                source_stream_url=info.get("stream_url"),
                video_id=info.get("id") or cand_id,
                media_path=info.get("media_path"),
                provider="annie",
                isrc=info.get("isrc") or candidate.get("isrc"),
                album=info.get("album"),
                media_type="audio",
            )
            monitoring.music_event(
                f"AUTOPLAY SELECTED · chat_id={chat_id} · source={cand_source} · "
                f"duration={next_track.duration or '?'}s · title={next_track.title!r}"
            )
            return next_track
        except Exception as exc:
            log.warning("AutoPlay failed for chat %s (attempt %s): %s", chat_id, attempt, exc)
            return None
    return None


async def _cleanup_idle_vc(chat_id: int, state, old_path: str | None = None) -> None:
    if runtime.voice:
        await runtime.voice.leave(chat_id)
    await _stop_tracker(state)
    state.current = None
    state.paused = False
    state.playback_path = None
    state.card_file_id = None
    cleanup_media(old_path)
    player_manager.remove_if_idle(chat_id)
    music_autoplay.clear_chat_history(chat_id)
    if runtime.voice:
        runtime.voice.release_chat(chat_id)
    _join_lock = _assistant_join_locks.get(int(chat_id))
    if _join_lock is not None and not _join_lock.locked():
        _assistant_join_locks.pop(int(chat_id), None)
    ram_manager.release_after_media("cleanup_idle_vc", clear_caches_cb=clear_metadata_cache)


async def _advance(chat_id: int, bot, skipped: bool = False):
    state = player_manager.get(chat_id)
    # A manual skip or normal queue advance ends the current track's loop.
    state.loop_infinite = False
    state.loop_remaining = 0
    old = state.current
    old_path = state.playback_path or (old.media_path if old else None)

    if old:
        ms_played = int(max(0.0, _position(state)) * 1000)
        if skipped:
            music_autoplay.record_skipped(chat_id, isrc=old.isrc, video_id=old.video_id, title=old.title)
            music_autoplay.schedule_musicapi_event(old.requested_by or chat_id, old.isrc, "skip", ms_played=ms_played)
        else:
            music_autoplay.schedule_musicapi_event(old.requested_by or chat_id, old.isrc, "complete", ms_played=ms_played)

    last_error: Exception | None = None
    for attempt in range(_MAX_AUTO_SKIP_ATTEMPTS):
        next_track = player_manager.pop_next(chat_id)
        if not next_track:
            next_track = await _resolve_autoplay_track(chat_id, old)
        if not next_track:
            break
        try:
            await _start_track(chat_id, next_track, replacing=True, bot=bot)
            cleanup_media(old_path)
            await _send_now_playing(bot, chat_id, state)
            _schedule_preload(chat_id)
            return True
        except Exception as exc:
            last_error = exc
            log.warning(
                "Skipping unplayable track %r in chat %s (attempt %s/%s): %s",
                next_track.title, chat_id, attempt + 1, _MAX_AUTO_SKIP_ATTEMPTS, exc,
            )
            cleanup_media(next_track.media_path)
            next_track.media_path = None
            music_autoplay.record_skipped(chat_id, isrc=next_track.isrc, video_id=next_track.video_id, title=next_track.title)
            # Only keep looping if there are queued items left or AutoPlay can pick another.
            if not state.queue and not music_autoplay.is_autoplay_on(chat_id):
                break

    if last_error is not None:
        log.warning("Stopping playback in %s after failed advance: %s", chat_id, last_error)
    monitoring.music_event(f"QUEUE EMPTY · playback ended · chat_id={chat_id}")
    await _cleanup_idle_vc(chat_id, state, old_path=old_path)
    if last_error is not None:
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=_friendly_music_error(last_error, "Playback"),
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
    return False


async def _relative_seek(chat_id: int, delta: float):
    state = player_manager.get(chat_id)
    track = state.current
    if not track or not track.media_path or not os.path.isfile(track.media_path):
        raise RuntimeError("Current track is unavailable")
    if track.media_type == "video":
        raise RuntimeError("Seeking is not available for video playback yet")
    duration = float(track.duration or 0)
    if duration <= 0:
        raise RuntimeError("Track duration is unavailable")
    current = _position(state)
    target = max(0.0, min(duration - 0.5, current + delta))
    if abs(target - current) < 0.5:
        return

    # Match the input container extension so stream-copy works for mp3, m4a, ogg, and webm.
    input_suffix = os.path.splitext(track.media_path)[1].lower()
    if input_suffix not in {".mp3", ".m4a", ".ogg", ".opus", ".webm", ".wav", ".flac"}:
        input_suffix = ".mp3"
    fd, candidate = tempfile.mkstemp(prefix="muichiro_seek_", suffix=input_suffix)
    os.close(fd)
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{target:.2f}", "-i", track.media_path,
            "-map", "0:a:0", "-vn", "-c:a", "copy", "-avoid_negative_ts", "make_zero", candidate,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=20)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            raise RuntimeError("Seek timed out")
        if proc.returncode != 0 or not os.path.exists(candidate) or os.path.getsize(candidate) < 1024:
            raise RuntimeError(err.decode(errors="ignore").strip() or "Seek failed")
    except Exception:
        cleanup_media(candidate)
        raise

    old_playback = state.playback_path or track.media_path
    was_paused = state.paused
    state.transition = True
    state.ignore_stream_end_until = asyncio.get_running_loop().time() + 5.0
    try:
        await runtime.voice.play(chat_id, candidate)
        state.playback_path = candidate
        state.position_offset = target
        state.paused_position = target
        state.started_at = asyncio.get_running_loop().time()
        state.ignore_stream_end_until = state.started_at + 3.0
        if was_paused:
            await runtime.voice.pause(chat_id)
    except Exception:
        cleanup_media(candidate)
        raise
    finally:
        state.transition = False
    if old_playback and old_playback != track.media_path and old_playback != candidate:
        cleanup_media(old_playback)


async def _stop(chat_id: int, bot):
    state = player_manager.get(chat_id)
    state.transition = True
    state.ignore_stream_end_until = asyncio.get_running_loop().time() + 5.0
    paths = [state.playback_path, state.current.media_path if state.current else None]
    paths.extend(t.media_path for t in state.queue)
    try:
        await runtime.voice.leave(chat_id)
    finally:
        await _stop_tracker(state)
        preload = state.preload_task
        state.preload_task = None
        state.preload_for = None
        if preload and not preload.done():
            preload.cancel()
        state.current = None
        state.queue.clear()
        state.paused = False
        state.loop_infinite = False
        state.loop_remaining = 0
        state.playback_path = None
        state.card_file_id = None
        state.position_offset = 0.0
        state.paused_position = 0.0
        state.started_at = 0.0
        state.transition = False
        for path in paths:
            cleanup_media(path)
        player_manager.remove_if_idle(chat_id)
        music_autoplay.clear_chat_history(chat_id)
        if runtime.voice:
            runtime.voice.release_chat(chat_id)
        _join_lock = _assistant_join_locks.get(int(chat_id))
        if _join_lock is not None and not _join_lock.locked():
            _assistant_join_locks.pop(int(chat_id), None)
        ram_manager.release_after_media("stop_vc", clear_caches_cb=clear_metadata_cache)


def _queue_text(state):
    if not state.queue:
        return "📋 <b>𝗤𝗨𝗘𝗨𝗘</b>\n\nQueue is empty."
    lines = [
        f"<b>{i:02}</b> · {'📺' if t.media_type == 'video' else '🎵'} {escape(_short_title(t.title, 36))} — {_mention_user(t.requested_by, t.requested_name)}"
        for i, t in enumerate(state.queue[:20], 1)
    ]
    return "📋 <b>𝗤𝗨𝗘𝗨𝗘</b>\n\n" + "\n".join(lines)


async def play_command(update, context):
    message = update.effective_message
    if not message:
        return
    query = " ".join(context.args).strip()
    if not query:
        await message.reply_text("🎙 <b>Usage</b>\n<code>/play song name</code>", parse_mode=ParseMode.HTML)
        return
    await react_random(message, "music")
    status = await message.reply_text("🔎 <b>Finding your track…</b>", parse_mode=ParseMode.HTML)
    try:
        track = await _make_track(update, query)
        chat_id = update.effective_chat.id
        async with player_manager.lock(chat_id):
            state = player_manager.get(chat_id)
            if state.current:
                pos = player_manager.enqueue(chat_id, track)
                chat = update.effective_chat
                monitoring.music_event(f"TRACK QUEUED · chat={getattr(chat, 'title', None) or getattr(chat, 'full_name', None) or 'unknown'} · chat_id={chat_id} · title={track.title!r} · position={pos} · requested_by={track.requested_name!r}")
                _schedule_preload(chat_id)
                await status.edit_text(
                    f"➕ <b>Queued</b> · <b>{escape(track.title)}</b>\n📍 Position: <b>#{pos}</b>\n📋 Waiting: <b>{len(state.queue)}</b>",
                    parse_mode=ParseMode.HTML,
                )
                return
            await _start_track(chat_id, track, bot=context.bot)
            await _send_now_playing(context.bot, chat_id, state, replace_message=status)
    except Exception as exc:
        monitoring.music_event(f"PLAYBACK FAILED · chat_id={getattr(update.effective_chat, 'id', '?')} · query={query!r} · error={type(exc).__name__}: {exc}", "ERROR")
        log.exception("VC playback failed")
        await _report_failure(message, status, _friendly_music_error(exc, "Playback"))


async def audio_command(update, context):
    message = update.effective_message
    if not message:
        return
    query = " ".join(context.args).strip()
    if not query:
        await message.reply_text("🎧 <b>Usage</b>\n<code>/audio song name</code>", parse_mode=ParseMode.HTML)
        return
    status = await message.reply_text("⚡ <b>Preparing audio…</b>", parse_mode=ParseMode.HTML)
    try:
        track = await _make_track(update, query)
        await _send_audio(update, track)
        monitoring.music_event(f"AUDIO DELIVERED · chat_id={getattr(update.effective_chat, 'id', '?')} · title={track.title!r} · requested_by={track.requested_name!r}")
        try:
            await status.delete()
        except Exception:
            pass
    except Exception as exc:
        monitoring.music_event(f"AUDIO DELIVERY FAILED · chat_id={getattr(update.effective_chat, 'id', '?')} · query={query!r} · error={type(exc).__name__}: {exc}", "ERROR")
        log.exception("Audio delivery failed")
        await _report_failure(message, status, _friendly_music_error(exc, "Audio delivery"))


async def video_command(update, context):
    """Download a video through Annie and deliver it to the current chat."""
    message = update.effective_message
    if not message:
        return
    query = " ".join(context.args).strip()
    if not query:
        await message.reply_text("🎬 <b>Usage</b>\n<code>/video video name or YouTube URL</code>", parse_mode=ParseMode.HTML)
        return
    status = await message.reply_text("🎬 <b>Preparing video with Annie…</b>", parse_mode=ParseMode.HTML)
    path = None
    try:
        metadata = await resolve_youtube_metadata(query)
        media_target = metadata.get("webpage_url") or query
        path = await annie.prepare_video(media_target)
        await message.reply_video(video=path, supports_streaming=True)
        try:
            await status.delete()
        except Exception:
            pass
    except Exception as exc:
        log.exception("Annie video delivery failed")
        await _report_failure(message, status, _friendly_music_error(exc, "Video download"))
    finally:
        cleanup_media(path)


async def vplay_command(update, context):
    """Queue an Annie video as a normal player item in the group voice chat."""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return
    query = " ".join(context.args).strip()
    if not query:
        await message.reply_text("📺 <b>Usage</b>\n<code>/vplay video name or YouTube URL</code>", parse_mode=ParseMode.HTML)
        return
    if getattr(chat, "type", "") not in ("group", "supergroup"):
        await message.reply_text("⚠️ /vplay works in a group with an active voice chat.")
        return
    status = await message.reply_text("📺 <b>Finding video and preparing player…</b>", parse_mode=ParseMode.HTML)
    try:
        track = await _make_video_track(update, query)
        async with player_manager.lock(chat.id):
            state = player_manager.get(chat.id)
            if state.current:
                pos = player_manager.enqueue(chat.id, track)
                _schedule_preload(chat.id)
                await status.edit_text(
                    f"➕ <b>Video queued</b> · <b>{escape(track.title)}</b>\n📍 Position: <b>#{pos}</b>\n📋 Waiting: <b>{len(state.queue)}</b>",
                    parse_mode=ParseMode.HTML,
                )
                return
            await _start_track(chat.id, track, bot=context.bot)
            await _send_now_playing(context.bot, chat.id, state, replace_message=status)
        monitoring.music_event(f"VIDEO QUEUED/PLAYING · chat_id={chat.id} · title={track.title!r} · requested_by={track.requested_name!r}")
    except Exception as exc:
        log.exception("Video queue/playback failed")
        await _report_failure(message, status, _friendly_music_error(exc, "Video playback"))


async def fav_command(update, context):
    """Show this Telegram user's saved favourite tracks."""
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    favorites = list_favorites(user.id, limit=10)
    if not favorites:
        await message.reply_text(
            "💗 <b>Your favourites are empty.</b>\n\nTap ♡ Favourite on a playing song to save it here.",
            parse_mode=ParseMode.HTML,
        )
        return
    shown = favorites[:10]
    lines = [f"<b>{i}.</b> {escape(item['title'])} — {escape(item.get('artist') or 'Unknown Artist')}" for i, item in enumerate(shown, 1)]
    suffix = ""
    await message.reply_text(
        "💗 <b>YOUR FAVOURITE SONGS</b>\n\n" + "\n".join(lines) + suffix + "\n\nUse <code>/playfav 2</code> or <code>/playfav all</code>.",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def delfav_command(update, context):
    """Delete one favourite belonging only to the requesting Telegram user."""
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return

    favorites = list_favorites(user.id, limit=10)
    if not favorites:
        await message.reply_text("💗 <b>Your favourites are already empty.</b>", parse_mode=ParseMode.HTML)
        return

    raw = " ".join(context.args).strip()
    if not raw:
        lines = [
            f"<b>{i}.</b> {escape(item['title'])} — {escape(item.get('artist') or 'Unknown Artist')}"
            for i, item in enumerate(favorites, 1)
        ]
        await message.reply_text(
            "🗑️ <b>DELETE A FAVOURITE</b>\n\n"
            + "\n".join(lines)
            + "\n\nUse <code>/delfav 2</code> to delete favourite number 2.",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    if not raw.isdigit() or int(raw) < 1:
        await message.reply_text("Usage: <code>/delfav 2</code> — choose a number from <code>/fav</code>.", parse_mode=ParseMode.HTML)
        return

    index = int(raw)
    if index > len(favorites):
        await message.reply_text(
            f"❌ You have only {len(favorites)} favourite song(s). Use /fav to see the list.",
            parse_mode=ParseMode.HTML,
        )
        return

    deleted = delete_favorite(user.id, index)
    if deleted:
        await message.reply_text(
            f"🗑️ Deleted favourite <b>#{index}</b>: <b>{escape(deleted['title'])}</b>.",
            parse_mode=ParseMode.HTML,
        )
    else:
        await message.reply_text("⚠️ I couldn't find that favourite. Please run /fav and try again.")


async def playfav_command(update, context):
    """Play one numbered favourite or enqueue all of the user's favourites."""
    user = update.effective_user
    message = update.effective_message
    chat = update.effective_chat
    if not user or not message or not chat:
        return
    query = " ".join(context.args).strip().lower()
    if not query:
        await message.reply_text("💗 <b>Usage</b>\n<code>/playfav all</code> or <code>/playfav 2</code>", parse_mode=ParseMode.HTML)
        return
    favorites = list_favorites(user.id, limit=10)
    if not favorites:
        await message.reply_text("💗 Your favourite songs list is empty. Tap ♡ Favourite on a playing track first.")
        return
    if query == "all":
        selected = favorites[:10]
    elif query.isdigit() and int(query) >= 1:
        index = int(query)
        if index > len(favorites):
            await message.reply_text(f"❌ You have only {len(favorites)} favourite song(s). Use /fav to see their numbers.")
            return
        selected = [favorites[index - 1]]
    else:
        await message.reply_text("💗 Use <code>/playfav all</code> or a song number, e.g. <code>/playfav 2</code>.", parse_mode=ParseMode.HTML)
        return

    requester_name = user.full_name or "Unknown"
    tracks = []
    for item in selected:
        source_url = item.get("source_url") or ""
        if source_url.startswith("hep-library://"):
            # Backward compatibility for favourites saved before Hep was removed.
            fallback_query = " ".join(
                part for part in (item.get("title") or "", item.get("artist") or "") if part and part != "Unknown Artist"
            ).strip()
            source_url = fallback_query or (item.get("title") or "")
        tracks.append(Track(
            query=item.get("title") or source_url,
            title=item.get("title") or "Unknown Track",
            requested_by=user.id,
            requested_name=requester_name,
            source_url=source_url,
            artist=item.get("artist") or "Unknown Artist",
            thumbnail=item.get("thumbnail"),
            duration=item.get("duration"),
            provider="annie",
            isrc=item.get("isrc"),
            album=item.get("album"),
        ))

    status = await message.reply_text("💗 <b>Preparing your favourite song(s)…</b>", parse_mode=ParseMode.HTML)
    try:
        async with player_manager.lock(chat.id):
            state = player_manager.get(chat.id)
            if state.current:
                for track in tracks:
                    player_manager.enqueue(chat.id, track)
                _schedule_preload(chat.id)
                await status.edit_text(
                    f"💗 <b>Added {len(tracks)} favourite song(s) to the queue.</b>\n📋 Waiting: <b>{len(state.queue)}</b>", 
                    parse_mode=ParseMode.HTML,
                )
                return

            first, *remaining = tracks
            try:
                await _start_track(chat.id, first, bot=context.bot)
            except Exception as first_error:
                cleanup_media(first.media_path)
                if not remaining:
                    raise first_error
                # A single unavailable favourite should not prevent the remaining saved songs from playing.
                for track in remaining:
                    player_manager.enqueue(chat.id, track)
                next_track = player_manager.pop_next(chat.id)
                await _start_track(chat.id, next_track, bot=context.bot)
                remaining = []
            for track in remaining:
                player_manager.enqueue(chat.id, track)
            await _send_now_playing(context.bot, chat.id, state, replace_message=status)
            _schedule_preload(chat.id)
    except Exception as exc:
        log.exception("Favourite playback failed")
        await _report_failure(message, status, _friendly_music_error(exc, "Favourite playback"))


async def queue_command(update, context):
    state = player_manager.get(update.effective_chat.id)
    await update.effective_message.reply_text(_queue_text(state), parse_mode=ParseMode.HTML)


async def now_command(update, context):
    state = player_manager.get(update.effective_chat.id)
    if not state.current:
        await update.effective_message.reply_text("🎵 Nothing is playing.")
        return
    # Do not replace or edit the player card. It already contains the live tracker.
    await update.effective_message.reply_text(_now_text(state), parse_mode=ParseMode.HTML)


async def skip_command(update, context):
    if not await _require_music_admin(update, context):
        return
    chat_id = update.effective_chat.id
    monitoring.music_event(f"SKIP REQUESTED · chat_id={chat_id} · user_id={getattr(update.effective_user, 'id', '?')}")
    async with player_manager.lock(chat_id):
        state = player_manager.get(chat_id)
        if not state.current:
            await update.effective_message.reply_text("Nothing is playing.")
            return
        try:
            ok = await _advance(chat_id, context.bot, skipped=True)
            await update.effective_message.reply_text("⏭ <b>Skipped.</b>" if ok else "⏹ <b>Queue finished.</b>", parse_mode=ParseMode.HTML)
        except Exception as exc:
            log.exception("Skip failed")
            await update.effective_message.reply_text(_friendly_music_error(exc, "Skip"), parse_mode=ParseMode.HTML)


async def pause_command(update, context):
    if not await _require_music_admin(update, context):
        return
    chat_id = update.effective_chat.id
    monitoring.music_event(f"PAUSE REQUESTED · chat_id={chat_id} · user_id={getattr(update.effective_user, 'id', '?')}")
    async with player_manager.lock(chat_id):
        state = player_manager.get(chat_id)
        if not state.current:
            await update.effective_message.reply_text("Nothing is playing.")
            return
        try:
            state.paused_position = _position(state)
            await runtime.voice.pause(chat_id)
            state.paused = True
            await _edit_player_keyboard(context.bot, chat_id, state)
        except Exception as exc:
            log.warning("Pause failed in %s: %s", chat_id, exc)
            await update.effective_message.reply_text(_friendly_music_error(exc, "Pause"), parse_mode=ParseMode.HTML)


async def resume_command(update, context):
    if not await _require_music_admin(update, context):
        return
    chat_id = update.effective_chat.id
    monitoring.music_event(f"RESUME REQUESTED · chat_id={chat_id} · user_id={getattr(update.effective_user, 'id', '?')}")
    async with player_manager.lock(chat_id):
        state = player_manager.get(chat_id)
        if not state.current:
            await update.effective_message.reply_text("Nothing is playing.")
            return
        try:
            state.position_offset = state.paused_position
            state.started_at = asyncio.get_running_loop().time()
            await runtime.voice.resume(chat_id)
            state.paused = False
            await _edit_player_keyboard(context.bot, chat_id, state)
        except Exception as exc:
            log.warning("Resume failed in %s: %s", chat_id, exc)
            await update.effective_message.reply_text(_friendly_music_error(exc, "Resume"), parse_mode=ParseMode.HTML)


async def loop_command(update, context):
    """Loop the current track forever or for a specified total play count."""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return
    if not await _require_music_admin(update, context):
        return

    state = player_manager.get(chat.id)
    if not state.current:
        await message.reply_text("🎵 Nothing is playing right now. Start a song first, then use /loop.")
        return

    raw = " ".join(context.args).strip().lower()
    if raw in {"off", "disable", "stop", "0"}:
        state.loop_infinite = False
        state.loop_remaining = 0
        await message.reply_text("🔁 Song loop disabled. The queue will continue normally.")
        return

    if not raw:
        # Bare /loop toggles infinite looping.
        if state.loop_infinite:
            state.loop_infinite = False
            state.loop_remaining = 0
            await message.reply_text("🔁 Infinite loop disabled.")
        else:
            state.loop_infinite = True
            state.loop_remaining = 0
            await message.reply_text(f"🔁 Infinite loop enabled for: <b>{escape(state.current.title)}</b>", parse_mode=ParseMode.HTML)
        return

    if not raw.isdigit() or int(raw) < 1:
        await message.reply_text(
            "Usage: <code>/loop</code> (toggle infinite), <code>/loop 5</code> (play 5 times total), or <code>/loop off</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    total_plays = int(raw)
    if total_plays > 100:
        await message.reply_text("⚠️ Please choose a repeat count from 1 to 100.")
        return
    state.loop_infinite = False
    state.loop_remaining = total_plays - 1
    if total_plays == 1:
        await message.reply_text("🔁 Repeat count set to 1: this song will not repeat.")
    else:
        await message.reply_text(
            f"🔁 <b>{escape(state.current.title)}</b> will play <b>{total_plays} times total</b>, then the queue continues.",
            parse_mode=ParseMode.HTML,
        )


async def stop_command(update, context):
    if not await _require_music_admin(update, context):
        return
    chat_id = update.effective_chat.id
    monitoring.music_event(f"STOP REQUESTED · chat_id={chat_id} · user_id={getattr(update.effective_user, 'id', '?')}")
    async with player_manager.lock(chat_id):
        await _stop(chat_id, context.bot)
    await update.effective_message.reply_text("⏹ <b>Playback stopped.</b>", parse_mode=ParseMode.HTML)


async def autoplay_command(update, context):
    """Toggle smart AutoPlay (similar songs after track ends) for this chat."""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return
    if not await _require_music_admin(update, context):
        return

    arg = " ".join(context.args).strip().lower()
    if arg in {"on", "enable", "1", "yes"}:
        enabled = music_autoplay.set_autoplay(chat.id, True)
    elif arg in {"off", "disable", "0", "no"}:
        enabled = music_autoplay.set_autoplay(chat.id, False)
    elif not arg:
        enabled = music_autoplay.toggle_autoplay(chat.id)
    else:
        await message.reply_text(
            "🔁 <b>AutoPlay Usage</b>\n"
            "• <code>/autoplay</code> — Toggle ON/OFF\n"
            "• <code>/autoplay on</code> — Play similar songs automatically\n"
            "• <code>/autoplay off</code> — Stop when the queue ends",
            parse_mode=ParseMode.HTML,
        )
        return

    await react_random(message, "music")
    status_badge = "🟢 <b>ON</b>" if enabled else "🔴 <b>OFF</b>"
    engine = "Groq AI" if music_autoplay.is_groq_configured() else "YouTube Smart Search"
    max_mins = music_autoplay.MAX_AUTOPLAY_DURATION_SECONDS // 60
    detail = (
        f"Similar single tracks (max {max_mins} min, playlists blocked) via <b>{engine}</b> will play automatically when the queue finishes."
        if enabled
        else "Playback will stop normally when the queue finishes."
    )
    await message.reply_text(
        f"🔁 <b>ᴀᴜᴛᴏᴘʟᴀʏ:</b> {status_badge}\n<i>{detail}</i>",
        parse_mode=ParseMode.HTML,
    )
    state = player_manager.players.get(chat.id)
    if state and state.current:
        await _edit_player_keyboard(context.bot, chat.id, state)


async def callback(update, context):
    call = update.callback_query
    if not call or not call.message:
        return
    data = call.data or ""
    if not data.startswith("music:player:"):
        await call.answer()
        return
    action = data.split(":", 2)[2]
    chat_id = call.message.chat.id
    monitoring.music_event(f"PLAYER CONTROL · action={action} · chat_id={chat_id} · user_id={getattr(call.from_user, 'id', '?')}")

    if action == "noop":
        await call.answer("🎧 Live playback tracker")
        return

    if action in {"pause_resume", "skip", "stop", "rewind", "forward", "autoplay"}:
        if not await _require_callback_admin(call, context):
            return

    if action == "autoplay":
        try:
            enabled = music_autoplay.toggle_autoplay(chat_id)
            await call.answer(
                "🔁 AutoPlay ON — similar songs will follow!"
                if enabled
                else "🔁 AutoPlay OFF",
                show_alert=True,
            )
            state = player_manager.get(chat_id)
            if state.current:
                await _edit_player_keyboard(context.bot, chat_id, state)
        except Exception:
            log.exception("AutoPlay toggle failed")
            await call.answer("Could not update AutoPlay right now.", show_alert=True)
        return

    if action == "favorite":
        user = call.from_user
        state = player_manager.get(chat_id)
        if not user or not state.current:
            await call.answer("No track is currently playing.", show_alert=True)
            return
        try:
            added, position = add_favorite(user.id, state.current)
            if added:
                music_autoplay.schedule_musicapi_event(user.id, state.current.isrc, "like")
                await call.answer(f"💗 Saved to your favourites (#{position})", show_alert=True)
            elif position == -1:
                await call.answer("💗 Favourite limit reached (10 songs). Remove a favourite before adding another.", show_alert=True)
            else:
                await call.answer("💗 This song is already in your favourites.", show_alert=True)
        except Exception:
            log.exception("Could not save favourite track")
            await call.answer("Could not save this favourite right now.", show_alert=True)
        return

    if action == "queue":
        state = player_manager.get(chat_id)
        await call.answer("📋 Queue")
        await context.bot.send_message(chat_id=chat_id, text=_queue_text(state), parse_mode=ParseMode.HTML)
        return

    async with player_manager.lock(chat_id):
        state = player_manager.get(chat_id)
        if action == "pause_resume":
            if not state.current:
                await call.answer("Nothing is playing.", show_alert=True)
                return
            try:
                if state.paused:
                    state.position_offset = state.paused_position
                    state.started_at = asyncio.get_running_loop().time()
                    await runtime.voice.resume(chat_id)
                    state.paused = False
                    await call.answer("▶️ Resumed")
                else:
                    state.paused_position = _position(state)
                    await runtime.voice.pause(chat_id)
                    state.paused = True
                    await call.answer("⏸️ Paused")
                await _edit_player_keyboard(context.bot, chat_id, state)
            except Exception as exc:
                log.warning("Callback pause/resume failed in %s: %s", chat_id, exc)
                await call.answer("Could not update voice chat state.", show_alert=True)
            return

        if action == "skip":
            if not state.current:
                await call.answer("Nothing is playing.", show_alert=True)
                return
            try:
                ok = await _advance(chat_id, context.bot, skipped=True)
                await call.answer("⏭ Skipped" if ok else "⏹ Queue finished")
            except Exception as exc:
                log.exception("Callback skip failed")
                await call.answer("Could not start next track.", show_alert=True)
                try:
                    await context.bot.send_message(chat_id=chat_id, text=_friendly_music_error(exc, "Playback"), parse_mode=ParseMode.HTML)
                except Exception:
                    log.debug("Could not send callback failure explanation", exc_info=True)
            return

        if action == "stop":
            await _stop(chat_id, context.bot)
            await call.answer("⏹ Stopped")
            try:
                await call.message.delete()
            except Exception:
                pass
            return

        if action in {"rewind", "forward"}:
            if not state.current:
                await call.answer("Nothing is playing.", show_alert=True)
                return
            try:
                await _relative_seek(chat_id, -REWIND_SECONDS if action == "rewind" else FORWARD_SECONDS)
                await call.answer("⏪ 10 seconds" if action == "rewind" else "⏩ 10 seconds")
                await _edit_player_keyboard(context.bot, chat_id, state)
            except Exception:
                log.exception("Relative seek failed")
                await call.answer("Seek failed.", show_alert=True)
            return

        if action == "now":
            await call.answer("🎧 Player is already showing the current track")
            return

    await call.answer()


def get_handlers():
    return [
        CommandHandler("musicconnection", musicconnection_command),
        CommandHandler("play", play_command),
        CommandHandler("audio", audio_command),
        CommandHandler("video", video_command),
        CommandHandler("vplay", vplay_command),
        CommandHandler("fav", fav_command),
        CommandHandler("delfav", delfav_command),
        CommandHandler("playfav", playfav_command),
        CommandHandler("queue", queue_command),
        CommandHandler("now", now_command),
        CommandHandler("skip", skip_command),
        CommandHandler("pause", pause_command),
        CommandHandler("resume", resume_command),
        CommandHandler("loop", loop_command),
        CommandHandler("autoplay", autoplay_command),
        CommandHandler("stop", stop_command),
        CallbackQueryHandler(callback, pattern=r"^music:"),
    ]


async def on_stream_end(chat_id: int, bot):
    monitoring.music_event(f"MEDIA ENDED · chat_id={chat_id}")
    async with player_manager.lock(chat_id):
        state = player_manager.get(chat_id)
        now = asyncio.get_running_loop().time()
        if state.transition or now < state.ignore_stream_end_until or not state.current:
            return
        try:
            # Repeat the same current media without deleting/re-downloading it.
            should_repeat = state.loop_infinite or state.loop_remaining > 0
            if should_repeat:
                track = state.current
                if not track or not track.media_path or not os.path.exists(track.media_path):
                    raise RuntimeError("Current track media is unavailable for looping")
                state.transition = True
                state.ignore_stream_end_until = asyncio.get_running_loop().time() + 5.0
                try:
                    if track.media_type == "video":
                        await runtime.voice.play_video(chat_id, track.media_path)
                    else:
                        await runtime.voice.play(chat_id, track.media_path)
                    if not state.loop_infinite:
                        state.loop_remaining = max(0, state.loop_remaining - 1)
                    state.position_offset = 0.0
                    state.paused_position = 0.0
                    state.started_at = asyncio.get_running_loop().time()
                    state.paused = False
                    await _send_now_playing(bot, chat_id, state, reuse_card=True)
                    _schedule_preload(chat_id)
                    monitoring.music_event(f"TRACK LOOPED · chat_id={chat_id} · title={track.title!r} · remaining={state.loop_remaining} · infinite={state.loop_infinite}")
                finally:
                    state.transition = False
                return
            await _advance(chat_id, bot, skipped=False)
        except Exception as exc:
            log.exception("Failed to auto-play next track in chat %s", chat_id)
            old_path = state.playback_path
            await _cleanup_idle_vc(chat_id, state, old_path=old_path)
            try:
                await bot.send_message(chat_id=chat_id, text=_friendly_music_error(exc, "Playback"), parse_mode=ParseMode.HTML)
            except Exception:
                log.debug("Could not send auto-next failure explanation", exc_info=True)


async def on_chat_update(chat_id: int, status, bot):
    """Clean up playback state when assistant is kicked/left or VC is closed."""
    monitoring.music_event(f"CHAT UPDATE · cleanup triggered · chat_id={chat_id} · status={status}")
    hard_flags = (
        ChatUpdate.Status.KICKED
        | ChatUpdate.Status.LEFT_GROUP
        | ChatUpdate.Status.CLOSED_VOICE_CHAT
    )
    async with player_manager.lock(chat_id):
        state = player_manager.players.get(chat_id)
        if state is None:
            return
        # Delayed BUSY_CALL/DISCARDED_CALL/LEFT_CALL events from a previous call
        # must not kill a brand-new playback session currently starting up.
        now = asyncio.get_running_loop().time()
        if not (status & hard_flags) and (state.transition or now < state.ignore_stream_end_until):
            log.debug("Ignoring transient ChatUpdate (%s) during transition in %s", status, chat_id)
            return
        await _stop(chat_id, bot)

import asyncio
import logging
import os
import tempfile
import time
from pathlib import Path

from pyrogram import Client
from pytgcalls import PyTgCalls
from pytgcalls.exceptions import (
    CallBusy,
    CallDiscarded,
    NoActiveGroupCall,
    NoAudioSourceFound,
    NoVideoSourceFound,
    NotInCallError,
    TimedOutAnswer,
)
from pytgcalls.types import AudioQuality, ChatUpdate, MediaStream, StreamEnded, VideoQuality

try:
    from ntgcalls import TelegramServerError
except Exception:  # pragma: no cover - optional internal import
    class TelegramServerError(Exception):
        pass

from core.ram_manager import (
    FFMPEG_THREADS,
    FFMPEG_VIDEO_TIMEOUT,
    MEDIA_SEM,
    ensure_headroom_async,
    release_after_media,
)

log = logging.getLogger(__name__)

MIN_VALID_MEDIA_BYTES = 1024
STREAM_END_DEBOUNCE_SECONDS = 1.5


class VoiceChat:
    def __init__(self, api_id: int, api_hash: str, session_string: str):
        if not api_id or not api_hash:
            raise RuntimeError("API_ID/API_HASH are not configured")
        if not session_string:
            raise RuntimeError(
                "SESSION_STRING is empty. A Pyrogram user session is required."
            )

        # Match VishalMusic's low-memory container setup: keep MTProto session
        # in memory (no ephemeral .session SQLite writes) and avoid FloodWait churn.
        self.client = Client(
            "muichiro_music_vc",
            api_id=api_id,
            api_hash=api_hash,
            session_string=session_string,
            in_memory=True,
            sleep_threshold=60,
        )
        self.calls = PyTgCalls(self.client)
        self.on_ended = None
        self.on_chat_update = None
        self._handlers_registered = False
        self.started = False
        self._dialogs_warmed = False
        self._join_locks: dict[int, asyncio.Lock] = {}
        self._last_stream_end: dict[int, float] = {}

    async def start(self):
        if self.started:
            return

        await self.client.start()
        me = await self.client.get_me()
        log.info(
            "Music VC assistant connected: @%s (%s)",
            me.username or "no_username",
            me.id,
        )

        # PyTgCalls ultimately asks Pyrogram to resolve the group ID.  On a
        # fresh Render restart, Pyrogram's local peer cache can be empty even
        # though the assistant is already a member of the group.  Loading the
        # dialogs once repopulates that cache and prevents:
        #   ValueError: Peer id invalid: -100...
        await self._warm_dialog_cache()

        await self.calls.start()
        self.started = True

    async def _warm_dialog_cache(self, target_chat_id: int | None = None):
        if self._dialogs_warmed and target_chat_id is None:
            return

        found = target_chat_id is None
        try:
            async for dialog in self.client.get_dialogs():
                if target_chat_id is not None and dialog.chat:
                    if dialog.chat.id == target_chat_id:
                        found = True
                        break
        except Exception as exc:
            log.warning("Could not warm Pyrogram peer cache: %s", exc)
            if target_chat_id is None:
                return

        if target_chat_id is None:
            self._dialogs_warmed = True
        elif found:
            log.debug("Pyrogram peer cache contains chat %s", target_chat_id)

    async def _ensure_peer_cached(self, chat_id: int):
        # Fast path: if Pyrogram already knows this peer, nothing else is
        # needed.  Do not expose resolve_peer() to the caller or swallow a
        # bad peer ID; PyTgCalls will perform the final resolution itself.
        try:
            await self.client.resolve_peer(chat_id)
            return
        except (KeyError, ValueError):
            pass

        # Fresh sessions commonly need this after a Render restart.
        await self._warm_dialog_cache(chat_id)

        try:
            await self.client.resolve_peer(chat_id)
        except (KeyError, ValueError) as exc:
            raise RuntimeError(
                "The music assistant cannot resolve this group. "
                "Make sure the assistant account is a member of the group "
                "and has access to its voice chat, then try /play again."
            ) from exc

    async def ensure_joined(self, chat_id: int, invite_link: str):
        """Ensure the assistant is a verified member and the group peer is cached.

        Caller should generate a short-lived invite link. Per-chat locking avoids
        concurrent requests racing to join the same group.
        """
        if not invite_link:
            raise RuntimeError("No invite link was provided for the assistant")

        lock = self._join_locks.setdefault(int(chat_id), asyncio.Lock())
        async with lock:
            if not self.started:
                raise RuntimeError("Music assistant client is not started")

            # Membership check can fail transiently while Telegram is warming up.
            for check_attempt in range(2):
                try:
                    member = await self.client.get_chat_member(chat_id, "me")
                    status = str(getattr(member, "status", "")).lower()
                    if status not in {"left", "kicked", "banned"}:
                        await self._ensure_peer_cached(chat_id)
                        return False
                    break
                except Exception as exc:
                    log.warning("Assistant membership check %s/2 failed for %s: %s", check_attempt + 1, chat_id, exc)
                    if check_attempt == 0:
                        await asyncio.sleep(0.6)

            log.info("Assistant joining group %s with a temporary invite", chat_id)
            last_error = None
            for attempt in range(3):
                try:
                    await self.client.join_chat(invite_link)
                    # Telegram may take a moment before membership/dialog state is visible.
                    for verify_attempt in range(3):
                        try:
                            member = await self.client.get_chat_member(chat_id, "me")
                            status = str(getattr(member, "status", "")).lower()
                            if status not in {"left", "kicked", "banned"}:
                                await self._warm_dialog_cache(chat_id)
                                await self._ensure_peer_cached(chat_id)
                                log.info("Assistant membership verified for %s", chat_id)
                                return True
                        except Exception as verify_exc:
                            log.debug("Membership verification %s/3 for %s: %s", verify_attempt + 1, chat_id, verify_exc)
                        await asyncio.sleep(0.4 * (verify_attempt + 1))
                    # Membership verification may be temporarily unavailable; peer resolution
                    # is a secondary signal, but do not claim a verified join without it.
                    await self._warm_dialog_cache(chat_id)
                    await self._ensure_peer_cached(chat_id)
                    log.warning("Assistant peer cached for %s; membership status could not be confirmed", chat_id)
                    return True
                except Exception as exc:
                    last_error = exc
                    message = str(exc).lower()
                    # These errors need human action; retrying cannot fix them.
                    permanent = any(term in message for term in (
                        "invite_hash_expired", "invite_hash_invalid", "user_banned_in_channel",
                        "user_not_participant", "chat_admin_required", "not enough rights",
                        "user already participant", "peer_id_invalid"
                    ))
                    if "already participant" in message or "user_already_participant" in message:
                        try:
                            await self._warm_dialog_cache(chat_id)
                            await self._ensure_peer_cached(chat_id)
                            return False
                        except Exception:
                            pass
                    if permanent or attempt == 2:
                        break
                    await asyncio.sleep(0.5 * (2 ** attempt))

            raise RuntimeError(
                "Assistant join failed after retries. Check that the invite is fresh, "
                "the assistant is not banned, and the group permits it to join. "
                f"Last error: {type(last_error).__name__}: {last_error}"
            ) from last_error

    @staticmethod
    def _validate_media_file(path: str, label: str = "media") -> str:
        if not path or not os.path.isfile(path):
            raise ValueError(f"Prepared {label} file is missing")
        try:
            size = os.path.getsize(path)
        except OSError as exc:
            raise ValueError(f"Prepared {label} file is unreadable") from exc
        if size < MIN_VALID_MEDIA_BYTES:
            raise ValueError(f"Prepared {label} file is empty or corrupted ({size} bytes)")
        return str(Path(path).resolve())

    async def _safe_play(self, chat_id: int, stream: MediaStream) -> None:
        """Call PyTgCalls.play with peer-cache refresh and transient-call recovery."""
        await self._ensure_peer_cached(chat_id)
        last_exc: BaseException | None = None
        for attempt in range(2):
            try:
                await self.calls.play(chat_id, stream)
                return
            except NoActiveGroupCall as exc:
                raise RuntimeError(
                    "No active voice chat found in this group. Start a voice chat first, then try /play again."
                ) from exc
            except (NoAudioSourceFound, NoVideoSourceFound) as exc:
                raise RuntimeError(
                    "The downloaded media file has no playable stream. Please try another track."
                ) from exc
            except (CallBusy, CallDiscarded, TelegramServerError, TimedOutAnswer, ConnectionError, OSError) as exc:
                last_exc = exc
                if attempt == 1:
                    break
                log.warning(
                    "Transient VC playback error in %s (%s: %s); resetting call and retrying once",
                    chat_id, type(exc).__name__, exc,
                )
                try:
                    await self.calls.leave_call(chat_id)
                except Exception:
                    pass
                await asyncio.sleep(0.5)
                try:
                    await self._ensure_peer_cached(chat_id)
                except Exception:
                    pass
            except (KeyError, ValueError) as exc:
                last_exc = exc
                msg = str(exc).lower()
                if attempt == 0 and ("peer" in msg or "chat" in msg):
                    log.warning("Peer resolution error in %s; refreshing dialog cache and retrying", chat_id)
                    await self._warm_dialog_cache(chat_id)
                    await asyncio.sleep(0.3)
                    continue
                raise
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                if attempt == 0 and any(tok in msg for tok in ("peer_id_invalid", "groupcall_invalid", "call_already", "connection", "timeout", "transport")):
                    log.warning("Recoverable VC error in %s (%s: %s); retrying once", chat_id, type(exc).__name__, exc)
                    try:
                        await self.calls.leave_call(chat_id)
                    except Exception:
                        pass
                    await asyncio.sleep(0.5)
                    try:
                        await self._warm_dialog_cache(chat_id)
                    except Exception:
                        pass
                    continue
                raise
        raise RuntimeError(
            f"Voice chat playback failed after retry ({type(last_exc).__name__}: {last_exc})"
        ) from last_exc

    async def play(self, chat_id: int, path: str):
        if not self.started:
            raise RuntimeError("Music voice layer is not started")
        resolved_path = self._validate_media_file(path, label="audio")

        stream = MediaStream(
            resolved_path,
            AudioQuality.HIGH,
            video_flags=MediaStream.Flags.IGNORE,
        )
        await self._safe_play(chat_id, stream)

    async def prepare_video_for_vc(self, path: str) -> str:
        """Normalize a video for reliable 480p group-call playback.

        This is deliberately used only by queued VC video playback. It leaves
        ordinary audio tracks and the /video file-download command untouched.
        Both streams are rebased to timestamp zero and the audio is resampled
        with async compensation to reduce start-time skew.
        """
        if not path or not os.path.isfile(path):
            raise ValueError("Prepared video file is missing")

        await ensure_headroom_async("vc_video_transcode")
        fd, output = tempfile.mkstemp(prefix="muichiro_vc_video_", suffix=".mp4")
        os.close(fd)
        command = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-threads", str(FFMPEG_THREADS),
            "-fflags", "+genpts", "-i", str(Path(path).resolve()),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-vf",
            "fps=25,scale=854:480:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,setpts=PTS-STARTPTS",
            "-af", "aresample=async=1:first_pts=0,asetpts=PTS-STARTPTS",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "27",
            "-profile:v", "baseline", "-level", "3.0", "-pix_fmt", "yuv420p",
            "-r", "25", "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2",
            "-max_muxing_queue_size", "256", "-avoid_negative_ts", "make_zero",
            "-movflags", "+faststart", output,
        ]
        try:
            async with MEDIA_SEM:
                proc = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    _, stderr = await asyncio.wait_for(
                        proc.communicate(),
                        timeout=FFMPEG_VIDEO_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.communicate()
                    raise RuntimeError("Video preparation timed out")
                if proc.returncode != 0 or not os.path.isfile(output) or os.path.getsize(output) < 1024:
                    detail = stderr.decode(errors="ignore").strip() if stderr else ""
                    raise RuntimeError(detail or "FFmpeg could not prepare this video for VC")
                return output
        except Exception:
            try:
                os.remove(output)
            except OSError:
                pass
            raise
        finally:
            release_after_media("vc_video_transcode")

    async def play_video(self, chat_id: int, path: str):
        """Cast a normalized MP4 with a 480p video profile into a group call."""
        if not self.started:
            raise RuntimeError("Music voice layer is not started")
        resolved_path = self._validate_media_file(path, label="video")
        stream = MediaStream(
            resolved_path,
            AudioQuality.HIGH,
            VideoQuality.SD_480p,
        )
        await self._safe_play(chat_id, stream)

    async def pause(self, chat_id: int):
        try:
            await self.calls.pause(chat_id)
        except (NotInCallError, NoActiveGroupCall) as exc:
            raise RuntimeError("No active voice chat playback to pause.") from exc

    async def resume(self, chat_id: int):
        try:
            await self.calls.resume(chat_id)
        except (NotInCallError, NoActiveGroupCall) as exc:
            raise RuntimeError("No active voice chat playback to resume.") from exc

    async def leave(self, chat_id: int):
        try:
            await self.calls.leave_call(chat_id)
        except (NotInCallError, NoActiveGroupCall):
            pass
        except Exception as exc:
            log.warning("Music VC leave failed for %s: %s", chat_id, exc)

    def release_chat(self, chat_id: int) -> None:
        """Drop per-chat join lock and debounce marker once a chat is idle."""
        cid = int(chat_id)
        self._last_stream_end.pop(cid, None)
        lock = self._join_locks.get(cid)
        if lock is not None and not lock.locked():
            self._join_locks.pop(cid, None)

    def _register_unified_handler(self):
        if self._handlers_registered:
            return
        self._handlers_registered = True

        # Mirror VishalMusic's ChatUpdate handling so kicked/left/closed VC
        # states do not leak PlayerState, tracker tasks, or temp files forever.
        # Guard LEFT_CALL via getattr because py-tgcalls 2.2.0 does not define it.
        critical_flags = (
            ChatUpdate.Status.KICKED
            | ChatUpdate.Status.LEFT_GROUP
            | ChatUpdate.Status.CLOSED_VOICE_CHAT
            | ChatUpdate.Status.DISCARDED_CALL
            | ChatUpdate.Status.BUSY_CALL
        )
        left_call_flag = getattr(ChatUpdate.Status, "LEFT_CALL", None)
        if left_call_flag is not None:
            critical_flags |= left_call_flag

        @self.calls.on_update()
        async def _on_update(_, update):
            try:
                if isinstance(update, StreamEnded):
                    if not self.on_ended:
                        return
                    cid = int(update.chat_id)
                    now = time.monotonic()
                    last_end = self._last_stream_end.get(cid, 0.0)
                    # PyTgCalls can emit AUDIO and VIDEO StreamEnded back-to-back
                    # for the same track; debounce prevents double-skipping.
                    if (now - last_end) < STREAM_END_DEBOUNCE_SECONDS:
                        log.debug("Ignoring duplicate StreamEnded in chat %s", cid)
                        return
                    self._last_stream_end[cid] = now
                    await self.on_ended(update.chat_id)
                elif isinstance(update, ChatUpdate):
                    if (update.status & critical_flags) and self.on_chat_update:
                        await self.on_chat_update(update.chat_id, update.status)
            except Exception as exc:
                log.exception("VoiceChat update handler error: %s", exc)

    def register_stream_end(self, callback):
        self.on_ended = callback
        self._register_unified_handler()

    def register_chat_update(self, callback):
        self.on_chat_update = callback
        self._register_unified_handler()

    async def stop(self):
        for chat_id in list(self._active_chat_ids()):
            await self.leave(chat_id)

        try:
            stop_calls = getattr(self.calls, "stop", None)
            if callable(stop_calls):
                await stop_calls()
        except Exception:
            pass

        try:
            await self.client.stop()
        except Exception:
            pass

        self._join_locks.clear()
        self._last_stream_end.clear()
        self.started = False
        self._dialogs_warmed = False

    def _active_chat_ids(self):
        try:
            from .manager import player_manager
            return player_manager.active_chats()
        except Exception:
            return []

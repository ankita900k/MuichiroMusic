"""Shared external API clients (Groq AI client and Pyrogram assistant)."""

from groq import AsyncGroq
from pyrogram import Client

from core.config import API_HASH, API_ID, GROQ_API_KEY, SESSION_STRING

# Share one async Groq client & HTTP connection pool to save RAM and sockets.
# Keep the three existing aliases so all handlers remain backward-compatible.
_shared_groq_client = AsyncGroq(api_key=GROQ_API_KEY)
groq_chat_client = _shared_groq_client  # chat
groq_client = _shared_groq_client  # solve
groq_translate_client = _shared_groq_client  # translate

_pyrogram_client: Client | None = None


def get_pyrogram_client() -> Client:
    """Return the active Pyrogram assistant client without duplicating sessions.

    Running two Pyrogram clients with the same SESSION_STRING risks
    AUTH_KEY_DUPLICATED errors and doubles MTProto RAM usage on Render's
    512 MB free tier. Reuse the music voice-chat client whenever it exists.
    """
    global _pyrogram_client

    try:
        from music import runtime as music_runtime

        voice = getattr(music_runtime, "voice", None)
        voice_client = getattr(voice, "client", None)
        if voice_client is not None:
            return voice_client
    except Exception:
        pass

    if _pyrogram_client is None:
        if not API_ID or not API_HASH or not SESSION_STRING:
            raise RuntimeError(
                "API_ID, API_HASH, and SESSION_STRING must be configured."
            )
        _pyrogram_client = Client(
            "muichiro_assistant",
            api_id=int(API_ID),
            api_hash=API_HASH,
            session_string=SESSION_STRING,
            in_memory=True,
            sleep_threshold=60,
        )
    return _pyrogram_client


async def close_shared_clients() -> None:
    """Close shared async client resources during graceful shutdown."""
    global _pyrogram_client
    try:
        await _shared_groq_client.close()
    except Exception:
        pass
    if _pyrogram_client is not None:
        try:
            if getattr(_pyrogram_client, "is_connected", False):
                await _pyrogram_client.stop()
        except Exception:
            pass
        finally:
            _pyrogram_client = None

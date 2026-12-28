"""Persistent global music provider selection with a small TTL cache."""
import time
from core.database import db, cursor

VALID_PROVIDERS = {"annie"}
DEFAULT_PROVIDER = "annie"
_CACHE_TTL_SECONDS = 30.0
_cached_provider: str | None = None
_cached_until: float = 0.0


def get_music_provider() -> str:
    global _cached_provider, _cached_until
    now = time.monotonic()
    if _cached_provider is not None and now < _cached_until:
        return _cached_provider
    try:
        cursor.execute("SELECT provider FROM music_provider_settings WHERE id = 1")
        row = cursor.fetchone()
        value = (row[0] if row else DEFAULT_PROVIDER) or DEFAULT_PROVIDER
    except Exception:
        value = DEFAULT_PROVIDER
    value = value.lower().strip()
    if value not in VALID_PROVIDERS:
        value = DEFAULT_PROVIDER
    _cached_provider = value
    _cached_until = now + _CACHE_TTL_SECONDS
    return value


def set_music_provider(provider: str) -> None:
    global _cached_provider, _cached_until
    provider = provider.lower().strip()
    if provider not in VALID_PROVIDERS:
        raise ValueError("Provider must be 'annie'")
    cursor.execute(
        """
        INSERT INTO music_provider_settings (id, provider, updated_at)
        VALUES (1, %s, CURRENT_TIMESTAMP)
        ON CONFLICT (id) DO UPDATE
        SET provider = EXCLUDED.provider, updated_at = CURRENT_TIMESTAMP
        """,
        (provider,),
    )
    db.commit()
    _cached_provider = provider
    _cached_until = time.monotonic() + _CACHE_TTL_SECONDS

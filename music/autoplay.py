"""Smart AutoPlay engine for Muichiro Music.

Ported from VishalMusic's utils/stream/autoplay.py with bounded in-memory
history, PostgreSQL persistence (chat_autoplay_settings), and zero extra
dependencies (uses stdlib unicodedata + existing YouTube Data API / yt-dlp).
"""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import html
import json
import logging
import os
import random
import re
import time
import unicodedata
from typing import Any

import aiohttp

from core.owner_settings import get_setting
from core.ram_manager import BoundedTTLCache, YTDLP_TIMEOUT

log = logging.getLogger("muichiro.autoplay")

_CACHE_TTL_SECONDS = 30.0
_status_cache: dict[int, tuple[float, bool]] = {}
_search_cache = BoundedTTLCache(max_size=64, ttl_seconds=600)

_ISRC_RE = re.compile(r"^[A-Z0-9]{12}$")
_MUSICAPI_EVENTS = {"play", "skip", "complete", "like", "dislike"}

# Bounded per-chat history (keeps RAM minimal on Render's 512 MB free tier).
_RECENT_IDS: dict[int, deque[str]] = {}
_RECENT_ISRCS: dict[int, deque[str]] = {}
_SKIPPED_ISRCS: dict[int, deque[str]] = {}
_RECENT_TITLES: dict[int, deque[str]] = {}
_SKIPPED_TITLES: dict[int, deque[str]] = {}
_RECENT_ARTISTS: dict[int, deque[str]] = {}
_GROQ_SUGGESTION_QUEUES: dict[int, deque[dict[str, Any]]] = {}
_GROQ_QUEUE_MAX_CHATS = 32
_MAX_RECENT_SONGS = 30
_MAX_RECENT_ISRCS = 50
_MAX_RECENT_ARTISTS = 10
_GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
_GROQ_FALLBACK_MODELS = (
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
)
_GROQ_MODEL_COOLDOWNS: dict[str, float] = {}
_GROQ_COOLDOWN_SECONDS = 120.0
_MAX_GROQ_VERIFY_ATTEMPTS = 4

# Hard duration boundaries for AutoPlay (max = 15 minutes strictly enforced).
MAX_AUTOPLAY_DURATION_SECONDS = 15 * 60  # 900 seconds (15 minutes)
MIN_AUTOPLAY_DURATION_SECONDS = 60       # 60 seconds (skip shorts/teasers)

_EPISODE_RE = re.compile(r"(?:ep(?:isode)?\s*\d+|s\d+e\d+|season\s+\d+)", re.IGNORECASE)
_NOISE_RE = re.compile(
    r"\b(official|video|music|audio|lyrics|lyrical|lyric|full|hd|hq|4k|song|new|latest|visualizer|teaser|promo)\b",
    re.IGNORECASE,
)
_BAD_WORDS = (
    "slowed", "reverb", "8d", "lofi", "lo-fi", "live", "mix", "dj remix",
    "bass boosted", "cover", "karaoke", "instrumental", "sped up", "reaction",
)
_BLOCKED_LONG_TERMS = (
    "playlist", "jukebox", "juke box", "nonstop", "non-stop", "non stop",
    "compilation", "megamix", "mega mix", "medley", "mashup", "full album",
    "all songs", "back to back", "back-to-back", "audio jukebox", "video jukebox",
    "party mix", "dj mix", "continuous mix", "extended mix", "mixtape",
    "full concert", "live concert", "live set", "dj set", "podcast", "interview",
    "full soundtrack", "full ost", "ost full", "full movie", "movie songs",
    "superhit songs", "evergreen hits", "hits of", "best of", "songs collection",
    "sad songs collection", "love songs collection", "romantic collection",
    "looped", "hour loop", "1 hour", "2 hour", "3 hour", "hours", "ghanta",
    "audiobook", "lecture", "webinar", "stream archive", "full show",
)
_BLOCKED_LONG_RE = re.compile(
    r"(?:"
    r"\b\d+\s*(?:hours?|hrs?|ghante?|ghanta)\b"
    r"|\b\d+\s*h\s*(?:mix|loop|playlist|jukebox|songs|music|non\s*-?\s*stop)\b"
    r"|\b(?:1[6-9]|[2-9]\d|\d{3,})\s*(?:mins?|minutes?)\b"
    r"|\b\d{1,2}:\d{2}:\d{2}\b"
    r"|\b(?:1[6-9]|[2-9]\d|\d{3,}):[0-5]\d\b"
    r"|\btop\s+(?:1[0-9]|[2-9]\d|\d{3,})\b"
    r"|\bbest\s+of\s+(?:19|20)\d{2}\b"
    r"|\b\d{2,}\s+(?:non\s*-?\s*stop|hit|best|romantic|sad|party)\s+songs\b"
    r"|\b(?:songs?|hits?)\s+collection\b"
    r"|\bfull\s+(?:album|jukebox|playlist|concert|movie|soundtrack|ost|set)\b"
    r")",
    re.IGNORECASE,
)
_PLAYLIST_URL_RE = re.compile(
    r"(?:/playlist\b|[?&]list=(?:PL|RD|OLAK|UU|LL|FL|WL)[A-Za-z0-9_-]*)",
    re.IGNORECASE,
)
_ISO_DURATION_RE = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")
_DEVOTIONAL_WORDS = (
    "bhajan", "aarti", "mantra", "chalisa", "bhakti", "devotional",
    "kirtan", "stotra", "stuti", "vandana", "pooja", "puja",
    "jai shri", "jai ram", "jai hanuman", "jai ganesh", "jai durga",
)


def is_playlist_url(url: str | None) -> bool:
    """Return True if a URL points to a playlist, radio mix, or album queue."""
    if not url:
        return False
    return bool(_PLAYLIST_URL_RE.search(str(url)))


def is_duration_allowed(duration: int | float | None, *, require_known: bool = False) -> bool:
    """Enforce the AutoPlay duration limit (1 min <= duration <= 15 min)."""
    if duration is None:
        return not require_known
    try:
        secs = int(duration)
    except (TypeError, ValueError):
        return not require_known
    if secs <= 0:
        return not require_known
    return MIN_AUTOPLAY_DURATION_SECONDS <= secs <= MAX_AUTOPLAY_DURATION_SECONDS


def is_blocked_autoplay_query(
    title: str | None,
    channel: str = "",
    duration: int | float | None = None,
    url: str | None = None,
) -> bool:
    """Block playlists, jukeboxes, compilations, long queries, and tracks > 15 min."""
    if is_playlist_url(url):
        return True
    if not is_duration_allowed(duration, require_known=False):
        return True
    combined = f"{title or ''} {channel or ''}".lower()
    if not combined.strip():
        return False
    if any(term in combined for term in _BLOCKED_LONG_TERMS):
        return True
    if _BLOCKED_LONG_RE.search(combined):
        return True
    return False


def sanitize_seed_title(title: str | None) -> str:
    """Strip playlist/jukebox/hour noise from a seed track title before prompting AI."""
    if not title:
        return ""
    cleaned = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", " ", str(title))
    cleaned = _BLOCKED_LONG_RE.sub(" ", cleaned)
    for term in _BLOCKED_LONG_TERMS:
        cleaned = re.sub(re.escape(term), " ", cleaned, flags=re.IGNORECASE)
    cleaned = _NOISE_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" -|—:,.")


def _parse_iso8601_duration(value: str | None) -> int:
    if not value:
        return 0
    match = _ISO_DURATION_RE.fullmatch(str(value).strip())
    if not match:
        return 0
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds

SIMILAR_ARTISTS: dict[str, list[str]] = {
    "arijit singh": ["jubin nautiyal", "atif aslam", "armaan malik", "shreya ghoshal", "darshan raval"],
    "jubin nautiyal": ["arijit singh", "armaan malik", "darshan raval", "vishal mishra"],
    "atif aslam": ["arijit singh", "jubin nautiyal", "rahat fateh ali", "falak shabir"],
    "shreya ghoshal": ["arijit singh", "alka yagnik", "sunidhi chauhan", "neha kakkar"],
    "sidhu moosewala": ["karan aujla", "shubh", "ap dhillon", "diljit dosanjh", "ammy virk"],
    "diljit dosanjh": ["sidhu moosewala", "karan aujla", "ammy virk", "guru randhawa"],
    "karan aujla": ["sidhu moosewala", "ap dhillon", "shubh", "diljit dosanjh"],
    "ap dhillon": ["karan aujla", "shubh", "gurinder gill", "diljit dosanjh"],
    "badshah": ["yo yo honey singh", "guru randhawa", "neha kakkar"],
    "yo yo honey singh": ["badshah", "guru randhawa", "raftaar"],
    "armaan malik": ["arijit singh", "jubin nautiyal", "darshan raval"],
    "anirudh ravichander": ["ar rahman", "yuvan shankar raja", "sid sriram"],
    "the weeknd": ["bruno mars", "drake", "post malone", "dua lipa"],
    "taylor swift": ["olivia rodrigo", "selena gomez", "dua lipa", "ed sheeran"],
    "ed sheeran": ["shawn mendes", "charlie puth", "justin bieber", "bruno mars"],
    "billie eilish": ["lana del rey", "lorde", "olivia rodrigo", "halsey"],
}

ARTIST_LANG: dict[str, tuple[str, ...]] = {
    "hindi": (
        "arijit singh", "jubin nautiyal", "atif aslam", "shreya ghoshal",
        "sonu nigam", "alka yagnik", "udit narayan", "kumar sanu",
        "lata mangeshkar", "kishore kumar", "mohammad rafi", "neha kakkar",
        "armaan malik", "darshan raval", "vishal mishra", "mohit chauhan",
        "kk", "shaan", "pritam", "amit trivedi",
    ),
    "punjabi": (
        "sidhu moosewala", "diljit dosanjh", "karan aujla", "ap dhillon",
        "ammy virk", "gurinder gill", "shubh", "guru randhawa",
        "badshah", "yo yo honey singh", "b praak", "jaani", "hardy sandhu",
    ),
    "bhojpuri": ("pawan singh", "khesari lal yadav", "pramod premi", "ritesh pandey"),
    "haryanvi": ("khasa aala chahar", "masoom sharma", "renuka panwar", "raj mawar"),
    "tamil": ("anirudh ravichander", "sid sriram", "dhanush", "g v prakash"),
    "telugu": ("devi sri prasad", "ss thaman", "chinmayi"),
    "english": (
        "ed sheeran", "taylor swift", "justin bieber", "the weeknd",
        "drake", "eminem", "billie eilish", "ariana grande", "dua lipa",
    ),
}

LANG_KEYWORDS: dict[str, tuple[str, ...]] = {
    "bhojpuri": ("bhojpuri", "pawan singh", "khesari"),
    "haryanvi": ("haryanvi", "mewati", "khasa aala chahar", "masoom sharma"),
    "gujarati": ("gujarati", "garba", "gujju"),
    "tamil": ("tamil", "kollywood"),
    "telugu": ("telugu", "tollywood"),
    "bengali": ("bengali", "bangla"),
    "marathi": ("marathi",),
    "punjabi": ("punjabi", "jatt", "pind"),
    "hindi": ("hindi", "bollywood"),
    "english": ("english song", "english version"),
}

INCOMPATIBLE_LANGS: dict[str, set[str]] = {
    "hindi": {"bhojpuri", "haryanvi", "gujarati", "tamil", "telugu", "bengali", "marathi"},
    "punjabi": {"bhojpuri", "haryanvi", "tamil", "telugu", "bengali"},
    "tamil": {"hindi", "punjabi", "bhojpuri", "haryanvi", "telugu", "bengali"},
    "telugu": {"hindi", "punjabi", "bhojpuri", "haryanvi", "tamil", "bengali"},
}

MOOD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "sad": ("sad", "broken", "heart", "bewafa", "alone", "cry", "dard", "tanha"),
    "love": ("love", "romantic", "ishq", "pyaar", "pyar", "mohabbat"),
    "party": ("party", "dj", "dance", "club", "bhangra"),
    "wedding": ("wedding", "shaadi", "marriage", "dulhan", "mehendi", "sangeet"),
    "devotional": ("devotional", "bhajan", "aarti", "mantra", "chalisa", "bhakti"),
    "oldschool": ("90s", "80s", "kishore", "lata", "rafi", "retro", "classic"),
    "sufi": ("sufi", "qawwali", "nusrat", "kalam"),
}


# ── DB persistence helpers ──────────────────────────────────────────────────

def is_autoplay_on(chat_id: int) -> bool:
    """Check if autoplay is enabled for a chat (falls back to owner default)."""
    now = time.monotonic()
    cached = _status_cache.get(chat_id)
    if cached is not None and now < cached[0]:
        return cached[1]

    default = get_setting("autoplay_default", False)
    enabled = default
    try:
        from core.database import cursor

        cursor.execute(
            "SELECT enabled FROM chat_autoplay_settings WHERE chat_id = %s",
            (int(chat_id),),
        )
        row = cursor.fetchone()
        if row is not None:
            enabled = bool(row[0])
    except Exception as exc:
        log.debug("Autoplay status lookup failed for %s: %s", chat_id, type(exc).__name__)

    _status_cache[chat_id] = (now + _CACHE_TTL_SECONDS, enabled)
    return enabled


def set_autoplay(chat_id: int, enabled: bool) -> bool:
    """Persist per-chat autoplay preference in PostgreSQL."""
    clean = bool(enabled)
    from core.database import cursor, db

    try:
        cursor.execute(
            """
            INSERT INTO chat_autoplay_settings (chat_id, enabled, updated_at)
            VALUES (%s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (chat_id) DO UPDATE
            SET enabled = EXCLUDED.enabled, updated_at = CURRENT_TIMESTAMP
            """,
            (int(chat_id), clean),
        )
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        raise

    _status_cache[int(chat_id)] = (time.monotonic() + _CACHE_TTL_SECONDS, clean)
    return clean


def toggle_autoplay(chat_id: int) -> bool:
    """Toggle per-chat autoplay and return the new boolean state."""
    return set_autoplay(chat_id, not is_autoplay_on(chat_id))


# ── History tracking & RAM cleanup ──────────────────────────────────────────

def normalize_title(title: str) -> str:
    if not title:
        return ""
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    text = text.lower().strip()
    for sep in (" - ", " | ", " — ", " ft ", " feat "):
        if sep in text:
            text = text.split(sep, 1)[0].strip()
            break
    text = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", "", text)
    text = _NOISE_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def _same_song(first: str, second: str) -> bool:
    if not first or not second or len(first) < 4 or len(second) < 4:
        return False
    if first == second:
        return True
    short, long = (first, second) if len(first) <= len(second) else (second, first)
    if len(short) >= 8 and long.startswith(short):
        return True
    sf = short.split()[0] if short else ""
    lf = long.split()[0] if long else ""
    return bool(sf and sf == lf and len(sf) >= 7)


def _clean_isrc(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"[\s\-]+", "", str(value).strip().upper())
    return cleaned if _ISRC_RE.fullmatch(cleaned) else None


def record_played(
    chat_id: int,
    video_id: str | None,
    title: str,
    artist: str = "",
    isrc: str | None = None,
) -> None:
    """Remember recently played tracks/ISRCs so AutoPlay does not repeat them."""
    cid = int(chat_id)
    if video_id:
        ids = _RECENT_IDS.setdefault(cid, deque(maxlen=_MAX_RECENT_SONGS))
        ids.append(str(video_id))
    clean_isrc = _clean_isrc(isrc)
    if clean_isrc:
        isrcs = _RECENT_ISRCS.setdefault(cid, deque(maxlen=_MAX_RECENT_ISRCS))
        try:
            isrcs.remove(clean_isrc)
        except ValueError:
            pass
        # Newest-first ordering matches MusicAPI's /recommendations/next contract.
        isrcs.appendleft(clean_isrc)
    norm = normalize_title(title)
    if norm and len(norm) >= 4:
        titles = _RECENT_TITLES.setdefault(cid, deque(maxlen=_MAX_RECENT_SONGS))
        titles.append(norm)
    if artist and artist.lower() != "unknown artist":
        artists = _RECENT_ARTISTS.setdefault(cid, deque(maxlen=_MAX_RECENT_ARTISTS))
        artists.append(artist.strip().lower())


def record_skipped(
    chat_id: int,
    isrc: str | None = None,
    video_id: str | None = None,
    title: str = "",
) -> None:
    """Record a manual skip so MusicAPI can steer AutoPlay away from it."""
    cid = int(chat_id)
    clean_isrc = _clean_isrc(isrc)
    if clean_isrc:
        skipped = _SKIPPED_ISRCS.setdefault(cid, deque(maxlen=_MAX_RECENT_ISRCS))
        try:
            skipped.remove(clean_isrc)
        except ValueError:
            pass
        skipped.appendleft(clean_isrc)
    if video_id:
        ids = _RECENT_IDS.setdefault(cid, deque(maxlen=_MAX_RECENT_SONGS))
        ids.append(str(video_id))
    norm = normalize_title(title)
    if norm and len(norm) >= 4:
        titles = _RECENT_TITLES.setdefault(cid, deque(maxlen=_MAX_RECENT_SONGS))
        titles.append(norm)
        skipped_titles = _SKIPPED_TITLES.setdefault(cid, deque(maxlen=_MAX_RECENT_SONGS))
        skipped_titles.append(norm)


def is_recent(chat_id: int, video_id: str | None, title: str, isrc: str | None = None) -> bool:
    cid = int(chat_id)
    clean_isrc = _clean_isrc(isrc)
    if clean_isrc:
        if clean_isrc in _RECENT_ISRCS.get(cid, ()) or clean_isrc in _SKIPPED_ISRCS.get(cid, ()):
            return True
    if video_id and str(video_id) in _RECENT_IDS.get(cid, ()):
        return True
    norm = normalize_title(title)
    if norm and len(norm) >= 4:
        for stored in _RECENT_TITLES.get(cid, ()):
            if _same_song(stored, norm):
                return True
    return False


def clear_chat_history(chat_id: int) -> None:
    cid = int(chat_id)
    _RECENT_IDS.pop(cid, None)
    _RECENT_ISRCS.pop(cid, None)
    _SKIPPED_ISRCS.pop(cid, None)
    _RECENT_TITLES.pop(cid, None)
    _SKIPPED_TITLES.pop(cid, None)
    _RECENT_ARTISTS.pop(cid, None)
    _GROQ_SUGGESTION_QUEUES.pop(cid, None)
    _status_cache.pop(cid, None)


def evict_inactive_chats(active_chat_ids: set[int]) -> int:
    """Drop per-chat AutoPlay memory for chats that are no longer active."""
    all_cids = (
        set(_RECENT_IDS)
        | set(_RECENT_ISRCS)
        | set(_SKIPPED_ISRCS)
        | set(_RECENT_TITLES)
        | set(_SKIPPED_TITLES)
        | set(_RECENT_ARTISTS)
        | set(_GROQ_SUGGESTION_QUEUES)
    )
    removed = 0
    for cid in all_cids:
        if cid not in active_chat_ids:
            clear_chat_history(cid)
            removed += 1
    return removed


def clear_caches() -> None:
    _search_cache.clear()
    _status_cache.clear()
    _GROQ_SUGGESTION_QUEUES.clear()


# ── Detection & query building ──────────────────────────────────────────────

def detect_lang(title: str, artist: str = "") -> str:
    sample = f"{title} {artist}".lower()
    for lang, keys in LANG_KEYWORDS.items():
        if any(k in sample for k in keys):
            return lang
    for lang, artists in ARTIST_LANG.items():
        if any(a in sample for a in artists):
            return lang
    return "hindi"


def detect_mood(title: str) -> str:
    low = (title or "").lower()
    for mood, keys in MOOD_KEYWORDS.items():
        if any(k in low for k in keys):
            return mood
    return "normal"


def clean_artist_name(artist: str, title: str = "") -> str:
    if artist and artist.strip().lower() not in {"unknown artist", "youtube"}:
        cleaned = artist.split(",")[0].strip().lower()
        for suffix in (" - topic", " vevo", " official"):
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)].strip()
        if 2 <= len(cleaned) <= 45:
            return cleaned
    low_title = (title or "").lower()
    for artists in ARTIST_LANG.values():
        for known in artists:
            if known in low_title:
                return known
    return ""


def build_queries(
    title: str,
    artist: str = "",
    recent_artists: list[str] | None = None,
) -> tuple[list[str], str, str, str]:
    """Build prioritized similar-song search queries from the last track."""
    resolved_artist = clean_artist_name(artist, title)
    lang = detect_lang(title, resolved_artist)
    mood = detect_mood(title)
    recent_artists = recent_artists or []
    clean_title = sanitize_seed_title(title)

    queries: list[str] = []
    if resolved_artist:
        same_count = recent_artists.count(resolved_artist)
        if same_count >= 3 and resolved_artist in SIMILAR_ARTISTS:
            for sim in SIMILAR_ARTISTS[resolved_artist][:3]:
                queries.append(f"{sim} {lang} official song")
        else:
            for sim in SIMILAR_ARTISTS.get(resolved_artist, [])[:2]:
                queries.append(f"{sim} official song")
            queries.append(f"{resolved_artist} official songs")
            if lang:
                queries.append(f"{resolved_artist} {lang} hits")

    if clean_title:
        queries.append(f"{clean_title} similar official songs")
        if lang:
            queries.append(f"{clean_title} {lang} song")

    if mood == "sad":
        queries.append(f"sad {lang} official songs")
    elif mood == "love":
        queries.append(f"romantic {lang} official songs")
    elif mood == "party":
        queries.append(f"party {lang} official songs")
    elif mood == "oldschool":
        queries.append(f"old classic {lang} songs")
    elif mood == "devotional":
        queries.append("hindi bhajan official")
    elif mood == "sufi":
        queries.append("sufi hindi official songs")

    queries.append(f"latest {lang} official songs")

    deduped: list[str] = []
    for q in queries:
        q = re.sub(r"\s+", " ", q).strip()
        if q and len(q) > 3 and q not in deduped:
            deduped.append(q)
    return deduped[:6], resolved_artist, lang, mood


# ── Groq AI song recommendations (primary, uses GROQ_API_KEY) ──────────────

def _groq_model() -> str:
    return (os.getenv("GROQ_AUTOPLAY_MODEL") or _GROQ_DEFAULT_MODEL).strip() or _GROQ_DEFAULT_MODEL


def _groq_model_chain() -> list[str]:
    """Return prioritized Groq models, skipping ones currently on cooldown."""
    configured = _groq_model()
    ordered: list[str] = []
    for m in (configured, *_GROQ_FALLBACK_MODELS):
        if m and m not in ordered:
            ordered.append(m)
    now = time.monotonic()
    active = [m for m in ordered if now >= _GROQ_MODEL_COOLDOWNS.get(m, 0.0)]
    return active or ordered[:1]


def is_groq_configured() -> bool:
    return bool((os.getenv("GROQ_API_KEY") or "").strip())


def _parse_groq_suggestions(raw_text: str) -> list[dict[str, Any]]:
    """Extract a validated list of single-song {title, artist} suggestions from Groq."""
    text = (raw_text or "").strip()
    if not text:
        return []
    # Strip markdown code fences if present.
    fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()

    parsed: Any = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        obj_match = re.search(r"\{.*\}", text, re.DOTALL)
        arr_match = re.search(r"\[.*\]", text, re.DOTALL)
        raw_match = obj_match or arr_match
        if not raw_match:
            return []
        try:
            parsed = json.loads(raw_match.group(0))
        except json.JSONDecodeError:
            return []

    if isinstance(parsed, dict):
        for key in ("recommendations", "songs", "tracks", "suggestions", "items"):
            if isinstance(parsed.get(key), list):
                parsed = parsed[key]
                break
        else:
            return []

    if not isinstance(parsed, list):
        return []

    max_mins = MAX_AUTOPLAY_DURATION_SECONDS / 60.0
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in parsed:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("song") or item.get("name") or "").strip()
        artist = str(item.get("artist") or item.get("singer") or "").strip()
        if not title or len(title) < 2 or len(title) > 90:
            continue
        if any(bad in title.lower() for bad in _BAD_WORDS):
            continue
        # Reject playlists, compilations, jukeboxes, hour mixes, etc.
        if is_blocked_autoplay_query(title, artist):
            continue
        # Enforce estimated duration if Groq supplied one.
        est_raw = item.get("estimated_minutes") or item.get("duration_minutes")
        if est_raw is not None:
            try:
                est_min = float(est_raw)
                if est_min < 1.0 or est_min > max_mins:
                    continue
            except (TypeError, ValueError):
                pass
        est_sec_raw = item.get("duration_seconds")
        if est_sec_raw is not None:
            try:
                if not is_duration_allowed(float(est_sec_raw), require_known=False):
                    continue
            except (TypeError, ValueError):
                pass

        norm = normalize_title(title)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        cleaned.append(
            {
                "id": f"groq:{norm[:40]}",
                "title": title,
                "artist": artist[:80] if artist else "",
                "url": None,
                "duration": 0,
                "source": "groq",
            }
        )
    return cleaned


def _pop_usable_groq_candidate(chat_id: int, last_norm: str) -> dict[str, Any] | None:
    queue = _GROQ_SUGGESTION_QUEUES.get(chat_id)
    if not queue:
        return None
    while queue:
        item = queue.popleft()
        title = item.get("title") or ""
        artist = item.get("artist") or ""
        if not title:
            continue
        if is_blocked_autoplay_query(title, artist):
            continue
        if last_norm and normalize_title(title) == last_norm:
            continue
        if is_recent(chat_id, None, title):
            continue
        return item
    _GROQ_SUGGESTION_QUEUES.pop(chat_id, None)
    return None


async def _call_groq_for_suggestions(prompt: str) -> list[dict[str, Any]]:
    """Call Groq with structured JSON output and automatic model fallback."""
    from core.clients import groq_chat_client

    system_prompt = (
        "You are an expert music AutoPlay DJ engine. "
        "Recommend ONLY real, individual, official studio single songs "
        "(ideal length 2.5 to 6 minutes, strictly NEVER longer than 15 minutes). "
        "STRICTLY FORBIDDEN: playlists, jukeboxes, compilations, non-stop mixes, "
        "full albums, mashups, medleys, concerts, live sets, DJ sets, podcasts, "
        "interviews, slowed/reverb, lofi, 8D, karaoke, covers, or hour-long videos. "
        "Keep every title clean (just the song name, no extra tags). "
        "Respond strictly with a JSON object: "
        '{"recommendations":[{"title":"Song Name","artist":"Artist Name","estimated_minutes":4}]}'
    )

    for model in _groq_model_chain():
        for use_json_mode in (True, False):
            kwargs: dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.65,
                "max_tokens": 420,
            }
            if use_json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            try:
                response = await asyncio.wait_for(
                    groq_chat_client.chat.completions.create(**kwargs),
                    timeout=12,
                )
                content = ""
                if response and getattr(response, "choices", None):
                    content = getattr(response.choices[0].message, "content", "") or ""
                suggestions = _parse_groq_suggestions(content)
                if suggestions:
                    log.debug("Groq AutoPlay returned %d tracks using %s", len(suggestions), model)
                    return suggestions
                break
            except Exception as exc:
                err_text = str(exc).lower()
                if use_json_mode and ("response_format" in err_text or "json" in err_text):
                    # Model rejected json_object mode — retry once without it.
                    continue
                _GROQ_MODEL_COOLDOWNS[model] = time.monotonic() + _GROQ_COOLDOWN_SECONDS
                log.debug("Groq AutoPlay model %s failed (cooling down): %s", model, type(exc).__name__)
                break
    return []


async def _verify_single_track_candidate(
    chat_id: int,
    title: str,
    artist: str,
    *,
    last_title: str,
    last_video_id: str | None,
    lang: str,
    mood: str,
) -> dict[str, Any] | None:
    """Resolve an AI/API suggestion to a verified single YouTube video (<= 15 min)."""
    if is_blocked_autoplay_query(title, artist):
        return None
    query = f"{title} {artist} official audio".strip() if artist else f"{title} official audio".strip()
    candidates = await search_similar_candidates(query, limit=6)
    if not candidates and artist:
        candidates = await search_similar_candidates(f"{title} {artist} song".strip(), limit=6)
    if not candidates:
        return None

    picked = pick_best_candidate(
        chat_id,
        candidates,
        last_title=last_title,
        last_video_id=last_video_id,
        artist=clean_artist_name(artist, title),
        lang=lang,
        mood=mood,
        require_duration=True,
    )
    if not picked:
        return None
    dur = int(picked.get("duration") or 0)
    if not is_duration_allowed(dur, require_known=True):
        return None
    if is_blocked_autoplay_query(picked.get("title"), picked.get("channel") or "", dur, picked.get("url")):
        return None
    return {
        "id": picked.get("id"),
        "title": picked.get("title") or title,
        "artist": artist or picked.get("channel") or "Unknown Artist",
        "url": picked.get("url"),
        "duration": dur,
        "channel": picked.get("channel") or "",
        "source": "groq",
    }


async def _refill_groq_queue(
    chat_id: int,
    *,
    last_title: str,
    last_artist: str = "",
) -> bool:
    """Populate the per-chat Groq suggestion queue with fresh single-track picks."""
    cid = int(chat_id)
    seed_title = sanitize_seed_title(last_title) or (last_title or "").strip()
    resolved_artist = clean_artist_name(last_artist, seed_title)
    lang = detect_lang(seed_title, resolved_artist)
    mood = detect_mood(seed_title)
    recent_titles = list(_RECENT_TITLES.get(cid, ()))[-15:]
    skipped_titles = list(_SKIPPED_TITLES.get(cid, ()))[-10:]
    recent_artists = list(_RECENT_ARTISTS.get(cid, ()))[-6:]

    constraints: list[str] = [
        f"Seed song: \"{seed_title}\""
        + (f" by {last_artist}" if last_artist and last_artist.lower() != "unknown artist" else ""),
        f"Language: {lang} | Mood: {mood}",
        f"Max duration per song: {MAX_AUTOPLAY_DURATION_SECONDS // 60} minutes (ideal: 2.5–6 min single tracks).",
    ]
    if recent_titles:
        constraints.append("Recently played (DO NOT repeat): " + ", ".join(recent_titles))
    if skipped_titles:
        constraints.append("User skipped (avoid similar vibe/tracks): " + ", ".join(skipped_titles))
    if recent_artists:
        constraints.append("Recent artists (keep variety, max 1-2 per artist): " + ", ".join(recent_artists))

    prompt = (
        "\n".join(constraints)
        + "\n\nSuggest 8 distinct, real, official SINGLE studio songs that flow smoothly "
        "right after the seed song. Never suggest playlists, jukeboxes, compilations, "
        "full albums, non-stop mixes, mashups, medleys, live concerts, or anything over 15 minutes. "
        "Return ONLY JSON matching: "
        '{"recommendations":[{"title":"Song Name","artist":"Artist Name","estimated_minutes":4}]}'
    )

    suggestions = await _call_groq_for_suggestions(prompt)
    if not suggestions:
        return False

    # Keep bounded chat count in memory for Render free tier.
    if cid not in _GROQ_SUGGESTION_QUEUES and len(_GROQ_SUGGESTION_QUEUES) >= _GROQ_QUEUE_MAX_CHATS:
        oldest_cid = next(iter(_GROQ_SUGGESTION_QUEUES))
        _GROQ_SUGGESTION_QUEUES.pop(oldest_cid, None)

    _GROQ_SUGGESTION_QUEUES[cid] = deque(suggestions, maxlen=10)
    return True


async def _find_via_groq(
    chat_id: int,
    *,
    last_title: str,
    last_artist: str = "",
    last_video_id: str | None = None,
) -> dict[str, Any] | None:
    """Use Groq AI to recommend and YouTube-verify a single song (<= 15 min)."""
    if not is_groq_configured():
        return None

    cid = int(chat_id)
    seed_title = sanitize_seed_title(last_title) or (last_title or "").strip()
    resolved_artist = clean_artist_name(last_artist, seed_title)
    lang = detect_lang(seed_title, resolved_artist)
    mood = detect_mood(seed_title)
    last_norm = normalize_title(seed_title)

    # Refill cache if empty.
    if not _GROQ_SUGGESTION_QUEUES.get(cid):
        refilled = await _refill_groq_queue(cid, last_title=seed_title, last_artist=last_artist)
        if not refilled:
            return None

    # Verify suggestions against real YouTube duration (<= 15 min, no playlists).
    for attempt in range(_MAX_GROQ_VERIFY_ATTEMPTS):
        raw_cand = _pop_usable_groq_candidate(cid, last_norm)
        if not raw_cand:
            if attempt == 0:
                refilled = await _refill_groq_queue(cid, last_title=seed_title, last_artist=last_artist)
                if not refilled:
                    break
                raw_cand = _pop_usable_groq_candidate(cid, last_norm)
            if not raw_cand:
                break

        cand_title = str(raw_cand.get("title") or "").strip()
        cand_artist = str(raw_cand.get("artist") or "").strip()
        verified = await _verify_single_track_candidate(
            cid,
            cand_title,
            cand_artist,
            last_title=seed_title,
            last_video_id=last_video_id,
            lang=lang,
            mood=mood,
        )
        if verified:
            verified["source"] = "groq"
            return verified

        log.info(
            "AutoPlay rejected Groq pick %r by %r (missing/blocked/>15 min)",
            cand_title,
            cand_artist or "unknown",
        )
        record_skipped(cid, title=cand_title)

    return None


# ── MusicAPI Recommendations integration (optional backup) ──────────────────

def _musicapi_config() -> tuple[str, str, str, str]:
    base_url = (os.getenv("MUSICAPI_BASE_URL") or "https://api.musicapi.com").rstrip("/")
    client_id = (os.getenv("MUSICAPI_CLIENT_ID") or "").strip()
    client_secret = (os.getenv("MUSICAPI_CLIENT_SECRET") or "").strip()
    catalogue = (os.getenv("MUSICAPI_CATALOGUE") or "").strip()
    return base_url, client_id, client_secret, catalogue


def is_musicapi_configured() -> bool:
    _, client_id, _, _ = _musicapi_config()
    return bool(client_id)


def _musicapi_auth(client_id: str, client_secret: str) -> tuple[aiohttp.BasicAuth | None, dict[str, str]]:
    if client_secret:
        return aiohttp.BasicAuth(client_id, client_secret), {"User-Agent": "MuichiroMusic/2.0"}
    return None, {"Authorization": f"Token {client_id}", "User-Agent": "MuichiroMusic/2.0"}


def _parse_musicapi_tracks(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    raw_tracks = payload.get("tracks")
    if not isinstance(raw_tracks, list):
        return []
    parsed: list[dict[str, Any]] = []
    for item in raw_tracks:
        if not isinstance(item, dict):
            continue
        isrc = _clean_isrc(item.get("isrc"))
        if not isrc:
            continue
        title = str(item.get("title") or "").strip()
        artist_raw = item.get("artist")
        if isinstance(artist_raw, dict):
            artist = str(artist_raw.get("name") or "").strip()
        elif isinstance(artist_raw, list):
            artist = ", ".join(
                str(a.get("name") if isinstance(a, dict) else a).strip()
                for a in artist_raw
                if a
            )
        else:
            artist = str(artist_raw or "").strip()
        try:
            score = float(item.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        parsed.append(
            {
                "isrc": isrc,
                "id": isrc,
                "title": title,
                "artist": artist,
                "score": score,
                "url": None,
                "source": "musicapi",
            }
        )
    return parsed


async def _musicapi_isrc_lookup(isrc: str) -> tuple[str, str]:
    """Resolve missing title/artist metadata for a recommended ISRC if supported."""
    base_url, client_id, client_secret, _ = _musicapi_config()
    if not client_id:
        return "", ""
    cache_key = f"mapi_isrc:{isrc}"
    cached = _search_cache.get(cache_key)
    if cached is not None:
        return cached
    from .downloader import _get_http_session

    auth, headers = _musicapi_auth(client_id, client_secret)
    timeout = aiohttp.ClientTimeout(total=8, connect=4, sock_read=5)
    try:
        session = await _get_http_session()
        async with session.get(
            f"{base_url}/public/isrc/{isrc}",
            auth=auth,
            headers=headers,
            timeout=timeout,
        ) as resp:
            if resp.status != 200:
                return "", ""
            payload = await resp.json(content_type=None)
        if not isinstance(payload, dict):
            return "", ""
        node = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        title = str(node.get("title") or node.get("name") or "").strip()
        artists = node.get("artists") or node.get("artist")
        if isinstance(artists, list):
            artist = ", ".join(
                str(a.get("name") if isinstance(a, dict) else a).strip()
                for a in artists
                if a
            )
        elif isinstance(artists, dict):
            artist = str(artists.get("name") or "").strip()
        else:
            artist = str(artists or "").strip()
        if title:
            _search_cache.set(cache_key, (title, artist))
        return title, artist
    except Exception as exc:
        log.debug("MusicAPI ISRC lookup failed for %s: %s", isrc, type(exc).__name__)
        return "", ""


async def _musicapi_next_tracks(
    chat_id: int,
    seed_isrc: str | None,
    user_id: int | str | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Query MusicAPI /public/recommendations/next then fall back to /similar-tracks."""
    base_url, client_id, client_secret, catalogue = _musicapi_config()
    if not client_id:
        return []
    from .downloader import _get_http_session

    cid = int(chat_id)
    auth, headers = _musicapi_auth(client_id, client_secret)
    timeout = aiohttp.ClientTimeout(total=10, connect=4, sock_read=6)
    session = await _get_http_session()

    recent_isrcs = list(_RECENT_ISRCS.get(cid, ()))
    if seed_isrc and seed_isrc not in recent_isrcs:
        recent_isrcs.insert(0, seed_isrc)
    skipped_isrcs = list(_SKIPPED_ISRCS.get(cid, ()))
    exclude_isrcs = list(dict.fromkeys([*recent_isrcs, *skipped_isrcs]))[:1000]

    candidates: list[dict[str, Any]] = []

    # 1) Session-aware /next endpoint (uses recent & skipped ISRCs).
    if recent_isrcs:
        body: dict[str, Any] = {
            "recent": recent_isrcs[:50],
            "limit": min(50, max(1, limit)),
            "maxPerArtist": 2,
        }
        if skipped_isrcs:
            body["skipped"] = skipped_isrcs[:50]
        if exclude_isrcs:
            body["exclude"] = exclude_isrcs
        if catalogue:
            body["catalogue"] = catalogue
        # MusicAPI requires Client Secret (Basic auth) when userId is sent.
        if client_secret and user_id:
            body["userId"] = str(user_id)[:128]
        try:
            async with session.post(
                f"{base_url}/public/recommendations/next",
                json=body,
                auth=auth,
                headers=headers,
                timeout=timeout,
            ) as resp:
                if resp.status == 200:
                    payload = await resp.json(content_type=None)
                    candidates = _parse_musicapi_tracks(payload)
                else:
                    log.debug("MusicAPI /next returned HTTP %s", resp.status)
        except Exception as exc:
            log.debug("MusicAPI /next request failed: %s", type(exc).__name__)

    # 2) Track-seeded /similar-tracks fallback.
    if not candidates and seed_isrc:
        params: dict[str, str] = {
            "isrc": seed_isrc,
            "limit": str(min(50, max(1, limit))),
            "maxPerArtist": "2",
        }
        if catalogue:
            params["catalogue"] = catalogue
        try:
            async with session.get(
                f"{base_url}/public/recommendations/similar-tracks",
                params=params,
                auth=auth,
                headers=headers,
                timeout=timeout,
            ) as resp:
                if resp.status == 200:
                    payload = await resp.json(content_type=None)
                    candidates = _parse_musicapi_tracks(payload)
                else:
                    log.debug("MusicAPI /similar-tracks returned HTTP %s", resp.status)
        except Exception as exc:
            log.debug("MusicAPI /similar-tracks request failed: %s", type(exc).__name__)

    return candidates


async def _find_via_musicapi(
    chat_id: int,
    *,
    last_title: str,
    last_artist: str = "",
    last_isrc: str | None = None,
    user_id: int | str | None = None,
) -> dict[str, Any] | None:
    if not is_musicapi_configured():
        return None

    cid = int(chat_id)
    seed_isrc = _clean_isrc(last_isrc)
    if not seed_isrc:
        recent = _RECENT_ISRCS.get(cid)
        if recent:
            seed_isrc = recent[0]
    if not seed_isrc:
        return None

    candidates = await _musicapi_next_tracks(cid, seed_isrc, user_id=user_id, limit=12)
    if not candidates:
        return None

    last_norm = normalize_title(last_title)
    for item in candidates:
        isrc = item["isrc"]
        title = item.get("title") or ""
        artist = item.get("artist") or ""
        if isrc == seed_isrc:
            continue
        if is_recent(cid, None, title, isrc=isrc):
            continue
        if title and last_norm and normalize_title(title) == last_norm:
            continue
        if title and (any(bad in title.lower() for bad in _BAD_WORDS) or is_blocked_autoplay_query(title, artist)):
            continue
        if not title:
            looked_title, looked_artist = await _musicapi_isrc_lookup(isrc)
            if looked_title:
                if is_recent(cid, None, looked_title, isrc=isrc):
                    continue
                item["title"] = looked_title
                item["artist"] = looked_artist or artist
        return item
    return None


async def send_musicapi_event(
    user_id: int | str | None,
    isrc: str | None,
    event_type: str,
    ms_played: int | None = None,
) -> None:
    """Best-effort listening event reporter for MusicAPI personal recommendations."""
    if event_type not in _MUSICAPI_EVENTS or not user_id:
        return
    clean_isrc = _clean_isrc(isrc)
    if not clean_isrc:
        return
    base_url, client_id, client_secret, _ = _musicapi_config()
    if not (client_id and client_secret):
        return
    event: dict[str, Any] = {
        "userId": str(user_id)[:128],
        "isrc": clean_isrc,
        "type": event_type,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if ms_played is not None:
        event["msPlayed"] = max(0, min(86_400_000, int(ms_played)))

    from .downloader import _get_http_session

    auth, headers = _musicapi_auth(client_id, client_secret)
    timeout = aiohttp.ClientTimeout(total=6, connect=3, sock_read=4)
    try:
        session = await _get_http_session()
        async with session.post(
            f"{base_url}/public/recommendations/events",
            json={"events": [event]},
            auth=auth,
            headers=headers,
            timeout=timeout,
        ) as resp:
            if resp.status >= 400:
                log.debug("MusicAPI /events returned HTTP %s", resp.status)
    except Exception as exc:
        log.debug("MusicAPI /events skipped: %s", type(exc).__name__)


def schedule_musicapi_event(
    user_id: int | str | None,
    isrc: str | None,
    event_type: str,
    ms_played: int | None = None,
) -> None:
    """Schedule a non-blocking MusicAPI taste event without delaying playback."""
    if event_type not in _MUSICAPI_EVENTS or not user_id or not _clean_isrc(isrc):
        return
    _, client_id, client_secret, _ = _musicapi_config()
    if not (client_id and client_secret):
        return
    try:
        asyncio.get_running_loop().create_task(
            send_musicapi_event(user_id, isrc, event_type, ms_played=ms_played),
            name=f"musicapi-event-{event_type}",
        )
    except RuntimeError:
        pass


# ── Search providers (YouTube Data API v3 first, yt-dlp fallback) ───────────

async def _search_youtube_api(query: str, limit: int = 8) -> list[dict[str, Any]]:
    from .downloader import (
        _get_http_session,
        _handle_youtube_api_error,
        _pick_snippet_thumbnail,
        _youtube_thumbnail_url,
        get_youtube_api_key,
        is_youtube_api_available,
    )

    if not is_youtube_api_available():
        return []
    key = get_youtube_api_key()

    timeout = aiohttp.ClientTimeout(total=10, connect=4, sock_read=6)
    params: dict[str, str] = {
        "part": "snippet",
        "type": "video",
        "maxResults": str(min(10, limit)),
        "q": query,
        "key": key,
    }
    region_code = (os.getenv("YOUTUBE_REGION_CODE", "IN") or "").strip()
    if region_code:
        params["regionCode"] = region_code
    category_id = (os.getenv("YOUTUBE_CATEGORY_ID") or "").strip()
    if category_id:
        params["videoCategoryId"] = category_id

    try:
        session = await _get_http_session()
        async with session.get(
            "https://www.googleapis.com/youtube/v3/search",
            params=params,
            timeout=timeout,
        ) as resp:
            if resp.status != 200:
                await _handle_youtube_api_error(resp, "autoplay search.list")
                return []
            payload = await resp.json(content_type=None)
        items = payload.get("items") or []
        prelim: list[dict[str, Any]] = []
        vids: list[str] = []
        for item in items:
            vid = (item.get("id") or {}).get("videoId")
            snippet = item.get("snippet") or {}
            title = html.unescape(str(snippet.get("title") or "")).strip()
            if not vid or not title:
                continue
            if snippet.get("liveBroadcastContent") in {"live", "upcoming"}:
                continue
            prelim.append(
                {
                    "id": vid,
                    "title": title,
                    "channel": html.unescape(str(snippet.get("channelTitle") or "")).strip(),
                    "thumbnail": _pick_snippet_thumbnail(snippet) or _youtube_thumbnail_url(vid),
                    "duration": 0,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                }
            )
            vids.append(vid)

        if not prelim:
            return []

        # Batch-fetch real durations (1 quota unit) so >15 min videos & playlists are blocked.
        durations: dict[str, int] = {}
        try:
            async with session.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "contentDetails", "id": ",".join(vids), "key": key},
                timeout=timeout,
            ) as dresp:
                if dresp.status == 200:
                    dpayload = await dresp.json(content_type=None)
                    for ditem in dpayload.get("items") or []:
                        dvid = ditem.get("id")
                        iso = (ditem.get("contentDetails") or {}).get("duration")
                        if dvid and iso:
                            durations[str(dvid)] = _parse_iso8601_duration(iso)
                else:
                    await _handle_youtube_api_error(dresp, "autoplay videos.list")
        except Exception as exc:
            log.debug("AutoPlay YouTube API duration enrichment skipped: %s", type(exc).__name__)

        results: list[dict[str, Any]] = []
        for row in prelim:
            dur = durations.get(row["id"], 0)
            row["duration"] = dur
            if is_blocked_autoplay_query(row["title"], row["channel"], dur, row["url"]):
                continue
            if dur and not is_duration_allowed(dur, require_known=True):
                continue
            results.append(row)
        return results
    except Exception as exc:
        log.debug("AutoPlay YouTube API search skipped: %s", type(exc).__name__)
        return []


def _search_ytdlp_sync(query: str, limit: int = 8) -> list[dict[str, Any]]:
    try:
        import yt_dlp
    except ImportError:
        return []

    options = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": min(12, YTDLP_TIMEOUT),
        "retries": 1,
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
        entries = (info or {}).get("entries") or []
        results: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid = entry.get("id")
            title = entry.get("title")
            if not vid or not title:
                continue
            url = entry.get("url") or f"https://www.youtube.com/watch?v={vid}"
            channel = entry.get("channel") or entry.get("uploader") or ""
            duration = int(entry.get("duration") or 0)
            if is_blocked_autoplay_query(title, channel, duration, url):
                continue
            if duration and not is_duration_allowed(duration, require_known=True):
                continue
            results.append(
                {
                    "id": vid,
                    "title": title,
                    "channel": channel,
                    "duration": duration,
                    "url": url,
                }
            )
        return results
    except Exception as exc:
        log.debug("AutoPlay yt-dlp search skipped: %s", type(exc).__name__)
        return []


async def search_similar_candidates(query: str, limit: int = 8) -> list[dict[str, Any]]:
    cache_key = f"ap:{query.strip().lower()}"
    cached = _search_cache.get(cache_key)
    if cached is not None:
        return list(cached)

    results = await _search_youtube_api(query, limit=limit)
    if not results:
        results = await asyncio.to_thread(_search_ytdlp_sync, query, limit)
    if results:
        _search_cache.set(cache_key, results)
    return results


def pick_best_candidate(
    chat_id: int,
    candidates: list[dict[str, Any]],
    *,
    last_title: str,
    last_video_id: str | None,
    artist: str,
    lang: str,
    mood: str,
    require_duration: bool = False,
) -> dict[str, Any] | None:
    """Filter out repeats, playlists, >15 min tracks, and score the closest match."""
    blocked_langs = INCOMPATIBLE_LANGS.get(lang, set())
    last_norm = normalize_title(last_title)
    recent_artists = list(_RECENT_ARTISTS.get(int(chat_id), ()))
    last_words = set(re.findall(r"[a-z]{3,}", last_norm))

    scored: list[tuple[int, dict[str, Any]]] = []
    for item in candidates:
        vid = str(item.get("id") or "")
        title = str(item.get("title") or "")
        channel = str(item.get("channel") or "").lower()
        duration = int(item.get("duration") or 0)
        url = item.get("url")
        low_title = title.lower()

        if not vid or (last_video_id and vid == last_video_id):
            continue
        if is_blocked_autoplay_query(title, channel, duration, url):
            continue
        if not is_duration_allowed(duration, require_known=require_duration):
            continue
        if any(bad in low_title for bad in _BAD_WORDS):
            continue
        if any(bad in channel for bad in ("lyrics", "lofi", "slowed", "reverb", "karaoke", "cover")):
            continue
        if _EPISODE_RE.search(low_title):
            continue
        cand_norm = normalize_title(title)
        if cand_norm and cand_norm == last_norm:
            continue
        if is_recent(chat_id, vid, title):
            continue
        if mood != "devotional" and any(dw in low_title for dw in _DEVOTIONAL_WORDS):
            continue
        if blocked_langs:
            cand_lang = next(
                (name for name, kws in LANG_KEYWORDS.items() if any(kw in low_title for kw in kws)),
                "",
            )
            if cand_lang in blocked_langs:
                continue

        score = 0
        if channel.endswith(" - topic"):
            score += 60
        if any(tag in channel for tag in ("vevo", "official", "records", "music")):
            score += 35
        if any(tag in low_title for tag in ("official video", "official audio", "official music")):
            score += 30
        if duration and 150 <= duration <= 390:
            score += 20  # Favor standard 2.5–6.5 min single studio tracks
        elif not duration:
            score -= 25  # Prefer tracks with verified duration
        if artist and artist in low_title:
            score += 20
        elif artist and artist in channel:
            score += 15
        if artist and recent_artists.count(artist) >= 3 and artist in low_title:
            score -= 25
        overlap = len(last_words & set(re.findall(r"[a-z]{3,}", cand_norm)))
        score += overlap * 5
        # Slight jitter so repeat sessions feel fresh.
        score += random.randint(0, 12)
        scored.append((score, item))

    if not scored:
        return None
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[0][1]


async def find_next_similar(
    chat_id: int,
    *,
    last_title: str,
    last_artist: str = "",
    last_video_id: str | None = None,
    last_isrc: str | None = None,
    user_id: int | str | None = None,
) -> dict[str, Any] | None:
    """Find the best verified <=15 min single song (Groq AI -> MusicAPI -> YouTube)."""
    clean_seed = sanitize_seed_title(last_title) or (last_title or "").strip()

    # 1) Primary: Groq AI recommendations verified against YouTube duration <= 15 min.
    try:
        groq_candidate = await _find_via_groq(
            chat_id,
            last_title=clean_seed,
            last_artist=last_artist,
            last_video_id=last_video_id,
        )
        if groq_candidate:
            log.info(
                "AutoPlay picked verified Groq track %r by %r (%ss)",
                groq_candidate.get("title"),
                groq_candidate.get("artist") or "unknown",
                groq_candidate.get("duration") or "?",
            )
            return groq_candidate
    except Exception as exc:
        log.debug("Groq AutoPlay lookup skipped: %s", type(exc).__name__)

    # 2) Optional backup: MusicAPI playlist co-occurrence / session recommendations.
    try:
        api_candidate = await _find_via_musicapi(
            chat_id,
            last_title=clean_seed,
            last_artist=last_artist,
            last_isrc=last_isrc,
            user_id=user_id,
        )
        if api_candidate:
            cand_title = (api_candidate.get("title") or "").strip()
            cand_artist = (api_candidate.get("artist") or "").strip()
            if cand_title:
                lang = detect_lang(clean_seed, clean_artist_name(last_artist, clean_seed))
                mood = detect_mood(clean_seed)
                verified = await _verify_single_track_candidate(
                    int(chat_id),
                    cand_title,
                    cand_artist,
                    last_title=clean_seed,
                    last_video_id=last_video_id,
                    lang=lang,
                    mood=mood,
                )
                if verified:
                    verified["source"] = "musicapi"
                    verified["isrc"] = api_candidate.get("isrc")
                    log.info(
                        "AutoPlay picked verified MusicAPI track %s (%s, %ss)",
                        verified.get("isrc"),
                        verified.get("title"),
                        verified.get("duration") or "?",
                    )
                    return verified
    except Exception as exc:
        log.debug("MusicAPI AutoPlay lookup skipped: %s", type(exc).__name__)

    # 3) Fallback: smart YouTube Data API / yt-dlp official-track search.
    recent_artists = list(_RECENT_ARTISTS.get(int(chat_id), ()))
    queries, artist, lang, mood = build_queries(clean_seed, last_artist, recent_artists)
    random.shuffle(queries)

    pool: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for query in queries[:3]:
        items = await search_similar_candidates(query, limit=8)
        for item in items:
            vid = str(item.get("id") or "")
            if vid and vid not in seen_ids:
                seen_ids.add(vid)
                pool.append(item)
        if len(pool) >= 12:
            break

    if not pool:
        return None

    return pick_best_candidate(
        chat_id,
        pool,
        last_title=clean_seed,
        last_video_id=last_video_id,
        artist=artist,
        lang=lang,
        mood=mood,
        require_duration=True,
    )

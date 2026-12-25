"""Smart AutoPlay engine for Muichiro Music.

Ported from VishalMusic's utils/stream/autoplay.py with bounded in-memory
history, PostgreSQL persistence (chat_autoplay_settings), and zero extra
dependencies (uses stdlib unicodedata + existing YouTube Data API / yt-dlp).
"""
from __future__ import annotations

import asyncio
from collections import deque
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

# Bounded per-chat history (keeps RAM minimal on Render's 512 MB free tier).
_RECENT_IDS: dict[int, deque[str]] = {}
_RECENT_TITLES: dict[int, deque[str]] = {}
_RECENT_ARTISTS: dict[int, deque[str]] = {}
_MAX_RECENT_SONGS = 30
_MAX_RECENT_ARTISTS = 10

_EPISODE_RE = re.compile(r"(?:ep(?:isode)?\s*\d+|s\d+e\d+|season\s+\d+)", re.IGNORECASE)
_NOISE_RE = re.compile(
    r"\b(official|video|music|audio|lyrics|lyrical|lyric|full|hd|hq|4k|song|new|latest|visualizer|teaser|promo)\b",
    re.IGNORECASE,
)
_BAD_WORDS = (
    "slowed", "reverb", "8d", "lofi", "lo-fi", "live", "mix", "dj remix",
    "bass boosted", "cover", "karaoke", "instrumental", "sped up", "reaction",
)
_DEVOTIONAL_WORDS = (
    "bhajan", "aarti", "mantra", "chalisa", "bhakti", "devotional",
    "kirtan", "stotra", "stuti", "vandana", "pooja", "puja",
    "jai shri", "jai ram", "jai hanuman", "jai ganesh", "jai durga",
)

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


def record_played(chat_id: int, video_id: str | None, title: str, artist: str = "") -> None:
    """Remember recently played tracks so AutoPlay does not repeat them."""
    cid = int(chat_id)
    if video_id:
        ids = _RECENT_IDS.setdefault(cid, deque(maxlen=_MAX_RECENT_SONGS))
        ids.append(str(video_id))
    norm = normalize_title(title)
    if norm and len(norm) >= 4:
        titles = _RECENT_TITLES.setdefault(cid, deque(maxlen=_MAX_RECENT_SONGS))
        titles.append(norm)
    if artist and artist.lower() != "unknown artist":
        artists = _RECENT_ARTISTS.setdefault(cid, deque(maxlen=_MAX_RECENT_ARTISTS))
        artists.append(artist.strip().lower())


def is_recent(chat_id: int, video_id: str | None, title: str) -> bool:
    cid = int(chat_id)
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
    _RECENT_TITLES.pop(cid, None)
    _RECENT_ARTISTS.pop(cid, None)
    _status_cache.pop(cid, None)


def clear_caches() -> None:
    _search_cache.clear()
    _status_cache.clear()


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
    clean_title = _NOISE_RE.sub("", re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", "", title or "")).strip()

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


# ── Search providers (YouTube Data API v3 first, yt-dlp fallback) ───────────

async def _search_youtube_api(query: str, limit: int = 8) -> list[dict[str, Any]]:
    key = (os.getenv("YOUTUBE_API_KEY") or "").strip()
    if not key:
        return []
    from .downloader import _get_http_session

    timeout = aiohttp.ClientTimeout(total=10, connect=4, sock_read=6)
    params = {
        "part": "snippet",
        "type": "video",
        "videoCategoryId": "10",  # Music category
        "maxResults": str(min(10, limit)),
        "q": query,
        "key": key,
        "regionCode": os.getenv("YOUTUBE_REGION_CODE", "IN"),
    }
    try:
        session = await _get_http_session()
        async with session.get(
            "https://www.googleapis.com/youtube/v3/search",
            params=params,
            timeout=timeout,
        ) as resp:
            if resp.status != 200:
                return []
            payload = await resp.json(content_type=None)
        items = payload.get("items") or []
        results: list[dict[str, Any]] = []
        for item in items:
            vid = (item.get("id") or {}).get("videoId")
            snippet = item.get("snippet") or {}
            title = snippet.get("title")
            if not vid or not title:
                continue
            results.append(
                {
                    "id": vid,
                    "title": title,
                    "channel": snippet.get("channelTitle") or "",
                    "duration": 0,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                }
            )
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
            results.append(
                {
                    "id": vid,
                    "title": title,
                    "channel": entry.get("channel") or entry.get("uploader") or "",
                    "duration": int(entry.get("duration") or 0),
                    "url": entry.get("url") or f"https://www.youtube.com/watch?v={vid}",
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
) -> dict[str, Any] | None:
    """Filter out repeats/bad content and score the closest similar track."""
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
        low_title = title.lower()

        if not vid or (last_video_id and vid == last_video_id):
            continue
        if any(bad in low_title for bad in _BAD_WORDS):
            continue
        if any(bad in channel for bad in ("lyrics", "lofi", "slowed", "reverb", "karaoke", "cover")):
            continue
        if _EPISODE_RE.search(low_title):
            continue
        if duration and (duration < 90 or duration > 600):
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
) -> dict[str, Any] | None:
    """Find the best non-repeated similar song for AutoPlay."""
    recent_artists = list(_RECENT_ARTISTS.get(int(chat_id), ()))
    queries, artist, lang, mood = build_queries(last_title, last_artist, recent_artists)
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
        last_title=last_title,
        last_video_id=last_video_id,
        artist=artist,
        lang=lang,
        mood=mood,
    )

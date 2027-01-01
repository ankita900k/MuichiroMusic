"""Annie-backed audio provider for Muichiro Music.

Audio downloads are handled exclusively by the Annie Music API.
Track metadata and search resolution use YouTube Data API v3 first,
falling back to yt-dlp metadata extraction only when needed.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import aiohttp

from .annie import annie
from core.ram_manager import (
    BoundedTTLCache,
    MEDIA_SEM,
    YOUTUBE_META_MAX,
    YOUTUBE_META_TTL,
    YTDLP_TIMEOUT,
    ensure_headroom_async,
    release_after_media,
)

log = logging.getLogger(__name__)

# Shared HTTP session, bounded metadata cache, and YouTube Data API cooldown.
_http_session: aiohttp.ClientSession | None = None
_http_session_lock = asyncio.Lock()
_meta_cache = BoundedTTLCache(max_size=YOUTUBE_META_MAX, ttl_seconds=YOUTUBE_META_TTL)
_yt_api_disabled_until: float = 0.0
_YT_API_COOLDOWN_SECONDS = 300.0
_YT_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PLACEHOLDER_METADATA_VALUES = {
    "unknown",
    "unknown track",
    "unknown artist",
    "unknown title",
    "none",
    "null",
    "n/a",
    "na",
}

_EXPLICIT_VARIANT_RE = re.compile(
    r"\b(official|lyric|lyrical|lyrics|audio|remix|lofi|lo-fi|slowed|reverb|"
    r"edit|cover|karaoke|instrumental|live|acoustic|sped\s*up|speed\s*up|8d|"
    r"bass\s*boosted|mashup|unplugged|bgm|ost|status|shorts|reel|reels|"
    r"teaser|trailer|reaction|amv|nightcore|version|dj)\b",
    re.IGNORECASE,
)
_UNWANTED_EDIT_TERMS = (
    "edit", "amv", "slowed", "reverb", "sped up", "speed up", "8d",
    "bass boosted", "tiktok", "shorts", "whatsapp status", "status video",
    "fan made", "fanmade", "reaction", "karaoke", "nightcore", "mashup",
    "reel", "reels", "dj remix",
)
_SOFT_PENALTY_TERMS = ("remix", "cover", "lofi", "lo-fi", "live", "instrumental")


def normalize_song_query(query: str, suffix: str = "official") -> str:
    """Append 'official' (or 'official lyric') unless query is a URL or explicit variant."""
    clean = (query or "").strip()
    if not clean:
        return clean
    if clean.startswith(("http://", "https://")):
        return clean
    if _EXPLICIT_VARIANT_RE.search(clean):
        return clean
    suffix_clean = (suffix or "official").strip()
    return f"{clean} {suffix_clean}" if suffix_clean else clean


def _score_search_candidate(title: str, channel: str, original_query: str) -> int:
    """Prefer official/studio/lyric tracks and strongly penalize edits/AMVs/reels."""
    low_title = (title or "").lower()
    low_channel = (channel or "").lower()
    low_query = (original_query or "").lower()
    score = 0

    for term in _UNWANTED_EDIT_TERMS:
        if term in low_title and term not in low_query:
            score -= 120
    for term in _SOFT_PENALTY_TERMS:
        if term in low_title and term not in low_query:
            score -= 45

    if low_channel.endswith(" - topic"):
        score += 70
    if any(tag in low_channel for tag in ("vevo", "official", "records", "t-series", "sony music", "zee music", "yrf", "saregama")):
        score += 40
    elif "music" in low_channel:
        score += 15

    if any(tag in low_title for tag in ("official audio", "official lyric", "official lyrics", "official music video", "official video")):
        score += 50
    elif "official" in low_title:
        score += 30
    elif "lyric" in low_title:
        score += 20

    query_words = [
        w for w in re.findall(r"[a-z0-9]{2,}", low_query)
        if w not in {"official", "lyric", "lyrics", "song", "audio"}
    ]
    if query_words:
        matched = sum(1 for w in query_words if w in low_title or w in low_channel)
        score += matched * 12

    return score


def _is_bad_edit(title: str, original_query: str) -> bool:
    low_title = (title or "").lower()
    low_query = (original_query or "").lower()
    return any(term in low_title and term not in low_query for term in _UNWANTED_EDIT_TERMS)


async def _get_http_session() -> aiohttp.ClientSession:
    global _http_session
    if _http_session is not None and not _http_session.closed:
        return _http_session
    async with _http_session_lock:
        if _http_session is not None and not _http_session.closed:
            return _http_session
        connector = aiohttp.TCPConnector(
            limit=12,
            limit_per_host=6,
            ttl_dns_cache=300,
            enable_cleanup_closed=True,
        )
        _http_session = aiohttp.ClientSession(connector=connector)
        return _http_session


async def close_http_session() -> None:
    """Close shared aiohttp session on shutdown."""
    global _http_session
    if _http_session is not None and not _http_session.closed:
        await _http_session.close()
    _http_session = None


def clear_metadata_cache() -> None:
    """Evict cached YouTube metadata under RAM pressure."""
    _meta_cache.clear()


def _candidate_value(item: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return None


def _duration_seconds(item: dict[str, Any]) -> int | None:
    raw = _candidate_value(item, "duration", "duration_seconds", "length")
    if raw is None:
        raw = item.get("duration_ms")
        if raw is not None:
            try:
                return max(1, int(float(raw) / 1000))
            except (TypeError, ValueError):
                return None
    try:
        if isinstance(raw, str) and ":" in raw:
            parts = [int(part) for part in raw.strip().split(":")]
            if 2 <= len(parts) <= 3 and all(part >= 0 for part in parts):
                value = parts[-1] + 60 * parts[-2]
                if len(parts) == 3:
                    value += 3600 * parts[0]
                return value if value > 0 else None
        value = int(float(raw))
        return value if value > 0 else None
    except (TypeError, ValueError):
        return None


def _is_placeholder_text(value: Any) -> bool:
    if value is None:
        return True
    cleaned = " ".join(str(value).split()).strip().lower()
    return not cleaned or cleaned in _PLACEHOLDER_METADATA_VALUES


def get_youtube_api_key() -> str:
    """Return configured YouTube Data API v3 key from environment."""
    for env_name in ("YOUTUBE_API_KEY", "YOUTUBE_DATA_API_KEY", "YT_API_KEY"):
        raw = (os.getenv(env_name) or "").strip().strip("'\"")
        if raw:
            return raw
    return ""


def is_youtube_api_available() -> bool:
    """Return True if a YouTube Data API key is configured and not in error cooldown."""
    return bool(get_youtube_api_key()) and time.monotonic() >= _yt_api_disabled_until


def _extract_youtube_error(payload: Any) -> tuple[str, str]:
    if not isinstance(payload, dict):
        return "", ""
    err = payload.get("error")
    if not isinstance(err, dict):
        return "", ""
    reason = ""
    errors = err.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        reason = str(errors[0].get("reason") or "")
    message = str(err.get("message") or "")
    return reason, message


async def _handle_youtube_api_error(response: aiohttp.ClientResponse, endpoint: str) -> bool:
    """Log actionable YouTube Data API error details and apply cooldown on fatal/quota errors.

    Returns True when the failure is key/quota/permission related and further API retries
    should stop immediately.
    """
    global _yt_api_disabled_until
    status = response.status
    reason = ""
    message = ""
    try:
        payload = await response.json(content_type=None)
        reason, message = _extract_youtube_error(payload)
    except Exception:
        pass

    low_reason = reason.lower()
    low_msg = message.lower()
    fatal_reasons = {
        "quotaused",
        "quotaexceeded",
        "dailylimitexceeded",
        "dailylimitexceededunreg",
        "ratelimitexceeded",
        "userratelimitexceeded",
        "keyinvalid",
        "accessnotconfigured",
        "iprefererblocked",
        "forbidden",
    }
    is_fatal = (
        status in {400, 401, 403, 429}
        or low_reason in fatal_reasons
        or any(tok in low_msg for tok in ("quota", "api key", "referer", "not been used", "disabled"))
    )
    if is_fatal:
        _yt_api_disabled_until = time.monotonic() + _YT_API_COOLDOWN_SECONDS
    log.warning(
        "YouTube Data API %s returned HTTP %s (reason=%s): %s",
        endpoint,
        status,
        reason or "unknown",
        message or "no error detail",
    )
    return is_fatal


def _youtube_thumbnail_url(video_id: str | None) -> str | None:
    vid = (video_id or "").strip()
    if _YT_VIDEO_ID_RE.fullmatch(vid):
        return f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    return None


def _pick_snippet_thumbnail(snippet: dict[str, Any] | None) -> str | None:
    thumbs = (snippet or {}).get("thumbnails") or {}
    if not isinstance(thumbs, dict):
        return None
    for name in ("maxres", "standard", "high", "medium", "default"):
        entry = thumbs.get(name)
        if isinstance(entry, dict) and entry.get("url"):
            return str(entry["url"])
    return None


def _annie_payload_metadata(raw: Any) -> dict[str, Any]:
    """Normalize metadata returned by Annie's optional JSON response."""
    if not isinstance(raw, dict):
        return {}

    candidates = [raw]
    for key in ("data", "result", "track", "metadata", "video"):
        value = raw.get(key)
        if isinstance(value, dict):
            candidates.append(value)

    normalized: dict[str, Any] = {}
    for item in candidates:
        for key in (
            "title", "name", "track_title", "artist", "artists",
            "artist_name", "performer", "creator", "uploader",
            "channel", "duration", "duration_seconds", "duration_ms",
            "length", "album", "collection", "thumbnail",
            "thumbnail_url", "cover", "cover_url", "artwork",
            "artwork_url", "image", "id", "video_id", "webpage_url",
            "youtube_url", "source_url",
        ):
            value = item.get(key)
            if value not in (None, "", [], {}) and not _is_placeholder_text(value):
                normalized.setdefault(key, value)
        thumbs = item.get("thumbnails")
        if isinstance(thumbs, list) and thumbs:
            for thumb in reversed(thumbs):
                if isinstance(thumb, dict) and thumb.get("url"):
                    normalized.setdefault("thumbnail", thumb["url"])
                    break
    return normalized


def _youtube_video_id(target: str) -> str | None:
    try:
        parsed = urlparse(target.strip())
        host = (parsed.hostname or "").lower()
        if host in {"youtu.be", "www.youtu.be"}:
            vid = parsed.path.strip("/").split("/")[0]
            return vid if _YT_VIDEO_ID_RE.fullmatch(vid) else None
        if host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
            path = parsed.path.rstrip("/")
            if path == "/watch":
                vid = (parse_qs(parsed.query).get("v", [None])[0] or "").strip()
                return vid if _YT_VIDEO_ID_RE.fullmatch(vid) else None
            parts = [part for part in parsed.path.split("/") if part]
            if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live", "v"}:
                vid = parts[1].strip()
                return vid if _YT_VIDEO_ID_RE.fullmatch(vid) else None
    except Exception:
        return None
    return None


def _iso8601_duration(value: str | None) -> int | None:
    if not value:
        return None
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value)
    if not match:
        return None
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    total = hours * 3600 + minutes * 60 + seconds
    return total or None


async def _youtube_oembed_metadata(video_id: str) -> dict[str, Any]:
    """Fetch public YouTube oEmbed metadata without needing an API key."""
    vid = (video_id or "").strip()
    if not _YT_VIDEO_ID_RE.fullmatch(vid):
        return {}
    cache_key = f"ytoembed:{vid}"
    cached = _meta_cache.get(cache_key)
    if cached is not None:
        return dict(cached)
    watch_url = f"https://www.youtube.com/watch?v={vid}"
    timeout = aiohttp.ClientTimeout(total=8, connect=3, sock_read=5)
    try:
        session = await _get_http_session()
        async with session.get(
            "https://www.youtube.com/oembed",
            params={"url": watch_url, "format": "json"},
            timeout=timeout,
        ) as response:
            if response.status != 200:
                return {}
            payload = await response.json(content_type=None)
        if not isinstance(payload, dict):
            return {}
        title = html.unescape(str(payload.get("title") or "")).strip()
        if _is_placeholder_text(title):
            return {}
        artist = html.unescape(str(payload.get("author_name") or "")).strip()
        result = {
            "id": vid,
            "title": title,
            "artist": None if _is_placeholder_text(artist) else artist,
            "thumbnail": payload.get("thumbnail_url") or _youtube_thumbnail_url(vid),
            "webpage_url": watch_url,
        }
        _meta_cache.set(cache_key, result)
        return dict(result)
    except Exception:
        return {}


async def _youtube_data_api_metadata(target: str, prefer_official: bool = False) -> dict[str, Any]:
    """Fetch official YouTube metadata first; this never downloads media bytes."""
    if not is_youtube_api_available():
        return {}
    key = get_youtube_api_key()
    cache_key = f"ytapi:{int(prefer_official)}:{target.strip().lower()}"
    cached = _meta_cache.get(cache_key)
    if cached is not None:
        return dict(cached)
    timeout = aiohttp.ClientTimeout(total=12, connect=4, sock_read=8)
    try:
        video_id = _youtube_video_id(target)
        session = await _get_http_session()
        search_fallback: dict[str, Any] = {}
        if not video_id:
            search_query = normalize_song_query(target, "official") if prefer_official else target
            params: dict[str, str] = {
                "part": "snippet",
                "type": "video",
                "maxResults": "8" if prefer_official else "1",
                "q": search_query,
                "key": key,
            }
            region_code = (os.getenv("YOUTUBE_REGION_CODE", "IN") or "").strip()
            if region_code:
                params["regionCode"] = region_code
            relevance_lang = (os.getenv("YOUTUBE_RELEVANCE_LANGUAGE") or "").strip()
            if relevance_lang:
                params["relevanceLanguage"] = relevance_lang

            async with session.get(
                "https://www.googleapis.com/youtube/v3/search",
                params=params,
                timeout=timeout,
            ) as response:
                if response.status != 200:
                    await _handle_youtube_api_error(response, "search.list")
                    return {}
                payload = await response.json(content_type=None)

            items = payload.get("items") or []
            best_item: dict[str, Any] | None = None
            best_score = -10_000
            for item in items:
                cand_id = (item.get("id") or {}).get("videoId")
                if not cand_id:
                    continue
                if not prefer_official:
                    best_item = item
                    break
                snippet = item.get("snippet") or {}
                cand_title = html.unescape(str(snippet.get("title") or ""))
                cand_channel = html.unescape(str(snippet.get("channelTitle") or ""))
                score = _score_search_candidate(cand_title, cand_channel, target)
                if score > best_score:
                    best_score = score
                    best_item = item
            if not best_item:
                return {}
            video_id = (best_item.get("id") or {}).get("videoId")
            if not video_id:
                return {}
            best_snippet = best_item.get("snippet") or {}
            search_fallback = {
                "id": video_id,
                "title": html.unescape(str(best_snippet.get("title") or "")).strip() or None,
                "artist": html.unescape(str(best_snippet.get("channelTitle") or "")).strip() or None,
                "thumbnail": _pick_snippet_thumbnail(best_snippet) or _youtube_thumbnail_url(video_id),
                "duration": None,
                "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
            }

        params = {"part": "snippet,contentDetails", "id": video_id, "key": key}
        async with session.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params=params,
            timeout=timeout,
        ) as response:
            if response.status != 200:
                await _handle_youtube_api_error(response, "videos.list")
                if search_fallback.get("title"):
                    _meta_cache.set(cache_key, search_fallback)
                    return dict(search_fallback)
                return {}
            payload = await response.json(content_type=None)
        items = payload.get("items") or []
        if not items:
            if search_fallback.get("title"):
                _meta_cache.set(cache_key, search_fallback)
                return dict(search_fallback)
            return {}
        item = items[0]
        snippet = item.get("snippet") or {}
        thumb = _pick_snippet_thumbnail(snippet) or search_fallback.get("thumbnail") or _youtube_thumbnail_url(video_id)
        title = html.unescape(str(snippet.get("title") or "")).strip() or search_fallback.get("title")
        artist = html.unescape(str(snippet.get("channelTitle") or "")).strip() or search_fallback.get("artist")
        result = {
            "id": video_id,
            "title": title,
            "artist": artist,
            "thumbnail": thumb,
            "duration": _iso8601_duration((item.get("contentDetails") or {}).get("duration")),
            "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
        }
        _meta_cache.set(cache_key, result)
        return dict(result)
    except Exception as exc:
        log.info("YouTube Data API metadata lookup skipped: %s", type(exc).__name__)
        return {}


def _cookiefile_path() -> str | None:
    """Optional Netscape cookie file path for yt-dlp fallback (from env)."""
    cookie_path = (os.getenv("YTDLP_COOKIE_FILE") or "").strip()
    if cookie_path and os.path.isfile(cookie_path) and os.path.getsize(cookie_path) > 0:
        return cookie_path
    return None


def _yt_dlp_metadata_sync(target: str, prefer_official: bool = False) -> dict[str, Any]:
    """Resolve public metadata only; Annie remains the audio download provider."""
    cache_key = f"ytdlp:{int(prefer_official)}:{target.strip().lower()}"
    cached = _meta_cache.get(cache_key)
    if cached is not None:
        return dict(cached)
    try:
        import yt_dlp
    except ImportError:
        log.warning("yt-dlp is not installed; Annie metadata enrichment is unavailable")
        return {}

    is_url = target.startswith(("http://", "https://"))
    if is_url:
        sources = [target]
    elif prefer_official:
        q1 = normalize_song_query(target, "official")
        q2 = normalize_song_query(target, "official lyric")
        sources = [f"ytsearch5:{q}" for q in dict.fromkeys((q1, q2)) if q]
    else:
        sources = [f"ytsearch1:{target}"]

    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "extract_flat": False if is_url else "in_playlist",
        "socket_timeout": min(12, YTDLP_TIMEOUT),
        "retries": 1,
        "playlist_items": "1:5" if (prefer_official and not is_url) else "1",
    }
    cookiefile = _cookiefile_path()
    if cookiefile:
        options["cookiefile"] = cookiefile
    try:
        best_info: dict[str, Any] = {}
        best_score = -10_000
        with yt_dlp.YoutubeDL(options) as ydl:
            for source in sources:
                info = ydl.extract_info(source, download=False)
                entries: list[dict[str, Any]] = []
                if isinstance(info, dict) and isinstance(info.get("entries"), list):
                    entries = [entry for entry in info["entries"] if isinstance(entry, dict)]
                elif isinstance(info, dict):
                    entries = [info]
                if not entries:
                    continue
                if not prefer_official or is_url:
                    best_info = entries[0]
                    break
                for entry in entries:
                    score = _score_search_candidate(
                        str(entry.get("track") or entry.get("title") or ""),
                        str(entry.get("channel") or entry.get("uploader") or entry.get("artist") or ""),
                        target,
                    )
                    if score > best_score:
                        best_score = score
                        best_info = entry
                if best_info and best_score >= 0:
                    break
        info = best_info
        if not info:
            return {}

        artist = (
            info.get("artist") or info.get("artists") or info.get("creator")
            or info.get("channel") or info.get("uploader")
        )
        if isinstance(artist, list):
            artist = ", ".join(str(value) for value in artist if value)

        vid = info.get("id") or _youtube_video_id(str(info.get("webpage_url") or info.get("url") or ""))
        thumbnail = info.get("thumbnail")
        if not thumbnail:
            thumbs = info.get("thumbnails") or []
            if isinstance(thumbs, list):
                valid = [item for item in thumbs if isinstance(item, dict) and item.get("url")]
                if valid:
                    thumbnail = valid[-1]["url"]
        if not thumbnail and vid:
            thumbnail = _youtube_thumbnail_url(str(vid))

        webpage_url = info.get("webpage_url") or info.get("original_url") or info.get("url")
        if not (isinstance(webpage_url, str) and webpage_url.startswith(("http://", "https://"))) and vid:
            webpage_url = f"https://www.youtube.com/watch?v={vid}"

        result = {
            "title": info.get("track") or info.get("title"),
            "artist": artist,
            "duration": info.get("duration"),
            "album": info.get("album"),
            "thumbnail": thumbnail,
            "webpage_url": webpage_url,
            "id": vid,
        }
        _meta_cache.set(cache_key, result)
        return dict(result)
    except Exception as exc:
        log.info("Could not enrich Annie metadata with yt-dlp: %s", type(exc).__name__)
        return {}


async def _yt_dlp_metadata(target: str, prefer_official: bool = False) -> dict[str, Any]:
    """Serialize yt-dlp metadata lookups to avoid concurrent RAM spikes."""
    await ensure_headroom_async("ytdlp_meta", clear_caches_cb=clear_metadata_cache)
    async with MEDIA_SEM:
        try:
            return await asyncio.to_thread(_yt_dlp_metadata_sync, target, prefer_official)
        finally:
            release_after_media("ytdlp_meta", clear_caches_cb=clear_metadata_cache)


async def _resolve_with_annie(target: str) -> dict[str, Any]:
    """Download audio from Annie and enrich missing fields independently."""
    await ensure_headroom_async("annie_resolve", clear_caches_cb=clear_metadata_cache)
    api_info = await _youtube_data_api_metadata(target, prefer_official=True)
    useful_api = bool(api_info.get("title") and api_info.get("id"))
    yt_info = api_info if useful_api else await _yt_dlp_metadata(target, True)
    if useful_api:
        log.debug("YouTube metadata resolved with YouTube Data API")
    elif yt_info:
        log.info("YouTube Data API unavailable/incomplete; using yt-dlp metadata fallback")

    resolved_url = yt_info.get("webpage_url")
    official_query = normalize_song_query(target, "official")
    annie_target = (
        resolved_url
        if (isinstance(resolved_url, str) and resolved_url.startswith(("http://", "https://")))
        else official_query
    )
    try:
        path = await annie.prepare_audio(annie_target)
    except Exception:
        if annie_target != official_query:
            log.info("Annie failed on resolved URL; retrying with official query fallback")
            path = await annie.prepare_audio(official_query)
        else:
            raise
    raw = _annie_payload_metadata(getattr(annie, "last_metadata", {}) or {})

    video_id = (
        yt_info.get("id")
        or raw.get("video_id")
        or raw.get("id")
        or _youtube_video_id(str(resolved_url or ""))
        or _youtube_video_id(str(raw.get("webpage_url") or raw.get("youtube_url") or raw.get("source_url") or ""))
        or _youtube_video_id(target)
    )
    if video_id and not (yt_info.get("title") and yt_info.get("thumbnail")):
        oembed = await _youtube_oembed_metadata(str(video_id))
        if oembed:
            yt_info = {**oembed, **{k: v for k, v in yt_info.items() if v not in (None, "", [], {})}}

    def first(*values):
        return next(
            (value for value in values if value not in (None, "", [], {}) and not _is_placeholder_text(value)),
            None,
        )

    title = str(first(
        raw.get("title"), raw.get("name"), raw.get("track_title"),
        yt_info.get("title"), target,
    ))
    artist_value = first(
        raw.get("artist"), raw.get("artists"), raw.get("artist_name"),
        raw.get("performer"), raw.get("creator"), yt_info.get("artist"),
        raw.get("channel"), raw.get("uploader"),
    )
    if isinstance(artist_value, list):
        artist_value = ", ".join(str(value) for value in artist_value if value and not _is_placeholder_text(value))
    artist = str(artist_value or "Unknown Artist").strip()

    duration = _duration_seconds(raw)
    if not duration:
        duration = _duration_seconds(yt_info)
    album = first(raw.get("album"), raw.get("collection"), yt_info.get("album"))
    thumbnail = first(
        raw.get("thumbnail"), raw.get("thumbnail_url"), raw.get("cover"),
        raw.get("cover_url"), raw.get("artwork"), raw.get("artwork_url"),
        raw.get("image"), yt_info.get("thumbnail"),
        _youtube_thumbnail_url(str(video_id) if video_id else None),
    )

    try:
        def probe():
            completed = subprocess.run(
                [
                    "ffprobe", "-v", "quiet", "-print_format", "json",
                    "-show_format", "-show_streams", path,
                ],
                capture_output=True, text=True, timeout=15, check=True,
            )
            return json.loads(completed.stdout or "{}")

        data = await asyncio.to_thread(probe)
        fmt = data.get("format") or {}
        try:
            probed_duration = max(1, int(float(fmt.get("duration") or 0)))
            duration = probed_duration or duration
        except (TypeError, ValueError):
            pass
        tags = {str(k).lower(): str(v) for k, v in (fmt.get("tags") or {}).items()}
        if not _is_placeholder_text(tags.get("title")):
            title = tags["title"].strip()
        tag_artist = tags.get("artist") or tags.get("album_artist")
        if not _is_placeholder_text(tag_artist):
            artist = tag_artist.strip()
        if not _is_placeholder_text(tags.get("album")):
            album = tags["album"].strip()
    except Exception:
        log.debug("Annie media metadata probe unavailable", exc_info=True)

    final_webpage_url = first(
        yt_info.get("webpage_url"),
        raw.get("webpage_url"),
        raw.get("youtube_url"),
        raw.get("source_url"),
        f"https://www.youtube.com/watch?v={video_id}" if video_id and _YT_VIDEO_ID_RE.fullmatch(str(video_id)) else None,
        target,
    )

    return {
        "title": title,
        "artist": artist,
        "duration": duration,
        "album": album,
        "thumbnail": thumbnail,
        "media_path": path,
        "provider": "annie",
        "webpage_url": final_webpage_url,
        "query": target,
        "id": video_id,
        "isrc": None,
        "stream_url": None,
    }


async def resolve_youtube_metadata(target: str, prefer_official: bool = False) -> dict[str, Any]:
    """Resolve YouTube metadata using Data API first, yt-dlp/oEmbed second."""
    target = target.strip()
    if not target:
        raise ValueError("Empty video query")
    info = await _youtube_data_api_metadata(target, prefer_official=prefer_official)
    if info.get("id") and info.get("title"):
        return info
    fallback = await _yt_dlp_metadata(target, prefer_official)
    if fallback and (fallback.get("title") or fallback.get("id")):
        log.info("YouTube Data API unavailable/incomplete; yt-dlp supplied video metadata")
        return fallback
    vid = _youtube_video_id(target)
    if vid:
        oembed = await _youtube_oembed_metadata(vid)
        if oembed:
            return oembed
        return {
            "title": target,
            "artist": "YouTube",
            "thumbnail": _youtube_thumbnail_url(vid),
            "webpage_url": f"https://www.youtube.com/watch?v={vid}",
            "id": vid,
        }
    return {
        "title": target,
        "artist": "YouTube",
        "webpage_url": target,
        "id": None,
    }


async def resolve(query: str) -> dict[str, Any]:
    """Resolve and prepare audio through Annie."""
    target = query.strip()
    if not target:
        raise ValueError("Empty music query")
    return await _resolve_with_annie(target)


async def download_audio(info: dict[str, Any]) -> str:
    """Return an existing local file path or download audio via Annie."""
    existing = info.get("media_path")
    if existing and Path(existing).is_file():
        return str(existing)

    await ensure_headroom_async("annie_download", clear_caches_cb=clear_metadata_cache)
    query = str(
        info.get("webpage_url")
        if isinstance(info.get("webpage_url"), str) and info.get("webpage_url", "").startswith(("http://", "https://"))
        else info.get("query") or info.get("title") or ""
    ).strip()
    if not query:
        raise RuntimeError("No playable query or URL available for Annie")
    path = await annie.prepare_audio(query)
    info["media_path"] = path
    info["provider"] = "annie"
    return path


def cleanup_media(path: str | None) -> None:
    if not path:
        return
    p = Path(path)
    try:
        if p.exists():
            p.unlink()
        parent = p.parent
        if parent.name.startswith((
            "muichiro_seek_",
            "muichiro_video_",
            "muichiro_vc_video_",
            "muichiro_music_",
            "muichiro_art_",
            "muichiro_thumb_",
        )):
            try:
                parent.rmdir()
            except OSError:
                pass
    except OSError:
        pass

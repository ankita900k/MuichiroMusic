"""Annie-backed audio provider for Muichiro Music.

Audio downloads are handled exclusively by the Annie Music API.
Track metadata and search resolution use YouTube Data API v3 first,
falling back to yt-dlp metadata extraction only when needed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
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

# Shared HTTP session and bounded metadata cache.
_http_session: aiohttp.ClientSession | None = None
_http_session_lock = asyncio.Lock()
_meta_cache = BoundedTTLCache(max_size=YOUTUBE_META_MAX, ttl_seconds=YOUTUBE_META_TTL)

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
            "artwork_url", "image",
        ):
            value = item.get(key)
            if value not in (None, "", [], {}):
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
        parsed = urlparse(target)
        if parsed.hostname in {"youtu.be", "www.youtu.be"}:
            return parsed.path.strip("/").split("/")[0] or None
        if parsed.hostname and parsed.hostname.endswith("youtube.com"):
            if parsed.path == "/watch":
                return parse_qs(parsed.query).get("v", [None])[0]
            parts = [part for part in parsed.path.split("/") if part]
            if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live"}:
                return parts[1]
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


async def _youtube_data_api_metadata(target: str, prefer_official: bool = False) -> dict[str, Any]:
    """Fetch official YouTube metadata first; this never downloads media bytes."""
    key = (os.getenv("YOUTUBE_API_KEY") or "").strip()
    if not key:
        return {}
    cache_key = f"ytapi:{int(prefer_official)}:{target.strip().lower()}"
    cached = _meta_cache.get(cache_key)
    if cached is not None:
        return dict(cached)
    timeout = aiohttp.ClientTimeout(total=12, connect=4, sock_read=8)
    try:
        video_id = _youtube_video_id(target)
        session = await _get_http_session()
        if not video_id:
            search_queries = (
                [
                    normalize_song_query(target, "official"),
                    normalize_song_query(target, "official lyric"),
                ]
                if prefer_official
                else [target]
            )
            deduped_queries = list(dict.fromkeys(q for q in search_queries if q))
            best_video_id = None
            best_score = -10_000
            for q in deduped_queries:
                params = {
                    "part": "snippet",
                    "type": "video",
                    "maxResults": "6" if prefer_official else "1",
                    "q": q,
                    "key": key,
                    "regionCode": os.getenv("YOUTUBE_REGION_CODE", "IN"),
                    "relevanceLanguage": os.getenv("YOUTUBE_RELEVANCE_LANGUAGE", "en"),
                }
                if prefer_official:
                    params["videoCategoryId"] = "10"
                async with session.get(
                    "https://www.googleapis.com/youtube/v3/search",
                    params=params,
                    timeout=timeout,
                ) as response:
                    if response.status != 200:
                        log.warning("YouTube Data API search returned HTTP %s", response.status)
                        continue
                    payload = await response.json(content_type=None)
                items = payload.get("items") or []
                for item in items:
                    cand_id = (item.get("id") or {}).get("videoId")
                    if not cand_id:
                        continue
                    if not prefer_official:
                        best_video_id = cand_id
                        break
                    snippet = item.get("snippet") or {}
                    score = _score_search_candidate(
                        snippet.get("title") or "",
                        snippet.get("channelTitle") or "",
                        target,
                    )
                    if score > best_score:
                        best_score = score
                        best_video_id = cand_id
                if best_video_id and (not prefer_official or best_score >= 0):
                    break
            if not best_video_id:
                return {}
            video_id = best_video_id

        params = {"part": "snippet,contentDetails", "id": video_id, "key": key}
        async with session.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params=params,
            timeout=timeout,
        ) as response:
            if response.status != 200:
                log.warning("YouTube Data API videos.list returned HTTP %s", response.status)
                return {}
            payload = await response.json(content_type=None)
        items = payload.get("items") or []
        if not items:
            return {}
        item = items[0]
        snippet = item.get("snippet") or {}
        thumbs = snippet.get("thumbnails") or {}
        thumb = next(
            (
                thumbs.get(name, {}).get("url")
                for name in ("maxres", "standard", "high", "medium", "default")
                if thumbs.get(name, {}).get("url")
            ),
            None,
        )
        result = {
            "id": video_id,
            "title": snippet.get("title"),
            "artist": snippet.get("channelTitle"),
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
        "extract_flat": False,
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

        thumbnail = info.get("thumbnail")
        if not thumbnail:
            thumbs = info.get("thumbnails") or []
            if isinstance(thumbs, list):
                valid = [item for item in thumbs if isinstance(item, dict) and item.get("url")]
                if valid:
                    thumbnail = valid[-1]["url"]

        result = {
            "title": info.get("track") or info.get("title"),
            "artist": artist,
            "duration": info.get("duration"),
            "album": info.get("album"),
            "thumbnail": thumbnail,
            "webpage_url": info.get("webpage_url") or info.get("original_url"),
            "id": info.get("id"),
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

    def first(*values):
        return next((value for value in values if value not in (None, "", [], {})), None)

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
        artist_value = ", ".join(str(value) for value in artist_value if value)
    artist = str(artist_value or "Unknown Artist").strip()

    duration = _duration_seconds(raw)
    if not duration:
        duration = _duration_seconds(yt_info)
    album = first(raw.get("album"), raw.get("collection"), yt_info.get("album"))
    thumbnail = first(
        raw.get("thumbnail"), raw.get("thumbnail_url"), raw.get("cover"),
        raw.get("cover_url"), raw.get("artwork"), raw.get("artwork_url"),
        raw.get("image"), yt_info.get("thumbnail"),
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
        title = tags.get("title") or title
        artist = tags.get("artist") or tags.get("album_artist") or artist
        album = tags.get("album") or album
    except Exception:
        log.debug("Annie media metadata probe unavailable", exc_info=True)

    return {
        "title": title,
        "artist": artist,
        "duration": duration,
        "album": album,
        "thumbnail": thumbnail,
        "media_path": path,
        "provider": "annie",
        "webpage_url": yt_info.get("webpage_url") or target,
        "query": target,
        "id": yt_info.get("id"),
        "isrc": None,
        "stream_url": None,
    }


async def resolve_youtube_metadata(target: str, prefer_official: bool = False) -> dict[str, Any]:
    """Resolve YouTube metadata using Data API first, yt-dlp second."""
    target = target.strip()
    if not target:
        raise ValueError("Empty video query")
    info = await _youtube_data_api_metadata(target, prefer_official=prefer_official)
    if info.get("id") and info.get("title"):
        return info
    fallback = await _yt_dlp_metadata(target, prefer_official)
    if fallback:
        log.info("YouTube Data API unavailable/incomplete; yt-dlp supplied video metadata")
        return fallback
    return {
        "title": target,
        "artist": "YouTube",
        "webpage_url": target,
        "id": _youtube_video_id(target),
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

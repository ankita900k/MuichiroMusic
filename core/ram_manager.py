"""Render free-tier RAM management, concurrency tuning, temp cleanup, and keep-alive.

Inspired by VishalMusic's tuning.py and periodic GC/keep-alive loops, adapted
for Muichiro's webhook + music + games workload inside Render's 512 MB RAM limit.
"""
from __future__ import annotations

import asyncio
import ctypes
import gc
import logging
import os
import shutil
import sys
import tempfile
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Iterable

log = logging.getLogger("muichiro.ram")


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    try:
        return max(minimum, float(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


# Tuning defaults tailored for Render's 512 MB free-tier container.
RAM_LIMIT_MB = _env_int("RAM_LIMIT_MB", 512, 128)
RAM_SOFT_TRIM_MB = _env_int("RAM_SOFT_TRIM_MB", 300, 64)
RAM_PRELOAD_SKIP_MB = _env_int("RAM_PRELOAD_SKIP_MB", 310, 64)
RAM_WARN_MB = _env_int("RAM_WARN_MB", 340, 64)
RAM_CRITICAL_MB = _env_int("RAM_CRITICAL_MB", 420, 96)

MAX_CONCURRENT_DOWNLOADS = _env_int("MAX_CONCURRENT_DOWNLOADS", 1, 1)
MAX_CONCURRENT_MEDIA_OPS = _env_int("MAX_CONCURRENT_MEDIA_OPS", 1, 1)
CHUNK_SIZE = _env_int("CHUNK_SIZE", 128 * 1024, 32 * 1024)
MAX_DOWNLOAD_BYTES = _env_int("MAX_DOWNLOAD_MB", 80, 5) * 1024 * 1024
MAX_THUMBNAIL_BYTES = _env_int("MAX_THUMBNAIL_MB", 2, 1) * 1024 * 1024

YTDLP_TIMEOUT = _env_int("YTDLP_TIMEOUT", 25, 5)
YOUTUBE_META_TTL = _env_int("YOUTUBE_META_TTL", 600, 30)
YOUTUBE_META_MAX = _env_int("YOUTUBE_META_MAX", 192, 16)

GC_INTERVAL_SECONDS = _env_int("GC_INTERVAL_SECONDS", 90, 30)
WATCHDOG_PRESSURE_INTERVAL = _env_int("WATCHDOG_PRESSURE_INTERVAL", 45, 15)
TRIM_DEBOUNCE_SECONDS = _env_float("TRIM_DEBOUNCE_SECONDS", 10.0, 1.0)
TEMP_FILE_MAX_AGE_SECONDS = _env_int("TEMP_FILE_MAX_AGE_SECONDS", 1200, 60)

FFMPEG_THREADS = _env_int("FFMPEG_THREADS", 1, 1)
FFMPEG_VIDEO_TIMEOUT = _env_int("FFMPEG_VIDEO_TIMEOUT", 300, 30)

TEMP_PREFIXES = (
    "muichiro_music_",
    "muichiro_video_",
    "muichiro_vc_video_",
    "muichiro_seek_",
    "muichiro_art_",
    "muichiro_thumb_",
)

DOWNLOAD_SEM = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
MEDIA_SEM = asyncio.Semaphore(MAX_CONCURRENT_MEDIA_OPS)

_last_trim_monotonic: float = 0.0
_gc_configured = False

_libc: Any = None
_libc_checked = False


def _get_libc():
    global _libc, _libc_checked
    if _libc_checked:
        return _libc
    _libc_checked = True
    if sys.platform.startswith("linux"):
        try:
            libc = ctypes.CDLL("libc.so.6")
            libc.malloc_trim.argtypes = [ctypes.c_size_t]
            libc.malloc_trim.restype = ctypes.c_int
            _libc = libc
        except Exception:
            _libc = None
    return _libc


def get_memory_mb() -> float:
    """Return current process RSS in MB without requiring psutil."""
    # Preferred on Linux containers (exact live RSS matching Render's meter).
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", "r", encoding="utf-8") as status_file:
                for line in status_file:
                    if line.startswith("VmRSS:"):
                        kb = float(line.split()[1])
                        return round(kb / 1024.0, 2)
        except OSError:
            pass

    try:
        import psutil  # type: ignore

        return round(psutil.Process().memory_info().rss / (1024.0 * 1024.0), 2)
    except Exception:
        pass

    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KB, macOS reports bytes.
        divisor = 1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0
        return round(float(usage) / divisor, 2)
    except Exception:
        return 0.0


def _collect_temp_stats() -> tuple[int, float]:
    tmp_dir = Path(tempfile.gettempdir())
    count = 0
    total_bytes = 0
    try:
        for entry in tmp_dir.iterdir():
            if not entry.name.startswith(TEMP_PREFIXES):
                continue
            if entry.is_file():
                count += 1
                try:
                    total_bytes += entry.stat().st_size
                except OSError:
                    pass
            elif entry.is_dir():
                for child in entry.rglob("*"):
                    if child.is_file():
                        count += 1
                        try:
                            total_bytes += child.stat().st_size
                        except OSError:
                            pass
    except OSError:
        pass
    return count, round(total_bytes / (1024.0 * 1024.0), 2)


def get_memory_snapshot() -> dict[str, Any]:
    rss_mb = get_memory_mb()
    percent = round((rss_mb / RAM_LIMIT_MB) * 100.0, 1) if RAM_LIMIT_MB > 0 else 0.0
    if rss_mb >= RAM_CRITICAL_MB:
        status = "critical"
    elif rss_mb >= RAM_WARN_MB:
        status = "warning"
    else:
        status = "ok"
    temp_files, temp_mb = _collect_temp_stats()
    return {
        "rss_mb": rss_mb,
        "limit_mb": RAM_LIMIT_MB,
        "soft_trim_mb": RAM_SOFT_TRIM_MB,
        "preload_skip_mb": RAM_PRELOAD_SKIP_MB,
        "warn_mb": RAM_WARN_MB,
        "critical_mb": RAM_CRITICAL_MB,
        "percent": percent,
        "status": status,
        "max_concurrent_downloads": MAX_CONCURRENT_DOWNLOADS,
        "max_concurrent_media_ops": MAX_CONCURRENT_MEDIA_OPS,
        "temp_files": temp_files,
        "temp_mb": temp_mb,
        "gc_counts": gc.get_count(),
        "gc_collections": tuple(s.get("collections", 0) for s in gc.get_stats()),
    }


def configure_gc_for_low_ram() -> None:
    """Tune CPython GC thresholds once at startup for 512 MB containers."""
    global _gc_configured
    if _gc_configured:
        return
    _gc_configured = True
    try:
        # Collect cyclic garbage earlier than defaults (700, 10, 10).
        gc.set_threshold(500, 8, 8)
    except Exception:
        pass


def should_skip_preload() -> bool:
    """Return True when RSS is high enough that background preloading risks OOM."""
    rss_mb = get_memory_mb()
    return rss_mb > 0 and rss_mb >= RAM_PRELOAD_SKIP_MB


def ensure_headroom(
    context: str = "media",
    clear_caches_cb: Callable[[], None] | None = None,
) -> dict[str, Any] | None:
    """Pre-flight reactive guard: trim RAM before heavy music/FFmpeg/Pillow spikes."""
    global _last_trim_monotonic
    rss_mb = get_memory_mb()
    if rss_mb <= 0 or rss_mb < RAM_SOFT_TRIM_MB:
        return None
    now = time.monotonic()
    if (now - _last_trim_monotonic) < TRIM_DEBOUNCE_SECONDS and rss_mb < RAM_CRITICAL_MB:
        return None
    _last_trim_monotonic = now
    aggressive = rss_mb >= RAM_WARN_MB
    return trim_memory(
        reason=f"preflight:{context}",
        aggressive=aggressive,
        clear_caches_cb=clear_caches_cb,
    )


async def ensure_headroom_async(
    context: str = "media",
    clear_caches_cb: Callable[[], None] | None = None,
) -> dict[str, Any] | None:
    """Non-blocking wrapper for pre-flight RAM guard inside async music handlers."""
    rss_mb = get_memory_mb()
    if rss_mb <= 0 or rss_mb < RAM_SOFT_TRIM_MB:
        return None
    return await asyncio.to_thread(ensure_headroom, context, clear_caches_cb)


def release_after_media(
    context: str = "media",
    clear_caches_cb: Callable[[], None] | None = None,
) -> None:
    """Lightweight post-operation reclamation right after heavy media work."""
    global _last_trim_monotonic
    try:
        gc.collect(0)
        rss_mb = get_memory_mb()
        now = time.monotonic()
        if rss_mb >= RAM_SOFT_TRIM_MB and (
            rss_mb >= RAM_CRITICAL_MB or (now - _last_trim_monotonic) >= TRIM_DEBOUNCE_SECONDS
        ):
            _last_trim_monotonic = now
            trim_memory(
                reason=f"post:{context}",
                aggressive=(rss_mb >= RAM_WARN_MB),
                clear_caches_cb=clear_caches_cb,
            )
        else:
            _malloc_trim()
    except Exception:
        pass


def _active_media_paths(extra_protected: Iterable[str] | None = None) -> set[str]:
    protected: set[str] = set()
    if extra_protected:
        for item in extra_protected:
            if item:
                try:
                    protected.add(str(Path(item).resolve()))
                except OSError:
                    protected.add(str(item))
    music_manager = sys.modules.get("music.manager")
    if music_manager is not None:
        try:
            for item in music_manager.player_manager.active_media_paths():
                if item:
                    try:
                        protected.add(str(Path(item).resolve()))
                    except OSError:
                        protected.add(str(item))
        except Exception:
            pass
    return protected


def cleanup_stale_temp_files(
    max_age_seconds: int | None = None,
    force_all: bool = False,
    protected_paths: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Remove orphaned Muichiro temp files/directories without touching active tracks."""
    age_limit = TEMP_FILE_MAX_AGE_SECONDS if max_age_seconds is None else max(0, int(max_age_seconds))
    now = time.time()
    tmp_dir = Path(tempfile.gettempdir())
    protected = set() if force_all else _active_media_paths(protected_paths)
    removed_files = 0
    removed_bytes = 0

    try:
        entries = list(tmp_dir.iterdir())
    except OSError:
        return {"removed_files": 0, "freed_mb": 0.0}

    for entry in entries:
        if not entry.name.startswith(TEMP_PREFIXES):
            continue
        try:
            resolved = str(entry.resolve())
        except OSError:
            resolved = str(entry)
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue
        if not force_all and (now - mtime) < age_limit:
            continue

        if entry.is_file():
            if resolved in protected:
                continue
            try:
                size = entry.stat().st_size
                entry.unlink(missing_ok=True)
                removed_files += 1
                removed_bytes += size
            except OSError:
                pass
        elif entry.is_dir():
            # Skip directory if any child file is still actively used.
            has_protected = False
            dir_bytes = 0
            dir_files = 0
            try:
                for child in entry.rglob("*"):
                    if not child.is_file():
                        continue
                    try:
                        child_resolved = str(child.resolve())
                    except OSError:
                        child_resolved = str(child)
                    if child_resolved in protected:
                        has_protected = True
                        break
                    dir_files += 1
                    try:
                        dir_bytes += child.stat().st_size
                    except OSError:
                        pass
                if has_protected:
                    continue
                shutil.rmtree(entry, ignore_errors=True)
                removed_files += dir_files
                removed_bytes += dir_bytes
            except OSError:
                pass

    return {
        "removed_files": removed_files,
        "freed_mb": round(removed_bytes / (1024.0 * 1024.0), 2),
    }


def _malloc_trim() -> bool:
    libc = _get_libc()
    if libc is None:
        return False
    try:
        return bool(libc.malloc_trim(0))
    except Exception:
        return False


def _cleanup_stale_in_memory_state(aggressive: bool = False) -> dict[str, int]:
    """Prune expired caches, finished tasks, and idle per-chat locks safely.

    Uses sys.modules lookups so RAM trimming never imports heavy modules that
    aren't already loaded in memory.
    """
    now_wall = time.time()
    now_mono = time.monotonic()
    stats = {
        "expired_hunt_entries": 0,
        "done_hunt_tasks": 0,
        "idle_locks": 0,
        "expired_caches": 0,
        "uno_orphans": 0,
    }

    # 1. Demon Slayer Hunt: expired cooldowns and completed background tasks.
    dh = sys.modules.get("features.demonslayer_hunt")
    if dh is not None:
        try:
            expired_cids = [
                cid for cid, exp in list(dh.RECENTLY_ENDED.items())
                if isinstance(exp, (int, float)) and exp < now_wall
            ]
            for cid in expired_cids:
                dh.RECENTLY_ENDED.pop(cid, None)
            stats["expired_hunt_entries"] = len(expired_cids)

            done_tasks = [
                cid for cid, task in list(dh.hunt_tasks.items())
                if task is None or (hasattr(task, "done") and task.done())
            ]
            for cid in done_tasks:
                dh.hunt_tasks.pop(cid, None)
            stats["done_hunt_tasks"] = len(done_tasks)
        except Exception:
            pass

    # 2. TagAll: unlocked locks for chats where TagAll is no longer running.
    tagall_mod = sys.modules.get("handlers.tagall")
    if tagall_mod is not None:
        try:
            for cid, lock in list(tagall_mod.tagall_locks.items()):
                if not tagall_mod.tagall_running.get(cid) and not lock.locked():
                    tagall_mod.tagall_locks.pop(cid, None)
                    stats["idle_locks"] += 1
        except Exception:
            pass

    # 3. Music assistant join locks: remove unlocked locks for inactive chats.
    music_handlers = sys.modules.get("music.handlers")
    music_manager = sys.modules.get("music.manager")
    if music_handlers is not None and music_manager is not None:
        try:
            active_ids = {int(cid) for cid in music_manager.player_manager.active_chats()}
            for cid, lock in list(music_handlers._assistant_join_locks.items()):
                if int(cid) not in active_ids and not lock.locked():
                    music_handlers._assistant_join_locks.pop(cid, None)
                    stats["idle_locks"] += 1
        except Exception:
            pass

    # 4. Owner settings TTL cache.
    owner_settings = sys.modules.get("core.owner_settings")
    if owner_settings is not None:
        try:
            if aggressive:
                stats["expired_caches"] += len(owner_settings._cache)
                owner_settings._cache.clear()
            else:
                expired_keys = [
                    k for k, (exp, _) in list(owner_settings._cache.items())
                    if now_mono >= exp
                ]
                for k in expired_keys:
                    owner_settings._cache.pop(k, None)
                stats["expired_caches"] += len(expired_keys)
        except Exception:
            pass

    # 5. AutoPlay status cache (bound to 256) and expired Groq model cooldowns.
    autoplay = sys.modules.get("music.autoplay")
    if autoplay is not None:
        try:
            expired_status = [
                cid for cid, (exp, _) in list(autoplay._status_cache.items())
                if now_mono >= exp
            ]
            for cid in expired_status:
                autoplay._status_cache.pop(cid, None)
            if len(autoplay._status_cache) > 256:
                overflow = len(autoplay._status_cache) - 256
                for cid in list(autoplay._status_cache.keys())[:overflow]:
                    autoplay._status_cache.pop(cid, None)
            stats["expired_caches"] += len(expired_status)

            expired_cd = [
                model for model, exp in list(autoplay._GROQ_MODEL_COOLDOWNS.items())
                if now_mono >= exp
            ]
            for model in expired_cd:
                autoplay._GROQ_MODEL_COOLDOWNS.pop(model, None)
            stats["expired_caches"] += len(expired_cd)
        except Exception:
            pass

    # 6. Utilities sticker cache (expired or aggressive trim).
    utilities = sys.modules.get("handlers.utilities")
    if utilities is not None:
        try:
            if utilities._cached_stickers and (
                aggressive or now_mono >= utilities._cached_stickers_until
            ):
                utilities._cached_stickers.clear()
                utilities._cached_stickers_until = 0.0
                stats["expired_caches"] += 1
        except Exception:
            pass

    # 7. Games points in-memory fallback dict (PostgreSQL is source of truth).
    if aggressive:
        game_points = sys.modules.get("games.points")
        if game_points is not None:
            try:
                for bucket in game_points._mem_store.values():
                    stats["expired_caches"] += len(bucket)
                    bucket.clear()
            except Exception:
                pass

    # 8. Inline UNO: remove orphaned player_games refs and expired recent_inline.
    uno_engine = sys.modules.get("games.uno.engine")
    if uno_engine is not None:
        try:
            for uid, game in list(uno_engine.player_games.items()):
                if uno_engine.games.get(getattr(game, "chat_id", None)) is not game or getattr(game, "closed", False):
                    uno_engine.player_games.pop(uid, None)
                    stats["uno_orphans"] += 1
            for game in list(uno_engine.games.values()):
                stale_inline = [
                    uid for uid, (exp, _) in list(getattr(game, "recent_inline", {}).items())
                    if now_mono - exp > 120.0
                ]
                for uid in stale_inline:
                    game.recent_inline.pop(uid, None)
        except Exception:
            pass

    # 9. GC Manager: prune flood trackers, join bursts, expired captchas & warns.
    gc_mod = sys.modules.get("gc_manager")
    if gc_mod is not None:
        try:
            stats["gc_pruned"] = int(gc_mod.prune_runtime_state() or 0)
            if aggressive:
                gc_mod.clear_caches()
        except Exception:
            pass

    return stats


def trim_memory(
    reason: str = "scheduled",
    aggressive: bool = False,
    clear_caches_cb: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run Python GC, stale-state pruning, glibc heap trim, idle player eviction, and temp cleanup."""
    before_mb = get_memory_mb()
    if aggressive and clear_caches_cb is not None:
        try:
            clear_caches_cb()
        except Exception:
            pass

    idle_evicted = 0
    autoplay_evicted = 0
    music_manager = sys.modules.get("music.manager")
    if music_manager is not None:
        try:
            pm = music_manager.player_manager
            idle_evicted = pm.cleanup_idle_chats()
            autoplay = sys.modules.get("music.autoplay")
            if autoplay is not None:
                try:
                    active_ids = {int(cid) for cid in pm.active_chats()}
                    autoplay_evicted = autoplay.evict_inactive_chats(active_ids)
                except Exception:
                    pass
        except Exception:
            pass

    state_pruned = _cleanup_stale_in_memory_state(aggressive=aggressive)
    total_state_pruned = sum(state_pruned.values())

    temp_result = cleanup_stale_temp_files(
        max_age_seconds=300 if aggressive else TEMP_FILE_MAX_AGE_SECONDS
    )
    collected = gc.collect()
    if aggressive:
        # Second pass catches cyclic references released by first pass.
        collected += gc.collect()
    trimmed = _malloc_trim()
    after_mb = get_memory_mb()

    if (
        aggressive
        or temp_result["removed_files"] > 0
        or idle_evicted > 0
        or autoplay_evicted > 0
        or total_state_pruned > 0
    ):
        log.info(
            "RAM trim (%s): %.1f -> %.1f MB | gc=%d | glibc_trim=%s | idle_evicted=%d | ap_evicted=%d | pruned=%d | temp_removed=%d (%.2f MB)",
            reason,
            before_mb,
            after_mb,
            collected,
            trimmed,
            idle_evicted,
            autoplay_evicted,
            total_state_pruned,
            temp_result["removed_files"],
            temp_result["freed_mb"],
        )

    return {
        "reason": reason,
        "before_mb": before_mb,
        "after_mb": after_mb,
        "gc_collected": collected,
        "glibc_trimmed": trimmed,
        "idle_evicted": idle_evicted,
        "autoplay_evicted": autoplay_evicted,
        "state_pruned": state_pruned,
        **temp_result,
    }


async def memory_watchdog_loop(
    interval_seconds: int | None = None,
    clear_caches_cb: Callable[[], None] | None = None,
    critical_async_cb: Callable[[], Any] | None = None,
) -> None:
    """Adaptive GC/temp cleanup and RSS watchdog tuned for Render free tier."""
    base_interval = max(30, interval_seconds or GC_INTERVAL_SECONDS)
    next_sleep = base_interval
    log.info(
        "RAM watchdog started (interval=%ds, pressure_interval=%ds, soft=%dMB, warn=%dMB, critical=%dMB, limit=%dMB, max_dl=%d, max_media=%d)",
        base_interval,
        WATCHDOG_PRESSURE_INTERVAL,
        RAM_SOFT_TRIM_MB,
        RAM_WARN_MB,
        RAM_CRITICAL_MB,
        RAM_LIMIT_MB,
        MAX_CONCURRENT_DOWNLOADS,
        MAX_CONCURRENT_MEDIA_OPS,
    )
    try:
        while True:
            await asyncio.sleep(next_sleep)
            snap = get_memory_snapshot()
            rss_mb = snap["rss_mb"]
            aggressive = rss_mb >= RAM_WARN_MB
            result = await asyncio.to_thread(
                trim_memory,
                "pressure" if aggressive else "scheduled",
                aggressive,
                clear_caches_cb,
            )
            if result["after_mb"] >= RAM_CRITICAL_MB and critical_async_cb is not None:
                try:
                    maybe_coro = critical_async_cb()
                    if asyncio.iscoroutine(maybe_coro):
                        await maybe_coro
                except Exception:
                    pass
                await asyncio.to_thread(gc.collect)
                await asyncio.to_thread(_malloc_trim)
                result["after_mb"] = get_memory_mb()
            # Wake up sooner whenever RSS stays elevated.
            next_sleep = (
                WATCHDOG_PRESSURE_INTERVAL
                if result["after_mb"] >= RAM_SOFT_TRIM_MB
                else base_interval
            )
            if result["after_mb"] >= RAM_CRITICAL_MB:
                log.warning(
                    "CRITICAL RAM usage: %.1f / %d MB (%.1f%%). Consider lowering MAX_CONCURRENT_DOWNLOADS or upgrading plan.",
                    result["after_mb"],
                    RAM_LIMIT_MB,
                    (result["after_mb"] / RAM_LIMIT_MB) * 100.0,
                )
            elif result["after_mb"] >= RAM_WARN_MB:
                log.warning(
                    "Elevated RAM usage: %.1f / %d MB (%.1f%%).",
                    result["after_mb"],
                    RAM_LIMIT_MB,
                    (result["after_mb"] / RAM_LIMIT_MB) * 100.0,
                )
    except asyncio.CancelledError:
        return


async def keepalive_ping_loop() -> None:
    """Optional Render free-tier keep-alive loop (inspired by VishalMusic).

    No-op unless KEEPALIVE_URL is configured (e.g. https://your-app.onrender.com).
    """
    url = (os.getenv("KEEPALIVE_URL") or "").strip().rstrip("/")
    if not url:
        return

    interval = _env_int("KEEPALIVE_INTERVAL", 600, 60)
    target = f"{url}/health"
    log.info("Keep-alive enabled: pinging %s every %ds", target, interval)

    import aiohttp

    timeout = aiohttp.ClientTimeout(total=20, connect=8, sock_read=12)
    try:
        while True:
            await asyncio.sleep(interval)
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(target) as response:
                        if response.status != 200:
                            log.warning("Keep-alive ping returned HTTP %s", response.status)
            except Exception as exc:
                log.warning("Keep-alive ping failed: %s", type(exc).__name__)
    except asyncio.CancelledError:
        return


class BoundedTTLCache:
    """Small LRU + TTL cache to prevent unbounded memory growth."""

    def __init__(self, max_size: int = 256, ttl_seconds: int = 600):
        self.max_size = max(1, int(max_size))
        self.ttl_seconds = max(1, int(ttl_seconds))
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires_at, value = item
        if time.monotonic() >= expires_at:
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: Any) -> None:
        expires_at = time.monotonic() + self.ttl_seconds
        self._data[key] = (expires_at, value)
        self._data.move_to_end(key)
        while len(self._data) > self.max_size:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)

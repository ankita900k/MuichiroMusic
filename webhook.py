"""Lightweight FastAPI Telegram webhook server optimized for Render's 512 MB tier.

Key optimizations:
- All heavy HTML/CSS/JS web dashboards removed (stops multi-GB HTTP polling drain).
- GZip compression enabled for JSON responses.
- Drops pending Telegram updates on boot (drop_pending_updates=True) and ignores
  stale pre-restart/old message commands + duplicate update_id retries before
  constructing Update objects or queuing them.
- Bounded update_queue backpressure and request body size limit.
"""
from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
import os
import secrets
import time
from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from telegram import Update

import bot
from core import monitoring, ram_manager
from core.clients import close_shared_clients
from features.demonslayer_hunt import initialize_demon_hunt
from music import runtime as music_runtime
from music.annie import annie
from music.autoplay import clear_caches as clear_autoplay_caches
from music.downloader import clear_metadata_cache, close_http_session
from music.handlers import on_chat_update, on_stream_end
from music.voice import VoiceChat


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


def _clear_all_caches() -> None:
    clear_metadata_cache()
    clear_autoplay_caches()
    import sys

    gc_mod = sys.modules.get("gc_manager")
    if gc_mod is not None:
        try:
            gc_mod.clear_caches()
        except Exception:
            pass


async def _close_idle_http_sessions() -> None:
    """Close idle outbound aiohttp sessions under critical RAM pressure."""
    try:
        if not ram_manager.DOWNLOAD_SEM.locked():
            await close_http_session()
            await annie.close_session()
    except Exception:
        pass


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=500)

monitor_security = HTTPBasic()
WEBHOOK_URL = os.environ.get("WEBHOOK_URL") or os.environ.get("RENDER_EXTERNAL_URL")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET")

# Restart / stale-update & dedup configuration.
DROP_PENDING_UPDATES_ON_BOOT = _env_bool("DROP_PENDING_UPDATES_ON_BOOT", True)
IGNORE_OLD_UPDATES = _env_bool("IGNORE_OLD_UPDATES", True)
OLD_UPDATE_GRACE_SECONDS = _env_int("OLD_UPDATE_GRACE_SECONDS", 10, 0)
MAX_UPDATE_AGE_SECONDS = _env_int("MAX_UPDATE_AGE_SECONDS", 600, 15)
UPDATE_DEDUP_SIZE = _env_int("UPDATE_DEDUP_SIZE", 500, 50)
UPDATE_QUEUE_MAXSIZE = _env_int("UPDATE_QUEUE_MAXSIZE", 100, 10)
MAX_WEBHOOK_BODY_BYTES = _env_int("MAX_WEBHOOK_BODY_BYTES", 1024 * 1024, 65536)

ptb_app = None
_background_tasks: list[asyncio.Task] = []
_service_boot_wall: float = time.time()
_service_boot_mono: float = time.monotonic()
_seen_update_ids: OrderedDict[int, None] = OrderedDict()
_webhook_stats: dict[str, int] = {
    "accepted": 0,
    "ignored_stale": 0,
    "ignored_duplicate": 0,
    "ignored_backpressure": 0,
}


def _extract_update_timestamp(payload: dict) -> int | None:
    """Return send/edit Unix timestamp for message-like updates only.

    Intentionally excludes callback_query.message.date because that is when the
    original inline menu was sent, NOT when the user tapped the button.
    """
    for key in ("message", "channel_post"):
        obj = payload.get(key)
        if isinstance(obj, dict):
            ts = obj.get("date")
            if isinstance(ts, (int, float)):
                return int(ts)
    for key in ("edited_message", "edited_channel_post"):
        obj = payload.get(key)
        if isinstance(obj, dict):
            ts = obj.get("edit_date") or obj.get("date")
            if isinstance(ts, (int, float)):
                return int(ts)
    return None


def _is_stale_update(payload: dict) -> bool:
    if not IGNORE_OLD_UPDATES:
        return False
    ts = _extract_update_timestamp(payload)
    if ts is None:
        return False
    # Ignore anything sent before this server booted (with small clock-skew grace).
    if ts < (_service_boot_wall - OLD_UPDATE_GRACE_SECONDS):
        return True
    # Also ignore delayed updates older than MAX_UPDATE_AGE_SECONDS while running.
    if (time.time() - ts) > MAX_UPDATE_AGE_SECONDS:
        return True
    return False


def _is_duplicate_update(update_id: object) -> bool:
    if not isinstance(update_id, int):
        return False
    if update_id in _seen_update_ids:
        _seen_update_ids.move_to_end(update_id)
        return True
    _seen_update_ids[update_id] = None
    while len(_seen_update_ids) > UPDATE_DEDUP_SIZE:
        _seen_update_ids.popitem(last=False)
    return False


def require_monitor_auth(credentials: HTTPBasicCredentials = Depends(monitor_security)):
    accounts = [
        (
            "owner",
            os.environ.get("MONITOR_OWNER_USERNAME", os.environ.get("MONITOR_USERNAME", "")).strip(),
            os.environ.get("MONITOR_OWNER_PASSWORD", os.environ.get("MONITOR_PASSWORD", "")),
        ),
        (
            "viewer",
            os.environ.get("MONITOR_VIEWER_USERNAME", "").strip(),
            os.environ.get("MONITOR_VIEWER_PASSWORD", ""),
        ),
    ]
    configured = [(role, user, password) for role, user, password in accounts if user and password]
    if not configured:
        raise HTTPException(
            status_code=503,
            detail="Configure MONITOR_OWNER_USERNAME/PASSWORD to access monitoring endpoints.",
        )
    for role, user, password in configured:
        valid_user = secrets.compare_digest(credentials.username.encode("utf-8"), user.encode("utf-8"))
        valid_password = secrets.compare_digest(credentials.password.encode("utf-8"), password.encode("utf-8"))
        if valid_user and valid_password:
            return {"username": user, "role": role}
    raise HTTPException(
        status_code=401,
        detail="Invalid monitoring credentials",
        headers={"WWW-Authenticate": "Basic"},
    )


@app.get("/")
async def home():
    """Minimal JSON root response (heavy HTML/JS dashboard removed to save RAM & bandwidth)."""
    return {
        "service": "muichiro-allinone",
        "status": "online",
        "uptime_seconds": int(time.monotonic() - _service_boot_mono),
    }


@app.get("/health")
async def health():
    # Liveness endpoint: keep Render's process check independent from DB outages.
    return {"status": "alive"}


@app.get("/health/database")
async def database_health():
    from core.database import get_status, health_check
    from core.emergency_journal import get_status as get_journal_status

    healthy = health_check()
    status = get_status()
    journal_status = get_journal_status()
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={
            "status": "connected" if healthy else "degraded",
            "backend": status.get("backend"),
            "generation": status.get("generation"),
            "emergency_journal_configured": journal_status.get("configured", False),
        },
    )


@app.get("/monitor/ram")
async def monitor_ram(account: dict = Depends(require_monitor_auth)):
    return {
        "memory": ram_manager.get_memory_snapshot(),
        "webhook": {
            **_webhook_stats,
            "boot_timestamp": int(_service_boot_wall),
            "ignore_old_updates": IGNORE_OLD_UPDATES,
            "dedup_cache_size": len(_seen_update_ids),
            "queue_size": ptb_app.update_queue.qsize() if ptb_app is not None else 0,
        },
        "monitor_db_enabled": monitoring.MONITOR_DB_ENABLED,
        "role": account["role"],
    }


@app.post("/monitor/ram/trim")
async def monitor_ram_trim(account: dict = Depends(require_monitor_auth)):
    if account["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner access required.")
    result = await asyncio.to_thread(
        ram_manager.trim_memory,
        "manual",
        True,
        _clear_all_caches,
    )
    await _close_idle_http_sessions()
    monitoring.activity_event(f"Manual RAM trim triggered by {account['username']}.", "INFO")
    return result


@app.get("/monitor/data")
async def monitor_data(account: dict = Depends(require_monitor_auth), limit: int = 50):
    safe_limit = max(10, min(int(limit), 100))
    data = monitoring.snapshot(limit=safe_limit)
    data["role"] = account["role"]
    data["memory"] = ram_manager.get_memory_snapshot()
    return data


@app.post("/monitor/clear")
async def monitor_clear(account: dict = Depends(require_monitor_auth)):
    if account["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner access required.")
    count = monitoring.clear_logs()
    return {"ok": True, "deleted": count}


@app.post("/telegram")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    if WEBHOOK_SECRET and x_telegram_bot_api_secret_token != WEBHOOK_SECRET:
        raise HTTPException(status_code=403, detail="Forbidden")

    if ptb_app is None:
        return JSONResponse(status_code=503, content={"ok": False, "error": "starting"})

    # Reject oversized payloads before parsing JSON into RAM.
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_WEBHOOK_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Payload too large")
        except ValueError:
            pass

    body = await request.body()
    if len(body) > MAX_WEBHOOK_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")

    try:
        data = json.loads(body)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid update payload")

    # Drop duplicate Telegram retries and stale commands from before restart.
    if _is_duplicate_update(data.get("update_id")):
        _webhook_stats["ignored_duplicate"] += 1
        return {"ok": True, "ignored": "duplicate"}

    if _is_stale_update(data):
        _webhook_stats["ignored_stale"] += 1
        return {"ok": True, "ignored": "stale"}

    # Backpressure guard: prevent update_queue from growing unbounded in RAM.
    if ptb_app.update_queue.qsize() >= UPDATE_QUEUE_MAXSIZE:
        _webhook_stats["ignored_backpressure"] += 1
        return {"ok": True, "ignored": "backpressure"}

    update = Update.de_json(data, ptb_app.bot)
    if monitoring.MONITOR_DB_ENABLED:
        summary = monitoring.describe_update(update)
        if summary:
            monitoring.activity_event(summary)

    _webhook_stats["accepted"] += 1
    await ptb_app.update_queue.put(update)
    return {"ok": True}


@app.on_event("startup")
async def startup():
    global ptb_app, _service_boot_wall, _service_boot_mono

    _service_boot_wall = time.time()
    _service_boot_mono = time.monotonic()
    _seen_update_ids.clear()

    monitoring.install_render_capture()
    monitoring.activity_event("Muichiro service startup beginning.")

    # Tune CPython GC early for low-RAM containers (Render 512 MB free tier).
    ram_manager.configure_gc_for_low_ram()

    # Sweep orphaned temp files from any previous crash/restart before booting.
    cleaned = ram_manager.cleanup_stale_temp_files(force_all=True)
    if cleaned["removed_files"]:
        print(f"🧹 Cleaned {cleaned['removed_files']} orphaned temp file(s) ({cleaned['freed_mb']} MB)")

    # Build bot application and all handlers.
    ptb_app = bot.main()
    print("Bot application created ✅")

    await ptb_app.initialize()
    await ptb_app.start()
    print("PTB application started ✅")

    # Start the separate MTProto user-session client used for voice-chat playback.
    try:
        api_id = int(os.environ.get("API_ID", "0"))
    except ValueError:
        api_id = 0

    try:
        music_runtime.voice = VoiceChat(
            api_id=api_id,
            api_hash=os.environ.get("API_HASH", ""),
            session_string=os.environ.get("SESSION_STRING", ""),
        )
        await music_runtime.voice.start()
        music_runtime.voice.register_stream_end(
            lambda chat_id: on_stream_end(chat_id, ptb_app.bot)
        )
        music_runtime.voice.register_chat_update(
            lambda chat_id, status: on_chat_update(chat_id, status, ptb_app.bot)
        )
        print("Music VC layer started ✅")
    except Exception as exc:
        music_runtime.voice = None
        print(f"⚠️ Music VC layer disabled at startup: {type(exc).__name__}: {exc}")

    # Background RAM watchdog & optional Render free-tier keep-alive loop.
    _background_tasks.clear()
    _background_tasks.append(
        asyncio.create_task(
            ram_manager.memory_watchdog_loop(
                clear_caches_cb=_clear_all_caches,
                critical_async_cb=_close_idle_http_sessions,
            ),
            name="muichiro-ram-watchdog",
        )
    )
    if (os.environ.get("KEEPALIVE_URL") or "").strip():
        _background_tasks.append(
            asyncio.create_task(
                ram_manager.keepalive_ping_loop(),
                name="muichiro-keepalive",
            )
        )

    await initialize_demon_hunt(ptb_app)
    print("Demon hunt ready")

    # Trim startup imports/temporary allocations before serving traffic.
    startup_trim = await asyncio.to_thread(ram_manager.trim_memory, "startup", False, None)
    print(f"🧠 Post-startup RAM: {startup_trim['after_mb']} / {ram_manager.RAM_LIMIT_MB} MB")

    if not WEBHOOK_URL:
        print("⚠️ WEBHOOK_URL not configured.")
        print("🌐 Local webhook server is running (JSON-only mode).")
        return

    webhook_endpoint = WEBHOOK_URL.rstrip("/") + "/telegram"

    await ptb_app.bot.set_webhook(
        url=webhook_endpoint,
        allowed_updates=Update.ALL_TYPES,
        secret_token=WEBHOOK_SECRET,
        drop_pending_updates=DROP_PENDING_UPDATES_ON_BOOT,
    )

    print("====================================")
    print("🌐 MUICHIRO WEBHOOK STARTED (LITE)")
    print("====================================")
    print(f"Webhook: {webhook_endpoint}")
    print(
        f"Drop pending on boot: {DROP_PENDING_UPDATES_ON_BOOT} | "
        f"Ignore old updates: {IGNORE_OLD_UPDATES} (grace={OLD_UPDATE_GRACE_SECONDS}s, max_age={MAX_UPDATE_AGE_SECONDS}s)"
    )
    print("Web UI: DISABLED (JSON-only low-RAM mode)")
    print("Status: ONLINE ✅")
    print("====================================")


@app.on_event("shutdown")
async def shutdown():
    global ptb_app

    print("🛑 PTB application shutting down...")

    for task in list(_background_tasks):
        task.cancel()
    for task in list(_background_tasks):
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    _background_tasks.clear()

    if music_runtime.voice:
        try:
            await music_runtime.voice.stop()
        except Exception as e:
            print(f"⚠️ Music shutdown error: {e}")
        finally:
            music_runtime.voice = None

    for closer in (close_http_session, annie.close_session, close_shared_clients):
        try:
            await closer()
        except Exception:
            pass

    if ptb_app:
        try:
            await ptb_app.stop()
        except Exception as e:
            print(f"⚠️ PTB stop error: {e}")

        try:
            await ptb_app.shutdown()
        except Exception as e:
            print(f"⚠️ PTB shutdown error: {e}")

    monitoring.close_connection()
    _seen_update_ids.clear()
    print("✅ PTB application shutdown complete.")

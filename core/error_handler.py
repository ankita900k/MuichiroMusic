"""Centralized error handling and safe command/callback wrappers for Muichiro."""
from __future__ import annotations

import functools
import logging
import re
from typing import Any, Callable

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import (
    BadRequest,
    Forbidden,
    NetworkError,
    RetryAfter,
    TimedOut,
)
from telegram.ext import ContextTypes

import core.monitoring as monitoring

log = logging.getLogger("muichiro.errors")

_SECRET_RE = re.compile(
    r"(?i)(bot_token|api[_-]?key|api[_-]?hash|session[_-]?string|secret[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|database_url)\s*[=:]\s*\S+"
)
_BOT_TOKEN_RE = re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{20,}\b")


def sanitize_error(exc: BaseException | Any) -> str:
    """Return a short, secret-scrubbed error summary safe for logs and dashboards."""
    name = type(exc).__name__ if isinstance(exc, BaseException) else "Error"
    try:
        detail = str(exc).strip()
    except Exception:
        detail = ""
    detail = _SECRET_RE.sub("[REDACTED]", detail)
    detail = _BOT_TOKEN_RE.sub("[REDACTED]", detail)
    if len(detail) > 400:
        detail = detail[:400] + "..."
    return f"{name}: {detail}" if detail else name


def friendly_error_text(exc: BaseException | Any, context_label: str = "This action") -> str:
    """Map exceptions to clean, user-friendly HTML messages.

    Note: in python-telegram-bot, Forbidden and BadRequest inherit from
    NetworkError, so check the specific subclasses BEFORE NetworkError.
    """
    if isinstance(exc, RetryAfter):
        wait = max(1, int(getattr(exc, "retry_after", 5)))
        return f"⏳ <b>Telegram rate limit reached.</b>\nPlease wait <code>{wait}s</code> and try again."
    if isinstance(exc, (TimedOut, TimeoutError)):
        return f"⏳ <b>{context_label} timed out.</b>\nPlease try again in a moment."
    if isinstance(exc, Forbidden):
        return (
            "🔒 <b>Permission denied.</b>\n"
            "Make sure I have the required rights in this chat, or start me in private first."
        )
    if isinstance(exc, BadRequest):
        low = str(exc).lower()
        if "message is not modified" in low:
            return ""
        if "chat not found" in low:
            return "❌ <b>Chat not found or inaccessible.</b>"
        if "not enough rights" in low:
            return "🔒 <b>I don't have enough admin rights to perform that action.</b>"
        return f"⚠️ <b>Couldn't complete {context_label.lower()}.</b>\nPlease check your command arguments and try again."
    if isinstance(exc, NetworkError):
        return f"🌐 <b>Network hiccup during {context_label.lower()}.</b>\nPlease retry shortly."
    return (
        f"⚠️ <b>Oops! {context_label} ran into an unexpected error.</b>\n"
        "It has been logged for the owner. Please try again shortly."
    )


def _should_ignore_error(exc: BaseException | None) -> bool:
    if exc is None:
        return True
    if isinstance(exc, BadRequest):
        low = str(exc).lower()
        if any(
            marker in low
            for marker in (
                "message is not modified",
                "query is too old",
                "message to delete not found",
                "message to edit not found",
            )
        ):
            return True
    return False


async def report_command_error(
    update: object,
    exc: BaseException,
    label: str = "This command",
) -> None:
    """Log a sanitized error and notify the user without crashing the bot."""
    if _should_ignore_error(exc):
        return

    summary = sanitize_error(exc)
    chat_id = "?"
    user_id = "?"
    command_hint = ""
    if isinstance(update, Update):
        if update.effective_chat:
            chat_id = str(update.effective_chat.id)
        if update.effective_user:
            user_id = str(update.effective_user.id)
        msg = update.effective_message
        if msg and msg.text and msg.text.startswith("/"):
            command_hint = msg.text.split(maxsplit=1)[0][:40]

    log.warning("Handled error (%s) chat=%s user=%s: %s", label, chat_id, user_id, summary)
    try:
        monitoring.activity_event(
            f"ERROR · {label} {command_hint} · chat={chat_id} · user={user_id} · {summary}",
            "ERROR",
        )
    except Exception:
        pass

    text = friendly_error_text(exc, label)
    if not text or not isinstance(update, Update):
        return

    try:
        if update.callback_query:
            plain = re.sub(r"<[^>]+>", "", text)
            await update.callback_query.answer(plain[:190], show_alert=True)
            return
        if update.effective_message:
            await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)
    except Exception:
        pass


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """PTB application-level safety net catching errors from any handler."""
    exc = context.error
    if exc is None:
        return
    if not isinstance(exc, BaseException):
        exc = RuntimeError(str(exc))
    await report_command_error(update, exc, label="Command")


def safe_handler(label: str = "This action") -> Callable:
    """Decorator wrapping an async command/callback handler with safe error handling."""

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
            try:
                return await func(update, context, *args, **kwargs)
            except Exception as exc:
                await report_command_error(update, exc, label=label)
                return None

        return wrapper

    return decorator

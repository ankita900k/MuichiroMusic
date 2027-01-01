"""Muichiro Rose-inspired GC Management Suite (native PTB 22.8 async + PostgreSQL)."""
from __future__ import annotations

from telegram.ext import Application, MessageHandler, filters

from gc_manager import content, db, greetings, moderation_plus, protection


def register_gc_handlers(application: Application) -> None:
    """Register all Rose-inspired GC management commands, guards, and greetings."""
    for handler in protection.get_protection_handlers():
        application.add_handler(handler)
    for handler in content.get_content_handlers():
        application.add_handler(handler)
    for handler in moderation_plus.get_moderation_plus_handlers():
        application.add_handler(handler)
    for handler in greetings.get_greetings_handlers():
        application.add_handler(handler)

    # Ordered enforcement, captcha, & trigger guards
    for group, handler in content.get_content_guards():
        application.add_handler(handler, group=group)
    for group, handler in protection.get_protection_guards():
        application.add_handler(handler, group=group)
    for group, handler in greetings.get_greetings_guards():
        application.add_handler(handler, group=group)

    # Enhanced welcome wrapper (keeps Muichiro's Pillow card as default!)
    application.add_handler(
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, greetings.rose_welcome_wrapper),
        group=-2,
    )


def clear_caches() -> None:
    db.clear_caches()
    protection.clear_runtime_state()


def prune_runtime_state() -> int:
    removed = protection.prune_runtime_state()
    removed += greetings.prune_captcha_tasks()
    removed += db.prune_expired_captchas()
    removed += db.prune_expired_warns()
    return removed

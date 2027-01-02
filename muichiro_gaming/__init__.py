"""Muichiro Gaming & Economy Suite."""
from __future__ import annotations

from telegram.ext import Application, MessageHandler, filters

from muichiro_gaming import economy, minigames, shop_powers, social_fun


def get_muichiro_gaming_handlers() -> list:
    """Return all command and callback handlers for the Muichiro Gaming suite."""
    return [
        *economy.get_economy_handlers(),
        *shop_powers.get_shop_powers_handlers(),
        *minigames.get_minigame_handlers(),
        *social_fun.get_social_fun_handlers(),
    ]


def register_muichiro_gaming(application: Application) -> None:
    """Attach all Muichiro Gaming handlers and passive member tracker."""
    for handler in get_muichiro_gaming_handlers():
        application.add_handler(handler)
    application.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.COMMAND,
            social_fun.track_member_for_couples,
        ),
        group=-11,
    )

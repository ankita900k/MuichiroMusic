"""Muichiro Inline UNO package (built with reference to UnuRobot)."""

from games.uno.handlers import (
    enduno_command,
    get_uno_handlers,
    uno_callback,
    uno_chosen_inline_result,
    uno_close_command,
    uno_command,
    uno_inline_query,
    uno_join_command,
    uno_leave_command,
    uno_open_command,
    uno_rules_command,
    uno_say_listener,
    uno_settings_command,
    uno_start_command,
    uno_stats_command,
    uno_via_bot_fallback,
)

__all__ = [
    "enduno_command",
    "get_uno_handlers",
    "uno_callback",
    "uno_chosen_inline_result",
    "uno_close_command",
    "uno_command",
    "uno_inline_query",
    "uno_join_command",
    "uno_leave_command",
    "uno_open_command",
    "uno_rules_command",
    "uno_say_listener",
    "uno_settings_command",
    "uno_start_command",
    "uno_stats_command",
    "uno_via_bot_fallback",
]

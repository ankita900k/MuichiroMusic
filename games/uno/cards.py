"""Theme loader and card helpers for Muichiro Inline UNO (UnuRobot-based)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

RED = "r"
BLUE = "b"
GREEN = "g"
YELLOW = "y"
BLACK = "x"

COLORS: tuple[str, ...] = (RED, BLUE, GREEN, YELLOW)
DEFAULT_THEME = "classic"

_THEMES_DIR = Path(__file__).resolve().parent / "themes"
_THEME_ORDER = ("classic", "colorblind", "minimalist", "nomercy")


def _load_themes() -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for path in sorted(_THEMES_DIR.glob("*.json")):
        with path.open(encoding="utf-8") as handle:
            loaded[path.stem] = json.load(handle)

    ordered: dict[str, dict[str, Any]] = {}
    for key in _THEME_ORDER:
        if key in loaded:
            ordered[key] = loaded.pop(key)
    for key, val in loaded.items():
        ordered[key] = val
    return ordered


THEMES: dict[str, dict[str, Any]] = _load_themes()


def get_theme(name: str | None) -> dict[str, Any]:
    """Return a valid theme dict, falling back to classic."""
    if name and name in THEMES:
        return THEMES[name]
    return THEMES[DEFAULT_THEME]


def resolve_theme_name(name: str | None) -> str:
    return name if (name and name in THEMES) else DEFAULT_THEME


def theme_label(name: str | None) -> str:
    return str(get_theme(name).get("LABEL") or resolve_theme_name(name).title())


def theme_description(name: str | None) -> str:
    return str(get_theme(name).get("DESCRIPTION") or "")


def card_key(card: tuple[str, str]) -> str:
    """Sticker lookup key matching UnuRobot's format."""
    color, value = card
    return value if color == BLACK else f"{color}_{value}"


def format_card(card: tuple[str, str] | None, theme: str | None = None) -> str:
    """Format a (color, value) tuple into a crisp display label."""
    if not card:
        return "None"
    data = get_theme(theme)["CARDS"]
    color, value = card
    c_icon = data["COLOR_ICONS"].get(color, "🃏")
    v_icon = data["VALUES_ICONS"].get(value, str(value))
    if color == BLACK:
        return v_icon
    return f"{c_icon} {v_icon}"


def format_color(color: str, theme: str | None = None) -> str:
    """Format a color code (r/b/g/y/x) cleanly."""
    data = get_theme(theme)["CARDS"]
    icon = data["COLOR_ICONS"].get(color, "🃏")
    name = data.get("COLOR_NAMES", {}).get(color, color.upper())
    if theme == "colorblind":
        return icon
    return f"{icon} {name}"


def get_sticker_id(
    theme: str | None,
    key: str,
    *,
    grey: bool = False,
) -> str | None:
    """Return a configured bot-owned sticker file_id if available."""
    bucket = "STICKERS_GREY" if grey else "STICKERS"
    file_id = get_theme(theme).get(bucket, {}).get(key)
    return str(file_id) if file_id else None


def is_card_playable(
    card: tuple[str, str],
    last_card: tuple[str, str],
    *,
    draw_pending: int,
    theme: str | None,
    allow_stack: bool,
) -> bool:
    """Check if `card` can legally be played according to UnuRobot's rules.

    During an active draw stack (`draw_pending >= 2`), only draw cards (or
    cards whose SPECIALS_INFO regex matches the synthetic stack target) may be
    played, and only when stacking is enabled.
    """
    cards_cfg = get_theme(theme)["CARDS"]
    specials_info: dict[str, list[Any]] = cards_cfg.get("SPECIALS_INFO", {})

    effective_last = ("p", "draw") if draw_pending >= 2 else last_card
    effective_target = f"{effective_last[0]}_{effective_last[1]}"

    is_draw_card = "draw" in str(card[1])
    if is_draw_card and draw_pending >= 2 and not allow_stack:
        return False

    if card[1] == "mirror" and draw_pending < 2:
        return False

    if draw_pending < 2 and card[1] in {"colorchooser", "buycolor"}:
        return True

    if card[1] in specials_info:
        pattern = str(specials_info[card[1]][1])
        if re.search(pattern, effective_target):
            return True

    if draw_pending >= 2:
        # While under a draw stack, non-special colored draw cards (+2, colored +4)
        # can stack if allow_stack is ON.
        return bool(allow_stack and is_draw_card)

    return card[0] == effective_last[0] or card[1] == effective_last[1]


def can_match_normal(card: tuple[str, str], last_card: tuple[str, str]) -> bool:
    """Used for 'draw until playable' checks."""
    return (
        card[0] == last_card[0]
        or card[1] == last_card[1]
        or card[0] == BLACK
        or ("draw" in card[1] and "draw" in last_card[1])
    )

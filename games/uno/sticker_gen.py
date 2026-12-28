"""Pillow UNO card sticker renderer & Telegram Sticker Set uploader.

Generates 512x512 static PNG stickers for any theme in `games/uno/themes/`
and uploads them to Telegram under the running bot so `STICKERS` and
`STICKERS_GREY` in `games/uno/themes/<theme>.json` are populated with valid,
bot-owned `file_id`s.

CLI usage (from `main_project/`):
    python -m games.uno.sticker_gen --theme classic
    python -m games.uno.sticker_gen --theme all
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
from pathlib import Path
from typing import Any, Awaitable, Callable

from PIL import Image, ImageDraw, ImageFont
from telegram import Bot, InputSticker
from telegram.constants import StickerFormat
from telegram.error import BadRequest, RetryAfter

from games.uno.cards import THEMES, get_theme, resolve_theme_name

_THEMES_DIR = Path(__file__).resolve().parent / "themes"

_COLOR_PALETTE: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "r": ((220, 48, 48), (158, 22, 22)),
    "b": ((30, 136, 229), (16, 84, 162)),
    "g": ((56, 168, 72), (32, 112, 44)),
    "y": ((245, 188, 24), (196, 136, 8)),
    "x": ((34, 36, 44), (18, 20, 26)),
}
_GREY_PALETTE = ((98, 104, 114), (66, 70, 78))

_COLOR_TAG = {"r": "RED", "b": "BLU", "g": "GRN", "y": "YLW", "x": "WLD"}
_COLOR_EMOJI = {"r": "🟥", "b": "🟦", "g": "🟩", "y": "🟨", "x": "🃏"}

_VALUE_DISPLAY: dict[str, tuple[str, str]] = {
    "draw": ("+2", "+2"),
    "draw_gfour": ("+4", "+4"),
    "draw_four": ("+4", "+4"),
    "draw_six": ("+6", "+6"),
    "draw_ten": ("+10", "+10"),
    "skip": ("Ø", "SKIP"),
    "skipall": ("ØØ", "SKIP ALL"),
    "reverse": ("⇄", "REV"),
    "colorchooser": ("★", "WILD"),
    "buycolor": ("+★", "BUY CLR"),
    "discart_all": ("ALL", "DROP ALL"),
    "mirror": ("◇", "MIRROR"),
    "option_draw": ("+", "DRAW"),
    "option_pass": ("»", "PASS"),
    "option_bluff": ("?!", "BLUFF"),
}

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _text_center(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    x = xy[0] - w / 2 - bbox[0]
    y = xy[1] - h / 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=fill)


def render_card_png(
    color: str,
    value: str,
    *,
    grey: bool = False,
    colorblind: bool = False,
) -> bytes:
    """Render a crisp 512x512 RGBA UNO card sticker as PNG bytes."""
    size = 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    card_rect = (86, 26, 426, 486)
    inner_rect = (100, 40, 412, 472)

    base_rgb, accent_rgb = _GREY_PALETTE if grey else _COLOR_PALETTE.get(color, _COLOR_PALETTE["x"])
    border_col = (210, 214, 220, 255) if grey else (255, 255, 255, 255)
    text_col = (225, 228, 234, 255) if grey else (255, 255, 255, 255)

    # Subtle drop shadow
    draw.rounded_rectangle((92, 34, 432, 494), radius=36, fill=(0, 0, 0, 75))
    # Outer white/light frame + inner color body
    draw.rounded_rectangle(card_rect, radius=34, fill=border_col)
    draw.rounded_rectangle(inner_rect, radius=24, fill=(*base_rgb, 255))

    # Inner accent band & center oval
    draw.rounded_rectangle((112, 52, 400, 460), radius=18, outline=(*accent_rgb, 255), width=4)
    oval_fill = (255, 255, 255, 36) if not grey else (255, 255, 255, 24)
    draw.ellipse((134, 136, 378, 376), fill=oval_fill, outline=(*border_col[:3], 180), width=5)

    # Wild multi-color quadrant hint when not grey
    if color == "x" and not grey and not value.startswith("option_"):
        quads = [
            ((146, 148, 256, 256), (220, 48, 48, 175)),
            ((256, 148, 366, 256), (30, 136, 229, 175)),
            ((146, 256, 256, 364), (245, 188, 24, 175)),
            ((256, 256, 366, 364), (56, 168, 72, 175)),
        ]
        for box, qcol in quads:
            draw.ellipse(box, fill=qcol)
        draw.ellipse((174, 174, 338, 338), fill=(26, 28, 36, 235))

    pip, center_label = _VALUE_DISPLAY.get(value, (value.upper(), value.upper()))

    # Corner pips
    corner_font = _load_font(42 if len(pip) <= 2 else 30)
    draw.text((118, 56), pip, font=corner_font, fill=text_col)
    bbox = draw.textbbox((0, 0), pip, font=corner_font)
    pw, ph = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((394 - pw - bbox[0], 456 - ph - bbox[1]), pip, font=corner_font, fill=text_col)

    # Optional colorblind tag in top-right & bottom-left
    if colorblind and not value.startswith("option_"):
        tag = _COLOR_TAG.get(color, "")
        if tag:
            tag_font = _load_font(24)
            tb = draw.textbbox((0, 0), tag, font=tag_font)
            tw = tb[2] - tb[0]
            draw.text((392 - tw - tb[0], 62), tag, font=tag_font, fill=text_col)
            draw.text((118, 424), tag, font=tag_font, fill=text_col)

    # Center label
    if len(center_label) <= 2:
        center_font = _load_font(124)
    elif len(center_label) <= 4:
        center_font = _load_font(78)
    else:
        center_font = _load_font(54)

    # Drop shadow behind center text for readability (especially on yellow)
    _text_center(draw, (259, 259), center_label, center_font, (0, 0, 0, 120))
    _text_center(draw, (256, 256), center_label, center_font, text_col)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_theme_card_specs(theme: str) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """Return ordered (key, color, value) specs for STICKERS and STICKERS_GREY."""
    cards_cfg = get_theme(theme)["CARDS"]
    colored: list[tuple[str, str, str]] = []
    grey: list[tuple[str, str, str]] = []

    for color in cards_cfg["COLORS"]:
        for val in cards_cfg["VALUES"]:
            key = f"{color}_{val}"
            colored.append((key, color, val))
            grey.append((key, color, val))

    for spec in cards_cfg["SPECIALS"]:
        colored.append((spec, "x", spec))
        grey.append((spec, "x", spec))

    for opt in ("option_draw", "option_pass", "option_bluff"):
        colored.append((opt, "x", opt))

    return colored, grey


async def _upload_sticker_pack(
    bot: Bot,
    owner_id: int,
    pack_name: str,
    pack_title: str,
    specs: list[tuple[str, str, str]],
    *,
    grey: bool,
    colorblind: bool,
    progress_cb: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, str]:
    """Create or resume a Telegram sticker set and return `{key: file_id}`."""
    existing_count = 0
    try:
        existing_set = await bot.get_sticker_set(pack_name)
        existing_count = len(existing_set.stickers)
        if existing_count >= len(specs):
            return {
                key: existing_set.stickers[idx].file_id
                for idx, (key, _, _) in enumerate(specs)
            }
    except BadRequest:
        existing_count = 0

    for idx, (key, color, value) in enumerate(specs):
        if idx < existing_count:
            continue

        png_bytes = render_card_png(color, value, grey=grey, colorblind=colorblind)
        emoji = _COLOR_EMOJI.get(color, "🃏")
        input_sticker = InputSticker(
            sticker=png_bytes,
            emoji_list=[emoji],
            format=StickerFormat.STATIC,
        )

        while True:
            try:
                if idx == 0 and existing_count == 0:
                    await bot.create_new_sticker_set(
                        user_id=owner_id,
                        name=pack_name,
                        title=pack_title,
                        stickers=[input_sticker],
                    )
                    existing_count = 1
                else:
                    await bot.add_sticker_to_set(
                        user_id=owner_id,
                        name=pack_name,
                        sticker=input_sticker,
                    )
                break
            except RetryAfter as exc:
                await asyncio.sleep(float(getattr(exc, "retry_after", 3)) + 0.5)

        if progress_cb and (idx + 1) % 15 == 0:
            await progress_cb(f"{pack_title}: {idx + 1}/{len(specs)}")
        await asyncio.sleep(0.15)

    final_set = await bot.get_sticker_set(pack_name)
    return {
        key: final_set.stickers[idx].file_id
        for idx, (key, _, _) in enumerate(specs)
        if idx < len(final_set.stickers)
    }


def save_theme_stickers(
    theme: str,
    colored_ids: dict[str, str],
    grey_ids: dict[str, str],
) -> Path:
    """Persist sticker file_ids into `games/uno/themes/<theme>.json` and live cache."""
    theme = resolve_theme_name(theme)
    path = _THEMES_DIR / f"{theme}.json"
    with path.open(encoding="utf-8") as handle:
        data: dict[str, Any] = json.load(handle)

    data["STICKERS"] = colored_ids
    data["STICKERS_GREY"] = grey_ids

    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    # Refresh in-memory theme dict so running bot uses stickers immediately.
    if theme in THEMES:
        THEMES[theme]["STICKERS"] = dict(colored_ids)
        THEMES[theme]["STICKERS_GREY"] = dict(grey_ids)
    return path


async def generate_theme_stickers(
    bot: Bot,
    owner_id: int,
    theme: str,
    *,
    progress_cb: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Generate & upload colored + grey sticker packs for `theme`."""
    theme = resolve_theme_name(theme)
    me = await bot.get_me()
    bot_username = (me.username or "").lower()
    if not bot_username:
        raise RuntimeError("Bot username is required to create Telegram sticker packs.")

    colored_specs, grey_specs = build_theme_card_specs(theme)
    colorblind = theme == "colorblind"
    label = get_theme(theme).get("LABEL", theme.title())

    pack_c = f"muichiro_uno_{theme}_c_by_{bot_username}"
    pack_g = f"muichiro_uno_{theme}_g_by_{bot_username}"

    colored_ids = await _upload_sticker_pack(
        bot,
        owner_id,
        pack_c,
        f"Muichiro UNO • {label}",
        colored_specs,
        grey=False,
        colorblind=colorblind,
        progress_cb=progress_cb,
    )
    grey_ids = await _upload_sticker_pack(
        bot,
        owner_id,
        pack_g,
        f"Muichiro UNO • {label} (Locked)",
        grey_specs,
        grey=True,
        colorblind=colorblind,
        progress_cb=progress_cb,
    )

    json_path = save_theme_stickers(theme, colored_ids, grey_ids)
    return {
        "theme": theme,
        "colored_pack": pack_c,
        "grey_pack": pack_g,
        "colored_count": len(colored_ids),
        "grey_count": len(grey_ids),
        "json_path": str(json_path),
    }


async def _cli_main() -> None:
    parser = argparse.ArgumentParser(description="Generate & upload Muichiro UNO card stickers.")
    parser.add_argument(
        "--theme",
        default="classic",
        help="Theme name (classic, colorblind, minimalist, nomercy, or all)",
    )
    args = parser.parse_args()

    from core.config import BOT_TOKEN, OWNER_ID

    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is not set in environment / .env")

    targets = list(THEMES.keys()) if args.theme == "all" else [resolve_theme_name(args.theme)]
    bot = Bot(token=BOT_TOKEN)
    async with bot:
        for theme in targets:
            print(f"Generating UNO stickers for theme: {theme}...")
            res = await generate_theme_stickers(
                bot,
                OWNER_ID,
                theme,
                progress_cb=lambda msg: _async_print(f"  -> {msg}"),
            )
            print(
                f"Done [{res['theme']}]: {res['colored_count']} colored + "
                f"{res['grey_count']} grey saved to {res['json_path']}"
            )
            print(f"  Colored pack: https://t.me/addstickers/{res['colored_pack']}")
            print(f"  Grey pack:    https://t.me/addstickers/{res['grey_pack']}")


async def _async_print(msg: str) -> None:
    print(msg)


if __name__ == "__main__":
    asyncio.run(_cli_main())

"""Pillow UNO card sticker renderer & Telegram Sticker Set uploader.

Generates crisp, realistic 512x512 static PNG stickers modeled after classic
UNO cards (2x supersampled at 1024x1024 and downsampled with LANCZOS) for any
theme in `games/uno/themes/`, and uploads them to Telegram under the running
bot so `STICKERS` and `STICKERS_GREY` in `games/uno/themes/<theme>.json` are
populated with valid, bot-owned `file_id`s.

CLI usage (from `main_project/`):
    python -m games.uno.sticker_gen --theme classic
    python -m games.uno.sticker_gen --theme all
    python -m games.uno.sticker_gen --theme classic --suffix v2
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import math
import os
from pathlib import Path
from typing import Any, Awaitable, Callable

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from telegram import Bot, InputSticker
from telegram.constants import StickerFormat
from telegram.error import BadRequest, RetryAfter

from games.uno.cards import THEMES, get_theme, resolve_theme_name

_THEMES_DIR = Path(__file__).resolve().parent / "themes"

# Supersampled canvas dimensions (downsampled 2x to 512x512 for crisp AA).
_FINAL_SIZE = 512
_SCALE = 2
_CANVAS = _FINAL_SIZE * _SCALE  # 1024

# Classic UNO card frame coordinates on the 1024x1024 canvas (~0.65 aspect).
_CARD_BOX = (196, 32, 828, 992)
_CARD_RADIUS = 64
_BORDER_PAD = 36
_INNER_BOX = (
    _CARD_BOX[0] + _BORDER_PAD,
    _CARD_BOX[1] + _BORDER_PAD,
    _CARD_BOX[2] - _BORDER_PAD,
    _CARD_BOX[3] - _BORDER_PAD,
)
_INNER_RADIUS = 38
_CX = (_CARD_BOX[0] + _CARD_BOX[2]) // 2  # 512
_CY = (_CARD_BOX[1] + _CARD_BOX[3]) // 2  # 512

# Vibrant authentic UNO card colors (RGB)
_COLOR_RGB: dict[str, tuple[int, int, int]] = {
    "r": (215, 22, 24),
    "b": (42, 92, 245),
    "g": (64, 158, 72),
    "y": (244, 194, 12),
    "x": (12, 14, 18),
}
# Slightly deeper shade used for subtle center depth / yellow pip legibility
_COLOR_DARK_RGB: dict[str, tuple[int, int, int]] = {
    "r": (176, 12, 16),
    "b": (26, 62, 196),
    "g": (40, 122, 48),
    "y": (204, 152, 0),
    "x": (8, 9, 12),
}
_WILD_QUADS: tuple[tuple[int, int, int], ...] = (
    (242, 24, 24),   # top-left: red
    (12, 68, 242),   # top-right: blue
    (252, 224, 0),   # bottom-left: yellow
    (22, 212, 32),   # bottom-right: green
)

# Desaturated locked/grey palette for unplayable inline cards
_GREY_BG: dict[str, tuple[int, int, int]] = {
    "r": (118, 122, 130),
    "b": (106, 112, 122),
    "g": (112, 118, 124),
    "y": (132, 136, 142),
    "x": (82, 86, 94),
}
_GREY_WILD_QUADS: tuple[tuple[int, int, int], ...] = (
    (148, 152, 160),
    (112, 116, 124),
    (172, 176, 184),
    (128, 132, 140),
)

_WHITE = (255, 255, 255, 255)
_BLACK = (16, 18, 22, 255)

_COLOR_TAG = {"r": "RED", "b": "BLU", "g": "GRN", "y": "YLW", "x": "WLD"}
_COLOR_SHAPE = {"r": "♥", "b": "◆", "g": "♣", "y": "★", "x": "✦"}
_COLOR_EMOJI = {"r": "🟥", "b": "🟦", "g": "🟩", "y": "🟨", "x": "🃏"}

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
) -> tuple[float, float, float, float]:
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    x = xy[0] - w / 2 - bbox[0]
    y = xy[1] - h / 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=fill)
    return (x + bbox[0], y + bbox[1], x + bbox[2], y + bbox[3])


def _inner_mask() -> Image.Image:
    mask = Image.new("L", (_CANVAS, _CANVAS), 0)
    ImageDraw.Draw(mask).rounded_rectangle(_INNER_BOX, radius=_INNER_RADIUS, fill=255)
    return mask


def _make_tilted_oval(
    rx: int,
    ry: int,
    fill: tuple[int, int, int, int],
    *,
    angle: float = 34.0,
    outline: tuple[int, int, int, int] | None = None,
    outline_width: int = 0,
) -> Image.Image:
    """Create a centered RGBA layer containing an anti-aliased tilted oval."""
    pad = outline_width + 16
    w, h = (rx + pad) * 2, (ry + pad) * 2
    # Draw slightly larger and rotate with bicubic resampling for smooth edges.
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    box = (pad, pad, w - pad, h - pad)
    d.ellipse(box, fill=fill, outline=outline, width=outline_width)
    rotated = layer.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)

    full = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))
    px = _CX - rotated.width // 2
    py = _CY - rotated.height // 2
    full.alpha_composite(rotated, (px, py))
    return full


def _make_wild_oval(
    rx: int,
    ry: int,
    *,
    ring_width: int = 28,
    angle: float = -34.0,
    grey: bool = False,
) -> Image.Image:
    """Create the iconic 4-quadrant tilted wild oval with crisp white border."""
    quads = _GREY_WILD_QUADS if grey else _WILD_QUADS
    pad = ring_width + 20
    w, h = (rx + pad) * 2, (ry + pad) * 2
    cx, cy = w // 2, h // 2

    # Base white ring ellipse
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((pad - ring_width, pad - ring_width, w - pad + ring_width, h - pad + ring_width), fill=_WHITE)

    # Quadrant color fill masked to inner ellipse
    inner_mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(inner_mask).ellipse((pad, pad, w - pad, h - pad), fill=255)

    quad_img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    qd = ImageDraw.Draw(quad_img)
    qd.rectangle((0, 0, cx, cy), fill=(*quads[0], 255))
    qd.rectangle((cx, 0, w, cy), fill=(*quads[1], 255))
    qd.rectangle((0, cy, cx, h), fill=(*quads[2], 255))
    qd.rectangle((cx, cy, w, h), fill=(*quads[3], 255))

    layer.paste(quad_img, (0, 0), mask=inner_mask)
    rotated = layer.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)

    full = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))
    full.alpha_composite(rotated, (_CX - rotated.width // 2, _CY - rotated.height // 2))
    return full


def _draw_skip_icon(
    canvas: Image.Image,
    cx: float,
    cy: float,
    radius: float,
    color: tuple[int, int, int, int],
    *,
    stroke: float | None = None,
) -> None:
    """Draw the classic UNO prohibited/skip ring with diagonal slash."""
    sw = stroke if stroke is not None else radius * 0.28
    d = ImageDraw.Draw(canvas)
    box = (cx - radius, cy - radius, cx + radius, cy + radius)
    d.ellipse(box, outline=color, width=max(2, round(sw)))

    # Diagonal bar from bottom-left to top-right inside the ring
    inset = radius - sw * 0.45
    dx = inset * math.cos(math.radians(45))
    dy = inset * math.sin(math.radians(45))
    d.line(
        [(cx - dx, cy + dy), (cx + dx, cy - dy)],
        fill=color,
        width=max(2, round(sw * 0.88)),
    )


def _make_reverse_glyph(
    size: int,
    fill: tuple[int, int, int, int] = _WHITE,
    shadow: tuple[int, int, int, int] = _BLACK,
    *,
    show_shadow: bool = True,
) -> Image.Image:
    """Render the iconic interlocked UNO Reverse double-arrow glyph."""
    # Draw horizontally inside a generous box, then rotate -45 deg? Better:
    # draw two clean curved hook-arrows natively oriented along the diagonal.
    s = size
    work = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    def _draw_one_arrow(img: Image.Image, col: tuple[int, int, int, int], width_scale: float = 1.0) -> None:
        d = ImageDraw.Draw(img)
        # Upper-right arrow: horizontal curved neck rising into diagonal arrowhead.
        # Points defined on normalized [0..1] grid matching the Red Reverse ref.
        # Thick upper curved bar + triangular tip pointing top-right.
        stroke = s * 0.145 * width_scale

        # Arrow shaft (smooth polyline curve from mid-left to upper-right)
        pts_top = [
            (0.24, 0.42),
            (0.28, 0.34),
            (0.36, 0.27),
            (0.47, 0.24),
            (0.60, 0.24),
        ]
        px_top = [(p[0] * s, p[1] * s) for p in pts_top]
        # Draw rounded tube shaft
        for i in range(len(px_top) - 1):
            d.line([px_top[i], px_top[i + 1]], fill=col, width=max(2, round(stroke)))
        for px, py in px_top:
            r = stroke / 2
            d.ellipse((px - r, py - r, px + r, py + r), fill=col)

        # Head pointing right-up (around angle 0° slightly tilted up)
        head_top = [
            (0.56 * s, 0.08 * s),
            (0.84 * s, 0.24 * s),
            (0.56 * s, 0.40 * s),
        ]
        d.polygon(head_top, fill=col)

        # Lower-left arrow (exact 180° rotational mirror)
        pts_bot = [(1.0 - x, 1.0 - y) for x, y in pts_top]
        px_bot = [(p[0] * s, p[1] * s) for p in pts_bot]
        for i in range(len(px_bot) - 1):
            d.line([px_bot[i], px_bot[i + 1]], fill=col, width=max(2, round(stroke)))
        for px, py in px_bot:
            r = stroke / 2
            d.ellipse((px - r, py - r, px + r, py + r), fill=col)

        head_bot = [(s - x, s - y) for x, y in head_top]
        d.polygon(head_bot, fill=col)

    # First rotate the glyph layer cleanly by constructing horizontal -> rotate 45°
    raw = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    if show_shadow:
        # 3D extruded black outline/shadow (offset down-left after rotation)
        sh_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        _draw_one_arrow(sh_layer, shadow, width_scale=1.18)
        sh_rot = sh_layer.rotate(42, resample=Image.Resampling.BICUBIC)

        fg_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        _draw_one_arrow(fg_layer, fill, width_scale=0.92)
        fg_rot = fg_layer.rotate(42, resample=Image.Resampling.BICUBIC)

        # Crisp dark outline right behind fg + deeper 3D extruded shadow copies
        ox, oy = -max(2, round(s * 0.032)), max(2, round(s * 0.038))
        for step in (1.0, 0.72, 0.44, 0.2):
            work.alpha_composite(sh_rot, (round(ox * step), round(oy * step)))
        work.alpha_composite(sh_rot, (0, 0))
        work.alpha_composite(fg_rot, (0, 0))
    else:
        fg_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        _draw_one_arrow(fg_layer, fill, width_scale=0.96)
        work = fg_layer.rotate(42, resample=Image.Resampling.BICUBIC)

    return work


def _make_mini_card(
    width: int,
    height: int,
    fill_rgb: tuple[int, int, int],
    *,
    skew: float = -0.26,
    border_w: int = 18,
    outline_w: int = 5,
) -> Image.Image:
    """Create a skewed/parallelogram miniature UNO card matching the +4 reference."""
    pad = 24
    w, h = width + pad * 2, height + pad * 2
    card = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)

    r_out = max(10, round(width * 0.16))
    r_in = max(6, round(width * 0.10))

    # Outer white card with thin black border
    d.rounded_rectangle(
        (pad, pad, w - pad, h - pad),
        radius=r_out,
        fill=_WHITE,
        outline=_BLACK,
        width=outline_w,
    )
    # Inner colored rectangle
    d.rounded_rectangle(
        (pad + border_w, pad + border_w, w - pad - border_w, h - pad - border_w),
        radius=r_in,
        fill=(*fill_rgb, 255),
    )

    # Apply horizontal slant (parallelogram look just like the official +4 ref)
    shift = abs(skew) * h
    new_w = round(w + shift)
    if skew < 0:
        # Tilt top edge right relative to bottom edge
        matrix = (1, -skew, skew * h * 0.9, 0, 1, 0)
    else:
        matrix = (1, -skew, 0, 0, 1, 0)

    sheared = card.transform(
        (new_w, h),
        Image.Transform.AFFINE,
        matrix,
        resample=Image.Resampling.BICUBIC,
    )
    bbox = sheared.getbbox()
    return sheared.crop(bbox) if bbox else sheared


def _paste_center(dst: Image.Image, src: Image.Image, cx: float, cy: float) -> None:
    dst.alpha_composite(src, (round(cx - src.width / 2), round(cy - src.height / 2)))


def _draw_corner_text(
    canvas: Image.Image,
    text: str,
    font: ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    *,
    shadow_fill: tuple[int, int, int, int] | None = None,
    margin_x: int = 34,
    margin_y: int = 24,
) -> None:
    """Draw upright top-left corner pip and 180°-rotated bottom-right pip."""
    # Render a small upright sprite so the bottom-right copy is a true 180° flip.
    tmp = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    if shadow_fill:
        d.text((22, 16), text, font=font, fill=shadow_fill)
    d.text((16, 10), text, font=font, fill=fill)
    bbox = tmp.getbbox()
    if not bbox:
        return
    pip = tmp.crop(bbox)
    pip_rot = pip.rotate(180, resample=Image.Resampling.BICUBIC)

    x1 = _INNER_BOX[0] + margin_x
    y1 = _INNER_BOX[1] + margin_y
    canvas.alpha_composite(pip, (x1, y1))

    x2 = _INNER_BOX[2] - margin_x - pip_rot.width
    y2 = _INNER_BOX[3] - margin_y - pip_rot.height
    canvas.alpha_composite(pip_rot, (x2, y2))


def _draw_corner_wild_ovals(canvas: Image.Image, *, grey: bool = False) -> None:
    """Small tilted 4-color wild ovals in corners (matching the Wild reference)."""
    quads = _GREY_WILD_QUADS if grey else _WILD_QUADS
    w, h = 112, 152
    ring = 10
    cx, cy = w // 2, h // 2

    mini = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(mini).ellipse((2, 2, w - 2, h - 2), fill=_WHITE)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).ellipse((ring, ring, w - ring, h - ring), fill=255)
    q = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    qd = ImageDraw.Draw(q)
    qd.rectangle((0, 0, cx, cy), fill=(*quads[0], 255))
    qd.rectangle((cx, 0, w, cy), fill=(*quads[1], 255))
    qd.rectangle((0, cy, cx, h), fill=(*quads[2], 255))
    qd.rectangle((cx, cy, w, h), fill=(*quads[3], 255))
    mini.paste(q, (0, 0), mask=mask)
    mini_rot = mini.rotate(32, resample=Image.Resampling.BICUBIC, expand=True)

    # Top-right and bottom-left matching the uploaded Wild card reference
    _paste_center(canvas, mini_rot, _INNER_BOX[2] - 78, _INNER_BOX[1] + 92)
    _paste_center(canvas, mini_rot, _INNER_BOX[0] + 78, _INNER_BOX[3] - 92)


def _draw_fanned_cards(canvas: Image.Image, colors: list[tuple[int, int, int]], *, scale: float = 1.0) -> None:
    """Draw fanned tilted mini UNO cards matching the official +2 / +4 / +6 refs."""
    cw = round(148 * scale)
    ch = round(232 * scale)
    bw = max(8, round(20 * scale))
    ow = max(3, round(5 * scale))

    n = len(colors)
    if n == 2:
        offsets = [(-58, 38), (58, -38)]
    elif n == 4:
        # Exact classic +4 diamond fan: red (left), blue (top), yellow (bottom), green (right)
        offsets = [(-112, -24), (20, -104), (-22, 92), (108, -10)]
    elif n == 6:
        offsets = [(-124, -76), (-8, -106), (108, -76), (-106, 62), (10, 96), (124, 58)]
    else:
        offsets = [(-118, -30), (-42, -92), (42, -92), (118, -30), (-58, 72), (58, 72)]

    for (ox, oy), rgb in zip(offsets, colors):
        mc = _make_mini_card(cw, ch, rgb, skew=-0.26, border_w=bw, outline_w=ow)
        _paste_center(canvas, mc, _CX + ox * scale, _CY + oy * scale)


def _draw_mirror_emblem(canvas: Image.Image, fg_rgb: tuple[int, int, int]) -> None:
    """Draw a sleek geometric mirror/reflect icon for the Minimalist theme."""
    d = ImageDraw.Draw(canvas)
    col = (*fg_rgb, 255)
    # Center vertical mirror line
    d.rounded_rectangle((_CX - 10, _CY - 140, _CX + 10, _CY + 140), radius=8, fill=col)
    # Left & right reflecting chevrons pointing inward/outward
    left_poly = [(_CX - 36, _CY - 82), (_CX - 150, _CY), (_CX - 36, _CY + 82), (_CX - 36, _CY + 44), (_CX - 98, _CY), (_CX - 36, _CY - 44)]
    right_poly = [(_CX + 36, _CY - 82), (_CX + 150, _CY), (_CX + 36, _CY + 82), (_CX + 36, _CY + 44), (_CX + 98, _CY), (_CX + 36, _CY - 44)]
    d.polygon(left_poly, fill=col)
    d.polygon(right_poly, fill=col)


def _draw_option_card(canvas: Image.Image, value: str) -> None:
    """Render cohesive UNO-themed action cards for inline Draw / Pass / Bluff."""
    inner_layer = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))
    if value == "option_draw":
        oval = _make_tilted_oval(338, 224, _WHITE, angle=34.0)
        inner_layer.alpha_composite(oval)
        # Stacked card deck silhouette inside oval
        _draw_fanned_cards(
            inner_layer,
            [(42, 92, 245), (215, 22, 24)],
            scale=0.92,
        )
        canvas.paste(inner_layer, (0, 0), mask=_inner_mask())
        _draw_corner_text(canvas, "+", _load_font(126), _WHITE)
        d = ImageDraw.Draw(canvas)
        _text_center(d, (_CX, _CY + 245), "DRAW", _load_font(72), _WHITE)
    elif value == "option_pass":
        oval = _make_tilted_oval(338, 224, _WHITE, angle=34.0)
        inner_layer.alpha_composite(oval)
        d = ImageDraw.Draw(inner_layer)
        # Bold double forward arrows
        col = (34, 152, 74, 255)
        for ox in (-78, 34):
            pts = [(_CX + ox - 44, _CY - 86), (_CX + ox + 52, _CY), (_CX + ox - 44, _CY + 86), (_CX + ox - 44, _CY + 40), (_CX + ox - 2, _CY), (_CX + ox - 44, _CY - 40)]
            d.polygon(pts, fill=col)
        canvas.paste(inner_layer, (0, 0), mask=_inner_mask())
        _draw_corner_text(canvas, "»", _load_font(120), _WHITE)
        d2 = ImageDraw.Draw(canvas)
        _text_center(d2, (_CX, _CY + 245), "PASS", _load_font(72), _WHITE)
    else:  # option_bluff
        oval = _make_tilted_oval(338, 224, _WHITE, angle=34.0)
        inner_layer.alpha_composite(oval)
        d = ImageDraw.Draw(inner_layer)
        _text_center(d, (_CX + 4, _CY - 6), "?!", _load_font(215), (215, 22, 24, 255))
        canvas.paste(inner_layer, (0, 0), mask=_inner_mask())
        _draw_corner_text(canvas, "?!", _load_font(96), _WHITE)
        d2 = ImageDraw.Draw(canvas)
        _text_center(d2, (_CX, _CY + 245), "BLUFF", _load_font(68), _WHITE)


def render_card_png(
    color: str,
    value: str,
    *,
    grey: bool = False,
    colorblind: bool = False,
) -> bytes:
    """Render a crisp, realistic 512x512 RGBA UNO card sticker as PNG bytes."""
    canvas = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))

    # 1. Soft realistic drop shadow behind the card
    shadow_layer = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))
    ImageDraw.Draw(shadow_layer).rounded_rectangle(
        (_CARD_BOX[0] + 6, _CARD_BOX[1] + 10, _CARD_BOX[2] + 6, _CARD_BOX[3] + 10),
        radius=_CARD_RADIUS,
        fill=(0, 0, 0, 65),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=14))
    canvas.alpha_composite(shadow_layer)

    # 2. Outer white card frame with thin crisp black outline (matches all refs)
    bg_rgb = _GREY_BG.get(color, _GREY_BG["x"]) if grey else _COLOR_RGB.get(color, _COLOR_RGB["x"])
    fg_rgb = _GREY_BG.get(color, _GREY_BG["x"]) if grey else _COLOR_RGB.get(color, _COLOR_RGB["x"])
    dark_rgb = (78, 82, 90) if grey else _COLOR_DARK_RGB.get(color, (12, 14, 18))

    if value.startswith("option_"):
        opt_bg = {"option_draw": (26, 30, 40), "option_pass": (36, 134, 68), "option_bluff": (176, 22, 26)}
        bg_rgb = opt_bg.get(value, (26, 30, 40))

    d = ImageDraw.Draw(canvas)
    card_outline = (92, 96, 104, 255) if grey else (22, 22, 24, 255)
    d.rounded_rectangle(_CARD_BOX, radius=_CARD_RADIUS, fill=_WHITE, outline=card_outline, width=4)
    d.rounded_rectangle(_INNER_BOX, radius=_INNER_RADIUS, fill=(*bg_rgb, 255))

    # Option action cards (inline Draw / Pass / Bluff)
    if value.startswith("option_"):
        _draw_option_card(canvas, value)
        out = canvas.resize((_FINAL_SIZE, _FINAL_SIZE), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue()

    # Clipped inner layer so tilted ovals meet the rounded inner frame cleanly
    inner = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))
    pip_shadow = (0, 0, 0, 95) if color == "y" and not grey else None

    # 3. Center oval & main card symbol (matched to the 5 reference images)
    if value == "reverse":
        # Thick tilted white oval ring over solid card background (Red Reverse ref)
        ring = _make_tilted_oval(
            358,
            234,
            (0, 0, 0, 0),
            angle=40.0,
            outline=_WHITE,
            outline_width=30,
        )
        inner.alpha_composite(ring)
        canvas.paste(inner, (0, 0), mask=_inner_mask())

        rev_center = _make_reverse_glyph(390, fill=_WHITE, shadow=_BLACK, show_shadow=not grey)
        _paste_center(canvas, rev_center, _CX, _CY)

        rev_corner = _make_reverse_glyph(128, fill=_WHITE, shadow=_BLACK, show_shadow=not grey)
        _paste_center(canvas, rev_corner, _INNER_BOX[0] + 92, _INNER_BOX[1] + 98)
        _paste_center(canvas, rev_corner, _INNER_BOX[2] - 92, _INNER_BOX[3] - 98)

    elif value == "skip":
        # Solid tilted white oval + colored prohibited ring (Green Skip ref)
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        canvas.paste(inner, (0, 0), mask=_inner_mask())

        _draw_skip_icon(canvas, _CX, _CY, 148, (*fg_rgb, 255), stroke=44)
        _draw_skip_icon(canvas, _INNER_BOX[0] + 90, _INNER_BOX[1] + 92, 54, _WHITE, stroke=16)
        _draw_skip_icon(canvas, _INNER_BOX[2] - 90, _INNER_BOX[3] - 92, 54, _WHITE, stroke=16)

    elif value == "skipall":
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        canvas.paste(inner, (0, 0), mask=_inner_mask())

        _draw_skip_icon(canvas, _CX - 46, _CY + 16, 114, (*fg_rgb, 255), stroke=34)
        _draw_skip_icon(canvas, _CX + 50, _CY - 20, 114, _WHITE, stroke=46)
        _draw_skip_icon(canvas, _CX + 50, _CY - 20, 114, (*fg_rgb, 255), stroke=32)
        _draw_corner_text(canvas, "ALL", _load_font(78), _WHITE, shadow_fill=pip_shadow, margin_x=28, margin_y=22)

    elif value == "colorchooser":
        # Iconic 4-quadrant tilted wild oval with thick white border (Wild ref)
        oval = _make_wild_oval(318, 206, ring_width=28, angle=-54.0, grey=grey)
        inner.alpha_composite(oval)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        _draw_corner_wild_ovals(canvas, grey=grey)

    elif value == "draw_four":
        # Black card, solid tilted white oval, 4 fanned mini cards (Wild +4 ref)
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        fan_colors = (
            [(148, 152, 160), (112, 116, 124), (172, 176, 184), (128, 132, 140)]
            if grey
            else [(240, 68, 68), (58, 92, 245), (250, 192, 16), (62, 168, 72)]
        )
        _draw_fanned_cards(inner, fan_colors, scale=1.0)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        _draw_corner_text(canvas, "+4", _load_font(122), _WHITE, margin_x=24, margin_y=18)

    elif value == "draw_gfour":
        # Colored +4 (No Mercy): same diamond fan in the card's own color
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        _draw_fanned_cards(inner, [fg_rgb, fg_rgb, fg_rgb, fg_rgb], scale=1.0)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        _draw_corner_text(canvas, "+4", _load_font(122), _WHITE, shadow_fill=pip_shadow, margin_x=24, margin_y=18)

    elif value == "draw":
        # Classic +2: solid tilted white oval with 2 overlapping slanted cards
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        _draw_fanned_cards(inner, [fg_rgb, fg_rgb], scale=1.08)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        _draw_corner_text(canvas, "+2", _load_font(122), _WHITE, shadow_fill=pip_shadow, margin_x=24, margin_y=18)

    elif value in {"draw_six", "draw_ten"}:
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        fan_colors = (
            [(140, 144, 152)] * 6
            if grey
            else [(240, 68, 68), (58, 92, 245), (250, 192, 16), (62, 168, 72), (240, 68, 68), (58, 92, 245)]
        )
        _draw_fanned_cards(inner, fan_colors, scale=0.82)
        if value == "draw_ten":
            badge = ImageDraw.Draw(inner)
            badge.ellipse((_CX - 98, _CY - 98, _CX + 98, _CY + 98), fill=(*dark_rgb, 240), outline=_WHITE, width=10)
            _text_center(badge, (_CX, _CY), "+10", _load_font(84), _WHITE)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        label = "+6" if value == "draw_six" else "+10"
        _draw_corner_text(canvas, label, _load_font(104 if value == "draw_ten" else 120), _WHITE, margin_x=20, margin_y=18)

    elif value == "buycolor":
        oval = _make_wild_oval(318, 206, ring_width=28, angle=-54.0, grey=grey)
        inner.alpha_composite(oval)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        mc = _make_mini_card(116, 178, (240, 240, 244) if grey else (255, 255, 255), skew=-0.24, border_w=12, outline_w=6)
        _paste_center(canvas, mc, _CX, _CY)
        cd = ImageDraw.Draw(canvas)
        _text_center(cd, (_CX, _CY - 6), "+", _load_font(112), _BLACK)
        _draw_corner_text(canvas, "+", _load_font(118), _WHITE, margin_x=28, margin_y=16)

    elif value == "discart_all":
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        _draw_fanned_cards(inner, [fg_rgb, fg_rgb, fg_rgb], scale=0.88)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        _draw_corner_text(canvas, "ALL", _load_font(78), _WHITE, shadow_fill=pip_shadow, margin_x=24, margin_y=22)

    elif value == "mirror":
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        canvas.paste(inner, (0, 0), mask=_inner_mask())
        _draw_mirror_emblem(canvas, fg_rgb)
        _draw_corner_text(canvas, "⇄", _load_font(110), _WHITE, margin_x=28, margin_y=18)

    else:
        # Classic Number Card (Blue 4 reference!)
        oval = _make_tilted_oval(346, 224, _WHITE, angle=34.0)
        inner.alpha_composite(oval)
        canvas.paste(inner, (0, 0), mask=_inner_mask())

        digit = str(value).upper()
        cd = ImageDraw.Draw(canvas)
        num_font = _load_font(340)
        num_color = (*fg_rgb, 255)
        bounds = _text_center(cd, (_CX, _CY - 6), digit, num_font, num_color)
        # Authentic UNO underline bar on 6 and 9 so orientation is unmistakable
        if digit in {"6", "9"}:
            bar_w = (bounds[2] - bounds[0]) * 0.78
            bar_y = bounds[3] + 18
            cd.rounded_rectangle(
                (_CX - bar_w / 2, bar_y, _CX + bar_w / 2, bar_y + 20),
                radius=6,
                fill=num_color,
            )

        corner_font = _load_font(134)
        _draw_corner_text(canvas, digit, corner_font, _WHITE, shadow_fill=pip_shadow, margin_x=34, margin_y=20)
        if digit in {"6", "9"}:
            # Small subtle indicator bars near corners for 6/9 clarity
            cd.rounded_rectangle(
                (_INNER_BOX[0] + 40, _INNER_BOX[1] + 150, _INNER_BOX[0] + 106, _INNER_BOX[1] + 162),
                radius=4,
                fill=_WHITE,
            )
            cd.rounded_rectangle(
                (_INNER_BOX[2] - 106, _INNER_BOX[3] - 162, _INNER_BOX[2] - 40, _INNER_BOX[3] - 150),
                radius=4,
                fill=_WHITE,
            )

    # 4. Optional colorblind accessibility badge in opposite corners
    if colorblind and color in _COLOR_TAG and value != "colorchooser":
        tag = _COLOR_TAG[color]
        tag_font = _load_font(42)
        cd = ImageDraw.Draw(canvas)
        tb = cd.textbbox((0, 0), tag, font=tag_font)
        tw = tb[2] - tb[0]
        badge_bg = (0, 0, 0, 120) if not grey else (0, 0, 0, 90)
        cd.rounded_rectangle(
            (_INNER_BOX[2] - tw - 48, _INNER_BOX[1] + 28, _INNER_BOX[2] - 20, _INNER_BOX[1] + 84),
            radius=14,
            fill=badge_bg,
        )
        cd.text((_INNER_BOX[2] - tw - 34 - tb[0], _INNER_BOX[1] + 36 - tb[1]), tag, font=tag_font, fill=_WHITE)
        cd.rounded_rectangle(
            (_INNER_BOX[0] + 20, _INNER_BOX[3] - 84, _INNER_BOX[0] + tw + 48, _INNER_BOX[3] - 28),
            radius=14,
            fill=badge_bg,
        )
        cd.text((_INNER_BOX[0] + 34 - tb[0], _INNER_BOX[3] - 76 - tb[1]), tag, font=tag_font, fill=_WHITE)

    # Downsample 2x -> 512x512 with LANCZOS for razor-sharp anti-aliasing
    final_img = canvas.resize((_FINAL_SIZE, _FINAL_SIZE), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    final_img.save(buf, format="PNG")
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
    suffix: str = "",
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

    clean_suffix = "".join(ch for ch in suffix.lower() if ch.isalnum() or ch == "_")
    tag = f"_{clean_suffix}" if clean_suffix else ""
    pack_c = f"muichiro_uno_{theme}{tag}_c_by_{bot_username}"
    pack_g = f"muichiro_uno_{theme}{tag}_g_by_{bot_username}"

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
    parser.add_argument(
        "--suffix",
        default="",
        help="Optional pack name suffix (e.g. v2) to create fresh sticker packs",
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
                suffix=args.suffix,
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

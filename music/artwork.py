"""Muichiro-branded dynamic music and welcome artwork."""
from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSET_DIR = ROOT / "assets" / "muichiro"
MUSIC_TEMPLATE = ASSET_DIR / "music_template.png"
WELCOME_TEMPLATE = ASSET_DIR / "welcome_template.jpg"
_MEASURE_DRAW = ImageDraw.Draw(Image.new("RGB", (1, 1)))


@lru_cache(maxsize=32)
def _font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _fit_with_font(text: str, max_width: int, start_size: int = 30, min_size: int = 22, bold: bool = True):
    """Shrink font slightly before truncating so long names look crisp."""
    clean = " ".join(str(text or "").split()) or "Unknown"
    for size in range(start_size, min_size - 1, -1):
        font = _font(size, bold=bold)
        if _MEASURE_DRAW.textbbox((0, 0), clean, font=font)[2] <= max_width:
            return clean, font
    font = _font(min_size, bold=bold)
    return _fit(clean, font, max_width), font


def _fit(text: str, font, max_width: int) -> str:
    text = str(text or "")
    if not text:
        return "Unknown"
    while text and _MEASURE_DRAW.textbbox((0, 0), text, font=font)[2] > max_width:
        text = text[:-2].rstrip() + "…"
    return text


def _duration(value):
    try:
        value = max(0, int(value or 0))
    except (TypeError, ValueError):
        value = 0
    return f"{value // 60}:{value % 60:02d}"


def _save_temp(image: Image.Image, suffix=".jpg") -> str:
    fd, path = tempfile.mkstemp(prefix="muichiro_art_", suffix=suffix)
    os.close(fd)
    if suffix == ".jpg":
        image.save(path, "JPEG", quality=88, optimize=True)
    else:
        image.save(path, "PNG", optimize=True)
    return path


def make_music_card(title: str, artist: str, duration: int | None, thumbnail_path: str | None = None) -> str:
    with Image.open(MUSIC_TEMPLATE) as template_img:
        base = template_img.convert("RGBA")
    draw = ImageDraw.Draw(base, "RGBA")

    # Place the actual track thumbnail inside the glowing Muichiro frame.
    frame = (84, 150, 672, 730)
    try:
        target_size = (frame[2] - frame[0], frame[3] - frame[1])
        if thumbnail_path and os.path.isfile(thumbnail_path):
            with Image.open(thumbnail_path) as raw_cover:
                # Decode JPEGs closer to frame size to avoid large temporary bitmaps.
                try:
                    raw_cover.draft("RGB", (target_size[0] * 2, target_size[1] * 2))
                except Exception:
                    pass
                cover = raw_cover.convert("RGB")
        else:
            # Annie's published docs do not promise a thumbnail field; use Muichiro
            # character artwork as a branded fallback rather than leaving a black box.
            with Image.open(WELCOME_TEMPLATE) as themed_img:
                cover = themed_img.convert("RGB").crop((760, 0, 1280, 720))
        side = min(cover.size)
        left = (cover.width - side) // 2
        top = (cover.height - side) // 2
        cropped = cover.crop((left, top, left + side, top + side))
        cover.close()
        resized = cropped.resize(target_size, Image.Resampling.LANCZOS)
        cropped.close()
        mask = Image.new("L", resized.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, resized.width - 1, resized.height - 1), radius=55, fill=255)
        base.paste(resized, (frame[0], frame[1]), mask)
        mask.close()
        resized.close()
    except Exception:
        pass

    # Dynamic text area: no view-count field is ever rendered.
    title_font = _font(58, True)
    artist_font = _font(40)
    meta_font = _font(32)
    draw.text((710, 235), _fit(title, title_font, 870), font=title_font, fill=(245, 252, 255, 255), stroke_width=1, stroke_fill=(0, 30, 42, 255))
    draw.text((712, 340), _fit(f"Artist: {artist or 'Unknown Artist'}", artist_font, 850), font=artist_font, fill=(205, 231, 238, 255))
    draw.text((712, 420), f"Duration: {_duration(duration)}", font=meta_font, fill=(0, 238, 220, 255))
    draw.text((712, 500), "MUICHIRO  •  MIST MUSIC  •  VOICE CHAT", font=_font(23, True), fill=(0, 238, 220, 230))

    # Clear the template's sample progress line, then draw a neutral 0%-start line.
    draw.rectangle((700, 550, 1620, 735), fill=(3, 13, 21, 255))
    draw.rounded_rectangle((758, 600, 1595, 622), radius=11, fill=(95, 111, 120, 220))
    draw.rounded_rectangle((758, 600, 760, 622), radius=11, fill=(0, 239, 215, 255))
    draw.ellipse((746, 590, 772, 632), fill=(245, 255, 255, 255))
    draw.text((758, 640), "0:00", font=_font(31), fill=(210, 227, 233, 255))
    draw.text((1490, 640), _duration(duration), font=_font(31), fill=(210, 227, 233, 255))
    rgb = base.convert("RGB")
    base.close()
    try:
        return _save_temp(rgb)
    finally:
        rgb.close()


def make_welcome_card(name: str, username: str | None, user_id: int) -> str:
    """Render user details directly into the Muichiro welcome template's pills."""
    with Image.open(WELCOME_TEMPLATE) as template_img:
        base = template_img.convert("RGBA")

    width, height = base.size
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    glow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    gd = ImageDraw.Draw(glow_layer)

    display_name = " ".join(str(name or "").split()) or "Telegram User"
    display_username = f"@{username.lstrip('@')}" if username else "Not set"
    display_id = str(user_id)

    # Exact slot coordinates matching welcome_template.jpg (1280x720) so the
    # glowing cyan icons, white labels, sakura divider, and border stay intact.
    # Tuple: (x_start, cover_end_x, max_end_x, center_y, value, start_font_size)
    rows = (
        (422, 628, 765, 342, display_name, 30),
        (500, 776, 782, 401, display_username, 28),
        (344, 550, 715, 459, display_id, 30),
    )

    pad_x = 16
    half_h = 23

    try:
        for x0, cover_x1, max_x1, cy, raw_val, start_size in rows:
            text_x = x0 + pad_x
            val, font = _fit_with_font(
                raw_val,
                max_width=max(60, max_x1 - text_x - pad_x),
                start_size=start_size,
                min_size=21,
                bold=True,
            )
            bbox = _MEASURE_DRAW.textbbox((0, 0), val, font=font, anchor="lm")
            tw = bbox[2] - bbox[0]

            pill_x1 = min(max_x1, max(cover_x1, text_x + tw + pad_x))
            pill_y0 = cy - half_h
            pill_y1 = cy + half_h
            pill_w = pill_x1 - x0
            pill_h = pill_y1 - pill_y0

            # Build a smooth frosted-glass backing sampled from just above/below
            # the slot so placeholder glyphs vanish cleanly without a harsh box.
            top_strip = base.crop((x0, max(0, pill_y0 - 8), pill_x1, pill_y0)).resize((pill_w, pill_h))
            bot_strip = base.crop((x0, pill_y1, pill_x1, min(height, pill_y1 + 8))).resize((pill_w, pill_h))
            blended_bg = Image.blend(top_strip, bot_strip, 0.5).filter(ImageFilter.GaussianBlur(radius=6))
            top_strip.close()
            bot_strip.close()

            dark_tint = Image.new("RGBA", (pill_w, pill_h), (3, 18, 30, 178))
            glass = Image.alpha_composite(blended_bg, dark_tint)
            blended_bg.close()
            dark_tint.close()

            mask = Image.new("L", (pill_w, pill_h), 0)
            ImageDraw.Draw(mask).rounded_rectangle(
                (0, 0, pill_w - 1, pill_h - 1),
                radius=12,
                fill=255,
            )
            base.paste(glass, (x0, pill_y0), mask)
            glass.close()
            mask.close()

            # Subtle frosted cyan outline matching the template palette.
            od.rounded_rectangle(
                (x0, pill_y0, pill_x1, pill_y1),
                radius=12,
                outline=(68, 232, 250, 118),
                width=1,
            )

            # Soft cyan glow + crisp shadow + ice-white text aligned on label midline.
            gd.text((text_x, cy), val, font=font, fill=(0, 235, 255, 190), anchor="lm")
            od.text((text_x + 1, cy + 1), val, font=font, fill=(0, 18, 28, 195), anchor="lm")
            od.text((text_x, cy), val, font=font, fill=(228, 252, 255, 255), anchor="lm")

        glow_blurred = glow_layer.filter(ImageFilter.GaussianBlur(radius=4))
        try:
            comp = Image.alpha_composite(base, glow_blurred)
            try:
                final_rgba = Image.alpha_composite(comp, overlay)
                try:
                    rgb = final_rgba.convert("RGB")
                finally:
                    final_rgba.close()
            finally:
                comp.close()
        finally:
            glow_blurred.close()

        try:
            return _save_temp(rgb)
        finally:
            rgb.close()
    finally:
        overlay.close()
        glow_layer.close()
        base.close()

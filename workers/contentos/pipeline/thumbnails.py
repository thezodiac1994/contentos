"""Code-rendered thumbnails in the show's palette, three layouts so the variants look different.

A stand-in until the Remotion Thumbnail compositions exist; free, and owned by us.
"""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from contentos.db import ROOT

GENERATOR_REF = "workers/contentos/pipeline/thumbnails.py@1"
LANDSCAPE, PORTRAIT = (1280, 720), (1080, 1920)
_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def object_dir() -> Path:
    return Path(os.environ.get("CONTENTOS_OBJECT_DIR") or ROOT / "data" / "objects")


def _font(size: int):
    return ImageFont.truetype(_FONT, size) if os.path.exists(_FONT) else ImageFont.load_default(size)


def _luminance(colour: str) -> float:
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(int(colour[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _readable_on(background: str) -> str:
    return max(("#ffffff", "#000000"), key=lambda c: (max(_luminance(c), _luminance(background)) + 0.05)
               / (min(_luminance(c), _luminance(background)) + 0.05))


def _fit(words: list[str], width: int, height: int):
    """The largest type that fits, over one to three lines."""
    best = (0, words)
    for per_line in range(1, len(words) + 1):
        lines = [" ".join(words[i:i + per_line]) for i in range(0, len(words), per_line)]
        if len(lines) > 3:
            continue
        for size in range(260, best[0], -10):
            if _font(size).getlength(max(lines, key=len)) <= width and size * 1.25 * len(lines) <= height:
                best = (size, lines)
                break
    return _font(max(best[0], 60)), best[1]


def draw(text: str, palette: dict, variant_no: int, size: tuple[int, int] = LANDSCAPE) -> Image.Image:
    w, h = size
    margin = round(w * 0.06)
    background = palette["accent"] if variant_no == 2 else palette["background"]
    image = Image.new("RGB", size, background)
    pen = ImageDraw.Draw(image)
    top, bottom = margin, h - margin
    if variant_no == 1:
        pen.rectangle((0, h - h // 8, w, h), fill=palette["accent"])
        bottom = h - h // 8 - margin // 2
    elif variant_no == 2:
        pen.ellipse((w - w // 3, -h // 6, w + w // 6, h // 3), fill=palette["background"])
        top = h // 3
    else:
        pen.rectangle((0, 0, w, h * 2 // 5), fill=palette["accent_alt"])
        pen.rectangle((w // 2, h // 10, w - margin, h * 3 // 10), fill=palette["surface"])
        top = h * 2 // 5 + margin // 2
    font, lines = _fit(text.upper().split(), w - 2 * margin, bottom - top)
    line_height = round(font.size * 1.2)
    y = top if variant_no == 1 else bottom - line_height * len(lines)
    for line in lines:
        x = w - margin - pen.textlength(line, font=font) if variant_no == 3 else margin
        pen.text((x, y), line, font=font, fill=_readable_on(background))
        y += line_height
    return image


def render(text: str, palette: dict, variant_no: int, size: tuple[int, int] = LANDSCAPE) -> tuple[Path, str]:
    """Write the PNG under a content-derived name and return (path, sha256)."""
    buffer = io.BytesIO()
    draw(text, palette, variant_no, size).save(buffer, "PNG")
    sha = hashlib.sha256(buffer.getvalue()).hexdigest()
    path = object_dir() / "thumbnails" / f"{sha}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buffer.getvalue())
    return path, sha


def render_to_store(
    store, text: str, palette: dict, variant_no: int, size: tuple[int, int] = LANDSCAPE
) -> tuple[str, str]:
    """Render PNG bytes and persist through ObjectStore; return (object_key, sha256)."""
    buffer = io.BytesIO()
    draw(text, palette, variant_no, size).save(buffer, "PNG")
    data = buffer.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    key = store.put_bytes(f"thumbnails/{sha}.png", data, content_type="image/png")
    return key, sha

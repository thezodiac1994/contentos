"""Will the thumbnail get noticed? OCR legibility at phone size, text contrast and variant similarity."""
from __future__ import annotations

import csv
import io
import re
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

PHONE_WIDTH, TV_WIDTH = 168, 426
MIN_LEGIBILITY, MIN_CONTRAST, MAX_VARIANT_SIMILARITY = 80.0, 4.5, 0.85


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _ocr(image: Image.Image, psm: int = 11) -> list[dict]:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    out = subprocess.run(["tesseract", "stdin", "stdout", "--psm", str(psm), "tsv"], input=buffer.getvalue(),
                         check=True, capture_output=True).stdout.decode()
    return [r for r in csv.DictReader(io.StringIO(out), delimiter="\t", quoting=csv.QUOTE_NONE)
            if (r.get("text") or "").strip()]


def _read_at(image: Image.Image, width: int) -> set[str]:
    small = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
    # Upscaling afterwards helps the OCR engine without restoring the lost detail.
    big = small.resize((small.width * 4, small.height * 4), Image.BICUBIC)
    return {w for row in _ocr(big) for w in _words(row["text"])}


def legibility(image: Image.Image, text: str) -> float:
    """0-100: the worse of phone size and TV distance, as the share of expected words the OCR reads."""
    expected = _words(text)
    if not expected:
        return 0.0
    return min(100 * sum(w in seen for w in expected) / len(expected)
               for seen in (_read_at(image, PHONE_WIDTH), _read_at(image, TV_WIDTH)))


def _luminance(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return c @ np.array([0.2126, 0.7152, 0.0722])


def contrast(image: Image.Image, text: str) -> float:
    """WCAG ratio between the two tones inside the boxes of the words the OCR found. 0 if none."""
    ratios = []
    expected = set(_words(text))
    for row in _ocr(image):
        if not expected & set(_words(row["text"])):
            continue
        x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
        lum = _luminance(np.asarray(image.crop((x, y, x + w, y + h)), dtype=np.float64)).ravel()
        split = (lum.min() + lum.max()) / 2
        dark, light = lum[lum <= split], lum[lum > split]
        if len(dark) and len(light):
            ratios.append((np.median(light) + 0.05) / (np.median(dark) + 0.05))
    return float(min(ratios)) if ratios else 0.0


def measure(path: Path, text: str) -> dict:
    image = Image.open(path).convert("RGB")
    return {"legibility": round(legibility(image, text), 1), "contrast": round(contrast(image, text), 2),
            "width": image.width, "height": image.height}


def similarity(a: Path, b: Path) -> float:
    """Correlation of small grayscale versions: 1.0 for the same picture."""
    va, vb = (np.asarray(Image.open(p).convert("L").resize((32, 18)), dtype=np.float64).ravel() for p in (a, b))
    va, vb = va - va.mean(), vb - vb.mean()
    norm = np.linalg.norm(va) * np.linalg.norm(vb)
    return float(va @ vb / norm) if norm else float(np.array_equal(va, vb))

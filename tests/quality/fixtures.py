"""Every file produced here is SYNTHETIC test data, not an example anyone labelled."""
import json
import subprocess

from PIL import Image, ImageDraw, ImageFont


def font(size):
    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", size) \
        if __import__("os").path.exists("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf") \
        else ImageFont.load_default(size)


def thumbnail(path, words, fg="#ffffff", bg="#101418", size=170):
    image = Image.new("RGB", (1280, 720), bg)
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(words.split(" ")):
        draw.text((80, 100 + i * (size + 40)), line, font=font(size), fill=fg)
    image.save(path)
    return path


def speech(path, text, pitch=50, speed=160):
    subprocess.run(["espeak-ng", "-p", str(pitch), "-s", str(speed), "-w", str(path), text], check=True)
    return path


def example(root, kind, name, content, **meta):
    folder = root / "examples" / kind
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(content)
    path.with_suffix(".json").write_text(json.dumps(meta))
    return path

"""Golden images for every composition in both layouts.

Fonts differ between machines, so regenerate on the render host with UPDATE_GOLDEN=1.
"""

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "packages/remotion"
GOLDEN = Path(__file__).with_name("stills")


def test_compositions_match_golden_images(tmp_path):
    if not (PACKAGE / "node_modules").is_dir():
        pytest.skip("run pnpm install to check golden images")
    update = os.environ.get("UPDATE_GOLDEN") == "1"
    out = GOLDEN if update else tmp_path
    subprocess.run([shutil.which("node"), "scripts/golden.mjs", str(out)], cwd=PACKAGE, check=True)
    rendered = sorted(p.name for p in out.glob("*.png"))
    assert rendered == sorted(p.name for p in GOLDEN.glob("*.png"))
    changed = []
    for name in rendered:
        a, b = (np.asarray(Image.open(d / name).convert("RGB"), dtype=np.int16) for d in (out, GOLDEN))
        if a.shape != b.shape or (np.abs(a - b).max(axis=2) > 32).mean() > 0.01:
            changed.append(name)
    assert not changed

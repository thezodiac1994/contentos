import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workers"))


@pytest.fixture(scope="session")
def bible() -> dict:
    return json.loads((ROOT / "shows/placeholder-show/show_bible.json").read_text(encoding="utf-8"))

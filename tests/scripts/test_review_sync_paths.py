"""Review sync staging must not pull secrets or data/."""
from __future__ import annotations

import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys_path = REPO / "scripts"
import sys

sys.path.insert(0, str(sys_path))
from sync_gemini_review_to_drive import stage_review_tree  # noqa: E402


def test_stage_has_remotion_and_not_env():
    with tempfile.TemporaryDirectory() as tmp:
        root = stage_review_tree(Path(tmp) / "staging")
        assert (root / "packages" / "remotion" / "src").is_dir()
        names = {p.name for p in root.rglob("*")}
        assert ".env" not in names
        rels = [p.relative_to(root) for p in root.rglob("*") if p.is_file()]
        assert not any(rel.parts[0] == "data" for rel in rels)
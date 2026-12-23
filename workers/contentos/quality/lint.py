"""Brand-safety linter. Free, deterministic, and a hard block: no judge or calibration can override it."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

from contentos.db import ROOT

WORD_LISTS = ROOT / "policies" / "brand_safety.yaml"
SURFACES = ("title", "thumbnail", "narration", "on_screen")


@lru_cache(maxsize=4)
def rules(path: Path = WORD_LISTS) -> tuple[str, list[tuple[str, frozenset, str, re.Pattern]]]:
    data = yaml.safe_load(path.read_text())
    compiled = []
    for name, entry in data["lists"].items():
        surfaces = frozenset(entry.get("surfaces", SURFACES))
        words = entry.get("words") or [line for line in (path.parent / entry["words_file"]).read_text().splitlines()
                                       if line and not line.startswith("#")]
        for term in words:
            body = r"[\s\-]+".join(re.escape(w) for w in re.split(r"[\s\-]+", term.lower()))
            compiled.append((name, surfaces, term, re.compile(rf"(?<![a-z]){body}(?:s|es|ed|ing)?(?![a-z])")))
    return str(data["version"]), compiled


def version() -> str:
    return rules()[0]


def _normal(text: str) -> str:
    # Common masking: "sh*t" and "d@mn" must not slip through.
    return re.sub(r"(?<=[a-z])[@](?=[a-z])", "a", text.lower().replace("\u2019", "'"))


def hits(text: str, surface: str) -> list[dict]:
    low = _normal(text)
    found = []
    for name, surfaces, term, pattern in rules()[1]:
        masked = "*" in low and any(
            len(token) == len(term) and all(a in (b, "*") for a, b in zip(token, term.lower()))
            for token in re.findall(r"[a-z]\S*\*\S*[a-z]", low))
        if surface in surfaces and (pattern.search(low) or masked):
            found.append({"list": name, "term": term, "surface": surface})
    return found

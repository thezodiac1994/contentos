"""Tier 0 AI-spam tells: counted by code, compared with strong human narration."""
from __future__ import annotations

import re
import statistics

STOCK_PHRASES = [
    "delve into", "in today's video", "let's dive in", "dive into", "game changer", "game-changer",
    "a testament to", "in the world of", "buckle up", "stay tuned", "without further ado", "little did",
    "the rest is history", "ever-evolving", "rich tapestry", "tapestry of", "it's important to note",
    "but here's the thing", "here's the kicker", "you won't believe", "in conclusion", "unlock the secrets",
    "hidden gem", "more than just", "not just a", "stands as a", "navigating the", "picture this",
]
_VAGUE = re.compile(r"\b(many|some) (people|experts|historians|say|believe)\b|\bexperts (say|agree|believe)\b|"
                    r"\bstudies (show|suggest)\b|\bit is (said|believed|widely)\b|\blegend has it\b", re.I)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def _attributed(sentence: str) -> bool:
    """A claim is anchored by a number or a proper noun beyond the sentence's first word."""
    return bool(re.search(r"\d", sentence)) or any(w[0].isupper() and w != "I" for w in sentence.split()[1:])


def tells(text: str, banned: list[str] = ()) -> dict:
    parts = sentences(text)
    low = text.lower().replace("\u2019", "'")
    stock = [p for p in [*STOCK_PHRASES, *(b.lower() for b in banned)] if p in low]
    openings = [" ".join(re.findall(r"[a-z']+", s.lower())[:2]) for s in parts]
    repeated = sum(openings.count(o) - 1 for o in set(openings) if o)
    lengths = [len(s.split()) for s in parts]
    evenness = 0.0
    if len(lengths) >= 4:
        evenness = max(0.0, 1 - statistics.pstdev(lengths) / statistics.mean(lengths) / 0.5)
    vague = [s for s in parts if _VAGUE.search(s) and not re.search(r"\d", s)]
    unsupported = [s for s in parts if len(s.split()) >= 8 and not _attributed(s)]
    n = max(len(parts), 1)
    # Weights are starting points; only the comparison with human references gives the number meaning.
    score = (2.0 * len(stock) + repeated + 2.0 * len(vague)) / n + evenness + 0.5 * len(unsupported) / n
    return {"score": round(score, 4), "stock_phrases": stock, "repeated_openings": repeated,
            "sentence_evenness": round(evenness, 3), "vague_claims": vague, "unsupported": unsupported}


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)

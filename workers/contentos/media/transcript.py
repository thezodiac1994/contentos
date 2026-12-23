"""Did the voice say what the script says? Compares the script with a transcript of the audio.

Recognisers misspell names and split compounds, so a single near miss is let through. A wrong figure, a
lost or added "not", or a run of words that are missing or different is not.
"""
from __future__ import annotations

from difflib import SequenceMatcher

from contentos.numbers import tokens

# Below this, two stretches of letters are different words and not a spelling variant.
SIMILAR = 0.6
MAX_WRONG_SHARE = 0.15
_NEGATIONS = {"no", "not", "never", "none", "nor", "cannot", "without"}


def _negations(words: list[str]) -> int:
    return sum(w in _NEGATIONS or w.endswith("n't") for w in words)


def misreads(script: str, heard: str) -> list[str]:
    """What is wrong with the reading, as "script words -> heard words". Empty when it is good enough."""
    want, got = tokens(script), tokens(heard)
    serious, minor, wrong = [], [], 0
    for op, a, b, c, d in SequenceMatcher(None, want, got, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        said, meant = got[c:d], want[a:b]
        alike = SequenceMatcher(None, "".join(meant), "".join(said), autojunk=False).ratio() >= SIMILAR
        note = f"'{' '.join(meant)}' -> '{' '.join(said)}'"
        figures = [t for t in meant if t[0].isdigit()] != [t for t in said if t[0].isdigit()]
        if figures and "".join(meant) != "".join(said) or _negations(meant) != _negations(said):
            serious.append(note)
        elif not alike:
            wrong += max(len(meant), len(said))
            (serious if max(len(meant), len(said)) > 1 else minor).append(note)
    if not serious and wrong > max(1, MAX_WRONG_SHARE * len(want)):
        serious = minor
    return serious

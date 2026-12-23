"""Reads numbers out of English text, whether written as digits or as words.

One reading is shared by the diagram guard (is this figure in the cited source?) and the narration check
(did the voice say what the script says?), so "forty two", "42" and "a hundred and forty" compare equal.
A bare "one" stays a word: it is far more often a pronoun than a quantity.
"""
from __future__ import annotations

import re

_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
          "sixteen seventeen eighteen nineteen").split()
UNITS = {w: i for i, w in enumerate(_UNITS)}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SCALES = {"thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}
_TOKEN = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|[^\W\d_]+(?:'[^\W\d_]+)?")
_ORDINAL_SUFFIXES = {"st", "nd", "rd", "th", "s"}


def _format(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(value)


def tokens(text: str) -> list[str]:
    """Lower-cased words, with every run of number words collapsed into one string of digits."""
    words = _TOKEN.findall(text.lower().replace("’", "'"))
    out: list[tuple[str, float | None, bool]] = []  # (token, value, spelled as words)
    i = 0
    while i < len(words):
        word = words[i]
        following = words[i + 1] if i + 1 < len(words) else ""
        if word[0].isdigit():
            value, i = float(word.replace(",", "")), i + 1
            if i < len(words) and words[i] in _ORDINAL_SUFFIXES:
                i += 1
            while i < len(words) and (words[i] == "hundred" or words[i] in SCALES):
                value, i = value * SCALES.get(words[i], 100), i + 1
            out.append((_format(value), value, False))
        elif word in UNITS or word in TENS or (word == "a" and (following == "hundred" or following in SCALES)):
            value, end = _read(words, i)
            if words[i:end] == ["one"]:
                out.append(("one", None, True))
            else:
                out.append((_format(value), value, True))
            i = end
        else:
            out.append((word, None, False))
            i += 1
    return [t for t, _, _ in _join_years(out)]


def _read(words: list[str], i: int) -> tuple[float, int]:
    """The number that starts at words[i] and the index after it."""
    total = current = 0
    last = ""
    while i < len(words):
        word = words[i]
        following = words[i + 1] if i + 1 < len(words) else ""
        if word in UNITS and (last in ("", "hundred", "scale", "and") or (last == "tens" and 0 < UNITS[word] < 10)):
            current, last = current + UNITS[word], "unit"
        elif word in TENS and last in ("", "hundred", "scale", "and"):
            current, last = current + TENS[word], "tens"
        elif word == "a" and not last and (following == "hundred" or following in SCALES):
            current, last = 1, "a"
        elif word == "hundred" and last:
            current, last = (current or 1) * 100, "hundred"
        elif word in SCALES and last:
            total, current, last = total + (current or 1) * SCALES[word], 0, "scale"
        elif word == "and" and last in ("hundred", "scale") and (following in UNITS or following in TENS):
            last = "and"
        else:
            break
        i += 1
    value = float(total + current)
    if following_point := _decimal(words, i):
        digits, i = following_point
        value = float(f"{int(value)}.{digits}")
    return value, i


def _decimal(words: list[str], i: int) -> tuple[str, int] | None:
    if i + 1 >= len(words) or words[i] != "point":
        return None
    digits, j = "", i + 1
    while j < len(words) and UNITS.get(words[j], 10) < 10:
        digits, j = digits + str(UNITS[words[j]]), j + 1
    return (digits, j) if digits else None


def _join_years(found: list[tuple[str, float | None, bool]]) -> list[tuple[str, float | None, bool]]:
    """"eighteen seventy four" and "nineteen oh nine" are years."""
    out: list[tuple[str, float | None, bool]] = []
    i = 0
    while i < len(found):
        token, value, spelled = found[i]
        if spelled and value is not None and 10 <= value <= 20:
            rest = found[i + 1:i + 3]
            if rest and rest[0][2] and rest[0][1] is not None and 10 <= rest[0][1] <= 99:
                year = value * 100 + rest[0][1]
                out.append((_format(year), year, True))
                i += 2
                continue
            if len(rest) == 2 and rest[0][0] == "oh" and rest[1][2] and rest[1][1] is not None and rest[1][1] < 10:
                year = value * 100 + rest[1][1]
                out.append((_format(year), year, True))
                i += 3
                continue
        out.append((token, value, spelled))
        i += 1
    return out


def numbers(text: str) -> list[float]:
    return [float(t) for t in tokens(text) if t[0].isdigit()]

"""Write candidate examples for a person to label. Costs money, so it estimates first and stops at a cap.

The candidates are model output, never labels: only a person marks them good or bad.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from contentos.db import ROOT
from contentos.pipeline import thumbnails
from contentos.quality import gold
from contentos.router.providers import ModelRequest
from contentos.router.router import ModelRouter, system_prompt
from contentos.router.tasks import TASKS

NICHES = ROOT / "policies" / "candidate_niches.yaml"
BATCH = 10
# A batch of ten is about 2,000 tokens of text; the rest is room for thinking.
EXPECTED_OUTPUT_TOKENS = 3_500
PALETTES = [
    {"background": "#101418", "surface": "#1c232b", "accent": "#ffb000", "accent_alt": "#2ec4b6"},
    {"background": "#0b1f33", "surface": "#14314f", "accent": "#f4f1ea", "accent_alt": "#e4572e"},
    {"background": "#14281d", "surface": "#1f3d2c", "accent": "#e9c46a", "accent_alt": "#8ab17d"},
]
# Deliberately hard to read, so some pairs test the legibility check.
FAINT = {"background": "#4a4f55", "surface": "#555a60", "accent": "#6b7077", "accent_alt": "#5f646b"}


class Opening(BaseModel):
    text: str = Field(min_length=1)


class Openings(BaseModel):
    items: list[Opening] = Field(min_length=1, max_length=BATCH)


class Angle(BaseModel):
    topic: str = Field(min_length=1)
    angle: str = Field(min_length=1)


class Angles(BaseModel):
    items: list[Angle] = Field(min_length=1, max_length=BATCH)


class Pair(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    thumbnail_text: str = Field(min_length=1)
    weak: bool = False


class Pairs(BaseModel):
    items: list[Pair] = Field(min_length=1, max_length=BATCH)


SETS = {
    # task, output, the kinds its items are labelled under
    "openings": ("candidate_openings", Openings, ("naturalness", "grip")),
    "angles": ("candidate_angles", Angles, ("uniqueness",)),
    "packaging": ("candidate_packaging", Pairs, ("packaging",)),
}


@dataclass(frozen=True)
class Call:
    set_name: str
    niche: str
    payload: dict


def plan(per_kind: int = 60) -> list[Call]:
    niches = yaml.safe_load(NICHES.read_text())["niches"]
    batches = max(1, -(-per_kind // (len(niches) * BATCH)))
    return [Call(set_name, niche, {"subject": brief, "batch": batch, "items": BATCH, "strong": BATCH // 2,
                                   "flawed": BATCH - BATCH // 2})
            for set_name in SETS for niche, brief in niches.items() for batch in range(batches)]


def estimate(router: ModelRouter, calls: list[Call]) -> tuple[Decimal, Decimal]:
    """(expected, worst case) in USD at today's price book. A JSON repair, if one is needed, adds cents."""
    expected = worst = Decimal(0)
    for call in calls:
        task, output, _ = SETS[call.set_name]
        spec = TASKS[task]
        model = router.tier_models[spec.tier][0]
        system, prompt = system_prompt(spec, output), str(call.payload)
        expected += router.prices.cost(model, input_tokens=len(system + prompt) // 3,
                                       output_tokens=EXPECTED_OUTPUT_TOKENS)
        worst += router.prices.worst_case(ModelRequest(task, model, system, "", prompt, spec.max_output_tokens))
    return expected, worst


def generate(router: ModelRouter, calls: list[Call], root: Path | None = None) -> dict[str, int]:
    """Stops with SpendCapExceeded at the cap. Finished calls are stored, so a rerun does not pay for them again."""
    written = dict.fromkeys(gold.KINDS, 0)
    root = root or gold.gold_dir()
    for call in calls:
        task, output, kinds = SETS[call.set_name]
        result = router.run(task, call.payload, output=output)
        model = router.models_for(task)[0]
        meta = {"generated_by": model, "niche": call.niche}
        if router.provider_for(model).is_fake:
            meta["synthetic"] = True
        with tempfile.TemporaryDirectory() as tmp:
            for n, item in enumerate(result.items):
                for kind, path, extra in _files(call, n, item, Path(tmp)):
                    if kind in kinds:
                        gold.add(kind, path, {**meta, **extra}, root)
                        written[kind] += 1
    return written


def _files(call: Call, n: int, item, folder: Path):
    if call.set_name == "packaging":
        palette = PALETTES[n % len(PALETTES)]
        if item.weak and n % 2:
            palette = {**palette, **FAINT}
        path = folder / f"{n}.png"
        image = thumbnails.draw(item.thumbnail_text, palette, 1 + n % 3)
        image.save(path)
        yield "packaging", path, {"title": item.title, "thumbnail_text": item.thumbnail_text}
        return
    path = folder / f"{n}.txt"
    path.write_text(item.text if call.set_name == "openings" else f"Topic: {item.topic}\nAngle: {item.angle}\n")
    for kind in SETS[call.set_name][2]:
        yield kind, path, {}

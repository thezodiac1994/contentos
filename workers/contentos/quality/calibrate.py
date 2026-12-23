"""Calibration report and the pass bar a check must clear before it may block (spec 8.2)."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from contentos.quality import gold, text, thumbnail, voice
from contentos.quality.checks import NATURALNESS_PERCENTILE, PASS_MARKS, CheckUnavailable, Lab
from contentos.router.router import digest
from contentos.router.tasks import TASKS

MIN_LABELLED, MIN_AGREEMENT, MAX_FALSE_PASS = 40, 0.80, 0.10
MIN_HIDDEN_PER_LABEL = 5
PROMPT_EXAMPLES_PER_LABEL = 3


@dataclass
class KindReport:
    kind: str
    files: int = 0
    labelled: int = 0
    synthetic: int = 0
    scored: int = 0
    hidden: int = 0
    hidden_good: int = 0
    hidden_bad: int = 0
    agreement: float | None = None
    false_pass: float | None = None
    eligible: bool = False
    recorded_role: str | None = None
    reasons: list[str] = field(default_factory=list)
    disagreements: list[str] = field(default_factory=list)


def lab_inputs(root: Path | None = None, **kw) -> Lab:
    """Human references live beside the examples, under reference/narration and reference/voice."""
    base = (root or gold.gold_dir()) / "reference"
    narration = [p.read_text() for p in sorted((base / "narration").glob("*.txt"))]
    clips = [voice.features(voice.decode(p)) for p in sorted((base / "voice").glob("*"))
             if p.suffix.lower() in gold.KINDS["voice"][2]]
    return Lab(human_narration=narration, voice_references=clips, **kw)


def _config(kind: str, lab: Lab) -> dict:
    config = {"pass_mark": PASS_MARKS.get(kind), "prompt_examples": lab.prompt_examples}
    if kind == "voice":
        config |= {"references": lab.voice_references, "max_wer": voice.MAX_WER}
    else:
        task = TASKS[f"judge_{kind}"]
        config |= {"model": lab.judge.model_id if lab.judge else None, "system": task.system, "v": task.version}
    if kind == "naturalness":
        config |= {"percentile": NATURALNESS_PERCENTILE, "references": digest(lab.human_narration),
                   "phrases": digest([text.STOCK_PHRASES, lab.banned_phrases])}
    if kind == "packaging":
        config |= {"legibility": thumbnail.MIN_LEGIBILITY, "contrast": thumbnail.MIN_CONTRAST}
    return config


def calibrate(conn: psycopg.Connection, kind: str, lab: Lab, root: Path | None = None) -> KindReport:
    report = KindReport(kind)
    on_disk = {e.object_key: e for e in gold.examples(kind, root)}
    labelled = gold.labels(conn, kind)
    report.files = len(on_disk)
    real = {k: v for k, v in labelled.items() if not v["is_synthetic"]}
    report.synthetic = len(labelled) - len(real)
    report.labelled = len(real)

    usable = []
    for key, row in real.items():
        example = on_disk.get(key)
        if example is None or example.sha256() != row["content_sha256"]:
            report.reasons.append(f"{key} is missing or changed since it was labelled")
        else:
            usable.append((example, row))

    prompts = []
    for good in (True, False):
        shown = [(e, r) for e, r in usable if not r["is_holdout"] and r["is_good"] is good and kind != "voice"]
        prompts += [{"example": e.path.read_text() if e.path.suffix == ".txt" else e.meta.get("title"),
                     "is_good": good, "reason": r["reason"]} for e, r in shown[:PROMPT_EXAMPLES_PER_LABEL]]
    lab = replace(lab, prompt_examples=prompts)

    results = []
    for example, row in usable:
        try:
            results.append((example, row, lab.check(example)))
        except CheckUnavailable as e:
            report.reasons.append(str(e))
            break
    report.scored = len(results)

    hidden = [(e, row, r) for e, row, r in results if row["is_holdout"]]
    bad = [h for h in hidden if not h[1]["is_good"]]
    report.hidden, report.hidden_bad = len(hidden), len(bad)
    report.hidden_good = report.hidden - report.hidden_bad
    if hidden:
        report.agreement = sum(r.passed == row["is_good"] for _, row, r in hidden) / len(hidden)
    if bad:
        report.false_pass = sum(r.passed for _, _, r in bad) / len(bad)
    report.disagreements = [
        f"{e.object_key}: you said {'good' if row['is_good'] else 'bad'}, the check "
        f"{'passed' if r.passed else 'failed'} it" + (f" ({'; '.join(r.notes)})" if r.notes else "")
        for e, row, r in hidden if r.passed != row["is_good"]]

    fake = kind != "voice" and lab.judge is not None and lab.judge.is_fake
    if report.scored < MIN_LABELLED:
        report.reasons.append(f"{report.scored} of {MIN_LABELLED} required labelled examples scored")
    if report.hidden_good < MIN_HIDDEN_PER_LABEL or report.hidden_bad < MIN_HIDDEN_PER_LABEL:
        report.reasons.append(f"hidden set needs {MIN_HIDDEN_PER_LABEL} good and {MIN_HIDDEN_PER_LABEL} bad "
                              f"(has {report.hidden_good} and {report.hidden_bad})")
    if report.agreement is not None and report.agreement < MIN_AGREEMENT:
        report.reasons.append(f"agreement {report.agreement:.1%} is below {MIN_AGREEMENT:.0%}")
    if report.false_pass is not None and report.false_pass > MAX_FALSE_PASS:
        report.reasons.append(f"passes {report.false_pass:.1%} of bad examples (limit {MAX_FALSE_PASS:.0%})")
    if fake:
        report.reasons.append("the judge is a fake, so nothing was recorded")
    report.reasons = list(dict.fromkeys(report.reasons))
    report.eligible = not report.reasons

    if report.scored and not fake and report.scored == len(real):
        report.recorded_role = _record(conn, kind, _config(kind, lab), report)
    elif not fake:
        # Whatever was blocking can no longer be shown to work.
        if real:
            conn.execute("UPDATE critic_versions SET role = 'advisory' WHERE kind = %s AND role = 'gating'", (kind,))
    return report


def _record(conn, kind: str, config: dict, report: KindReport) -> str:
    role = "gating" if report.eligible else "advisory"
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('contentos.critic'))")
        conn.execute("UPDATE critic_versions SET role = 'advisory' WHERE kind = %s AND role = 'gating'", (kind,))
        rows = conn.execute("SELECT version, config FROM critic_versions WHERE kind = %s", (kind,)).fetchall()
        same = next((r["version"] for r in rows if digest(r["config"]) == digest(config)), None)
        version = same or max((r["version"] for r in rows), default=0) + 1
        conn.execute(
            "INSERT INTO critic_versions (kind, version, role, config, gold_n, gold_agreement, gold_false_pass) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (kind, version) DO UPDATE SET role = EXCLUDED.role, "
            "gold_n = EXCLUDED.gold_n, gold_agreement = EXCLUDED.gold_agreement, "
            "gold_false_pass = EXCLUDED.gold_false_pass",
            (kind, version, role, Jsonb(config), report.scored, report.agreement, report.false_pass))
    return role


def render(reports: list[KindReport]) -> str:
    def pct(x):
        return "n/a" if x is None else f"{x:.0%}"

    now = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d %H:%M Pacific")
    lines = [
        "# Calibration report", "", f"Generated {now}.", "",
        f"A check may block only with {MIN_LABELLED}+ of your labels, at least {MIN_AGREEMENT:.0%} agreement and "
        f"at most {MAX_FALSE_PASS:.0%} of bad examples passed, measured on the hidden third. Synthetic fixtures "
        "never count.", "",
        "| Check | Files | Your labels | Scored | Hidden (good/bad) | Agreement | Bad passed | Result |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    lines += [f"| {r.kind} | {r.files} | {r.labelled} | {r.scored} | {r.hidden} ({r.hidden_good}/{r.hidden_bad}) | "
              f"{pct(r.agreement)} | {pct(r.false_pass)} | {'PASS: may block' if r.eligible else 'FAIL: advisory'} |"
              for r in reports]
    for r in reports:
        if not r.reasons and not r.disagreements:
            continue
        lines += ["", f"## {r.kind}", ""]
        lines += [f"- {x}" for x in r.reasons + r.disagreements]
        if r.synthetic:
            lines.append(f"- {r.synthetic} synthetic labels ignored")
    return "\n".join(lines) + "\n"

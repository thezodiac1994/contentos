"""Generator-then-critic loop: one draft plus at most two revisions, then breaker 4."""
from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from contentos.pipeline.machine import Advance, QualityFloor

MAX_LOOP = 2
# The database refuses to advance without these, whether or not a judge has been calibrated.
ALWAYS_BLOCKING = {"packaging", "script", "hook_alignment", "originality"}


@dataclass(frozen=True)
class Verdict:
    kind: str
    score: float
    threshold: float
    passed: bool
    notes: list
    max_cosine: float | None = None


def position_of(revision: int) -> tuple[int, int]:
    """Critics score the stored draft's revision, so a re-run after a crash lands on the same row."""
    return divmod(revision, MAX_LOOP + 1)


def revision_of(position: tuple[int, int]) -> int:
    return position[0] * (MAX_LOOP + 1) + position[1]


def draft_position(conn: psycopg.Connection, video_id, lead_kind: str) -> tuple[int, int]:
    """(retry_round, loop_no) of the draft a generator should write next."""
    last = conn.execute(
        "SELECT retry_round, loop_no, passed FROM critique_runs WHERE video_id = %s AND kind = %s "
        "ORDER BY retry_round DESC, loop_no DESC LIMIT 1", (video_id, lead_kind)).fetchone()
    if not last:
        return 0, 0
    # A video whose third draft failed is held; if it is claimable again, a person chose Retry.
    if last["loop_no"] >= MAX_LOOP:
        return last["retry_round"] + 1, 0
    return last["retry_round"], last["loop_no"] + 1


def blocking_kinds(conn: psycopg.Connection) -> set[str]:
    rows = conn.execute("SELECT kind::text AS kind FROM critic_versions WHERE role = 'gating'")
    return ALWAYS_BLOCKING | {r["kind"] for r in rows}


def record(conn: psycopg.Connection, video_id, position: tuple[int, int], verdicts: list[Verdict]) -> None:
    with conn.transaction():
        for v in verdicts:
            conn.execute(
                "INSERT INTO critique_runs (video_id, kind, retry_round, loop_no, scores, total_score, threshold, "
                "max_cosine, passed, notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (video_id, kind, retry_round, loop_no) DO NOTHING",
                (video_id, v.kind, *position, Jsonb({v.kind: v.score}), v.score, v.threshold, v.max_cosine,
                 v.passed, Jsonb(v.notes)))


def decide(conn: psycopg.Connection, position: tuple[int, int], verdicts: list[Verdict], *, on_pass: str,
           on_revise: str) -> Advance:
    blocking = blocking_kinds(conn)
    failed = [v.kind for v in verdicts if not v.passed and v.kind in blocking]
    if not failed:
        return Advance(on_pass)
    if position[1] >= MAX_LOOP:
        raise QualityFloor(f"three drafts failed: {', '.join(failed)}")
    return Advance(on_revise)

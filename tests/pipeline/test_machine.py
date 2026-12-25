import subprocess
import sys
import time

import pytest

from contentos.db import ROOT
from contentos.pipeline.machine import (
    TransientError,
    Worker,
    force_restart,
    force_revoice,
    release_day_cap_holds,
    retry,
    wake_backoff,
)

from .seed import HANDLERS, fake_router, seed_video


def drive(worker, limit=40):
    seen = []
    for _ in range(limit):
        result = worker.run_once()
        if result is None:
            break
        seen.append(result)
    return seen


def video(conn, vid):
    return conn.execute("SELECT * FROM videos WHERE id=%s", (vid,)).fetchone()


def test_runs_from_queued_to_uploading(conn, db_url):
    vid = seed_video(conn)
    router, provider = fake_router(conn)
    seen = drive(Worker(conn, "w1", HANDLERS, router, heartbeat_url=db_url))
    assert seen[-1] == "uploading"
    assert video(conn, vid)["lease_owner"] is None
    assert [c.task for c in provider.calls] == ["packaging_ideas", "judge_packaging", "scene_script",
                                                "judge_naturalness"]
    ledger = conn.execute("SELECT status, count(*) AS n FROM token_ledger GROUP BY status").fetchall()
    assert ledger == [{"status": "settled", "n": 4}]


def test_resume_after_failure_does_not_repeat_a_paid_step(conn):
    vid = seed_video(conn)
    router, provider = fake_router(conn)
    crashed = []

    def crash_once(ctx):
        advance = HANDLERS["packaging"](ctx)
        if not crashed:
            crashed.append(True)
            raise KeyboardInterrupt
        return advance

    worker = Worker(conn, "w1", {**HANDLERS, "packaging": crash_once}, router)
    assert worker.run_once() == "packaging"
    with pytest.raises(KeyboardInterrupt):
        worker.run_once()
    assert video(conn, vid)["state"] == "packaging"
    assert worker.run_once() == "packaging_critique"
    assert len(provider.calls) == 1
    assert conn.execute("SELECT count(*) AS n FROM packaging_variants").fetchone()["n"] == 3


def test_resume_after_the_process_is_killed(conn, db_url):
    vid = seed_video(conn)
    child = f"""
import os, sys
from contentos import db
from contentos.pipeline.machine import Worker
from tests.pipeline.seed import HANDLERS, fake_router
conn = db.connect({db_url!r})
router, _ = fake_router(conn)
def die(ctx):
    HANDLERS["packaging"](ctx)
    os._exit(9)
worker = Worker(conn, "doomed", {{**HANDLERS, "packaging": die}}, router, ttl="2 seconds")
worker.run_once()
worker.run_once()
"""
    assert subprocess.run([sys.executable, "-c", child], cwd=ROOT).returncode == 9
    row = video(conn, vid)
    assert (row["state"], row["lease_owner"]) == ("packaging", "doomed")
    router, provider = fake_router(conn)
    worker = Worker(conn, "w2", HANDLERS, router)
    assert worker.run_once() is None, "the dead worker's lease has not expired yet"
    time.sleep(2.2)
    assert worker.run_once() == "packaging_critique"
    assert provider.calls == []


def test_three_failed_drafts_hold_the_video_and_retry_opens_a_new_round(conn):
    vid = seed_video(conn)
    router, provider = fake_router(conn, {"judge_packaging": 40})
    worker = Worker(conn, "w1", HANDLERS, router)
    assert drive(worker)[-1] == "hold:quality_floor"
    assert [c.task for c in provider.calls].count("packaging_ideas") == 3
    alert = conn.execute("SELECT breaker FROM alert_events WHERE video_id=%s", (vid,)).fetchone()
    assert alert["breaker"] == "quality_floor"
    retry(conn, vid)
    router, _ = fake_router(conn)
    drive(Worker(conn, "w1", HANDLERS, router))
    assert video(conn, vid)["state"] == "uploading"
    rounds = conn.execute("SELECT max(retry_round) AS r FROM critique_runs WHERE kind='packaging'").fetchone()
    assert rounds["r"] == 1


def test_an_uncalibrated_judge_only_advises(conn):
    vid = seed_video(conn)
    router, _ = fake_router(conn, {"judge_naturalness": 10})
    drive(Worker(conn, "w1", HANDLERS, router))
    assert video(conn, vid)["state"] == "uploading"


def test_a_calibrated_judge_blocks(conn):
    vid = seed_video(conn)
    conn.execute("INSERT INTO critic_versions (kind, version, role, config, gold_n, gold_agreement, gold_false_pass) "
                 "VALUES ('naturalness',1,'gating','{}',60,0.9,0.05)")
    router, _ = fake_router(conn, {"judge_naturalness": 10})
    assert drive(Worker(conn, "w1", HANDLERS, router))[-1] == "hold:quality_floor"
    assert video(conn, vid)["state"] == "script_critique"


def test_spend_cap_holds_before_any_call_and_a_day_cap_clears_next_day(conn):
    vid = seed_video(conn)
    conn.execute("UPDATE spend_caps SET cap_usd=0.01 WHERE period='day'")
    router, provider = fake_router(conn)
    assert drive(Worker(conn, "w1", HANDLERS, router))[-1] == "hold:spend_cap"
    assert provider.calls == []
    assert release_day_cap_holds(conn) == 0
    conn.execute("ALTER TABLE videos DISABLE TRIGGER guard_video")
    conn.execute("UPDATE videos SET updated_at = now() - interval '2 days' WHERE id=%s", (vid,))
    conn.execute("ALTER TABLE videos ENABLE TRIGGER guard_video")
    assert release_day_cap_holds(conn) == 1


def test_missing_provenance_holds_the_video(conn):
    vid = seed_video(conn)
    router, _ = fake_router(conn)
    handlers = {**HANDLERS, "provenance_check": lambda ctx: type(HANDLERS["queued"](ctx))("rendering")}
    assert drive(Worker(conn, "w1", handlers, router))[-1] == "hold:provenance"
    assert video(conn, vid)["state"] == "provenance_check"


def test_wake_backoff_lets_claim_run_immediately(conn):
    vid = seed_video(conn)

    def flaky(ctx):
        raise TransientError("temporary")

    worker = Worker(conn, "w1", {"queued": flaky})
    assert worker.run_once() == "retry_later"
    assert worker.run_once() is None
    assert wake_backoff(conn, vid) == 1
    assert worker.run_once() == "retry_later"


def test_force_revoice_sends_preflight_video_back_to_voicing(conn):
    vid = seed_video(conn)
    conn.execute(
        "UPDATE videos SET state = 'preflight', hold = 'provenance', "
        "hold_reason = 'placeholder voice' WHERE id = %s",
        (vid,),
    )
    conn.execute(
        "INSERT INTO render_jobs (video_id, kind, composition_id, props_hash, status) "
        "VALUES (%s,'scene','ColdOpen',repeat('b',64),'succeeded')",
        (vid,),
    )
    conn.execute(
        "INSERT INTO asset_provenance (title, object_key, sha256, source_type, ai_provider) "
        "VALUES ('old', 'x', repeat('a',64), 'code_rendered', 'fake-local') RETURNING id"
    )
    aid = conn.execute("SELECT id FROM asset_provenance WHERE sha256 = repeat('a',64)").fetchone()["id"]
    conn.execute("INSERT INTO video_assets (video_id, asset_id, role) VALUES (%s,%s,'voice')", (vid, aid))
    force_revoice(conn, vid)
    row = video(conn, vid)
    assert row["state"] == "voicing" and row["hold"] is None
    assert conn.execute("SELECT count(*) AS n FROM render_jobs WHERE video_id = %s", (vid,)).fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM video_assets WHERE video_id = %s AND role = 'voice'",
                        (vid,)).fetchone()["n"] == 0


def test_force_restart_on_held_video_clears_hold_and_render_jobs(conn):
    vid = seed_video(conn)
    conn.execute(
        "UPDATE videos SET hold = 'quality_floor', hold_reason = 'ColdOpen: 3 renders failed', state = 'rendering' "
        "WHERE id = %s",
        (vid,),
    )
    conn.execute(
        "INSERT INTO render_jobs (video_id, kind, composition_id, props_hash, status, attempt) "
        "VALUES (%s,'scene','ColdOpen',repeat('a',64),'failed',3)",
        (vid,),
    )
    force_restart(conn, vid)
    row = video(conn, vid)
    assert row["hold"] is None
    assert conn.execute("SELECT count(*) AS n FROM render_jobs WHERE video_id = %s", (vid,)).fetchone()["n"] == 0
    assert row["lease_expires_at"] is None


def test_transient_errors_back_off_then_trip_the_quality_floor(conn):
    vid = seed_video(conn)

    def flaky(ctx):
        raise TransientError("temporary")

    worker = Worker(conn, "w1", {"queued": flaky})
    assert worker.run_once() == "retry_later"
    assert worker.run_once() is None, "backing off"
    results = []
    for _ in range(4):
        conn.execute("UPDATE videos SET lease_expires_at = now() - interval '1 second' WHERE id=%s", (vid,))
        results.append(worker.run_once())
    assert results == ["retry_later"] * 3 + ["hold:quality_floor"]

"""M1 acceptance tests 3, 4, 5 and 6 (spec section 14), with everything that needs an account faked.

One long run is disrupted three times: a ledger row is removed during rendering, the worker is killed
during rendering, and it is killed again half way through the first upload. All data is synthetic.
"""
import json
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from contentos import db
from contentos.db import ROOT
from contentos.media import audit, ffmpeg
from contentos.ops import (OpsService, PostgresOpsBackend, PostgresOpsStore, TelegramChannelAdapter,
                           TelegramConfig, create_telegram_router)
from contentos.ops.tests.test_telegram_adapter import FakeTelegramServer
from tests.e2e.harness import Factory, all_soaking, seed, videos

EVIDENCE = ROOT / "data" / "acceptance.json"


@pytest.fixture(scope="module")
def database(template_db):
    name = f"e2e_{uuid.uuid4().hex[:8]}"
    with db.connect() as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name),
                                                                      sql.Identifier(template_db)))
    yield make_conninfo(db.database_url(), dbname=name)
    with db.connect() as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def tap(url: str, telegram_url: str, data: str) -> None:
    """A button tap, delivered to the real webhook route."""
    config = TelegramConfig(bot_token="fake-token", webhook_secret="fake-secret",
                            allowed_chat_ids=frozenset({"7777"}), api_base_url=telegram_url)
    service = OpsService(channel=TelegramChannelAdapter(config), backend=PostgresOpsBackend(url),
                         store=PostgresOpsStore(url))
    app = FastAPI()
    app.include_router(create_telegram_router(service, config))
    update = {"callback_query": {"id": "tap-1", "from": {"id": 11, "username": "owner"}, "data": data,
                                 "message": {"message_id": 101, "chat": {"id": 7777}}}}
    reply = TestClient(app).post("/webhooks/telegram", json=update,
                                 headers={"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret})
    assert reply.status_code == 200 and reply.json()["status"] == "handled", reply.text


def scene_jobs(conn, episode) -> list[dict]:
    return conn.execute("SELECT id, status::text AS status, attempt, output_sha256, output_object_key "
                        "FROM render_jobs WHERE video_id = %s AND kind = 'scene' ORDER BY created_at",
                        (episode,)).fetchall()


def done(conn, episode) -> list[dict]:
    return [j for j in scene_jobs(conn, episode) if j["status"] == "succeeded"]


@pytest.fixture(scope="module")
def run(database, tmp_path_factory):
    telegram = FakeTelegramServer()
    factory = Factory(database, tmp_path_factory.mktemp("factory"), telegram_url=telegram.base_url)
    seen: dict = {}
    try:
        with db.connect(database) as conn:
            episode = seed(conn, factory.fake)
            halfway = factory.fake.stop_halfway = threading.Event()
            factory.start()

            # Test 4: remove a licence row while the episode renders.
            factory.wait(lambda c: done(c, episode))
            row = conn.execute("SELECT * FROM video_assets WHERE video_id = %s AND role = 'font' LIMIT 1",
                               (episode,)).fetchone()
            removed_at = time.monotonic()
            conn.execute("DELETE FROM video_assets WHERE video_id = %s AND asset_id = %s AND role = 'font'",
                         (episode, row["asset_id"]))

            def alert(_):
                return next((body for method, body in telegram.calls
                             if method == "sendMessage" and "HOLD" in body.get("text", "")), None)

            message = factory.wait(alert, timeout_s=60, stop_on_hold=False)
            held = conn.execute("SELECT state::text AS state, hold::text AS hold, hold_reason FROM videos "
                                "WHERE id = %s", (episode,)).fetchone()
            rendered = len(done(conn, episode))
            time.sleep(8)
            buttons = {b["text"]: b["callback_data"]
                       for line in message["reply_markup"]["inline_keyboard"] for b in line}
            seen["test4"] = {**held, "alert_seconds": round(time.monotonic() - removed_at - 8, 1),
                             "alert": message["text"], "buttons": sorted(buttons),
                             "scenes_rendered_at_hold": rendered,
                             "scenes_rendered_8s_later": len(done(conn, episode))}
            conn.execute("INSERT INTO video_assets (video_id, asset_id, scene_id, role) VALUES (%s,%s,%s,%s)",
                         (episode, row["asset_id"], row["scene_id"], row["role"]))
            tap(database, telegram.base_url, buttons["Retry"])

            # Kill during rendering.
            factory.wait(lambda c: len(done(c, episode)) >= rendered + 1
                         and any(j["status"] == "running" for j in scene_jobs(c, episode)))
            factory.kill()
            before = scene_jobs(conn, episode)
            finished = {j["id"]: (factory.objects / j["output_object_key"]).stat().st_mtime_ns
                        for j in before if j["status"] == "succeeded"}
            factory.start()

            # Test 5: kill half way through the upload.
            factory.wait(lambda _: halfway.is_set())
            factory.kill()
            at_kill = conn.execute("SELECT status::text AS status, final_chunk_sent_at FROM upload_attempts "
                                   "WHERE video_id = %s", (episode,)).fetchall()
            session = next(iter(factory.fake.sessions.values()))
            seen["test5"] = {"bytes_received_at_kill": len(session["data"]), "file_bytes": session["size"],
                             "videos_on_youtube_at_kill": len(factory.fake.videos),
                             "attempt_at_kill": [a["status"] for a in at_kill]}
            factory.fake.release.set()
            factory.start()
            factory.wait(all_soaking)

            after = {j["id"]: j for j in scene_jobs(conn, episode)}
            seen["render_resume"] = {
                "finished_before_kill": len(finished),
                "finished_scenes_left_alone": all(
                    after[i]["attempt"] == next(j["attempt"] for j in before if j["id"] == i)
                    and (factory.objects / after[i]["output_object_key"]).stat().st_mtime_ns == mtime
                    for i, mtime in finished.items()),
                "attempts_of_interrupted_scene": [after[j["id"]]["attempt"] for j in before
                                                  if j["status"] == "running"],
                "scenes": len(after)}
            episode_row, short_row = videos(conn)
            mine = [v for v in factory.fake.videos if v["snippet"]["title"] == episode_row["title"]]
            seen["test5"] |= {
                "videos_on_youtube_for_the_episode": len(mine),
                "videos_on_youtube_in_total": len(factory.fake.videos),
                "upload_attempts": conn.execute("SELECT count(*) AS n FROM upload_attempts WHERE video_id = %s",
                                                (episode,)).fetchone()["n"],
                "bytes_match_master": mine[0]["sha256"] == episode_row["master_sha256"]}
            seen["test3"] = {}
            for name, video in (("episode", episode_row), ("short", short_row)):
                master = factory.objects / video["master_object_key"]
                seen["test3"][name] = {
                    **ffmpeg.measure_loudness(master), "duration_s": float(video["duration_s"]),
                    "longest_static_s": round(max(r.duration_s for r in audit.shot_runs(master)), 2)}
        EVIDENCE.parent.mkdir(exist_ok=True)
        EVIDENCE.write_text(json.dumps(seen, indent=2) + "\n")
        yield seen
    finally:
        factory.close()
        telegram.stop()


def test_3_loudness_peak_and_no_static_shot_over_six_seconds(run):
    for name, m in run["test3"].items():
        assert -14.5 <= m["integrated_lufs"] <= -13.5, name
        assert m["true_peak_dbtp"] <= -1.0, name
        assert m["longest_static_s"] <= 6.0, name
    assert 60 <= run["test3"]["episode"]["duration_s"] <= 100
    assert run["test3"]["short"]["duration_s"] <= 59


def test_4_a_missing_licence_row_stops_the_render_alerts_and_retry_resumes(run):
    t4 = run["test4"]
    assert (t4["state"], t4["hold"]) == ("rendering", "provenance") and "Font" in t4["hold_reason"]
    assert t4["alert_seconds"] < 60
    assert t4["buttons"] == ["Kill", "Retry"]
    assert t4["scenes_rendered_8s_later"] == t4["scenes_rendered_at_hold"]


def test_a_kill_during_rendering_only_repeats_the_unfinished_scene(run):
    resume = run["render_resume"]
    assert resume["finished_before_kill"] >= 2 and resume["finished_scenes_left_alone"]
    assert resume["attempts_of_interrupted_scene"] == [2]


def test_5_a_kill_half_way_through_an_upload_leaves_exactly_one_video(run):
    t5 = run["test5"]
    assert t5["videos_on_youtube_at_kill"] == 0 and t5["attempt_at_kill"] == ["session_open"]
    assert 0 < t5["bytes_received_at_kill"] < t5["file_bytes"]
    assert t5["videos_on_youtube_for_the_episode"] == 1 and t5["videos_on_youtube_in_total"] == 2
    assert t5["upload_attempts"] == 1 and t5["bytes_match_master"]


def test_6_a_ten_cent_cap_stops_before_the_call_that_would_exceed_it(db_url, tmp_path):
    factory = Factory(db_url, tmp_path)
    try:
        with db.connect(db_url) as conn:
            episode = seed(conn, factory.fake)
            conn.execute("UPDATE spend_caps SET cap_usd = 0.10 WHERE period = 'video' AND kind = 'long_form'")
            factory.start()
            row = factory.wait(lambda c: c.execute(
                "SELECT state::text AS state, hold::text AS hold, hold_reason FROM videos WHERE id = %s "
                "AND hold IS NOT NULL", (episode,)).fetchone(), timeout_s=60, stop_on_hold=False)
            spent = conn.execute("SELECT coalesce(sum(coalesce(actual_usd, reserved_usd)), 0) AS usd, count(*) AS n "
                                 "FROM token_ledger WHERE status <> 'released'").fetchone()
        made = [json.loads(line)["task"] for line in factory.calls.read_text().splitlines()] \
            if factory.calls.exists() else []
        assert row["hold"] == "spend_cap" and row["hold_reason"].startswith("video cap"), row
        assert spent["usd"] <= 0.10 and len(made) == spent["n"]
        assert "scene_script" not in made
        print({"held_in": row["state"], "reason": row["hold_reason"], "spent_usd": float(spent["usd"]),
               "calls_made": made})
    finally:
        factory.close()

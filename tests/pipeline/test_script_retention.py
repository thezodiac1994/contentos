"""Accepted scripts stay with the video across Retry and Approve. Synthetic data only."""
import json
import logging

from contentos.ops import PostgresOpsBackend, PostgresOpsStore
from contentos.pipeline.gemini import GeminiIntake
from contentos.pipeline.handlers import HOOK_MARK, SCRIPT_MARK, Pipeline
from contentos.pipeline.machine import Worker, approve_quality_floor, retry
from contentos.router.providers import FakeProvider
from contentos.router.router import ModelRouter

from .test_gemini_intake import draft, only_request, packet
from .test_handlers import QUILL, Model, fake_embed, run, scenes, seed, video


def _to_scripting(conn, video_id):
    model = Model()
    worker = Worker(conn, "w1", Pipeline(embed=fake_embed).handlers(),
                    ModelRouter(conn, {"anthropic": FakeProvider(model)}))
    assert [worker.run_once() for _ in range(3)] == ["packaging", "packaging_critique", "scripting"]
    assert video(conn, video_id)["state"] == "scripting"
    return worker, model


def _payload(item):
    raw = item["prompt"].split("\n\nInput:\n")[1]
    return json.loads(raw[: raw.rfind("}") + 1])


def _cleaned_draft(item):
    payload = _payload(item)
    urls = [s["url"] for s in payload["sources"]]
    drafted = scenes("cleaned", urls)
    drafted[0]["narration"] = "The toll promise is paid in the first line. " + drafted[0]["narration"]
    drafted[2]["props"] = {"title": "Tolls", "bars": [{"label": "1901", "value": 4}]}
    drafted[2]["calculations"] = []
    return {"thesis": "A cleaned thesis.", "scenes": drafted}


def test_accepting_a_script_packet_stores_it_on_the_video(conn, db_url):
    video_id = seed(conn, QUILL, "Sluice tolls")
    _to_scripting(conn, video_id)
    intake = GeminiIntake(db_url)
    item = only_request(intake)
    accepted = draft(item)
    intake.submit(video_id, "scene_script", packet(item, accepted))
    stored = conn.execute("SELECT last_accepted_script FROM videos WHERE id = %s", (video_id,)).fetchone()
    assert stored["last_accepted_script"]["thesis"] == accepted["thesis"]
    assert stored["last_accepted_script"]["scenes"][0]["narration"] == accepted["scenes"][0]["narration"]


def test_retry_rewrites_from_the_retained_script_and_keeps_cleanup(conn, db_url, caplog):
    video_id = seed(conn, QUILL, "Sluice tolls")
    worker, model = _to_scripting(conn, video_id)
    intake = GeminiIntake(db_url)
    item = only_request(intake)
    cleaned = _cleaned_draft(item)
    intake.submit(video_id, "scene_script", packet(item, cleaned))

    def undo_cleanup(data):
        wrecked = json.loads(json.dumps(cleaned))
        wrecked["scenes"][0]["narration"] = "A later rewrite dropped the hook fix."
        wrecked["scenes"][2]["props"] = {"title": "Tolls", "bars": [{"label": "1901", "value": 61}]}
        return wrecked

    model.overrides["scene_script"] = undo_cleanup
    model.overrides["judge_hook"] = lambda data: {"score": 95, "promise_addressed_at_s": 22}
    assert worker.run_once() == "script_critique"
    # Two automatic rewrites still fail the hook bar, then breaker 4.
    for _ in range(8):
        outcome = worker.run_once()
        if outcome == "hold:quality_floor":
            break
    assert video(conn, video_id)["hold"] == "quality_floor"
    retry(conn, video_id)
    assert video(conn, video_id)["state"] == "scripting"
    item = only_request(intake)
    payload = _payload(item)
    assert payload["previous_draft"]
    assert payload["previous_draft"][0]["narration"].startswith("The toll promise is paid")
    assert payload["previous_draft"][2]["props"]["bars"][0]["value"] == 4
    assert "previous accepted script" in item["prompt"]
    with caplog.at_level(logging.INFO, logger="contentos.pipeline"):
        worker.run_once()
    assert any("rewrite starts from retained base" in r.message for r in caplog.records)


def test_quality_floor_approve_advances_even_when_script_and_hook_miss(conn):
    model = Model({
        "judge_script": lambda data: dict.fromkeys(["hook", "pacing", "insight", "tv_readability", "citations"], 70),
        "judge_hook": lambda data: {"score": 70, "promise_addressed_at_s": 22},
    })
    video_id = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    assert run(conn, model)[-1] == "hold:quality_floor"
    row = video(conn, video_id)
    assert row["state"] == "script_critique"
    script = conn.execute(
        "SELECT total_score, threshold FROM critique_runs WHERE video_id = %s AND kind = 'script' "
        "ORDER BY retry_round DESC, loop_no DESC LIMIT 1", (video_id,)).fetchone()
    hook = conn.execute(
        "SELECT total_score, threshold FROM critique_runs WHERE video_id = %s AND kind = 'hook_alignment' "
        "ORDER BY retry_round DESC, loop_no DESC LIMIT 1", (video_id,)).fetchone()
    assert float(script["threshold"]) == SCRIPT_MARK == 78
    assert float(hook["threshold"]) == HOOK_MARK == 80
    assert float(script["total_score"]) < 78 and float(hook["total_score"]) < 80

    approve_quality_floor(conn, video_id)
    row = video(conn, video_id)
    assert row["hold"] is None and row["state"] == "voicing"
    assert row["quality_floor_approved_at"] is not None
    # Critique stays on record; advancing did not rewrite or re-hold the approved draft.
    assert conn.execute("SELECT count(*) AS n FROM scenes WHERE video_id = %s", (video_id,)).fetchone()["n"] >= 1
    assert conn.execute(
        "SELECT passed FROM critique_runs WHERE video_id = %s AND kind = 'hook_alignment' "
        "ORDER BY retry_round DESC, loop_no DESC LIMIT 1", (video_id,)).fetchone()["passed"] is False


def test_hold_card_lists_failed_scores_beside_the_bars(conn, db_url):
    model = Model({
        "judge_script": lambda data: dict.fromkeys(["hook", "pacing", "insight", "tv_readability", "citations"], 70),
        "judge_hook": lambda data: {"score": 70, "promise_addressed_at_s": 22},
    })
    video_id = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    assert run(conn, model)[-1] == "hold:quality_floor"
    cards = PostgresOpsBackend(db_url).get_home_data(PostgresOpsStore(db_url))["breakers"]
    card = next(c for c in cards if c["video_id"] == str(video_id) and c["status"] == "open")
    by_kind = {c["kind"]: c for c in card["failed_bars"]}
    assert by_kind["script"]["threshold"] == 78 and by_kind["script"]["score"] < 78
    assert by_kind["hook_alignment"]["threshold"] == 80 and by_kind["hook_alignment"]["score"] < 80
    assert by_kind["script"]["label"] == "script" and by_kind["hook_alignment"]["label"] == "hook alignment"

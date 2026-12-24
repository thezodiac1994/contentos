"""Hand-pasted Gemini packets: what is accepted, and that the pipeline uses it. All content is invented."""
import json

import pytest
from fastapi.testclient import TestClient

from contentos.auth import SESSION_COOKIE
from contentos.pipeline.gemini import GeminiIntake, PacketError
from contentos.pipeline.handlers import Pipeline
from contentos.pipeline.machine import Worker
from contentos.router.providers import FakeProvider
from contentos.router.router import ModelRouter
from contentos_api.app import app

from .test_handlers import QUILL, Model, fake_embed, objects, scenes, seed  # noqa: F401 (autouse fixture)

ORIGIN = "http://localhost:3000"


def concepts():
    return {"concepts": [{"concept": f"angle {i}", "title": f"Pasted title {i}", "thumbnail_text": f"SLUICE {w}"}
                         for i, w in enumerate(["PUZZLE", "SECRET", "LEDGER"], 1)]}


def draft(request_item):
    raw = request_item["prompt"].split("\n\nInput:\n")[1]
    payload = json.loads(raw[: raw.rfind("}") + 1])
    return {"thesis": "A pasted thesis.", "scenes": scenes("pasted", [s["url"] for s in payload["sources"]])}


def packet(item, output, **override):
    return json.dumps({"step": item["step"], "input_id": item["input_id"], "output": output} | override)


def only_request(intake):
    [item] = intake.requests()
    return item


def keyless(conn, db_url):
    return Worker(conn, "w1", Pipeline(embed=fake_embed).handlers(), ModelRouter(conn, {}), heartbeat_url=db_url)


def row(conn, video_id):
    return conn.execute("SELECT state::text AS state, hold::text AS hold, hold_reason, lease_expires_at, title "
                        "FROM videos WHERE id = %s", (video_id,)).fetchone()


def ledger(conn):
    return [(r["tier"], r["step"]) for r in conn.execute(
        "SELECT tier::text AS tier, step FROM token_ledger ORDER BY created_at")]


def test_bad_packets_are_refused_with_the_reason_and_nothing_is_stored(conn, db_url):
    video = seed(conn, QUILL, "Sluice tolls")
    other = seed(conn, QUILL, "Weir tolls")
    intake = GeminiIntake(db_url)
    items = {i["video_id"]: i for i in intake.requests()}
    item = items[str(video)]
    good = concepts()
    for text, why in [
        ("not json", "no JSON object"),
        ("{broken", "no JSON object"),
        ("{broken}", "not valid JSON"),
        (json.dumps(good), 'exactly "step", "input_id" and "output"'),
        (packet(item, good, step="scene_script"), "for the step 'scene_script'"),
        (packet(items[str(other)], good), "different input"),
        (packet(item, {"concepts": good["concepts"][:2]}), "does not match the packaging_ideas schema: concepts"),
        (packet(item, {"thesis": "t", "scenes": []}), "does not match the packaging_ideas schema"),
    ]:
        with pytest.raises(PacketError, match=why):
            intake.submit(video, "packaging_ideas", text)
    with pytest.raises(PacketError, match="only accepted in scripting"):
        intake.submit(video, "scene_script", packet(item, good))
    assert conn.execute("SELECT count(*) AS n FROM gemini_packets").fetchone()["n"] == 0


def test_a_packet_for_an_input_that_has_changed_is_refused(conn, db_url):
    video = seed(conn, QUILL, "Sluice tolls")
    intake = GeminiIntake(db_url)
    old = only_request(intake)
    conn.execute("UPDATE topics SET headline = 'Sluice tolls, revised'")
    with pytest.raises(PacketError, match="different input"):
        intake.submit(video, "packaging_ideas", packet(old, concepts()))


def test_a_video_a_worker_is_running_takes_no_packet(conn, db_url):
    video = seed(conn, QUILL, "Sluice tolls")
    intake = GeminiIntake(db_url)
    item = only_request(intake)
    conn.execute("UPDATE videos SET lease_owner = 'w9', lease_expires_at = now() + interval '5 minutes'")
    with pytest.raises(PacketError, match="a worker is running"):
        intake.submit(video, "packaging_ideas", packet(item, concepts()))


def test_pasted_packaging_and_script_replace_the_paid_calls(conn, db_url):
    video = seed(conn, QUILL, "Sluice tolls")
    intake = GeminiIntake(db_url)
    item = only_request(intake)
    assert item["state"] == "queued" and item["step"] == "packaging_ideas"
    # Pasting again before the step runs replaces the earlier answer; code fences are tolerated.
    first = concepts()
    first["concepts"][0]["title"] = "Replaced before use"
    intake.submit(video, "packaging_ideas", packet(item, first))
    intake.submit(video, "packaging_ideas", f"```json\n{packet(item, concepts())}\n```")
    assert only_request(intake)["packet_waiting"]

    model = Model()
    worker = Worker(conn, "w1", Pipeline(embed=fake_embed).handlers(),
                    ModelRouter(conn, {"anthropic": FakeProvider(model)}))
    assert [worker.run_once() for _ in range(3)] == ["packaging", "packaging_critique", "scripting"]
    assert row(conn, video)["state"] == "scripting"
    assert "packaging_ideas" not in [r.task for r in model.requests]
    assert [r["title"] for r in conn.execute("SELECT title FROM packaging_variants ORDER BY variant_no")] == [
        "Pasted title 1", "Pasted title 2", "Pasted title 3"]

    item = only_request(intake)
    assert item["step"] == "scene_script" and not item["packet_waiting"]
    bad = draft(item)
    bad["scenes"][0]["citations"] = ["https://example.invalid/elsewhere"]
    with pytest.raises(PacketError, match="not in this video's input"):
        intake.submit(video, "scene_script", packet(item, bad))
    bad = draft(item)
    bad["scenes"][0]["composition_id"] = "Hologram"
    with pytest.raises(PacketError, match="scenes.0.composition_id"):
        intake.submit(video, "scene_script", packet(item, bad))
    intake.submit(video, "scene_script", packet(item, draft(item)))

    assert worker.run_once() == "script_critique"
    assert "scene_script" not in [r.task for r in model.requests]
    assert conn.execute("SELECT narration FROM scenes ORDER BY scene_no LIMIT 1").fetchone()[
        "narration"].startswith("pasted0 ")
    assert [s for t, s in ledger(conn) if t == "gemini_async_bridge"] == ["llm:packaging_ideas", "llm:scene_script"]
    assert conn.execute("SELECT count(*) AS n FROM gemini_packets WHERE consumed_at IS NOT NULL").fetchone()["n"] == 2


def test_without_a_key_a_packet_wakes_a_backing_off_video_and_is_used(conn, db_url):
    video = seed(conn, QUILL, "Sluice tolls")
    worker = keyless(conn, db_url)
    assert [worker.run_once(), worker.run_once()] == ["packaging", "retry_later"]
    assert row(conn, video)["lease_expires_at"] is not None and worker.run_once() is None

    intake = GeminiIntake(db_url)
    intake.submit(video, "packaging_ideas", packet(only_request(intake), concepts()))
    assert worker.run_once() == "packaging_critique"
    assert ledger(conn) == [("gemini_async_bridge", "llm:packaging_ideas")]
    # The judges are not covered by packets, so without a key the critique still waits.
    assert worker.run_once() == "retry_later"


def test_a_packet_releases_the_hold_left_by_running_out_of_retries_without_a_key(conn, db_url):
    video = seed(conn, QUILL, "Sluice tolls")
    worker = keyless(conn, db_url)
    worker.run_once()
    for _ in range(5):
        outcome = worker.run_once()
        conn.execute("UPDATE videos SET lease_expires_at = NULL")
    assert outcome == "hold:quality_floor"

    intake = GeminiIntake(db_url)
    item = only_request(intake)
    assert item["hold_reason"].startswith("retries ran out")
    assert intake.submit(video, "packaging_ideas", packet(item, concepts()))["hold_reason"] is None
    assert worker.run_once() == "packaging_critique"


def test_any_other_hold_stays(conn, db_url):
    video = seed(conn, QUILL, "Sluice tolls")
    conn.execute("UPDATE videos SET hold = 'spend_cap', hold_reason = 'video cap reached'")
    intake = GeminiIntake(db_url)
    result = intake.submit(video, "packaging_ideas", packet(only_request(intake), concepts()))
    assert result["hold_reason"] == "video cap reached" and row(conn, video)["hold"] == "spend_cap"


def test_shorts_cut_from_an_episode_are_not_offered(conn, db_url):
    episode = seed(conn, QUILL, "Sluice tolls")
    video = seed(conn, QUILL, "Weir tolls")
    conn.execute("UPDATE videos SET kind = 'derivative_short', parent_video_id = %s WHERE id = %s", (episode, video))
    intake = GeminiIntake(db_url)
    assert [i["video_id"] for i in intake.requests()] == [str(episode)]
    with pytest.raises(PacketError, match="takes no Gemini packet"):
        intake.submit(video, "packaging_ideas", "{}")


def test_the_api_needs_sign_in_and_our_origin(conn, db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("CONTENTOS_RP_ORIGIN", ORIGIN)
    monkeypatch.setenv("CONTENTOS_CLI_TOKEN", "gemini-cli-secret-0123")
    video = seed(conn, QUILL, "Sluice tolls")
    signed = {"Authorization": "Bearer gemini-cli-secret-0123", "Origin": ORIGIN}
    client = TestClient(app)

    signed_out = client.get("/api/v1/gemini/requests")
    assert signed_out.status_code == 401 and "Sluice" not in signed_out.text
    body = {"video_id": str(video), "step": "packaging_ideas", "packet": "{}"}
    assert client.post("/api/v1/gemini/packets", json=body, headers={"Origin": ORIGIN}).status_code == 401
    foreign = signed | {"Origin": "https://evil.example"}
    assert client.post("/api/v1/gemini/packets", json=body, headers=foreign).status_code == 403
    # A cookie with no Origin header is not a script's request either.
    client.cookies.set(SESSION_COOKIE, "anything")
    assert client.post("/api/v1/gemini/packets", json=body).status_code == 403
    client.cookies.clear()

    [item] = client.get("/api/v1/gemini/requests", headers=signed).json()["requests"]
    refused = client.post("/api/v1/gemini/packets", json=body, headers=signed)
    assert refused.status_code == 400 and "exactly" in refused.json()["detail"]
    saved = client.post("/api/v1/gemini/packets", json=body | {"packet": packet(item, concepts())}, headers=signed)
    assert saved.status_code == 200, saved.text
    assert conn.execute("SELECT count(*) AS n FROM gemini_packets").fetchone()["n"] == 1

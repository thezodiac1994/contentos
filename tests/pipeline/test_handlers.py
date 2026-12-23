"""Two FICTIONAL shows through the same handlers, and the ways a draft gets stopped.

Every bible, topic, source and script here is invented test data. Model calls are faked.
"""
import copy
import hashlib
import json
from dataclasses import dataclass, field

import numpy as np
import pytest
from psycopg.types.json import Jsonb

from contentos.db import ROOT
from contentos.pipeline import manifest, thumbnails
from contentos.pipeline.handlers import Pipeline
from contentos.pipeline.machine import Worker, retry
from contentos.quality import thumbnail
from contentos.router.providers import FakeProvider
from contentos.router.router import ModelRouter

BASE = json.loads((ROOT / "shows/placeholder-show/show_bible.json").read_text())


def fictional_show(slug, name, palette, banned, view):
    bible = copy.deepcopy(BASE)
    bible["show"] = {"id": slug, "name": f"{name} (fictional)", "description": "Invented for tests.",
                     "is_placeholder": True}
    bible["palette"] = palette
    bible["persona"] = {"point_of_view": view, "banned_phrases": banned}
    return bible


QUILL = fictional_show("quillby-ledger", "The Quillby Ledger", BASE["palette"], ["rest assured"],
                       "A fussy clerk.")
MARROW = fictional_show(
    "marrowfen-atlas", "The Marrowfen Atlas",
    {"background": "#f4f1ea", "surface": "#dcd6c8", "text": "#101418", "muted": "#55606b", "accent": "#0b3d5c",
     "accent_alt": "#8c2f1b"}, ["mark my words"], "A cheerful surveyor.")


def fake_embed(texts):
    """Bag of words hashed into the column's 384 dimensions: same words, high cosine."""
    out = np.zeros((len(texts), 384))
    for row, text in enumerate(texts):
        for word in text.lower().split():
            out[row, int.from_bytes(hashlib.sha256(word.encode()).digest()[:4]) % 384] += 1
    return out


def scenes(tag, urls, compositions=None):
    words = " ".join(f"{tag}{i}" for i in range(40))
    props = {
        "ColdOpen": {"title": f"The {tag} puzzle"},
        "Timeline": {"title": "Dates", "events": [{"when": "1901", "label": "Opened"}]},
        "AnimatedChart": {"title": "Tolls", "bars": [{"label": "1901", "value": 4}]},
        "DiagramBuild": {"title": "Parts", "nodes": ["Gate", "Weir"]},
        "KeyTerm": {"term": "Sluice", "definition": "A small gate"},
        "Outro": {"title": "Until next time"},
    }
    return [{"composition_id": c, "narration": f"{words} {c} {tag}.", "props": props[c],
             "citations": [urls[i % len(urls)]]} for i, c in enumerate(compositions or props)]


@dataclass
class Model:
    """A fake model whose answers a test can bend. Keyed by task."""

    overrides: dict = field(default_factory=dict)
    requests: list = field(default_factory=list)

    def __call__(self, request):
        self.requests.append(request)
        data = json.loads(request.prompt)
        if request.task in self.overrides:
            return self.overrides[request.task](data)
        if request.task == "packaging_ideas":
            word = data["topic"].split()[0].upper()
            return {"concepts": [{"concept": f"angle {i}", "title": f"{data['topic']}, part {i}",
                                  "thumbnail_text": f"{word} {second}"}
                                 for i, second in enumerate(["PUZZLE", "SECRET", "LEDGER"], 1)]}
        if request.task == "scene_script":
            tag = data["topic"].split()[0].lower()
            return {"thesis": "A made-up thesis.", "scenes": scenes(tag, [s["url"] for s in data["sources"]])}
        return {
            "judge_packaging": {"curiosity": 90, "distinctness": 85, "honesty": 95},
            "judge_uniqueness": {"score": 85, "closest": ["x"], "additions": ["a chart", "a source"]},
            "judge_script": dict.fromkeys(["hook", "pacing", "insight", "tv_readability", "citations"], 85),
            "judge_hook": {"score": 88, "promise_addressed_at_s": 6},
            "judge_naturalness": {"score": 84},
            "judge_grip": {"score": 80, "exits": []},
        }[request.task]


@pytest.fixture(autouse=True)
def objects(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTENTOS_OBJECT_DIR", str(tmp_path / "objects"))
    monkeypatch.setenv("CONTENTOS_GOLD_DIR", str(tmp_path / "gold"))


def seed(conn, bible, topic, sources=5, key=None):
    key = key or f"{bible['show']['id']}:{topic}"
    with conn.transaction():
        row = conn.execute("SELECT id FROM channels WHERE brand_name = %s", (bible["show"]["name"],)).fetchone()
        if row:
            channel = row["id"]
            show = conn.execute("SELECT v.id, s.id AS series FROM show_bibles b JOIN show_bible_versions v ON "
                                "v.show_bible_id = b.id JOIN series s ON s.channel_id = b.channel_id "
                                "WHERE b.channel_id = %s", (channel,)).fetchone()
            version, series = show["id"], show["series"]
        else:
            channel = conn.execute("INSERT INTO channels (brand_name, track) VALUES (%s,'niche') RETURNING id",
                                   (bible["show"]["name"],)).fetchone()["id"]
            book = conn.execute("INSERT INTO show_bibles (channel_id) VALUES (%s) RETURNING id",
                                (channel,)).fetchone()["id"]
            version = conn.execute("INSERT INTO show_bible_versions (show_bible_id, version, bible, created_by) "
                                   "VALUES (%s,1,%s,'test') RETURNING id", (book, Jsonb(bible))).fetchone()["id"]
            series = conn.execute("INSERT INTO series (channel_id, name, premise) VALUES (%s,'s','test') "
                                  "RETURNING id", (channel,)).fetchone()["id"]
        research = [{"title": f"Invented record {i}", "url": f"https://example.invalid/{topic.split()[0]}/{i}",
                     "excerpt": "Invented: in 1901 the toll was 4."} for i in range(sources)]
        topic_id = conn.execute("INSERT INTO topics (channel_id, headline, dedupe_hash, sources) "
                                "VALUES (%s,%s,%s,%s) RETURNING id", (channel, topic, key, Jsonb(research))
                                ).fetchone()["id"]
        return conn.execute(
            "INSERT INTO videos (idempotency_key, channel_id, topic_id, series_id, show_bible_version_id, kind) "
            "VALUES (%s,%s,%s,%s,%s,'long_form') RETURNING id", (key, channel, topic_id, series, version)
        ).fetchone()["id"]


def run(conn, model=None, steps=20):
    model = model or Model()
    router = ModelRouter(conn, {"anthropic": FakeProvider(model)})
    worker = Worker(conn, "w1", Pipeline(embed=fake_embed).handlers(), router=router)
    outcomes = []
    for _ in range(steps):
        outcome = worker.run_once()
        if outcome is None:
            break
        outcomes.append(outcome)
    return outcomes


def video(conn, video_id):
    return conn.execute("SELECT * FROM videos WHERE id = %s", (video_id,)).fetchone()


def critiques(conn, video_id, kind):
    return conn.execute("SELECT passed, notes, retry_round, loop_no, max_cosine FROM critique_runs "
                        "WHERE video_id = %s AND kind = %s ORDER BY retry_round, loop_no", (video_id, kind)).fetchall()


def test_two_fictional_shows_share_one_pipeline(conn):
    a = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    b = seed(conn, MARROW, "Osier causeways across Marrowfen")
    model = Model()
    run(conn, model)
    for video_id, bible in ((a, QUILL), (b, MARROW)):
        row = video(conn, video_id)
        assert (row["state"], row["hold"]) == ("voicing", None), row["hold_reason"]
        variants = conn.execute("SELECT p.*, a.object_key, a.status::text AS status FROM packaging_variants p "
                                "JOIN asset_provenance a ON a.id = p.thumbnail_asset_id WHERE video_id = %s "
                                "ORDER BY variant_no", (video_id,)).fetchall()
        assert len(variants) == 3 and sum(v["is_selected"] for v in variants) == 1
        assert row["title"] == next(v["title"] for v in variants if v["is_selected"])
        files = [thumbnails.object_dir() / v["object_key"] for v in variants]
        for v, path in zip(variants, files):
            measured = thumbnail.measure(path, v["thumbnail_text"])
            assert measured["legibility"] >= 80 and measured["contrast"] >= 4.5, (bible["show"]["id"], v["variant_no"])
        assert max(thumbnail.similarity(x, y) for i, x in enumerate(files) for y in files[i + 1:]) <= 0.85

        cut = manifest.load(conn, video_id)  # validates against the shared contracts
        assert cut["show_id"] == bible["show"]["id"]
        assert len({c["url"] for s in cut["scenes"] for c in s["citations"]}) >= 5
        assert all(c["title"].startswith("Invented record") for s in cut["scenes"] for c in s["citations"])
        assert critiques(conn, video_id, "originality")[-1]["max_cosine"] < 0.75

    scripts = [json.loads(r.prompt) for r in model.requests if r.task == "scene_script"]
    assert [s["show"]["point_of_view"] for s in scripts] == ["A fussy clerk.", "A cheerful surveyor."]
    assert all(r.model == "claude-sonnet-5-6" for r in model.requests if r.task == "scene_script")


def test_a_repeated_script_is_rewritten_twice_then_held(conn):
    seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    run(conn)
    # The second channel is handed the first channel's script.
    b = seed(conn, MARROW, "Vellum tolls again")
    assert run(conn)[-1] == "hold:quality_floor"
    runs = critiques(conn, b, "originality")
    assert [(r["loop_no"], r["passed"]) for r in runs] == [(0, False), (1, False), (2, False)]
    assert all(r["max_cosine"] >= 0.75 for r in runs)
    assert video(conn, b)["script_embedding"] is None


def test_lint_is_a_hard_block_after_two_rewrites(conn):
    foul = {"concepts": [{"concept": "c", "title": f"A damn fine lock {i}", "thumbnail_text": f"LOCK {i}"}
                         for i in range(3)]}
    model = Model({"packaging_ideas": lambda data: foul})
    a = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    assert run(conn, model)[-1] == "hold:brand_safety_or_claim"
    assert sum(r.task == "packaging_ideas" for r in model.requests) == 3
    assert not any(r.task == "judge_packaging" for r in model.requests)  # nothing is spent judging it
    assert video(conn, a)["state"] == "packaging_critique"
    audits = conn.execute("SELECT verdict::text AS v FROM compliance_audits WHERE video_id = %s", (a,)).fetchall()
    assert [r["v"] for r in audits] == ["fail"] * 3
    # A person's Retry writes a new round.
    retry(conn, a)
    run(conn)
    assert video(conn, a)["state"] == "voicing"
    assert critiques(conn, a, "packaging")[-1]["retry_round"] == 1


def test_a_weak_script_is_rewritten_with_the_faults_and_then_passes(conn):
    def script(data):
        tag, urls = "vellum", [s["url"] for s in data["sources"]]
        if not data["faults"]:
            return {"thesis": "t", "scenes": scenes(tag, urls[:2] + ["https://example.invalid/made-up"],
                                                    ["ColdOpen", "KeyTerm", "Outro"])}
        assert data["previous_draft"]
        return {"thesis": "t", "scenes": scenes(tag, urls)}

    a = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    model = Model({"scene_script": script})
    run(conn, model)
    assert video(conn, a)["state"] == "voicing"
    first, second = critiques(conn, a, "script")
    faults = " ".join(first["notes"])
    for expected in ("not in the research", "fewer than 5 sources", "no chart", "composition families"):
        assert expected in faults
    assert second["passed"]
    assert manifest.load(conn, a)["revision"] == 1


def test_the_first_30_seconds_must_pay_off_the_promise(conn):
    model = Model({"judge_hook": lambda data: {"score": 95, "promise_addressed_at_s": 22}})
    a = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    assert run(conn, model)[-1] == "hold:quality_floor"
    assert "by 15s" in critiques(conn, a, "hook_alignment")[-1]["notes"][-1]


def test_too_few_sources_stops_before_any_paid_call(conn):
    model = Model()
    a = seed(conn, QUILL, "Vellum tolls", sources=2)
    assert run(conn, model)[-1] == "hold:quality_floor"
    assert model.requests == [] and "needs 5" in video(conn, a)["hold_reason"]


def test_mistyped_props_get_one_repair_then_hold(conn):
    def bad(data):
        out = scenes("vellum", ["u"])
        out[0]["props"] = {"headline": "wrong key"}
        return {"thesis": "t", "scenes": out}

    model = Model({"scene_script": bad, "json_repair": lambda data: bad(data)})
    a = seed(conn, QUILL, "Vellum tolls")
    assert run(conn, model)[-1] == "hold:quality_floor"
    assert video(conn, a)["state"] == "scripting"


def test_narration_that_fails_the_linter_is_not_judged(conn):
    def foul(data):
        out = scenes("vellum", [s["url"] for s in data["sources"]])
        out[1]["narration"] += " What a damn gate."
        return {"thesis": "t", "scenes": out}

    a = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    model = Model({"scene_script": foul})
    assert run(conn, model)[-1] == "hold:brand_safety_or_claim"
    assert not any(r.task == "judge_script" for r in model.requests)
    assert [r["passed"] for r in critiques(conn, a, "script")] == [False, False, False]
    assert video(conn, a)["state"] == "script_critique"


def test_a_derivative_short_gets_cheap_packaging_and_skips_scripting(conn):
    episode = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    run(conn)
    short = conn.execute(
        "INSERT INTO videos (idempotency_key, channel_id, topic_id, parent_video_id, show_bible_version_id, kind) "
        "SELECT 'short', channel_id, topic_id, id, show_bible_version_id, 'derivative_short' FROM videos "
        "WHERE id = %s RETURNING id", (episode,)).fetchone()["id"]
    model = Model()
    model.overrides["packaging_ideas_short"] = lambda data: Model()(
        type("Request", (), {"task": "packaging_ideas", "prompt": json.dumps(data)}))
    run(conn, model)
    row = video(conn, short)
    assert (row["state"], row["hold"]) == ("mastering", None), row["hold_reason"]
    assert {r.model for r in model.requests} == {"claude-haiku-5-5"}
    assert "judge_uniqueness" not in {r.task for r in model.requests}
    assert conn.execute("SELECT width, height FROM packaging_variants WHERE video_id = %s LIMIT 1",
                        (short,)).fetchone() == {"width": 1080, "height": 1920}

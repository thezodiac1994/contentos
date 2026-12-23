"""Candidate generation against a fake model. Everything written here is SYNTHETIC test data."""
import itertools
import json
from decimal import Decimal

import pytest

from contentos.quality import candidates, gold
from contentos.quality.__main__ import main, paid_judge
from contentos.router.providers import Completion, FakeProvider
from contentos.router.router import ModelRouter, SpendCapExceeded


def fake(conn, output_tokens=None, **kw):
    count = itertools.count()

    def respond(request):
        items = range(10)
        n = next(count)
        if request.task == "candidate_openings":
            return {"items": [{"text": f"synthetic opening {n}-{i}"} for i in items]}
        if request.task == "candidate_angles":
            return {"items": [{"topic": f"synthetic topic {n}-{i}", "angle": "synthetic"} for i in items]}
        return {"items": [{"title": f"Synthetic {n}-{i}", "thumbnail_text": f"SAMPLE {n} {i}", "weak": i > 4}
                          for i in items]}

    def billed(request):
        return Completion(json.dumps(respond(request)), input_tokens=500, output_tokens=output_tokens)

    provider = FakeProvider(billed if output_tokens else respond)
    return ModelRouter(conn, {"anthropic": provider}, **kw), provider


def test_a_full_set_is_about_sixty_per_kind_and_a_rerun_is_free(conn, tmp_path):
    router, provider = fake(conn)
    written = candidates.generate(router, candidates.plan(), tmp_path)
    assert written == {"naturalness": 60, "grip": 60, "uniqueness": 60, "packaging": 60, "voice": 0}
    assert len(provider.calls) == 18
    examples = gold.examples("packaging", tmp_path)
    assert len(examples) == 60 and examples[0].synthetic and examples[0].meta["title"]
    assert conn.execute("SELECT count(*) AS n FROM gold_examples").fetchone()["n"] == 0  # nothing is labelled

    candidates.generate(router, candidates.plan(), tmp_path)
    assert len(provider.calls) == 18


def test_generation_stops_at_the_cap(conn, tmp_path):
    router, provider = fake(conn, output_tokens=8000, run_budget_usd=Decimal("0.20"))
    with pytest.raises(SpendCapExceeded):
        candidates.generate(router, candidates.plan(), tmp_path)
    assert 0 < len(provider.calls) < 18
    assert router.run_spent_usd <= Decimal("0.20")


def test_dry_run_prints_the_estimate_without_a_key_or_database(monkeypatch, capsys):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DATABASE_URL", "CONTENTOS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    assert main(["candidates", "--dry-run"]) == 0
    assert "18 calls to claude-sonnet-5-6. Estimated cost $" in capsys.readouterr().out
    assert main(["candidates", "--yes"]) == 2


def test_calibration_with_models_pins_one_judge(conn, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    judge = paid_judge(conn, Decimal("1.00"))
    assert judge.router.models_for("judge_grip") == [judge.model_id] == ["claude-haiku-5-5"]
    assert not judge.is_fake

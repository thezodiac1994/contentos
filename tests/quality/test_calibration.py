"""All labels here are SYNTHETIC. Some tests mark them real to exercise the pass bar in a throwaway database."""
import pytest

from contentos.quality import gold
from contentos.quality.calibrate import calibrate, render
from contentos.quality.checks import Lab
from contentos.quality.judge import GripReport, RouterJudge, Score
from contentos.router.providers import FakeProvider
from contentos.router.router import ModelRouter

from . import fixtures


class StubJudge:
    """Stands in for a real model: fails drafts containing BAD unless told to miss some."""

    model_id, is_fake = "stub", False

    def __init__(self, miss: set[str] = frozenset()):
        self.miss, self.payloads = miss, []

    def grip(self, payload):
        self.payloads.append(payload)
        bad = "BAD" in payload["draft"] and payload["draft"] not in self.miss
        return GripReport(score=20 if bad else 90)


def label_set(conn, root, n=60, synthetic=False):
    for i in range(n):
        good = i % 2 == 0
        fixtures.example(root, "grip", f"{i:03}.txt", f"SYNTHETIC {'ok' if good else 'BAD'} {i}", synthetic=synthetic)
    for e in gold.examples("grip", root):
        gold.save_label(conn, e, "BAD" not in e.path.read_text(), "test", "synthetic")


def role(conn):
    return [r["role"] for r in conn.execute("SELECT role FROM critic_versions WHERE kind='grip' ORDER BY version")]


def test_a_third_of_each_label_is_hidden_and_never_shown_to_the_judge(conn, tmp_path):
    label_set(conn, tmp_path)
    rows = gold.labels(conn, "grip").values()
    assert sum(r["is_holdout"] for r in rows) == 20
    assert sum(r["is_holdout"] and not r["is_good"] for r in rows) == 10
    hidden = {(tmp_path / r["object_key"]).read_text() for r in rows if r["is_holdout"]}
    judge = StubJudge()
    calibrate(conn, "grip", Lab(judge=judge), tmp_path)
    shown = {x["example"] for p in judge.payloads for x in p["labelled_examples"]}
    assert shown and not shown & hidden


def test_passing_check_earns_the_right_to_block_and_loses_it(conn, tmp_path):
    label_set(conn, tmp_path)
    report = calibrate(conn, "grip", Lab(judge=StubJudge()), tmp_path)
    assert report.eligible and report.agreement == 1 and report.false_pass == 0
    assert role(conn) == ["gating"]
    bad_hidden = [k for k, r in gold.labels(conn, "grip").items() if r["is_holdout"] and not r["is_good"]]
    two_of_ten = {(tmp_path / k).read_text() for k in bad_hidden[:2]}
    report = calibrate(conn, "grip", Lab(judge=StubJudge(miss=two_of_ten)), tmp_path)
    assert not report.eligible and report.false_pass == pytest.approx(0.2)
    assert role(conn) == ["advisory"]
    assert "passes 20.0% of bad examples" in render([report])


def test_one_false_pass_in_ten_is_allowed(conn, tmp_path):
    label_set(conn, tmp_path)
    key = next(k for k, r in gold.labels(conn, "grip").items() if r["is_holdout"] and not r["is_good"])
    report = calibrate(conn, "grip", Lab(judge=StubJudge(miss={(tmp_path / key).read_text()})), tmp_path)
    assert report.eligible and report.false_pass == pytest.approx(0.1)


def test_too_few_labels_cannot_block(conn, tmp_path):
    label_set(conn, tmp_path, n=39)
    report = calibrate(conn, "grip", Lab(judge=StubJudge()), tmp_path)
    assert not report.eligible and "39 of 40" in report.reasons[0]
    assert role(conn) == ["advisory"]


def test_synthetic_labels_never_count(conn, tmp_path):
    label_set(conn, tmp_path, synthetic=True)
    report = calibrate(conn, "grip", Lab(judge=StubJudge()), tmp_path)
    assert (report.labelled, report.synthetic, report.eligible) == (0, 60, False)
    assert role(conn) == []


def test_a_fake_judge_through_the_router_records_nothing(conn, tmp_path):
    label_set(conn, tmp_path)
    router = ModelRouter(conn, {"anthropic": FakeProvider(lambda r: {"score": 90})})
    report = calibrate(conn, "grip", Lab(judge=RouterJudge(router)), tmp_path)
    assert report.scored == 60 and not report.eligible and role(conn) == []


def test_an_edited_example_no_longer_counts(conn, tmp_path):
    label_set(conn, tmp_path)
    (tmp_path / "examples/grip/000.txt").write_text("SYNTHETIC changed after labelling")
    report = calibrate(conn, "grip", Lab(judge=StubJudge()), tmp_path)
    assert not report.eligible and "changed since" in report.reasons[0]


def test_without_a_judge_the_report_says_so(conn, tmp_path):
    label_set(conn, tmp_path)
    report = calibrate(conn, "grip", Lab(), tmp_path)
    assert report.reasons[0] == "no judge model is configured"
    assert "FAIL: advisory" in render([report])


@pytest.mark.parametrize("kind,meta", [("naturalness", {}), ("uniqueness", {})])
def test_text_judges_run_through_the_router(conn, tmp_path, kind, meta):
    def respond(request):
        return {"naturalness": {"score": 90}, "uniqueness": {"score": 80, "additions": ["a", "b"]}}[kind]

    router = ModelRouter(conn, {"anthropic": FakeProvider(respond)})
    lab = Lab(judge=RouterJudge(router), human_narration=["SYNTHETIC Ada Penn built 3 mills."] * 3)
    path = fixtures.example(tmp_path, kind, "a.txt", "SYNTHETIC Orla Penn counted 40 goats in 1871.", **meta)
    assert lab.check(gold.Example(kind, path, meta)).passed


def test_packaging_pair_is_scored_from_measurements_and_the_judge(conn, tmp_path):
    fixtures.thumbnail(tmp_path / "t.png", "GOAT BRIDGE")
    router = ModelRouter(conn, {"anthropic": FakeProvider(
        lambda r: {"curiosity": 85, "distinctness": 80, "honesty": 90})})
    meta = {"title": "The bridge the goats refused", "thumbnail_text": "GOAT BRIDGE"}
    result = Lab(judge=RouterJudge(router)).check(gold.Example("packaging", tmp_path / "t.png", meta))
    assert result.passed, result.notes

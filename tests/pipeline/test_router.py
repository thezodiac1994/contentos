from decimal import Decimal

import pytest
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from contentos import db
from contentos.router.providers import FakeProvider, ProviderUnavailable
from contentos.router.router import InvalidModelOutput, ModelRouter, PriceBook, SpendCapExceeded, packet_hash
from contentos.router.tasks import TASKS

from .seed import seed_video


class Score(BaseModel):
    score: int


def make(conn, respond, **kw):
    provider = FakeProvider(respond)
    return ModelRouter(conn, {"anthropic": provider}, **kw), provider


def ledger(conn):
    return conn.execute("SELECT * FROM token_ledger ORDER BY created_at, idempotency_key").fetchall()


def test_reserves_then_settles_and_replays_the_stored_result(conn):
    router, provider = make(conn, lambda r: {"score": 80})
    vid = seed_video(conn)
    for _ in range(2):
        assert router.run("judge_naturalness", {"text": "synthetic"}, output=Score, video_id=vid).score == 80
    assert len(provider.calls) == 1
    [row] = ledger(conn)
    assert row["status"] == "settled" and row["tier"] == "tier1"
    assert 0 < row["actual_usd"] <= row["reserved_usd"]


def test_a_ten_cent_cap_stops_the_call_before_it_is_made(conn):
    conn.execute("UPDATE spend_caps SET cap_usd=0.10 WHERE period='video' AND kind='long_form'")
    router, provider = make(conn, lambda r: {"score": 80})
    vid = seed_video(conn)
    with pytest.raises(SpendCapExceeded, match="video cap"):
        router.run("scene_script", {"topic": "synthetic"}, output=Score, video_id=vid)
    assert provider.calls == [] and ledger(conn) == []


def test_two_workers_cannot_both_take_the_last_of_the_cap(db_url, conn):
    one = PriceBook.load()
    cost = one.cost("claude-haiku-5-5", output_tokens=TASKS["judge_naturalness"].max_output_tokens)
    conn.execute("UPDATE spend_caps SET cap_usd=%s WHERE period='day'", (cost * Decimal("1.5"),))
    with db.connect(db_url) as other:
        def respond(request):
            # A second caller arrives while the first call is still in flight.
            with pytest.raises(SpendCapExceeded):
                make(other, lambda r: {"score": 1}, prices=one)[0].run(
                    "judge_naturalness", {"text": "second"}, output=Score)
            return {"score": 80}

        assert make(conn, respond)[0].run("judge_naturalness", {"text": "first"}, output=Score).score == 80


def test_invalid_json_gets_one_repair(conn):
    router, provider = make(conn, lambda r: {"score": 7} if r.task == "json_repair" else "not json")
    assert router.run("judge_naturalness", {"text": "x"}, output=Score).score == 7
    assert [c.task for c in provider.calls] == ["judge_naturalness", "json_repair"]
    assert len(ledger(conn)) == 2


def test_still_invalid_after_repair_fails(conn):
    router, _ = make(conn, lambda r: "nope")
    with pytest.raises(InvalidModelOutput):
        router.run("judge_naturalness", {"text": "x"}, output=Score)


def test_outage_releases_the_reservation_and_fails_over(conn):
    def down(request):
        raise ProviderUnavailable("down")

    prices = PriceBook.load()
    prices.models["synthetic-backup"] = {**prices.models["claude-haiku-5-5"], "provider": "backup"}
    router = ModelRouter(conn, {"anthropic": FakeProvider(down), "backup": FakeProvider(lambda r: {"score": 5})},
                         prices, {"tier1": ["claude-haiku-5-5", "synthetic-backup"]})
    assert router.run("judge_naturalness", {"text": "x"}, output=Score).score == 5
    assert sorted((r["provider"], r["status"]) for r in ledger(conn)) == [
        ("anthropic", "released"), ("backup", "settled")]


def test_a_crash_mid_call_stays_counted_and_the_repeat_is_reserved_again(conn):
    attempts = []

    def respond(request):
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError("the provider may have billed this")
        return {"score": 1}

    router, _ = make(conn, respond)
    with pytest.raises(TimeoutError):
        router.run("judge_naturalness", {"text": "x"}, output=Score)
    router.run("judge_naturalness", {"text": "x"}, output=Score)
    assert sorted(r["status"] for r in ledger(conn)) == ["reserved", "settled"]


def test_refuses_to_reserve_inside_a_callers_transaction(conn):
    router, provider = make(conn, lambda r: {"score": 1})
    with conn.transaction(), pytest.raises(RuntimeError):
        router.run("judge_naturalness", {"text": "x"}, output=Score)
    assert provider.calls == []


def test_a_waiting_gemini_packet_is_used_at_no_cost(conn):
    vid = seed_video(conn)
    router, provider = make(conn, lambda r: {"score": 1})
    input_hash = packet_hash(TASKS["packaging_ideas"], {"topic": "x"}, Score)
    conn.execute("INSERT INTO gemini_packets (video_id, step, input_hash, prompt, response, received_at) "
                 "VALUES (%s,'packaging_ideas',%s,'p',%s,now())", (vid, input_hash, Jsonb({"score": 42})))
    calls = len(provider.calls)
    assert router.run("packaging_ideas", {"topic": "x"}, output=Score, video_id=vid).score == 42
    assert len(provider.calls) == calls
    assert [r["actual_usd"] for r in ledger(conn) if r["tier"] == "gemini_async_bridge"] == [0]


def test_a_packet_is_used_with_no_provider_and_without_one_nothing_changes(conn):
    vid = seed_video(conn)
    router = ModelRouter(conn, {})
    with pytest.raises(ProviderUnavailable, match="no provider is configured for tier tier2"):
        router.run("packaging_ideas", {"topic": "x"}, output=Score, video_id=vid)
    assert ledger(conn) == []

    conn.execute("INSERT INTO gemini_packets (video_id, step, input_hash, prompt, response, received_at) "
                 "VALUES (%s,'packaging_ideas',%s,'p',%s,now())",
                 (vid, packet_hash(TASKS["packaging_ideas"], {"topic": "x"}, Score), Jsonb({"score": 42})))
    with pytest.raises(ProviderUnavailable):
        router.run("packaging_ideas", {"topic": "another input"}, output=Score, video_id=vid)
    # The second run replays the stored result: the packet is already consumed.
    for _ in range(2):
        assert router.run("packaging_ideas", {"topic": "x"}, output=Score, video_id=vid).score == 42
    assert [r["tier"] for r in ledger(conn)] == ["gemini_async_bridge"]

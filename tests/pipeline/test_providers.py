"""The real adapters against fake HTTP responses. Nothing here reaches the network."""
import json
from decimal import Decimal

import httpx
import pytest
from pydantic import BaseModel

from contentos.router.anthropic import AnthropicProvider
from contentos.router.factory import apply_caps, build_router, providers_from_env
from contentos.router.openai import OpenAIProvider
from contentos.router.providers import ModelRequest, ProviderRejected, ProviderUncertain, ProviderUnavailable
from contentos.router.router import InvalidModelOutput, ModelRouter, PriceBook, SpendCapExceeded, load_profile


class Score(BaseModel):
    score: float


def anthropic_body(text='{"score": 90}', stop="end_turn", **usage):
    return {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}], "stop_reason": stop,
            "usage": {"input_tokens": 100, "output_tokens": 20, **usage}}


def openai_body(text='{"score": 80}'):
    return {"status": "completed", "output": [
        {"type": "web_search_call"}, {"type": "message", "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": 1000, "output_tokens": 50,
                  "input_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 100}}}


def client(*replies, seen=None):
    queue = list(replies)

    def handle(request):
        if seen is not None:
            seen.append(request)
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(handle))


def request(**kw):
    return ModelRequest(**{"task": "judge_uniqueness", "model": "claude-haiku-5-5", "system": "sys", "prefix": "bible",
                           "prompt": "hello", "max_output_tokens": 500, "max_searches": 6, "effort": "low", **kw})


def test_anthropic_request_and_usage():
    seen = []
    body = anthropic_body(cache_read_input_tokens=40, cache_creation_input_tokens=7,
                          server_tool_use={"web_search_requests": 2})
    body["content"] = [{"type": "text", "text": "Let me search."}, {"type": "web_search_tool_result", "content": []},
                       {"type": "text", "text": '{"score": '}, {"type": "text", "text": "90}"}]
    done = AnthropicProvider("test-key", client((200, body), seen=seen)).complete(request())
    assert done.text == '{"score": 90}'
    assert (done.input_tokens, done.output_tokens, done.cached_tokens, done.cache_write_tokens, done.searches) == (
        100, 20, 40, 7, 2)
    sent = json.loads(seen[0].content)
    assert seen[0].headers["x-api-key"] == "test-key" and seen[0].headers["anthropic-version"] == "2026-10-21"
    assert sent["model"] == "claude-haiku-5-5" and sent["max_tokens"] == 500
    assert sent["system"][0] == {"type": "text", "text": "bible", "cache_control": {"type": "ephemeral", "ttl": "1h"}}
    assert sent["tools"][0]["max_uses"] == 6 and sent["output_config"] == {"effort": "low"}
    assert "temperature" not in sent


def test_openai_request_and_usage():
    seen = []
    done = OpenAIProvider("test-key", client((200, openai_body()), seen=seen)).complete(request(model="gpt-6-luna"))
    assert done.text == '{"score": 80}'
    assert (done.input_tokens, done.cached_tokens, done.cache_write_tokens, done.output_tokens, done.searches) == (
        300, 600, 100, 50, 1)
    sent = json.loads(seen[0].content)
    assert seen[0].headers["authorization"] == "Bearer test-key"
    assert sent["max_tool_calls"] == 6 and sent["store"] is False and sent["instructions"] == "bible\n\nsys"


@pytest.mark.parametrize("reply, error", [
    ((429, {"error": {"type": "rate_limit_error"}}), ProviderUnavailable),
    ((529, {"error": {"type": "overloaded_error"}}), ProviderUnavailable),
    (httpx.ConnectError("refused"), ProviderUnavailable),
    (httpx.ReadTimeout("slow"), ProviderUncertain),
    ((504, {"error": {"type": "timeout_error"}}), ProviderUncertain),
    ((401, {"error": {"type": "authentication_error", "message": "bad key test-key"}}), ProviderRejected),
])
def test_errors_say_whether_the_call_may_have_been_billed(reply, error):
    for cls in (AnthropicProvider, OpenAIProvider):
        with pytest.raises(error) as caught:
            cls("test-key", client(reply)).complete(request())
        assert "test-key" not in str(caught.value)


def make_router(conn, anthropic=(200, anthropic_body()), openai=(200, openai_body()), **kw):
    return ModelRouter(conn, {"anthropic": AnthropicProvider("k", client(anthropic)),
                              "openai": OpenAIProvider("k", client(openai))}, **kw)


def ledger(conn):
    return conn.execute("SELECT model, status::text AS status, actual_usd, reserved_usd FROM token_ledger "
                        "ORDER BY created_at").fetchall()


def test_an_outage_fails_over_to_openai_at_openai_prices(conn):
    router = make_router(conn, anthropic=(529, {"error": {"type": "overloaded_error"}}))
    assert router.run("judge_grip", {"draft": "x"}, output=Score).score == 80
    first, second = ledger(conn)
    assert (first["model"], first["status"]) == ("claude-haiku-5-5", "released")
    assert (second["model"], second["status"]) == ("gpt-6-luna", "settled")
    expected = router.prices.cost("gpt-6-luna", input_tokens=300, cached_tokens=600, cache_write_tokens=100,
                                  output_tokens=50, searches=1)
    assert second["actual_usd"] == expected.quantize(Decimal("0.000001"))


def test_a_rejected_key_is_released_and_not_failed_over(conn):
    router = make_router(conn, anthropic=(401, {"error": {"type": "authentication_error"}}))
    with pytest.raises(ProviderRejected):
        router.run("judge_grip", {"draft": "x"}, output=Score)
    assert [(r["model"], r["status"]) for r in ledger(conn)] == [("claude-haiku-5-5", "released")]
    assert router.run_spent_usd == 0


def test_a_lost_answer_keeps_its_reservation(conn):
    router = make_router(conn, anthropic=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderUncertain):
        router.run("judge_grip", {"draft": "x"}, output=Score)
    assert [r["status"] for r in ledger(conn)] == ["reserved"]
    assert router.run_spent_usd > 0


def test_a_refusal_is_paid_for_and_rejected(conn):
    router = make_router(conn, anthropic=(200, anthropic_body(stop="refusal")))
    with pytest.raises(InvalidModelOutput, match="refused"):
        router.run("judge_grip", {"draft": "x"}, output=Score)
    assert [r["status"] for r in ledger(conn)] == ["settled"]


def test_the_run_budget_stops_before_the_call(conn):
    router = make_router(conn, run_budget_usd=Decimal("0.0001"))
    with pytest.raises(SpendCapExceeded, match="run cap"):
        router.run("judge_grip", {"draft": "x"}, output=Score)
    assert ledger(conn) == []


def test_long_prompts_are_priced_at_the_higher_rate():
    prices = PriceBook.load()
    short = prices.cost("claude-haiku-5-5", input_tokens=100_000)
    assert prices.cost("claude-haiku-5-5", input_tokens=100_001) > 4 * short
    assert prices.cost("gpt-6-luna", input_tokens=272_001) > prices.cost("gpt-6-luna", input_tokens=272_000) * Decimal("1.9")


def test_every_profile_model_is_priced():
    for name in ("dev", "production"):
        for models in load_profile(name)["tiers"].values():
            assert set(models) <= PriceBook.load().models.keys()


def test_dev_profile_lowers_the_caps_and_never_raises_them(conn):
    cap = "SELECT cap_usd FROM spend_caps WHERE period = %s AND channel_id IS NULL"
    router = build_router(conn, "dev", providers={})
    assert router.tier_models["tier2"] == ["claude-sonnet-5-6"]
    assert [conn.execute(cap, (p,)).fetchone()["cap_usd"] for p in ("day", "month")] == [5, 30]
    conn.execute("UPDATE spend_caps SET cap_usd = 2 WHERE period = 'day'")
    apply_caps(conn, load_profile("dev"))
    apply_caps(conn, load_profile("production"))
    assert conn.execute(cap, ("day",)).fetchone()["cap_usd"] == 2


def test_keys_come_from_the_environment_only():
    assert providers_from_env({}) == {}
    assert set(providers_from_env({"OPENAI_API_KEY": "k"})) == {"openai"}

"""ModelRouter (spec section 7): every paid call is reserved against the caps before it is made."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, TypeVar
from uuid import UUID

import psycopg
import yaml
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ValidationError

from contentos.db import ROOT
from contentos.router.providers import (Completion, ModelRequest, Provider, ProviderRejected, ProviderUnavailable,
                                       ProviderUncertain)
from contentos.router.tasks import TASKS, TaskSpec

T = TypeVar("T", bound=BaseModel)
PRICE_BOOK = Path(os.environ.get("CONTENTOS_PRICE_BOOK", ROOT / "policies" / "price_book.yaml"))
PROFILES = ROOT / "policies" / "profiles.yaml"
# Tokens a provider adds around the request (tool and format instructions).
OVERHEAD_TOKENS = 1_000
SEARCH_CONTENT_TOKENS = 20_000
# How long a narration request that was cut off is given to finish at the provider before it is sent again.
SPEECH_IN_FLIGHT = timedelta(minutes=3)


def load_profile(name: str | None = None) -> dict:
    name = name or os.environ.get("CONTENTOS_PROFILE", "dev")
    profiles = yaml.safe_load(PROFILES.read_text())
    if name not in profiles:
        raise ValueError(f"unknown profile {name!r}; choose one of {', '.join(profiles)}")
    return profiles[name]


class SpendCapExceeded(Exception):
    pass


class InvalidModelOutput(Exception):
    pass


class NarrationLost(Exception):
    """Paid-for audio that nobody still has. Buying it again is a person's decision."""


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class PriceBook:
    version: str
    models: dict[str, dict]
    search_usd: Decimal
    speech: dict[str, dict]

    @classmethod
    def load(cls, path: Path = PRICE_BOOK) -> PriceBook:
        data = yaml.safe_load(path.read_text())
        return cls(data["version"], data["models"], Decimal(str(data["web_search_per_call"])), data.get("speech", {}))

    def _rate(self, model: str, key: str, prompt_tokens: int) -> Decimal:
        entry = self.models[model]
        long = entry.get("long_prompt")
        if long and prompt_tokens > long["over_tokens"]:
            entry = long
        return Decimal(str(entry[key])) / 1_000_000

    def cost(self, model: str, *, input_tokens: int = 0, output_tokens: int = 0, cached_tokens: int = 0,
             cache_write_tokens: int = 0, searches: int = 0) -> Decimal:
        prompt = input_tokens + cached_tokens + cache_write_tokens
        return (input_tokens * self._rate(model, "input_per_mtok", prompt)
                + cached_tokens * self._rate(model, "cache_read_per_mtok", prompt)
                + cache_write_tokens * self._rate(model, "cache_write_per_mtok", prompt)
                + output_tokens * self._rate(model, "output_per_mtok", prompt)
                + searches * self.search_usd)

    def speech_cost(self, model: str, characters: int) -> Decimal:
        if model not in self.speech:
            raise ProviderRejected(f"{model} has no price in the price book, so it cannot be called")
        return Decimal(str(self.speech[model]["usd_per_1k_chars"])) * characters / 1000

    def worst_case(self, request: ModelRequest) -> Decimal:
        # A token is at least one byte, so byte length bounds the token count from above.
        fresh = (len((request.system + request.prompt).encode()) + OVERHEAD_TOKENS
                 + request.max_searches * SEARCH_CONTENT_TOKENS)
        prefix = len(request.prefix.encode())
        return self.cost(request.model, input_tokens=fresh, cache_write_tokens=prefix,
                         output_tokens=request.max_output_tokens, searches=request.max_searches)

    def actual(self, model: str, c: Completion) -> Decimal:
        return self.cost(model, input_tokens=c.input_tokens, output_tokens=c.output_tokens,
                         cached_tokens=c.cached_tokens, cache_write_tokens=c.cache_write_tokens, searches=c.searches)


class ModelRouter:
    """`providers` maps a price-book provider name (e.g. "anthropic") to its adapter."""

    def __init__(self, conn: psycopg.Connection, providers: dict[str, Provider], prices: PriceBook | None = None,
                 tier_models: dict[str, list[str]] | None = None, run_budget_usd: Decimal | None = None):
        self.conn = conn
        self.providers = providers
        self.prices = prices or PriceBook.load()
        self.tier_models = tier_models or load_profile()["tiers"]
        # An optional ceiling for this router object, on top of the caps in the database.
        self.run_budget_usd = run_budget_usd
        self.run_spent_usd = Decimal(0)

    def models_for(self, task: str) -> list[str]:
        return [m for m in self.tier_models[TASKS[task].tier]
                if m in self.prices.models and self.prices.models[m]["provider"] in self.providers]

    def provider_for(self, model: str) -> Provider:
        return self.providers[self.prices.models[model]["provider"]]

    def run(self, task: str, payload: BaseModel | dict, *, output: type[T], video_id: UUID | None = None,
            topic_id: UUID | None = None, prefix: str = "") -> T:
        # A reservation inside a caller's transaction would vanish with a crash after money was spent.
        if self.conn.info.transaction_status != TransactionStatus.IDLE or not self.conn.autocommit:
            raise RuntimeError("ModelRouter needs an idle autocommit connection")
        spec = TASKS[task]
        data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
        models = self.models_for(task)
        step = f"llm:{task}"
        # A pasted packet needs no provider, so it is looked for before one is required.
        hashes = []
        if spec.gemini_allowed:
            hashes.append(packet_hash(spec, data, output, prefix))
            result = self._gemini(spec, output, hashes[0], video_id, topic_id)
            if result is not None:
                return result
        input_hash = None
        if models:
            input_hash = digest({
                "task": task, "v": spec.version, "system": spec.system, "payload": data, "prefix": prefix,
                "output": output.model_json_schema(), "model": models[0],
                # Results from a fake must never be replayed to a real caller.
                "fake": self.provider_for(models[0]).is_fake,
            })
            hashes.append(input_hash)
        if hashes:
            row = self.conn.execute(
                "SELECT output FROM job_steps WHERE video_id IS NOT DISTINCT FROM %s AND step = %s "
                "AND input_hash = ANY (%s::text[]) AND status = 'succeeded'", (video_id, step, hashes)).fetchone()
            if row:
                return output.model_validate(row["output"])
        if not models:
            raise ProviderUnavailable(f"no provider is configured for tier {spec.tier}")

        prompt = json.dumps(data, sort_keys=True, ensure_ascii=False)
        system = system_prompt(spec, output)
        text = self._call(spec, system, models, prompt, prefix, video_id, step, input_hash)
        try:
            result = output.model_validate_json(_json_part(text))
        except ValidationError as first:
            repair = TASKS["json_repair"]
            fix = json.dumps({"schema": output.model_json_schema(), "text": text, "errors": str(first)})
            text = self._call(repair, system_prompt(repair, output), self.models_for(repair.name), fix, "", video_id,
                              f"{step}:repair", input_hash)
            try:
                result = output.model_validate_json(_json_part(text))
            except ValidationError as second:
                raise InvalidModelOutput(f"{task}: output still invalid after one repair: {second}") from second
        self._store(video_id, step, input_hash, result)
        return result

    def _store(self, video_id, step: str, input_hash: str, result: BaseModel) -> None:
        self.conn.execute(
            "INSERT INTO job_steps (video_id, step, input_hash, status, output, finished_at) "
            "VALUES (%s, %s, %s, 'succeeded', %s, now()) "
            "ON CONFLICT (video_id, step, input_hash) DO UPDATE "
            "SET status = 'succeeded', output = EXCLUDED.output, finished_at = now()",
            (video_id, step, input_hash, Jsonb(result.model_dump(mode="json"))))

    def _reserve(self, key: str, video_id, tier: str, provider: str, model: str, step: str, usd: Decimal):
        try:
            return self.conn.execute(
                "INSERT INTO token_ledger (idempotency_key, video_id, tier, provider, model, step, reserved_usd, "
                "price_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (key, video_id, tier, provider, model, step, usd.quantize(Decimal("0.000001"), "ROUND_UP"),
                 self.prices.version)).fetchone()["id"]
        except psycopg.Error as e:
            if e.sqlstate == "CO001":
                raise SpendCapExceeded(e.diag.message_primary) from e
            raise

    def _next_key(self, video_id, step: str, input_hash: str) -> str:
        base = f"{video_id or '-'}:{step}:{input_hash}:"
        n = self.conn.execute("SELECT count(*) AS n FROM token_ledger WHERE starts_with(idempotency_key, %s)",
                              (base,)).fetchone()["n"]
        return f"{base}{n + 1}"

    def _call(self, spec: TaskSpec, system: str, models: list[str], prompt: str, prefix: str, video_id, step: str,
              input_hash: str) -> str:
        outage: Exception | None = None
        for model in models:
            provider = self.provider_for(model)
            request = ModelRequest(spec.name, model, system, prefix, prompt, spec.max_output_tokens,
                                   spec.max_searches, spec.effort)
            worst = self.prices.worst_case(request)
            if self.run_budget_usd is not None and self.run_spent_usd + worst > self.run_budget_usd:
                raise SpendCapExceeded(f"run cap ${self.run_budget_usd} would be exceeded "
                                       f"(used ${self.run_spent_usd:.4f}, next call up to ${worst:.4f})")
            ledger_id = self._reserve(self._next_key(video_id, step, input_hash), video_id, spec.tier,
                                      self.prices.models[model]["provider"], model, step, worst)
            self.run_spent_usd += worst
            try:
                c = provider.complete(request)
            except ProviderUnavailable as e:
                self._release(ledger_id, worst)
                outage = e
                continue
            except ProviderRejected:
                self._release(ledger_id, worst)
                raise
            # Any other exception leaves the reservation counted: the provider may have billed it.
            actual = self.prices.actual(model, c)
            self.run_spent_usd += actual - worst
            self.conn.execute(
                "UPDATE token_ledger SET status = 'settled', actual_usd = %s, input_tokens = %s, "
                "cached_tokens = %s, cache_write_tokens = %s, output_tokens = %s WHERE id = %s",
                (actual, c.input_tokens, c.cached_tokens, c.cache_write_tokens,
                 c.output_tokens, ledger_id))
            if c.refused:
                raise InvalidModelOutput(f"{spec.name}: the model refused")
            return c.text
        raise ProviderUnavailable(f"{spec.name}: every provider is unavailable") from outage

    # -- paid speech ---------------------------------------------------------------------------------

    def narrate(self, key: str, model: str, characters: int, video_id, *, cached: Callable[[], bool],
                buy: Callable[[], None], recover: Callable[[datetime], bool]) -> None:
        """Pay for one piece of narration at most once, however often this is retried.

        `cached` says whether the audio is already saved here. `buy` calls the provider and saves it.
        `recover(since)` fetches audio the provider made after `since` but that was never saved, and says
        whether it found any. The reservation is committed before `buy`, so a kill at any point leaves a
        row that sends the next attempt to the provider's history and not straight to a second purchase.
        """
        if self.conn.info.transaction_status != TransactionStatus.IDLE or not self.conn.autocommit:
            raise RuntimeError("ModelRouter needs an idle autocommit connection")
        usd = self.prices.speech_cost(model, characters)
        provider = self.prices.speech[model]["provider"]
        prefix = f"tts:{key}:"
        self.conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (prefix,))
        try:
            paid = self.conn.execute(
                "SELECT id, status::text AS status, created_at, now() - created_at AS age FROM token_ledger "
                "WHERE starts_with(idempotency_key, %s) AND status <> 'released' ORDER BY created_at DESC LIMIT 1",
                (prefix,)).fetchone()
            if paid and (cached() or recover(paid["created_at"])):
                if paid["status"] == "reserved":
                    self._settle_speech(paid["id"], usd, characters)
                return
            if cached():
                return  # bought under an earlier database; the file and its receipt are still here
            if paid:
                if paid["status"] == "settled":
                    raise NarrationLost("narration was paid for but neither this machine nor the provider "
                                                "still has it; it will not be bought again without a person")
                if paid["age"] < SPEECH_IN_FLIGHT:
                    raise ProviderUncertain("an earlier narration request may still be running")
                self._release(paid["id"], Decimal(0))  # the provider has no record of making it
            count = self.conn.execute("SELECT count(*) AS n FROM token_ledger WHERE starts_with(idempotency_key, %s)",
                                      (prefix,)).fetchone()["n"]
            if self.run_budget_usd is not None and self.run_spent_usd + usd > self.run_budget_usd:
                raise SpendCapExceeded(f"run cap ${self.run_budget_usd} would be exceeded")
            ledger_id = self._reserve(f"{prefix}{count + 1}", video_id, "tts", provider, model, "tts", usd)
            self.run_spent_usd += usd
            try:
                buy()
            except (ProviderUnavailable, ProviderRejected):
                self._release(ledger_id, usd)
                raise
            # Any other exception leaves the reservation counted: the provider may have billed it.
            self._settle_speech(ledger_id, usd, characters)
        finally:
            if not self.conn.closed:
                self.conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (prefix,))

    def _settle_speech(self, ledger_id, usd: Decimal, characters: int) -> None:
        self.conn.execute(
            "UPDATE token_ledger SET status = 'settled', actual_usd = %s, billed_units = %s WHERE id = %s",
            (usd.quantize(Decimal("0.000001"), "ROUND_UP"), characters, ledger_id))

    def _release(self, ledger_id, worst: Decimal) -> None:
        self.conn.execute("UPDATE token_ledger SET status = 'released' WHERE id = %s", (ledger_id,))
        self.run_spent_usd -= worst

    def _gemini(self, spec: TaskSpec, output: type[T], input_hash: str, video_id, topic_id) -> T | None:
        """Use a packet that has already arrived. Never waits."""
        packet = self.conn.execute(
            "SELECT id, response FROM gemini_packets WHERE step = %s AND input_hash = %s AND response IS NOT NULL "
            "AND consumed_at IS NULL AND video_id IS NOT DISTINCT FROM %s AND topic_id IS NOT DISTINCT FROM %s",
            (spec.name, input_hash, video_id, topic_id)).fetchone()
        if not packet:
            return None
        try:
            result = output.model_validate(packet["response"])
        except ValidationError:
            return None
        step = f"llm:{spec.name}"
        with self.conn.transaction():
            ledger_id = self._reserve(self._next_key(video_id, step, input_hash), video_id, "gemini_async_bridge",
                                      "gemini_async_bridge", "gemini-app", step, Decimal(0))
            self.conn.execute("UPDATE token_ledger SET status = 'settled', actual_usd = 0 WHERE id = %s",
                              (ledger_id,))
            self.conn.execute("UPDATE gemini_packets SET consumed_at = now() WHERE id = %s", (packet["id"],))
            self._store(video_id, step, input_hash, result)
        return result


def packet_hash(spec: TaskSpec, data: Any, output: type[BaseModel], prefix: str = "") -> str:
    """What a pasted packet answers. No model is in it: the same paste is good with or without a key."""
    return digest({"task": spec.name, "v": spec.version, "system": spec.system, "payload": data, "prefix": prefix,
                   "output": output.model_json_schema()})


def system_prompt(spec: TaskSpec, output: type[BaseModel]) -> str:
    schema = json.dumps(output.model_json_schema(), separators=(",", ":"))
    return f"{spec.system}\nThe JSON must match this JSON Schema:\n{schema}"


def _json_part(text: str) -> str:
    """Drop code fences or prose around the object; validation still decides whether it is right."""
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text.strip()

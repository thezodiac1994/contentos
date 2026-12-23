"""ModelRouter (spec section 7): every paid call is reserved against the caps before it is made."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID

import psycopg
import yaml
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ValidationError

from contentos.db import ROOT
from contentos.router.providers import Completion, ModelRequest, Provider, ProviderUnavailable
from contentos.router.tasks import TASKS, TIER_MODELS, TaskSpec

T = TypeVar("T", bound=BaseModel)
PRICE_BOOK = Path(os.environ.get("CONTENTOS_PRICE_BOOK", ROOT / "policies" / "price_book.yaml"))


class SpendCapExceeded(Exception):
    pass


class InvalidModelOutput(Exception):
    pass


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class PriceBook:
    version: str
    models: dict[str, dict]
    search_usd: Decimal

    @classmethod
    def load(cls, path: Path = PRICE_BOOK) -> PriceBook:
        data = yaml.safe_load(path.read_text())
        return cls(data["version"], data["models"], Decimal(str(data["web_search_per_call"])))

    def _rate(self, model: str, key: str) -> Decimal:
        return Decimal(str(self.models[model][key])) / 1_000_000

    def worst_case(self, request: ModelRequest) -> Decimal:
        # A token is at least one byte, so byte length bounds the token count from above.
        prompt = len((request.system + request.prompt).encode())
        prefix = len(request.prefix.encode())
        # Search results enter the input; allow a generous block per search.
        prompt += request.max_searches * 10_000
        return (prompt * self._rate(request.model, "input_per_mtok")
                + prefix * max(self._rate(request.model, "cache_write_per_mtok"),
                               self._rate(request.model, "input_per_mtok"))
                + request.max_output_tokens * self._rate(request.model, "output_per_mtok")
                + request.max_searches * self.search_usd)

    def actual(self, model: str, c: Completion) -> Decimal:
        return (c.input_tokens * self._rate(model, "input_per_mtok")
                + c.cached_tokens * self._rate(model, "cache_read_per_mtok")
                + c.cache_write_tokens * self._rate(model, "cache_write_per_mtok")
                + c.output_tokens * self._rate(model, "output_per_mtok")
                + c.searches * self.search_usd)


class ModelRouter:
    """`providers` maps a price-book provider name (e.g. "anthropic") to its adapter."""

    def __init__(self, conn: psycopg.Connection, providers: dict[str, Provider], prices: PriceBook | None = None,
                 tier_models: dict[str, list[str]] | None = None):
        self.conn = conn
        self.providers = providers
        self.prices = prices or PriceBook.load()
        self.tier_models = tier_models or TIER_MODELS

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
        if not models:
            raise ProviderUnavailable(f"no provider is configured for tier {spec.tier}")
        input_hash = digest({
            "task": task, "v": spec.version, "system": spec.system, "payload": data, "prefix": prefix,
            "output": output.model_json_schema(), "model": models[0],
            # Results from a fake must never be replayed to a real caller.
            "fake": self.provider_for(models[0]).is_fake,
        })
        step = f"llm:{task}"
        row = self.conn.execute(
            "SELECT output FROM job_steps WHERE video_id IS NOT DISTINCT FROM %s AND step = %s "
            "AND input_hash = %s AND status = 'succeeded'", (video_id, step, input_hash)).fetchone()
        if row:
            return output.model_validate(row["output"])

        if spec.gemini_allowed:
            result = self._gemini(spec, output, input_hash, video_id, topic_id)
            if result is not None:
                return result

        prompt = json.dumps(data, sort_keys=True, ensure_ascii=False)
        text = self._call(spec, models, prompt, prefix, video_id, step, input_hash)
        try:
            result = output.model_validate_json(_strip_fences(text))
        except ValidationError as first:
            repair = TASKS["json_repair"]
            fix = json.dumps({"schema": output.model_json_schema(), "text": text, "errors": str(first)})
            text = self._call(repair, self.models_for(repair.name), fix, "", video_id, f"{step}:repair", input_hash)
            try:
                result = output.model_validate_json(_strip_fences(text))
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

    def _call(self, spec: TaskSpec, models: list[str], prompt: str, prefix: str, video_id, step: str,
              input_hash: str) -> str:
        outage: Exception | None = None
        for model in models:
            provider = self.provider_for(model)
            request = ModelRequest(spec.name, model, spec.system, prefix, prompt, spec.max_output_tokens,
                                   spec.max_searches)
            ledger_id = self._reserve(self._next_key(video_id, step, input_hash), video_id, spec.tier,
                                      self.prices.models[model]["provider"], model, step,
                                      self.prices.worst_case(request))
            try:
                c = provider.complete(request)
            except ProviderUnavailable as e:
                self.conn.execute("UPDATE token_ledger SET status = 'released' WHERE id = %s", (ledger_id,))
                outage = e
                continue
            # Any other exception leaves the reservation counted: the provider may have billed it.
            self.conn.execute(
                "UPDATE token_ledger SET status = 'settled', actual_usd = %s, input_tokens = %s, "
                "cached_tokens = %s, cache_write_tokens = %s, output_tokens = %s WHERE id = %s",
                (self.prices.actual(model, c), c.input_tokens, c.cached_tokens, c.cache_write_tokens,
                 c.output_tokens, ledger_id))
            return c.text
        raise ProviderUnavailable(f"{spec.name}: every provider is unavailable") from outage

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


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    return text

"""3-tier LLM failover and repeat-fault escalation helper for ContentOS.

Tuned to the $5-$10/video quality ceiling:
- Tier 1 (fast draft / low-cost): initial pass
- Tier 2 (primary reasoning): fallback or first escalation
- Tier 3 (stronger escalation): triggered when the same ``rule_id`` fails
  twice in a row on the same scene

Emits typed ``Fault`` metadata on exhaustion instead of silent fallbacks.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any

from contentos.quality.faults import (
    Fault,
    FaultCategory,
    FaultSeverity,
    RecoveryAction,
)

DEFAULT_VIDEO_BUDGET_MIN_USD = Decimal("5.00")
DEFAULT_VIDEO_BUDGET_MAX_USD = Decimal("10.00")


class ModelTier(str, Enum):
    """3-tier escalation ladder aligned with ContentOS router tiers."""

    DRAFT = "tier1"
    PRIMARY = "tier2"
    ESCALATION = "tier3"


TIER_ORDER: tuple[ModelTier, ...] = (
    ModelTier.DRAFT,
    ModelTier.PRIMARY,
    ModelTier.ESCALATION,
)

DEFAULT_MODELS_BY_TIER: dict[ModelTier, tuple[str, ...]] = {
    ModelTier.DRAFT: ("gemini-2.5-flash", "claude-haiku-4-5"),
    ModelTier.PRIMARY: ("gemini-2.5-pro", "claude-sonnet-4-5"),
    ModelTier.ESCALATION: ("claude-opus-4-5", "o3"),
}


class FailoverExhaustedError(RuntimeError):
    """Raised when all tiers fail or budget cap is hit, carrying typed ``Fault`` metadata."""

    def __init__(self, message: str, *, fault: Fault, attempts: list[TierAttempt]) -> None:
        super().__init__(message)
        self.fault = fault
        self.attempts = attempts


@dataclass(frozen=True)
class TierAttempt:
    """Single attempt record inside a failover/escalation run."""

    tier: ModelTier
    model: str
    outcome: str
    error: str | None = None
    cost_usd: Decimal = Decimal("0.00")


@dataclass
class FailoverResult:
    """Successful response from ``run_with_failover``."""

    output: Any
    tier_used: ModelTier
    model_used: str
    total_cost_usd: Decimal = Decimal("0.00")
    attempts: list[TierAttempt] = field(default_factory=list)


def select_starting_tier(
    *,
    scene_id: str | None,
    rule_id: str | None,
    consecutive_rule_failures: dict[tuple[str, str], int] | None = None,
    default_tier: ModelTier = ModelTier.DRAFT,
) -> ModelTier:
    """Select starting tier, escalating to ``ModelTier.ESCALATION`` on repeat faults.

    If the same ``rule_id`` has failed >= 2 consecutive times on ``scene_id``,
    jump straight to ``ModelTier.ESCALATION`` (tier3).
    """
    if not scene_id or not rule_id or not consecutive_rule_failures:
        return default_tier
    count = consecutive_rule_failures.get((scene_id, rule_id), 0)
    if count >= 2:
        return ModelTier.ESCALATION
    if count == 1 and default_tier is ModelTier.DRAFT:
        return ModelTier.PRIMARY
    return default_tier


def record_rule_failure(
    consecutive_rule_failures: dict[tuple[str, str], int],
    *,
    scene_id: str,
    rule_id: str,
) -> int:
    """Increment and return the consecutive failure count for ``(scene_id, rule_id)``."""
    key = (scene_id, rule_id)
    new_count = consecutive_rule_failures.get(key, 0) + 1
    consecutive_rule_failures[key] = new_count
    return new_count


def clear_rule_failure(
    consecutive_rule_failures: dict[tuple[str, str], int],
    *,
    scene_id: str,
    rule_id: str,
) -> None:
    """Reset the consecutive failure counter once a scene passes ``rule_id``."""
    consecutive_rule_failures.pop((scene_id, rule_id), None)


def run_with_failover(
    invoke: Callable[[ModelTier, str], tuple[Any, Decimal] | Any],
    *,
    scene_id: str | None = None,
    rule_id: str | None = None,
    consecutive_rule_failures: dict[tuple[str, str], int] | None = None,
    models_by_tier: dict[ModelTier, Sequence[str]] | None = None,
    starting_tier: ModelTier = ModelTier.DRAFT,
    budget_ceiling_usd: Decimal = DEFAULT_VIDEO_BUDGET_MAX_USD,
    spent_usd: Decimal = Decimal("0.00"),
) -> FailoverResult:
    """Execute ``invoke(tier, model)`` across the 3-tier ladder with strict error propagation.

    ``invoke`` may return either ``output`` or ``(output, call_cost_usd)``.
    If all candidates fail or the ``budget_ceiling_usd`` ($10/video default) is
    exhausted, raises ``FailoverExhaustedError`` populated with a typed ``Fault``
    rather than falling back silently.
    """
    catalog = models_by_tier or DEFAULT_MODELS_BY_TIER
    start = select_starting_tier(
        scene_id=scene_id,
        rule_id=rule_id,
        consecutive_rule_failures=consecutive_rule_failures,
        default_tier=starting_tier,
    )
    start_idx = TIER_ORDER.index(start)
    attempts: list[TierAttempt] = []
    running_spent = Decimal(str(spent_usd))
    last_error: str | None = None

    for tier in TIER_ORDER[start_idx:]:
        for model in catalog.get(tier, ()):
            if running_spent >= budget_ceiling_usd:
                fault = Fault(
                    scene_id=scene_id,
                    rule_id=rule_id or "router.budget_ceiling_exhausted",
                    category=FaultCategory.DAY_CAP,
                    severity=FaultSeverity.BLOCKER,
                    evidence=(
                        f"Video spend ${running_spent:.2f} reached ceiling "
                        f"${budget_ceiling_usd:.2f} before calling {tier.value}/{model}."
                    ),
                    fix_instruction="Approve higher spend cap or resolve the failing scene manually.",
                    recovery_action=RecoveryAction.APPROVE_CAP,
                    attempt_history=[
                        {
                            "attempt": idx + 1,
                            "action": RecoveryAction.APPROVE_CAP.value,
                            "outcome": a.outcome,
                            "note": f"{a.tier.value}/{a.model}: {a.error or 'ok'}",
                        }
                        for idx, a in enumerate(attempts)
                    ],
                )
                raise FailoverExhaustedError(
                    f"Budget ceiling ${budget_ceiling_usd:.2f} exhausted",
                    fault=fault,
                    attempts=attempts,
                )

            try:
                raw = invoke(tier, model)
                if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], (Decimal, int, float)):
                    output, call_cost = raw[0], Decimal(str(raw[1]))
                else:
                    output, call_cost = raw, Decimal("0.00")

                running_spent += call_cost
                attempts.append(
                    TierAttempt(
                        tier=tier,
                        model=model,
                        outcome="ok",
                        cost_usd=call_cost,
                    )
                )
                if consecutive_rule_failures is not None and scene_id and rule_id:
                    clear_rule_failure(consecutive_rule_failures, scene_id=scene_id, rule_id=rule_id)
                return FailoverResult(
                    output=output,
                    tier_used=tier,
                    model_used=model,
                    total_cost_usd=running_spent - Decimal(str(spent_usd)),
                    attempts=attempts,
                )
            except Exception as exc:  # noqa: BLE001 - intentional failover boundary, re-raised as typed Fault
                last_error = f"{type(exc).__name__}: {exc}"
                attempts.append(
                    TierAttempt(
                        tier=tier,
                        model=model,
                        outcome="error",
                        error=last_error,
                    )
                )

    fault = Fault(
        scene_id=scene_id,
        rule_id=rule_id or "router.failover_exhausted",
        category=FaultCategory.INFRA_RENDER,
        severity=FaultSeverity.BLOCKER,
        evidence=f"All failover tiers exhausted starting at {start.value}. Last error: {last_error}",
        fix_instruction="Inspect provider availability/errors and retry once healthy; do not silently accept fallback output.",
        recovery_action=RecoveryAction.RETRY_CLEAR_JOBS,
        stderr_snippet=last_error,
        attempt_history=[
            {
                "attempt": idx + 1,
                "action": RecoveryAction.RETRY_CLEAR_JOBS.value,
                "outcome": a.outcome,
                "note": f"{a.tier.value}/{a.model}: {a.error or 'ok'}",
            }
            for idx, a in enumerate(attempts)
        ],
    )
    raise FailoverExhaustedError(
        f"All failover tiers exhausted (last error: {last_error})",
        fault=fault,
        attempts=attempts,
    )

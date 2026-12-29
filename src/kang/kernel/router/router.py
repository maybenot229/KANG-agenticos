"""The Model Router (D010, ADR-038) — `TaskSpec` in, `ModelResult` out,
never a model name from the caller.

Layer: kernel.
Constitutional home: 04_ARCHITECTURE D010 (fallback chains + circuit
breakers; structured-output discipline is delegated to the adapter —
the Router doesn't know or care whether a call asked for structured
output, only whether it succeeded or raised), 05_AGENTS §9 (`model.*`:
"Via Model Router only... direct provider SDK access is architecturally
absent from the runtime" — this class is the only door), AG-008 (every
call logged to `model_call`, and caps enforced before each paid call by
`BudgetGate` — ADR-061), ADR-038 D4
(privacy-tier fail-closed, the circuit breaker's exact shape).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable, TypeVar

from pydantic import BaseModel

from kang.domain.ports.clock import Clock
from kang.domain.ports.model_call import ModelCall, ModelCallStore
from kang.domain.ports.model_provider import (
    BudgetRefused,
    EmbeddingResult,
    ModelProvider,
    ModelResult,
    NoProviderAvailable,
    ProviderRefused,
    ProviderTimedOut,
    ProviderUnavailable,
    TaskSpec,
)
from kang.domain.ports.provider_config import ProviderEntry, ProvidersConfig
from kang.kernel.router.budget import BudgetGate

__all__ = ["Router"]

_Result = TypeVar("_Result")

_logger = logging.getLogger(__name__)


class Router:
    """Routes a `TaskSpec` to a provider via `providers.toml`'s chain for
    its `task_class`, honoring `privacy_tier` (fails closed) and a
    per-provider circuit breaker. Every attempt, success or failure, is
    logged to `model_call` (AG-008's ledger half)."""

    def __init__(
        self,
        config: ProvidersConfig,
        providers: dict[str, ModelProvider],
        calls: ModelCallStore,
        clock: Clock,
    ) -> None:
        self._config = config
        self._providers = providers
        self._calls = calls
        self._clock = clock
        self._budget = BudgetGate(config, calls, clock)
        self._consecutive_failures: dict[str, int] = {}
        self._breaker_open_until: dict[str, datetime] = {}

    def route(
        self,
        spec: TaskSpec,
        prompt: str,
        response_schema: type[BaseModel] | None = None,
    ) -> ModelResult:
        """Try each candidate in `spec.task_class`'s chain, in order,
        skipping any presently circuit-broken. Raises `NoProviderAvailable`
        if no candidate can even be tried (D4: an empty/filtered chain,
        or every candidate circuit-broken) — a candidate genuinely tried
        and refused propagates its own `ProviderUnavailable`/
        `ProviderRefused` instead, since "tried and failed" and "never
        reachable to begin with" are different facts. Raises
        `BudgetRefused` when nothing was tried because the budget allows no
        reachable candidate (ADR-061 D3)."""
        entry, result = self._run_chain(
            spec,
            prompt,
            lambda provider, entry: provider.call(
                spec, entry.model, prompt, response_schema
            ),
        )
        self._log(entry, spec, "ok", result.tokens_in, result.tokens_out, result)
        return result

    def embed(
        self, spec: TaskSpec, texts: tuple[str, ...], model: str | None = None
    ) -> EmbeddingResult:
        """ADR-055 D1: embed `texts` through `spec`'s chain — the same
        privacy filter, breaker, fallback and `model_call` ledger as
        `route`. `spec.task_class` must be `embedding`; anything else is a
        caller bug, raised as `ValueError` before any provider is tried.

        ADR-056 D6: `model`, when given, keeps only chain entries serving
        that model. A vector is meaningful only inside its own model's space
        (DB-004), so a query must be embedded by the model of the version it
        searches — during a migration the chain lists both models, the
        worker takes the first, and a query pins the active one."""
        if spec.task_class != "embedding":
            raise ValueError(
                f"Router.embed needs task_class='embedding', got {spec.task_class!r}"
            )
        entry, result = self._run_chain(
            spec,
            "\n".join(texts),
            lambda provider, entry: provider.embed(spec, entry.model, texts),
            model,
        )
        self._log(entry, spec, "ok", result.tokens_in, 0, result)
        return result

    def _run_chain(
        self,
        spec: TaskSpec,
        input_text: str,
        invoke: Callable[[ModelProvider, ProviderEntry], _Result],
        model: str | None = None,
    ) -> tuple[ProviderEntry, _Result]:
        candidates = [
            c for c in self._candidates(spec) if model is None or c.model == model
        ]
        triable = [c for c in candidates if not self._breaker_is_open(c.name)]
        if not triable:
            raise NoProviderAvailable(
                f"no provider available for task_class={spec.task_class!r} "
                f"privacy_tier={spec.privacy_tier!r}"
            )

        last_error: ProviderUnavailable | None = None
        budget_refusal: str | None = None
        for index, entry in enumerate(triable):
            provider = self._providers.get(entry.name)
            if provider is None:
                continue  # configured in providers.toml, not wired at boot
            refusal = self._budget.refusal(
                spec, entry.model, provider.worst_case_cost_usd(entry.model, input_text)
            )
            if refusal is not None:
                budget_refusal = refusal
                continue  # a cheaper or local candidate may still serve
            has_next = any(
                self._providers.get(e.name) is not None for e in triable[index + 1 :]
            )
            try:
                result = invoke(provider, entry)
            except ProviderUnavailable as exc:
                last_error = exc
                self._record_failure(entry.name)
                billed = exc.billed
                outcome = "fallback" if has_next else "error"
                if isinstance(exc, ProviderTimedOut):
                    outcome = "timeout"
                self._log(
                    entry,
                    spec,
                    outcome,
                    billed.tokens_in if billed is not None else 0,
                    billed.tokens_out if billed is not None else 0,
                    billed,
                )
                continue
            except ProviderRefused:
                self._log(entry, spec, "error", 0, 0)
                raise
            self._record_success(entry.name)
            return entry, result

        if last_error is not None:
            raise last_error
        if budget_refusal is not None:
            _logger.warning(
                "model call refused by the budget",
                extra={"task_class": spec.task_class, "reason": budget_refusal},
            )
            raise BudgetRefused(budget_refusal)
        raise NoProviderAvailable(
            f"no wired provider for task_class={spec.task_class!r} "
            f"privacy_tier={spec.privacy_tier!r}"
        )

    def _candidates(self, spec: TaskSpec) -> tuple[ProviderEntry, ...]:
        chain = self._config.chain_for(spec.task_class)
        if spec.privacy_tier == "private":
            # D4: fails closed — never a cloud provider for private
            # content, even if the chain has one configured.
            return tuple(entry for entry in chain if entry.local_only)
        return chain

    def _breaker_is_open(self, name: str) -> bool:
        open_until = self._breaker_open_until.get(name)
        if open_until is None:
            return False
        if self._clock.now() >= open_until:
            del self._breaker_open_until[name]
            self._consecutive_failures[name] = 0
            return False
        return True

    def _record_failure(self, name: str) -> None:
        count = self._consecutive_failures.get(name, 0) + 1
        self._consecutive_failures[name] = count
        if count >= self._config.circuit_breaker_failure_threshold:
            self._breaker_open_until[name] = self._clock.now() + timedelta(
                seconds=self._config.circuit_breaker_cooldown_s
            )

    def _record_success(self, name: str) -> None:
        self._consecutive_failures[name] = 0

    def _log(
        self,
        entry: ProviderEntry,
        spec: TaskSpec,
        outcome: str,
        tokens_in: int,
        tokens_out: int,
        result: ModelResult | EmbeddingResult | None = None,
    ) -> None:
        self._calls.record(
            ModelCall(
                provider=entry.name,
                model=entry.model,
                task_class=spec.task_class,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=result.cost_usd if result is not None else 0.0,
                latency_ms=result.latency_ms if result is not None else 0,
                outcome=outcome,
                at=self._clock.now().isoformat(),
            )
        )

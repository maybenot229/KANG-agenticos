"""The budget caps, enforced by the Router (AG-008, ADR-061; 18 §3 M7's gate
"budget cap enforcement tested") — against fakes, zero network."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from kang.adapters.fakes.clock import FakeClock
from kang.adapters.fakes.model_provider import FakeModelCallStore, FakeModelProvider
from kang.domain.ports.model_call import ModelCall
from kang.domain.ports.model_provider import (
    BudgetRefused,
    ModelResult,
    NoProviderAvailable,
    ProviderTimedOut,
    ProviderUnavailable,
    TaskSpec,
)
from kang.domain.ports.provider_config import ProviderEntry, ProvidersConfig
from kang.kernel.router.router import Router

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
CHAT = TaskSpec("deep_reasoning", "normal", 100, "interactive")
BACKGROUND = TaskSpec("deep_reasoning", "normal", 100, "background")


def _result(cost: float) -> ModelResult:
    return ModelResult("hi", None, 10, 10, cost, 1)


def _paid(cost: float = 0.25, worst: float | None = 0.5) -> FakeModelProvider:
    provider = FakeModelProvider(result=_result(cost))
    provider.worst_case_usd = worst
    return provider


def _ledger(
    spent: float, task_class: str = "routine", at: str = "2026-12-02T00:00:00+00:00"
) -> FakeModelCallStore:
    calls = FakeModelCallStore()
    calls.record(
        ModelCall("anthropic", "m", task_class, 1, 1, spent, 1, "ok", at),
    )
    return calls


def _router(calls, provider, *, cap=50.0, class_caps=None, clock=None) -> Router:
    config = ProvidersConfig(
        chains={"deep_reasoning": (ProviderEntry("paid", "m1"),)},
        monthly_cap_usd=cap,
        per_task_class_cap_usd_by_class=class_caps or {},
    )
    return Router(config, {"paid": provider}, calls, clock or FakeClock(NOW))


@pytest.mark.parametrize("worst", [0.3, 0.5, 1.7])
@pytest.mark.parametrize("share_used", [0.1, 0.6, 1.0])
@pytest.mark.parametrize("cap", [1.0, 5.0, 50.0])
def test_recorded_spend_never_passes_the_monthly_cap(cap, share_used, worst):
    # The property M7's gate asks for: call until refused, whatever the call
    # sizes, and the ledger is still at or under the cap.
    calls = FakeModelCallStore()
    provider = _paid(cost=worst * share_used, worst=worst)
    router = _router(calls, provider, cap=cap)
    for _ in range(2000):
        try:
            router.route(CHAT, "hello")
        except BudgetRefused:
            break
    else:
        pytest.fail("never refused")
    spent = sum(call.cost_usd for call in calls.calls)
    assert cap - worst < spent <= cap + 1e-9


def test_a_refused_call_reaches_no_provider_and_writes_no_ledger_row():
    calls, provider = _ledger(49.8), _paid(worst=0.5)
    with pytest.raises(BudgetRefused, match=r"\$50\.00.*\$49\.80.*monthly_cap_usd"):
        _router(calls, provider).route(CHAT, "hello")
    assert provider.calls == []
    assert len(calls.calls) == 1


def test_a_task_class_stops_at_its_own_cap_and_says_which():
    calls = _ledger(29.8, task_class="deep_reasoning")
    router = _router(calls, _paid(worst=0.5), class_caps={"deep_reasoning": 30.0})
    with pytest.raises(BudgetRefused, match=r"'deep_reasoning'.*\$30\.00"):
        router.route(CHAT, "hello")


def test_another_class_does_not_use_up_this_class_cap():
    calls = _ledger(29.8, task_class="routine")
    router = _router(calls, _paid(worst=0.5), class_caps={"deep_reasoning": 30.0})
    assert router.route(CHAT, "hello").text == "hi"


def test_at_95_percent_only_interactive_calls_are_made():
    calls, provider = _ledger(47.5), _paid(worst=0.5)
    router = _router(calls, provider)
    with pytest.raises(BudgetRefused, match="background"):
        router.route(BACKGROUND, "hello")
    assert router.route(CHAT, "hello").text == "hi"


def test_below_95_percent_background_calls_are_made():
    router = _router(_ledger(47.4), _paid(worst=0.5))
    assert router.route(BACKGROUND, "hello").text == "hi"


def test_the_budget_resets_with_the_utc_month():
    clock = FakeClock(datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
    router = _router(_ledger(50.0), _paid(), clock=clock)
    with pytest.raises(BudgetRefused):
        router.route(CHAT, "hello")
    clock.advance(1)
    assert router.route(CHAT, "hello").text == "hi"


def test_a_model_with_no_price_is_refused_not_run_uncounted():
    provider = _paid(worst=None)
    with pytest.raises(BudgetRefused, match="no price for the model 'm1'"):
        _router(FakeModelCallStore(), provider).route(CHAT, "hello")
    assert provider.calls == []


def test_with_no_monthly_cap_paid_calls_are_off_and_free_ones_are_not():
    with pytest.raises(BudgetRefused, match="no monthly budget is set"):
        _router(FakeModelCallStore(), _paid(), cap=None).route(CHAT, "hello")
    free = FakeModelProvider()
    assert _router(FakeModelCallStore(), free, cap=None).route(CHAT, "hello")


def test_an_exhausted_budget_still_lets_a_free_candidate_serve():
    paid, free = _paid(), FakeModelProvider()
    config = ProvidersConfig(
        chains={
            "deep_reasoning": (
                ProviderEntry("paid", "m1"),
                ProviderEntry("free", "m2", local_only=True),
            )
        },
        monthly_cap_usd=50.0,
    )
    router = Router(config, {"paid": paid, "free": free}, _ledger(50.0), FakeClock(NOW))
    assert router.route(BACKGROUND, "hello").text == "ok"
    assert paid.calls == [] and len(free.calls) == 1


def test_embeddings_pass_the_same_gate():
    provider = _paid()
    config = ProvidersConfig(
        chains={"embedding": (ProviderEntry("paid", "m"),)}, monthly_cap_usd=50.0
    )
    router = Router(config, {"paid": provider}, _ledger(50.0), FakeClock(NOW))
    with pytest.raises(BudgetRefused):
        router.embed(TaskSpec("embedding", "normal", 1, "background"), ("a",))
    assert provider.embed_calls == []


def test_a_failed_call_that_was_billed_counts_toward_the_cap():
    calls, provider = FakeModelCallStore(), _paid(worst=0.5)
    provider.queue(ProviderUnavailable("empty answer", billed=_result(0.4)))
    router = _router(calls, provider, cap=0.8)
    with pytest.raises(ProviderUnavailable):
        router.route(CHAT, "hello")
    assert [(c.outcome, c.cost_usd) for c in calls.calls] == [("error", 0.4)]
    with pytest.raises(BudgetRefused):
        router.route(CHAT, "hello")


def test_timeouts_use_up_the_budget_at_their_worst_case():
    calls, provider = FakeModelCallStore(), _paid(worst=0.5)
    provider.queue(ProviderTimedOut("no answer", 0.5))
    router = _router(calls, provider, cap=0.9)
    with pytest.raises(ProviderTimedOut):
        router.route(CHAT, "hello")
    assert [(c.outcome, c.cost_usd) for c in calls.calls] == [("timeout", 0.5)]
    with pytest.raises(BudgetRefused):
        router.route(CHAT, "hello")


def test_a_budget_refusal_degrades_every_caller_that_handles_no_provider():
    # Search and the embedding pass catch NoProviderAvailable (ADR-055/056).
    assert issubclass(BudgetRefused, NoProviderAvailable)

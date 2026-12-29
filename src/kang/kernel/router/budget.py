"""The budget gate — AG-008's caps, checked before a paid model call.

Layer: kernel.
Constitutional home: 05_AGENTS §12 AG-008 (the hierarchy and the ladder:
"all enforced by the Model Router"), 05 §13 (a budget refusal "states which
constraint applied, in one sentence, with a pointer" — every sentence below
reaches Kang verbatim), docs/adr/061-budget-cap-enforcement.md.

Built: the monthly cap, the per-task-class caps, and the 95% rung. Not
built, and named there: the 80% confirmation rung and the emergency reserve
(neither has a caller), so the monthly cap is a hard stop.
"""

from __future__ import annotations

from datetime import datetime, timezone

from kang.domain.ports.clock import Clock
from kang.domain.ports.model_call import ModelCallStore
from kang.domain.ports.model_provider import TaskSpec
from kang.domain.ports.provider_config import ProvidersConfig

__all__ = ["BudgetGate"]

# AG-008's own number: at 95% of the monthly cap "only user-sync invocations
# get models".
_INTERACTIVE_ONLY_SHARE = 0.95


def _month_start(now: datetime) -> str:
    """The first day of `now`'s UTC month, as the prefix every ledger `at`
    in that month sorts at or after (`at` is a UTC ISO-8601 string)."""
    return now.astimezone(timezone.utc).strftime("%Y-%m-01")


class BudgetGate:
    """Decides, from the ledger and the call's worst-case cost, whether a
    call may be made. Counting the worst case first is what keeps recorded
    spend under the cap, rather than one call over it."""

    def __init__(
        self, config: ProvidersConfig, calls: ModelCallStore, clock: Clock
    ) -> None:
        self._config = config
        self._calls = calls
        self._clock = clock

    def refusal(
        self, spec: TaskSpec, model: str, worst_case_usd: float | None
    ) -> str | None:
        """Why this call may not be made, or None when it may. A call that
        cannot cost anything (a local provider) is never refused."""
        if worst_case_usd == 0.0:
            return None
        if worst_case_usd is None:
            return (
                f"KANG has no price for the model '{model}', so it can't count "
                "the cost against your budget and won't call it. Check the model "
                "name in providers.toml."
            )
        cap = self._config.monthly_cap_usd
        if cap is None:
            return (
                "Paid model calls are off because no monthly budget is set. Set "
                "monthly_cap_usd under [budget] in providers.toml."
            )
        by_class = self._calls.spent_since(_month_start(self._clock.now()))
        return self._monthly_refusal(
            spec, cap, sum(by_class.values()), worst_case_usd
        ) or self._class_refusal(
            spec.task_class, by_class.get(spec.task_class, 0.0), worst_case_usd
        )

    def _monthly_refusal(
        self, spec: TaskSpec, cap: float, spent: float, worst_case_usd: float
    ) -> str | None:
        if spent + worst_case_usd > cap:
            return (
                f"This call could take model spend past your ${cap:.2f} monthly "
                f"budget (${spent:.2f} used), so KANG didn't make it. The budget "
                "resets on the 1st (UTC); the limit is monthly_cap_usd in "
                "providers.toml."
            )
        if (
            spec.latency_tolerance != "interactive"
            and spent >= cap * _INTERACTIVE_ONLY_SHARE
        ):
            return (
                f"Model spend is at ${spent:.2f} of your ${cap:.2f} monthly "
                "budget, so background model calls are paused and what's left is "
                "kept for you. The limit is monthly_cap_usd in providers.toml."
            )
        return None

    def _class_refusal(
        self, task_class: str, spent: float, worst_case_usd: float
    ) -> str | None:
        cap = self._config.per_task_class_cap_usd_by_class.get(task_class)
        if cap is None or spent + worst_case_usd <= cap:
            return None
        return (
            f"This call could take '{task_class}' model spend past its "
            f"${cap:.2f} monthly budget (${spent:.2f} used), so KANG didn't make "
            f"it. The budget resets on the 1st (UTC); the limit is {task_class} "
            "under [budget.per_task_class_cap_usd] in providers.toml."
        )

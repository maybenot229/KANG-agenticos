"""Task deferral end to end through a real Core (FR-002, ADR-059).

The claim: a deferred task leaves the plan, stays out until its return day,
comes back open on that day, and is never lost — and "today" is Kang's local
day, not the UTC one.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from kang.adapters.fakes.clock import FakeClock
from kang.adapters.sqlite.connection import open_connection
from kang.api.dispatch import ApiRequest
from kang.kernel.runtime.composition import build_core
from kang.kernel.runtime.scheduler_wiring import make_planning_day

DEFAULTS = Path(__file__).resolve().parents[3] / "config" / "defaults"


def _seed_config(kang_home: Path) -> None:
    config = kang_home / "config"
    config.mkdir(parents=True, exist_ok=True)
    for name in ("permissions.toml", "kang.toml"):
        (config / name).write_text(
            (DEFAULTS / name).read_text(encoding="utf-8"), encoding="utf-8"
        )


@pytest.fixture
def call(tmp_path):
    _seed_config(tmp_path)
    core = build_core(tmp_path)
    session = core.mint_first_party_session()
    keys = iter(range(1000))

    def _call(operation, **params):
        response = core.dispatcher.dispatch(
            ApiRequest(
                operation, params, session.token, idempotency_key=f"k{next(keys)}"
            )
        )
        assert response["ok"] is True, response
        return response["result"]

    yield _call
    core.close()


def _status(kang_home: Path, task_id: str) -> str:
    # `task.get` is served by the read pool (ADR-036 D4), not `dispatch()`.
    conn = open_connection(kang_home / "kang.db")
    try:
        return conn.execute(
            "SELECT status FROM task WHERE id = ?", (task_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_a_deferred_quest_leaves_the_plan_and_returns_on_its_day(call, tmp_path):
    task_id = call("task.create", title="Olympiad drill", priority=1)["task_id"]
    assert call("plan.generate")["quest_ids"] == [task_id]

    until = date.fromisoformat(call("task.defer", id=task_id)["deferred_until"])
    today = (until - timedelta(days=1)).isoformat()

    assert call("plan.generate")["plan_date"] == today
    assert call("plan.generate")["quest_ids"] == []
    assert _status(tmp_path, task_id) == "deferred"

    back = call("plan.generate", plan_date=until.isoformat())
    assert back["quest_ids"] == back["stamped"] == [task_id]
    assert _status(tmp_path, task_id) == "open"
    # stamped once: the second run of the same day changes nothing
    assert call("plan.generate", plan_date=until.isoformat())["stamped"] == []


def test_a_returned_task_that_did_not_fit_is_still_there_the_next_day(call):
    late = call("task.create", title="low priority", priority=5)["task_id"]
    until = date.fromisoformat(call("task.defer", id=late)["deferred_until"])
    ahead = [
        call("task.create", title=f"first {n}", priority=1)["task_id"] for n in range(5)
    ]
    crowded = call("plan.generate", plan_date=until.isoformat())
    assert late not in crowded["quest_ids"]
    assert crowded["deferred_count"] == 1

    for task_id in ahead:
        call("task.complete", id=task_id)
    next_day = (until + timedelta(days=1)).isoformat()
    assert call("plan.generate", plan_date=next_day)["quest_ids"] == [late]


class TestPlanningDay:
    """ADR-059 D4."""

    # 05:45 in Kuching on 28 December, the morning trigger's own time
    MORNING = datetime(2026, 12, 27, 21, 45, tzinfo=timezone.utc)

    def test_the_morning_plan_is_dated_by_kangs_day(self, tmp_path):
        _seed_config(tmp_path)
        assert make_planning_day(tmp_path, FakeClock(self.MORNING))() == date(
            2026, 12, 28
        )

    def test_without_a_config_the_day_is_the_utc_one(self, tmp_path):
        assert make_planning_day(tmp_path, FakeClock(self.MORNING))() == date(
            2026, 12, 27
        )

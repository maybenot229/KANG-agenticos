"""Task service invariants (07 §5.2 CHECK constraints, mirrored in domain)."""

from __future__ import annotations

from datetime import date

import pytest

from kang.adapters.fakes.clock import FakeClock
from kang.domain.tasks import (
    TaskDraft,
    TaskValidationError,
    complete_task,
    create_task,
    defer_task,
    plan_task,
)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _task(clock: FakeClock, **draft_overrides):
    draft = TaskDraft(**{"title": "a title", **draft_overrides})
    return create_task(draft, task_id="task-0001", clock=clock, device_id="device-test")


def test_create_stamps_the_sync_quartet(clock):
    task = _task(clock)
    assert task.created_at == clock.now()
    assert task.updated_at == clock.now()
    assert task.device_id == "device-test"
    assert task.revision == 1


def test_create_defaults_match_schema_defaults(clock):
    task = _task(clock)
    assert task.status == "open"
    assert task.priority == 3


def test_empty_title_rejected(clock):
    with pytest.raises(TaskValidationError):
        _task(clock, title="   ")


def test_unknown_status_rejected(clock):
    with pytest.raises(TaskValidationError):
        _task(clock, status="paused")


@pytest.mark.parametrize("priority", [0, 6, -1])
def test_priority_out_of_bounds_rejected(clock, priority):
    with pytest.raises(TaskValidationError):
        _task(clock, priority=priority)


def test_complete_sets_status_and_completion_time(clock):
    task = _task(clock)
    clock.advance(3600)
    done = complete_task(task, clock)
    assert done.status == "done"
    assert done.completed_at == clock.now()
    assert done.updated_at == clock.now()  # a real mutation, not just completed_at
    assert task.status == "open"  # snapshots are immutable


def test_completing_a_done_task_rejected(clock):
    done = complete_task(_task(clock), clock)
    with pytest.raises(TaskValidationError):
        complete_task(done, clock)


TODAY = date(2026, 3, 2)


@pytest.mark.parametrize("status", ["open", "scheduled", "deferred"])
def test_defer_sets_the_status_and_the_return_day(clock, status):
    task = _task(clock, status=status)
    clock.advance(60)
    deferred = defer_task(task, date(2026, 3, 9), TODAY, clock)
    assert deferred.status == "deferred"
    assert deferred.plan_date == "2026-03-09"
    assert deferred.updated_at == clock.now()


@pytest.mark.parametrize("until", [TODAY, date(2026, 3, 1)])
def test_defer_to_today_or_earlier_rejected(clock, until):
    with pytest.raises(TaskValidationError):
        defer_task(_task(clock), until, TODAY, clock)


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_defer_a_finished_task_rejected(clock, status):
    with pytest.raises(TaskValidationError):
        defer_task(_task(clock, status=status), date(2026, 3, 9), TODAY, clock)


def test_planning_reopens_a_deferred_task_and_keeps_other_statuses(clock):
    assert plan_task(_task(clock, status="deferred"), "2026-03-09").status == "open"
    assert plan_task(_task(clock, status="scheduled"), "2026-03-09").status == (
        "scheduled"
    )

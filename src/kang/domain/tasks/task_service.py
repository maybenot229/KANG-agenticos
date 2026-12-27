"""Task domain service — invariants and transitions for the task entity.

Layer: domain/tasks (capability service; deterministic, zero I/O).
Constitutional home: 02_PRD tasks capability; 07_DATABASE §5.2 (statuses,
priority bounds); 17 §6.1 (algorithms live in domain services, never agents).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date

from kang.domain.ports.clock import Clock
from kang.domain.ports.task_store import TASK_STATUSES, Task

__all__ = [
    "EDITABLE_FIELDS",
    "TaskDraft",
    "TaskValidationError",
    "complete_task",
    "create_task",
    "defer_task",
    "plan_task",
    "task_event_payload",
    "update_task",
]

# What Kang may change by editing (ADR-060 D1). Status is absent on purpose:
# it moves only through a transition (complete, defer), never through an edit.
EDITABLE_FIELDS = ("title", "priority", "due", "notes")


class TaskValidationError(Exception):
    """A task invariant was violated. Raised before anything is persisted."""


@dataclass(frozen=True)
class TaskDraft:
    """What Kang states about a new task; the system stamps the rest
    (11 §4: beyond four parameters, it's a dataclass)."""

    title: str
    status: str = "open"
    priority: int = 3
    project_id: str | None = None
    notes: str | None = None
    due: str | None = None


def _validate(draft: TaskDraft) -> None:
    if not isinstance(draft.title, str) or not draft.title.strip():
        raise TaskValidationError("title must be non-empty")
    if draft.status not in TASK_STATUSES:
        raise TaskValidationError(f"status must be one of {TASK_STATUSES}")
    if not isinstance(draft.priority, int) or not 1 <= draft.priority <= 5:
        raise TaskValidationError("priority must be between 1 and 5")


def create_task(draft: TaskDraft, task_id: str, clock: Clock, device_id: str) -> Task:
    """Build a valid new Task with the sync quartet stamped (D009):
    created_at/updated_at from the injected clock, device_id, revision 1."""
    _validate(draft)
    now = clock.now()
    return Task(
        id=task_id,
        title=draft.title,
        status=draft.status,
        priority=draft.priority,
        project_id=draft.project_id,
        notes=draft.notes,
        due=draft.due,
        created_at=now,
        updated_at=now,
        device_id=device_id,
        revision=1,
    )


def complete_task(task: Task, clock: Clock) -> Task:
    """Return the completed snapshot; persistence bumps the revision.
    `updated_at` is stamped too (D009's sync quartet — any real mutation
    updates it), not just `completed_at`: this function predates its
    first real caller (`task.complete`, added 2026-08-09), so this was
    never exercised through a published event before — an event
    announcing the transition needs a real `occurred_at`, not the task's
    stale creation-time `updated_at`."""
    if task.status == "done":
        raise TaskValidationError(f"task {task.id} is already done")
    now = clock.now()
    return replace(task, status="done", completed_at=now, updated_at=now)


def defer_task(task: Task, until: date, today: date, clock: Clock) -> Task:
    """Return the task set aside until `until`, the day it comes back
    (ADR-059 D1/D2): `status="deferred"`, `plan_date=until`.

    The return day is not optional here. A deferral without one would be a
    task nothing ever shows again. Deferring an already-deferred task moves
    its return day; a finished task cannot be deferred."""
    if task.status in ("done", "dropped"):
        raise TaskValidationError(f"task {task.id} is {task.status}, not deferrable")
    if until <= today:
        raise TaskValidationError(
            f"until must be after today ({today.isoformat()}), got {until.isoformat()}"
        )
    return replace(
        task, status="deferred", plan_date=until.isoformat(), updated_at=clock.now()
    )


def update_task(task: Task, changes: Mapping[str, object], clock: Clock) -> Task:
    """Return the task with `changes` applied (ADR-060 D1). A field that is
    absent keeps its value; `due` and `notes` accept None, which clears them.

    `due` is stored as `YYYY-MM-DD` whatever ISO form it arrives in, because
    the Planner ranks due dates as text. A deferred task stays deferred and
    keeps its return day; a finished task is a record and is not editable."""
    if task.status in ("done", "dropped"):
        raise TaskValidationError(f"task {task.id} is {task.status}, not editable")
    unknown = sorted(set(changes) - set(EDITABLE_FIELDS))
    if unknown:
        raise TaskValidationError(f"not editable: {', '.join(unknown)}")
    if not changes:
        raise TaskValidationError(
            f"nothing to change: give one of {', '.join(EDITABLE_FIELDS)}"
        )
    fields = dict(changes)
    if fields.get("due") is not None:
        fields["due"] = _iso_day(fields["due"])
    updated = replace(task, **fields, updated_at=clock.now())
    _validate(TaskDraft(title=updated.title, priority=updated.priority))
    return updated


def _iso_day(value: object) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as exc:
        raise TaskValidationError(f"due must be an ISO date, got {value!r}") from exc


def plan_task(task: Task, plan_date: str) -> Task:
    """Return the task placed in the plan for `plan_date`. A deferred task
    whose return day has come is `open` again (ADR-059 D3); any other status
    is kept."""
    status = "open" if task.status == "deferred" else task.status
    return replace(task, status=status, plan_date=plan_date)


def task_event_payload(task: Task) -> dict:
    """The self-sufficient task payload for task.* events (EB-003): the full
    field set, so a recovery-grade replay reconstructs the row exactly. One
    source both the event producer (api) and the recovery applier agree on."""
    return {
        "id": task.id,
        "project_id": task.project_id,
        "title": task.title,
        "notes": task.notes,
        "status": task.status,
        "priority": task.priority,
        "due": task.due,
        "plan_date": task.plan_date,
        "estimate_min": task.estimate_min,
        "actual_min": task.actual_min,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
        "device_id": task.device_id,
        "revision": task.revision,
    }

"""task.create / task.get / task.complete / task.defer handlers.

Layer: api.
Constitutional home: 12_API §2/§7/§8. `task.create` follows EB-004 through
the bus: the task.created event is published on the truth the task domain
owns (principal `kernel:tasks`, EB-010) with the request's correlation_id
threaded through, and the state commit is the bus's step 3. `task.complete`
(added 2026-08-09) follows the same shape publishing `task.updated`
instead — already-registered event, ADR-004. `task.defer` (ADR-059) is the
second transition and shares that publish path.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable

from kang.api.dispatch import Handler, HandlerContext
from kang.api.errors import ApiError
from kang.domain.ports.clock import Clock
from kang.domain.ports.eventlog import EventEnvelope
from kang.domain.ports.task_store import (
    RevisionConflictError,
    Task,
    TaskNotFoundError,
    TaskStore,
)
from kang.domain.tasks import (
    TaskDraft,
    TaskValidationError,
    complete_task,
    create_task,
    defer_task,
    task_event_payload,
)
from kang.kernel.bus.bus import EventBus

__all__ = [
    "TASKS_PRINCIPAL",
    "make_task_complete_handler",
    "make_task_create_handler",
    "make_task_defer_handler",
    "make_task_get_handler",
]

TASKS_PRINCIPAL = "kernel:tasks"  # the domain that owns task truth (EB-010)


def make_task_create_handler(
    bus: EventBus,
    task_store: TaskStore,
    clock: Clock,
    new_id: Callable[[], str],
    device_id: str,
) -> Handler:
    def handler(context: HandlerContext, params: dict[str, Any]) -> dict[str, Any]:
        title = params.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ApiError("invalid_request", "task.create requires a 'title'")
        try:
            task = create_task(
                TaskDraft(title=title, priority=int(params.get("priority", 3))),
                task_id=new_id(),
                clock=clock,
                device_id=device_id,
            )
        except (TaskValidationError, ValueError) as exc:
            raise ApiError("invalid_request", str(exc)) from exc
        envelope = EventEnvelope(
            event_id=new_id(),
            type="task.created",
            occurred_at=task.created_at.isoformat(),
            principal=TASKS_PRINCIPAL,
            correlation_id=context.correlation_id,
            device_id=device_id,
            payload=task_event_payload(task),
            recovery_grade=True,
            entity_refs=({"kind": "task", "id": task.id},),
        )
        bus.publish(envelope, commit_state=lambda: task_store.create(task))
        return {"task_id": task.id, "revision": task.revision}

    return handler


def make_task_get_handler(task_store: TaskStore) -> Handler:
    def handler(context: HandlerContext, params: dict[str, Any]) -> dict[str, Any]:
        task_id = params.get("id")
        if not isinstance(task_id, str):
            raise ApiError("invalid_request", "task.get requires an 'id'")
        try:
            task = task_store.get(task_id)
        except TaskNotFoundError as exc:
            raise ApiError("not_found", f"no task {task_id}") from exc
        return {
            "id": task.id,
            "title": task.title,
            "status": task.status,
            "priority": task.priority,
            "revision": task.revision,
        }

    return handler


@dataclass(frozen=True)
class _TransitionDeps:
    """What publishing one task transition needs (11 §4)."""

    bus: EventBus
    task_store: TaskStore
    new_id: Callable[[], str]
    device_id: str


def _fetch(task_store: TaskStore, params: dict[str, Any], operation: str) -> Task:
    task_id = params.get("id")
    if not isinstance(task_id, str) or not task_id:
        raise ApiError("invalid_request", f"{operation} requires an 'id'")
    try:
        return task_store.get(task_id)
    except TaskNotFoundError as exc:
        raise ApiError("not_found", f"no task {task_id}") from exc


def _publish_transition(
    deps: _TransitionDeps, updated: Task, correlation_id: str
) -> Task:
    """Publish `task.updated` (already registered, ADR-004) under
    `kernel:tasks` and commit `updated` inside that publish (EB-004), via
    `TaskStore.update`'s optimistic-concurrency contract. Returns the
    committed snapshot.

    A stale read (fetched by the handler, changed elsewhere before this
    commits) is a genuine, if rare, race for a resident single-user Core —
    `conflict` exists precisely for it (API-006: "returns the current
    revision")."""
    # `commit_state` is a plain callable (no return value threaded through
    # `bus.publish`); capture the store's committed snapshot (revision
    # bumped) via a one-element closure cell.
    committed_box: list[Task] = []

    def _commit() -> None:
        committed_box.append(deps.task_store.update(updated))

    try:
        deps.bus.publish(
            EventEnvelope(
                event_id=deps.new_id(),
                type="task.updated",
                occurred_at=updated.updated_at.isoformat(),
                principal=TASKS_PRINCIPAL,
                correlation_id=correlation_id,
                device_id=deps.device_id,
                payload=task_event_payload(updated),
                recovery_grade=True,
                entity_refs=({"kind": "task", "id": updated.id},),
            ),
            commit_state=_commit,
        )
    except RevisionConflictError as exc:
        current = deps.task_store.get(updated.id)
        raise ApiError(
            "conflict",
            f"task {updated.id} changed since it was read",
            details={"current_revision": current.revision},
        ) from exc
    return committed_box[0]


def make_task_complete_handler(
    bus: EventBus,
    task_store: TaskStore,
    clock: Clock,
    new_id: Callable[[], str],
    device_id: str,
) -> Handler:
    """`task.complete`: open/scheduled/deferred -> done, with
    `completed_at`/`updated_at` stamped by `complete_task`."""
    deps = _TransitionDeps(bus, task_store, new_id, device_id)

    def handler(context: HandlerContext, params: dict[str, Any]) -> dict[str, Any]:
        task = _fetch(task_store, params, "task.complete")
        try:
            completed = complete_task(task, clock)
        except TaskValidationError as exc:
            raise ApiError("invalid_request", str(exc)) from exc
        committed = _publish_transition(deps, completed, context.correlation_id)
        return {
            "task_id": committed.id,
            "revision": committed.revision,
            "completed_at": committed.completed_at.isoformat(),
        }

    return handler


def make_task_defer_handler(
    bus: EventBus,
    task_store: TaskStore,
    clock: Clock,
    new_id: Callable[[], str],
    device_id: str,
    today: Callable[[], date],
) -> Handler:
    """`task.defer` (FR-002, ADR-059): set a task aside until a day. `until`
    omitted means tomorrow, computed here from Kang's local day so no client
    does date arithmetic of its own (UI-P1)."""
    deps = _TransitionDeps(bus, task_store, new_id, device_id)

    def handler(context: HandlerContext, params: dict[str, Any]) -> dict[str, Any]:
        task = _fetch(task_store, params, "task.defer")
        current_day = today()
        raw_until = params.get("until")
        try:
            until = (
                current_day + timedelta(days=1)
                if raw_until is None
                else date.fromisoformat(raw_until)
            )
            deferred = defer_task(task, until, current_day, clock)
        except (TaskValidationError, TypeError, ValueError) as exc:
            raise ApiError("invalid_request", str(exc)) from exc
        committed = _publish_transition(deps, deferred, context.correlation_id)
        return {
            "task_id": committed.id,
            "revision": committed.revision,
            "deferred_until": committed.plan_date,
        }

    return handler

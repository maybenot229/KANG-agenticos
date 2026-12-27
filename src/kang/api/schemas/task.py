"""Request/response schemas for task.* operations (ADR-010 Ruling 1).

Layer: api.
Constitutional home: 12_API §2 (the wire contract is the API layer's own
concern, distinct from domain representations — ADR-010 Ruling 1's 1A
bullet). Mirrors `domain/tasks/task_service.py`'s existing, already-enforced
invariants (title non-empty after stripping, priority 1-5) rather than
inventing new ones — these schemas describe the real contract as it already
behaves, they do not tighten it.

Proof-of-pattern pair for ADR-010's rollout (session 2026-07-31): the first
two operations to get real schemas, chosen as the simplest, most-obviously-
typed params among the currently-wired operations. Not yet attached to
dispatch validation (ADR-010 Ruling 4 is deliberately unimplemented this
session — see the session report; Ruling 4 landed for real in a later
session, exercised by every schema-attached operation since, this one
included).

`TaskCompleteRequest`/`TaskCompleteResponse` (added 2026-08-09): the
task entity's first status-transition operation — `done` is the one
transition it has (`complete_task`, `domain/tasks/task_service.py`),
mirroring `deadline.updated`'s existing `mark_alerted` pattern (fetch,
transition, publish under the domain's own principal, commit via the
store's existing optimistic-concurrency `update()`).

`TaskDeferRequest`/`TaskDeferResponse`: the second transition (ADR-059).

`TaskUpdateRequest`/`TaskListRequest` and their responses: editing a task and
finding one to edit (ADR-060).
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, field_validator

__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "TaskCompleteRequest",
    "TaskCompleteResponse",
    "TaskCreateRequest",
    "TaskCreateResponse",
    "TaskDeferRequest",
    "TaskDeferResponse",
    "TaskGetRequest",
    "TaskGetResponse",
    "TaskListItem",
    "TaskListRequest",
    "TaskListResponse",
    "TaskUpdateRequest",
    "TaskUpdateResponse",
]

# 12_API §15's standing page sizes.
DEFAULT_LIMIT = 50
MAX_LIMIT = 500


class TaskCreateRequest(BaseModel):
    """`task.create` params (operations.py::make_task_create_handler).
    `priority` bounds (1-5) mirror `domain/tasks/task_service.py::_validate`
    — an existing, already-enforced invariant, not a new one."""

    title: str
    priority: int = 3

    @field_validator("title")
    @classmethod
    def _title_not_blank_after_strip(cls, value: str) -> str:
        # Mirrors the handler's `not title.strip()` check exactly — the
        # schema must describe the real contract, never a stricter one.
        if not value.strip():
            raise ValueError("title must be non-empty")
        return value

    @field_validator("priority")
    @classmethod
    def _priority_in_domain_bounds(cls, value: int) -> int:
        # Mirrors domain/tasks/task_service.py::_validate's
        # `1 <= draft.priority <= 5` exactly.
        if not 1 <= value <= 5:
            raise ValueError("priority must be between 1 and 5")
        return value


class TaskCreateResponse(BaseModel):
    """`task.create` result (operations.py::make_task_create_handler)."""

    task_id: str
    revision: int


class TaskGetRequest(BaseModel):
    """`task.get` params (operations.py::make_task_get_handler). No
    non-empty constraint on `id`: the current handler only checks
    `isinstance(task_id, str)` — an empty string reaches `task_store.get`
    and surfaces as `not_found`, not `invalid_request`. Mirrored here
    exactly rather than tightened."""

    id: str


class TaskGetResponse(BaseModel):
    """`task.get` result (operations.py::make_task_get_handler)."""

    id: str
    title: str
    status: str
    priority: int
    revision: int


class TaskCompleteRequest(BaseModel):
    """`task.complete` params (operations.py::make_task_complete_handler).
    No non-empty constraint on `id`, mirroring `TaskGetRequest`'s own
    documented convention: an empty string reaches `task_store.get` and
    surfaces as `not_found`, not `invalid_request`."""

    id: str


class TaskCompleteResponse(BaseModel):
    """`task.complete` result
    (operations.py::make_task_complete_handler)."""

    task_id: str
    revision: int
    completed_at: str


class TaskDeferRequest(BaseModel):
    """`task.defer` params (operations.py::make_task_defer_handler).
    `until` is the day the task comes back, an ISO date; omitted means
    tomorrow. That it lies after today is the domain's rule (`defer_task`),
    not this schema's: a schema has no clock."""

    id: str
    until: str | None = None

    @field_validator("until")
    @classmethod
    def _until_is_an_iso_date(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)  # ValueError -> invalid_request
        return value


class TaskDeferResponse(BaseModel):
    """`task.defer` result (operations.py::make_task_defer_handler)."""

    task_id: str
    revision: int
    deferred_until: str


class TaskUpdateRequest(BaseModel):
    """`task.update` params (operations.py::make_task_update_handler).
    A field left out keeps its value; an explicit null clears `due` or
    `notes`. `title` and `priority` cannot be null, which the domain checks
    (`update_task`), as it does the title, priority and date rules.
    `expected_revision` is the revision the edit was made from: a stale one
    is refused with `conflict` (12_API §4), as `memory.update` does."""

    id: str
    expected_revision: int
    title: str | None = None
    priority: int | None = None
    due: str | None = None
    notes: str | None = None


class TaskUpdateResponse(BaseModel):
    """`task.update` result (operations.py::make_task_update_handler)."""

    task_id: str
    revision: int


class TaskListRequest(BaseModel):
    """`task.list` params (operations.py::make_task_list_handler). `cursor`
    is a previous page's `next_cursor`, opaque to clients (API-008). `limit`
    is clamped to 1..500."""

    limit: int | None = None
    cursor: str | None = None


class TaskListItem(BaseModel):
    """One unfinished task, with every field an edit can change. On a
    `deferred` task `plan_date` is the day it returns (ADR-059 D1)."""

    id: str
    title: str
    status: str
    priority: int
    due: str | None
    notes: str | None
    plan_date: str | None
    updated_at: str
    revision: int


class TaskListResponse(BaseModel):
    """`task.list` result, last changed first. `next_cursor` is null on the
    last page, so a client always knows whether it has seen every task."""

    tasks: list[TaskListItem]
    next_cursor: str | None

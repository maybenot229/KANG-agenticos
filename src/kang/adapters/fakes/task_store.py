"""FakeTaskStore — in-memory TaskStore, contract-paired with SqliteTaskStore.

Layer: adapters/fakes (shipped, versioned; fakes that lie are red — 13 §2.3:
the same contract suite runs against this and the real adapter).
Constitutional home: 11_CODING §5/§7 (every port has an in-memory fake).
"""

from __future__ import annotations

from dataclasses import replace

from kang.domain.ports.clock import Clock
from kang.domain.ports.task_store import (
    UNFINISHED_STATUSES,
    RevisionConflictError,
    Task,
    TaskListPosition,
    TaskNotFoundError,
)

__all__ = ["FakeTaskStore"]


class FakeTaskStore:
    """TaskStore over a dict. Mirrors the port contract exactly: optimistic
    revision checks, bump-on-update, tombstones on delete."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._tasks: dict[str, Task] = {}
        self.tombstones: list[tuple[str, str, str]] = []  # (id, entity, by)

    def create(self, task: Task) -> None:
        if task.id in self._tasks:
            raise ValueError(f"duplicate task id {task.id}")
        self._tasks[task.id] = task

    def get(self, task_id: str) -> Task:
        try:
            return self._tasks[task_id]
        except KeyError:
            raise TaskNotFoundError(task_id) from None

    def update(self, task: Task) -> Task:
        current = self.get(task.id)
        if current.revision != task.revision:
            raise RevisionConflictError(
                f"task {task.id}: expected revision {task.revision}, "
                f"store has {current.revision}"
            )
        committed = replace(
            task, updated_at=self._clock.now(), revision=task.revision + 1
        )
        self._tasks[task.id] = committed
        return committed

    def plannable(self, plan_date: str) -> list[Task]:
        return sorted(
            (
                t
                for t in self._tasks.values()
                if t.status in ("open", "scheduled")
                or (
                    t.status == "deferred"
                    and t.plan_date is not None
                    and t.plan_date <= plan_date
                )
            ),
            key=lambda t: (t.priority, t.due is None, t.due or "", t.id),
        )

    def list_unfinished(
        self, limit: int, after: TaskListPosition | None = None
    ) -> list[Task]:
        def position(at, task_id: str) -> tuple[str, str]:
            return (at.isoformat(), task_id)  # text, as SQLite compares it

        rows = [
            t
            for t in self._tasks.values()
            if t.status in UNFINISHED_STATUSES
            and (
                after is None
                or position(t.updated_at, t.id) < position(after.updated_at, after.id)
            )
        ]
        rows.sort(key=lambda t: position(t.updated_at, t.id), reverse=True)
        return rows[:limit]

    def delete(self, task_id: str, deleted_by: str) -> None:
        if task_id not in self._tasks:
            raise TaskNotFoundError(task_id)
        del self._tasks[task_id]
        self.tombstones.append((task_id, "task", deleted_by))

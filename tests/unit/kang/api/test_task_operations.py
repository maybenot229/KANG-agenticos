"""Task API handlers — `task.complete` (added 2026-08-09), the task
entity's first status-transition operation.

The claim under test: `task.complete` publishes `task.updated`
(already-registered, ADR-004, recovery-grade, full row) under
`kernel:tasks`, and the write commits only inside that publish (EB-004)
— mirroring `_publish_deadline_alert`'s established shape for
`deadline.updated`. `task.create`/`task.get` have no handler-level test
file of their own yet (a pre-existing gap, not touched here); this file
starts with `task.complete` and can grow to cover them later.
`task.defer` (ADR-059) makes the same claim and adds its return day, and
`task.update` (ADR-060) adds that a stale edit never overwrites a newer change.
`task.list` pages through every unfinished task once.
"""

from __future__ import annotations

import itertools
from datetime import date

import pytest

from kang.adapters.fakes.audit_log import FakeAuditLog
from kang.adapters.fakes.clock import FakeClock
from kang.adapters.fakes.delivery_store import FakeDeliveryStore
from kang.adapters.fakes.event_log import FakeEventLog
from kang.adapters.fakes.recovery import FakeRecoveryApplier
from kang.adapters.fakes.sleeper import FakeSleeper
from kang.adapters.fakes.task_store import FakeTaskStore
from kang.api.dispatch import HandlerContext
from kang.api.errors import ApiError
from kang.api.operations import (
    make_task_complete_handler,
    make_task_defer_handler,
    make_task_list_handler,
    make_task_update_handler,
)
from kang.domain.ports.task_store import RevisionConflictError
from kang.domain.tasks import TaskDraft, create_task
from kang.kernel.audit.service import AuditService
from kang.kernel.bus.bus import EventBus
from kang.kernel.bus.delivery import Delivery
from kang.kernel.bus.reconciliation import Reconciliation
from kang.kernel.permissions.engine import PermissionEngine

DEVICE = "device-test"


@pytest.fixture
def wiring():
    clock = FakeClock()
    ids = (f"id-{n:04d}" for n in itertools.count())
    event_log = FakeEventLog(clock)
    audit = AuditService(FakeAuditLog(), clock)
    bus = EventBus(
        event_log,
        Delivery(
            event_log,
            FakeDeliveryStore(clock),
            audit,
            dead_letter_id=lambda: "dl",
            sleeper=FakeSleeper(),
        ),
        Reconciliation(event_log, FakeRecoveryApplier(), audit, clock),
        PermissionEngine({"kernel:tasks": ("events.publish:kang",)}),
        audit,
    )
    store = FakeTaskStore(clock)
    context = HandlerContext(
        principal="kang", correlation_id="corr-1", trigger="cli", first_party=True
    )
    return {
        "bus": bus,
        "store": store,
        "clock": clock,
        "new_id": lambda: next(ids),
        "log": event_log,
        "context": context,
    }


def _seed_task(wiring, **overrides):
    task = create_task(
        TaskDraft(title="a title", **overrides),
        task_id="task-0001",
        clock=wiring["clock"],
        device_id=DEVICE,
    )
    wiring["store"].create(task)
    return task


def _complete(wiring, **params):
    handler = make_task_complete_handler(
        wiring["bus"], wiring["store"], wiring["clock"], wiring["new_id"], DEVICE
    )
    return handler(wiring["context"], params)


def _published(wiring) -> list[str]:
    return [s.envelope.type for s in wiring["log"].read_from(0)]


class TestComplete:
    def test_completes_and_publishes_task_updated(self, wiring):
        _seed_task(wiring)
        result = _complete(wiring, id="task-0001")
        assert result["task_id"] == "task-0001"
        assert result["revision"] == 2  # store bumps on update
        assert wiring["store"].get("task-0001").status == "done"
        assert _published(wiring) == ["task.updated"]

    def test_updated_event_is_recovery_grade_with_the_full_row(self, wiring):
        _seed_task(wiring)
        _complete(wiring, id="task-0001")
        (stored,) = wiring["log"].read_from(0)
        assert stored.envelope.recovery_grade is True
        assert stored.envelope.payload["status"] == "done"
        assert stored.envelope.payload["completed_at"] is not None

    def test_completed_at_is_returned(self, wiring):
        _seed_task(wiring)
        result = _complete(wiring, id="task-0001")
        assert result["completed_at"] == wiring["clock"].now().isoformat()

    def test_unknown_id_is_not_found(self, wiring):
        with pytest.raises(ApiError) as exc_info:
            _complete(wiring, id="task-ghost")
        assert exc_info.value.code == "not_found"

    def test_missing_id_is_invalid_request(self, wiring):
        with pytest.raises(ApiError) as exc_info:
            _complete(wiring, id="")
        assert exc_info.value.code == "invalid_request"

    def test_completing_an_already_done_task_is_invalid_request(self, wiring):
        _seed_task(wiring)
        _complete(wiring, id="task-0001")
        with pytest.raises(ApiError) as exc_info:
            _complete(wiring, id="task-0001")
        assert exc_info.value.code == "invalid_request"
        # The second call's failed validation must not have published or
        # committed a second event — exactly one task.updated total.
        assert _published(wiring) == ["task.updated"]

    def test_revision_conflict_from_a_concurrent_write_is_a_conflict_error(
        self, wiring, monkeypatch
    ):
        _seed_task(wiring)

        def _always_conflicts(task):
            raise RevisionConflictError("stale revision")

        monkeypatch.setattr(wiring["store"], "update", _always_conflicts)
        with pytest.raises(ApiError) as exc_info:
            _complete(wiring, id="task-0001")
        assert exc_info.value.code == "conflict"
        assert exc_info.value.details["current_revision"] == 1


TODAY = date(2026, 3, 2)


def _defer(wiring, **params):
    handler = make_task_defer_handler(
        wiring["bus"],
        wiring["store"],
        wiring["clock"],
        wiring["new_id"],
        DEVICE,
        lambda: TODAY,
    )
    return handler(wiring["context"], params)


class TestDefer:
    """`task.defer` (FR-002, ADR-059)."""

    def test_defers_to_the_given_day_and_publishes_task_updated(self, wiring):
        _seed_task(wiring)
        result = _defer(wiring, id="task-0001", until="2026-03-09")
        assert result == {
            "task_id": "task-0001",
            "revision": 2,
            "deferred_until": "2026-03-09",
        }
        assert wiring["store"].get("task-0001").status == "deferred"
        (stored,) = wiring["log"].read_from(0)
        assert stored.envelope.type == "task.updated"
        assert stored.envelope.recovery_grade is True
        assert stored.envelope.payload["status"] == "deferred"
        assert stored.envelope.payload["plan_date"] == "2026-03-09"

    def test_no_day_given_means_tomorrow_by_the_injected_day(self, wiring):
        _seed_task(wiring)
        assert _defer(wiring, id="task-0001")["deferred_until"] == "2026-03-03"

    def test_a_deferred_task_can_be_deferred_again(self, wiring):
        _seed_task(wiring)
        _defer(wiring, id="task-0001")
        result = _defer(wiring, id="task-0001", until="2026-04-01")
        assert result["deferred_until"] == "2026-04-01"

    @pytest.mark.parametrize("until", ["2026-03-02", "2026-03-01", "soon", 5])
    def test_a_day_not_after_today_or_not_a_date_is_invalid_request(
        self, wiring, until
    ):
        _seed_task(wiring)
        with pytest.raises(ApiError) as exc_info:
            _defer(wiring, id="task-0001", until=until)
        assert exc_info.value.code == "invalid_request"
        assert _published(wiring) == []

    def test_deferring_a_done_task_is_invalid_request(self, wiring):
        _seed_task(wiring)
        _complete(wiring, id="task-0001")
        with pytest.raises(ApiError) as exc_info:
            _defer(wiring, id="task-0001")
        assert exc_info.value.code == "invalid_request"

    def test_unknown_id_is_not_found(self, wiring):
        with pytest.raises(ApiError) as exc_info:
            _defer(wiring, id="task-ghost")
        assert exc_info.value.code == "not_found"


def _update(wiring, **params):
    handler = make_task_update_handler(
        wiring["bus"], wiring["store"], wiring["clock"], wiring["new_id"], DEVICE
    )
    return handler(wiring["context"], params)


class TestUpdate:
    """`task.update` (FR-002, ADR-060)."""

    def test_edits_and_publishes_the_full_row(self, wiring):
        _seed_task(wiring, notes="keep me")
        result = _update(
            wiring, id="task-0001", expected_revision=1, title="b", due="2026-03-09"
        )
        assert result == {"task_id": "task-0001", "revision": 2}
        (stored,) = wiring["log"].read_from(0)
        assert stored.envelope.type == "task.updated"
        assert stored.envelope.recovery_grade is True
        assert stored.envelope.payload["title"] == "b"
        assert stored.envelope.payload["due"] == "2026-03-09"
        assert stored.envelope.payload["notes"] == "keep me"
        assert wiring["store"].get("task-0001").title == "b"

    def test_an_edit_from_a_stale_copy_is_a_conflict_and_changes_nothing(self, wiring):
        _seed_task(wiring)
        _update(wiring, id="task-0001", expected_revision=1, title="first")
        with pytest.raises(ApiError) as exc_info:
            _update(wiring, id="task-0001", expected_revision=1, title="second")
        assert exc_info.value.code == "conflict"
        assert exc_info.value.details == {"current_revision": 2}
        assert wiring["store"].get("task-0001").title == "first"
        assert _published(wiring) == ["task.updated"]

    @pytest.mark.parametrize(
        "changes", [{}, {"title": None}, {"due": "soon"}, {"priority": 9}]
    )
    def test_a_bad_edit_is_invalid_request_and_publishes_nothing(self, wiring, changes):
        _seed_task(wiring)
        with pytest.raises(ApiError) as exc_info:
            _update(wiring, id="task-0001", expected_revision=1, **changes)
        assert exc_info.value.code == "invalid_request"
        assert _published(wiring) == []

    def test_unknown_id_is_not_found(self, wiring):
        with pytest.raises(ApiError) as exc_info:
            _update(wiring, id="task-ghost", expected_revision=1, title="x")
        assert exc_info.value.code == "not_found"


def _list(wiring, **params):
    return make_task_list_handler(wiring["store"])(wiring["context"], params)


class TestList:
    """`task.list` (ADR-060 D3)."""

    def _seed(self, wiring, count):
        for n in range(count):
            wiring["store"].create(
                create_task(
                    TaskDraft(title=f"t{n}"), f"task-{n}", wiring["clock"], DEVICE
                )
            )
            if n % 2:  # neighbours share a timestamp, so the id breaks the tie
                wiring["clock"].advance(1)

    def test_paging_reaches_every_task_once(self, wiring):
        self._seed(wiring, 7)
        seen, cursor, pages = [], None, 0
        while pages == 0 or cursor is not None:
            page = _list(wiring, limit=3, cursor=cursor)
            seen += [t["id"] for t in page["tasks"]]
            cursor, pages = page["next_cursor"], pages + 1
        assert seen == [f"task-{n}" for n in reversed(range(7))]
        assert pages == 3

    def test_a_full_last_page_offers_no_next_page(self, wiring):
        self._seed(wiring, 3)
        assert _list(wiring, limit=3)["next_cursor"] is None

    def test_a_deferred_task_is_listed_with_its_return_day(self, wiring):
        _seed_task(wiring)
        _defer(wiring, id="task-0001", until="2026-03-09")
        (task,) = _list(wiring)["tasks"]
        assert (task["status"], task["plan_date"]) == ("deferred", "2026-03-09")
        assert task["revision"] == 2

    @pytest.mark.parametrize("limit", [0, -1])
    def test_a_non_positive_limit_never_means_unlimited(self, wiring, limit):
        self._seed(wiring, 3)
        assert len(_list(wiring, limit=limit)["tasks"]) == 1

    @pytest.mark.parametrize("cursor", ["", "x", "bm90IGpzb24=", "é"])
    def test_a_cursor_it_did_not_give_is_invalid_request(self, wiring, cursor):
        with pytest.raises(ApiError) as exc_info:
            _list(wiring, cursor=cursor)
        assert exc_info.value.code == "invalid_request"

"""ADR-064 D2/D3: the digest lists what is new or finished, once per entity,
and never carries memory text."""

from __future__ import annotations

import pytest

from kang.domain.change_digest import build_digest
from kang.domain.ports.eventlog import EventEnvelope, StoredEvent


def _stored(seq: int, type_: str, payload: dict) -> StoredEvent:
    envelope = EventEnvelope(
        event_id=f"event-{seq}",
        type=type_,
        occurred_at=f"2026-01-01T00:00:0{seq}+00:00",
        principal="kernel:test",
        correlation_id="corr",
        device_id="device-test",
        payload=payload,
    )
    return StoredEvent(seq, envelope, envelope.occurred_at, "confirmed")


def _changes(*newest_first: StoredEvent) -> list[tuple]:
    return [(i.change, i.kind, i.title) for i in build_digest(newest_first)]


def test_an_entity_created_and_finished_in_one_window_is_listed_once_as_finished():
    assert _changes(
        _stored(3, "task.updated", {"id": "t1", "title": "Essay", "status": "done"}),
        _stored(2, "project.created", {"id": "p1", "name": "Robot"}),
        _stored(1, "task.created", {"id": "t1", "title": "Essay", "status": "open"}),
    ) == [("done", "task", "Essay"), ("new", "project", "Robot")]


def test_an_edit_after_creation_does_not_hide_that_the_entity_is_new():
    assert _changes(
        _stored(2, "task.updated", {"id": "t1", "title": "Essay", "status": "open"}),
        _stored(1, "task.created", {"id": "t1", "title": "Essay", "status": "open"}),
    ) == [("new", "task", "Essay")]


def test_a_task_renamed_after_creation_is_listed_under_its_new_title():
    assert _changes(
        _stored(2, "task.updated", {"id": "t1", "title": "Essay", "status": "open"}),
        _stored(1, "task.created", {"id": "t1", "title": "Esay", "status": "open"}),
    ) == [("new", "task", "Essay")]


@pytest.mark.parametrize(
    ("type_", "payload"),
    [
        ("task.updated", {"id": "t1", "title": "Essay", "status": "open"}),
        ("deadline.updated", {"id": "d1", "title": "Entry", "status": "alerted"}),
        ("deadline.approaching", {"deadline_id": "d1", "title": "Entry", "at": "x"}),
        ("notification.requested", {"notification_id": "n1", "priority": "digest"}),
        ("plan.generated", {"plan_date": "2026-01-01"}),
        ("memory.updated", {"id": "m1", "content": "secret", "status": "archived"}),
    ],
)
def test_facts_that_neither_start_nor_finish_anything_are_left_out(type_, payload):
    assert _changes(_stored(1, type_, payload)) == []


def test_a_saved_memory_is_listed_without_its_text():
    (item,) = build_digest(
        [_stored(1, "memory.saved", {"id": "m1", "content": "SECRET"})]
    )
    assert (item.change, item.kind, item.title) == ("new", "memory", None)
    assert "SECRET" not in repr(item)

"""digest.get (ADR-064): the marker resumes the digest, a lost marker and a
cut page are reported, and agent runs are counted from the marker's time."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kang.adapters.fakes.api_stores import FakeInvocationStore
from kang.adapters.fakes.clock import FakeClock
from kang.adapters.fakes.event_log import FakeEventLog
from kang.api.dispatch import HandlerContext
from kang.api.operations import make_digest_get_handler
from kang.api.registry import operation
from kang.api.schemas.digest import MAX_EVENTS, DigestGetRequest
from kang.domain.ports.invocation import Invocation
from tests.fixtures.event_log_contract import make_envelope

CONTEXT = HandlerContext(
    principal="kang", correlation_id="corr-1", trigger="cli", first_party=True
)


class _Zone:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.log = FakeEventLog(self.clock)
        self.invocations = FakeInvocationStore()
        self._handler = make_digest_get_handler(self.log, self.invocations, self.clock)

    def add_task(self, index: int) -> None:
        self.log.confirm(self.log.append(make_envelope(index)))

    def run(self, run_id: str, principal: str, outcome: str = "ok") -> None:
        now = self.clock.now().isoformat()
        self.invocations.start(
            Invocation(
                run_id, run_id, "command", "op", principal, "t", now, now, outcome
            )
        )

    def get(self, marker: dict | None = None) -> dict:
        params = {}
        if marker is not None:
            params = {"marker_event_id": marker["event_id"], "marker_at": marker["at"]}
        return self._handler(CONTEXT, params)


@pytest.fixture
def zone() -> _Zone:
    return _Zone()


def _ids(digest: dict) -> list[str]:
    return [item["entity_id"] for item in digest["items"]]


def test_without_a_marker_the_digest_covers_the_log(zone):
    zone.add_task(1)
    zone.add_task(2)
    digest = zone.get()
    assert _ids(digest) == ["task-0002", "task-0001"]
    assert digest["marker"]["event_id"] == "event-0002"
    assert digest["marker_found"] is True


def test_the_returned_marker_resumes_after_what_was_shown(zone):
    zone.add_task(1)
    marker = zone.get()["marker"]
    assert _ids(zone.get(marker)) == []
    assert zone.get(marker)["marker"]["event_id"] == marker["event_id"]
    zone.add_task(2)
    assert _ids(zone.get(marker)) == ["task-0002"]


def test_reading_the_digest_never_marks_it_as_seen(zone):
    zone.add_task(1)
    assert zone.get() == zone.get()


def test_a_marker_taken_on_an_empty_log_works(zone):
    marker = zone.get()["marker"]
    assert marker["event_id"] is None
    zone.add_task(1)
    digest = zone.get(marker)
    assert _ids(digest) == ["task-0001"]
    assert digest["marker_found"] is True


def test_a_marker_no_longer_in_the_log_is_reported_and_replaced(zone):
    lost = {"event_id": "event-gone", "at": "2025-01-01T00:00:00+00:00"}
    assert zone.get(lost)["marker"]["event_id"] is None
    zone.add_task(1)
    digest = zone.get(lost)
    assert digest["marker_found"] is False
    assert _ids(digest) == ["task-0001"]


def test_a_cut_page_says_so(zone):
    for index in range(MAX_EVENTS):
        zone.add_task(index)
    assert zone.get()["truncated"] is False
    zone.add_task(MAX_EVENTS)
    digest = zone.get()
    assert digest["truncated"] is True
    assert len(digest["items"]) == MAX_EVENTS


def test_agent_runs_are_counted_from_the_marker_time(zone):
    zone.run("before", "agent:deadline_sweep", "failed")
    marker = zone.get()["marker"]
    zone.clock.advance(60)
    zone.run("a", "agent:deadline_sweep")
    zone.run("b", "agent:backup_monitor", "failed")
    zone.run("c", "kang", "failed")
    assert zone.get()["agent_runs"] == {"total": 3, "failed": 2}
    assert zone.get(marker)["agent_runs"] == {"total": 2, "failed": 1}
    # The same instant written with another offset is the same marker.
    marker["at"] = "2026-01-01T08:00:00+08:00"
    assert zone.get(marker)["agent_runs"] == {"total": 2, "failed": 1}


@pytest.mark.parametrize("at", ["yesterday", "2026-01-01T00:00:00"])
def test_a_marker_time_that_names_no_instant_is_refused(at):
    with pytest.raises(ValidationError):
        DigestGetRequest(marker_at=at)


def test_the_digest_is_a_scoped_query():
    entry = operation("digest.get")
    assert (entry["kind"], entry["scope"]) == ("query", "digest.read")

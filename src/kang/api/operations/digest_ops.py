"""digest.get handler — the dashboard's "What changed?" zone (09_UI §4).

Layer: api.
Constitutional home: 12_API §6 (the zone is a cursor resume of the event
log), ADR-064. A pure query: the marker is the client's, so reading the
digest never marks it as seen (API-001).
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from kang.api.dispatch import Handler, HandlerContext
from kang.api.schemas.digest import MAX_EVENTS
from kang.domain.change_digest import build_digest
from kang.domain.ports.clock import Clock
from kang.domain.ports.eventlog import EventLog
from kang.domain.ports.invocation import InvocationStore

__all__ = ["make_digest_get_handler"]


def make_digest_get_handler(
    event_log: EventLog, invocations: InvocationStore, clock: Clock
) -> Handler:
    """`digest.get`: what is new or finished since the marker, and how many
    agent runs there were. A marked event that is no longer in the log is
    reported (`marker_found: false`), never passed over in silence."""

    def handler(context: HandlerContext, params: dict[str, Any]) -> dict[str, Any]:
        event_id = params.get("marker_event_id")
        marked = event_log.find_by_event_id(event_id) if event_id else None
        # One more than the page, only to learn whether the page was enough.
        events = event_log.recent_confirmed(
            after_seq=marked.seq if marked else 0, limit=MAX_EVENTS + 1
        )
        seen = events[0] if events else marked
        runs = invocations.agent_run_counts(_utc_iso(params.get("marker_at")))
        return {
            "items": [asdict(item) for item in build_digest(events[:MAX_EVENTS])],
            "agent_runs": {"total": runs.total, "failed": runs.failed},
            "marker": {
                "event_id": seen.envelope.event_id if seen else None,
                "at": clock.now().isoformat(),
            },
            "marker_found": event_id is None or marked is not None,
            "truncated": len(events) > MAX_EVENTS,
        }

    return handler


def _utc_iso(marker_at: str | None) -> str | None:
    """The marker time as the ledger writes times, so the two compare as
    text."""
    if marker_at is None:
        return None
    return datetime.fromisoformat(marker_at).astimezone(timezone.utc).isoformat()

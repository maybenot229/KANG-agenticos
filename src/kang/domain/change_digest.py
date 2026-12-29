"""Change digest — which logged facts answer "What changed?" (09_UI §4).

Layer: domain (root module: it reads facts from every capability area and
belongs to none, 17 §6). Pure, zero I/O.
Constitutional home: 09_UI §4 zone 3 ("completed/new items digest"),
12_API §6 (the zone is a cursor resume of the event log), ADR-064 D2/D3.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from kang.domain.ports.eventlog import EventEnvelope, StoredEvent

__all__ = ["DigestItem", "build_digest"]

NEW = "new"
_NEW_VERBS = ("created", "saved")

# The statuses that finish an entity, per entity kind. An `.updated` event
# carrying any other status is an edit, a plan date or an alert: not a
# "completed" item, so the digest leaves it out (ADR-064 D2).
_FINISHED_STATUSES: dict[str, tuple[str, ...]] = {
    "task": ("done", "dropped"),
    "project": ("completed",),
    "milestone": ("reached", "missed", "dropped"),
    "goal": ("achieved", "retired"),
    "deadline": ("met", "missed", "cancelled"),
}


@dataclass(frozen=True)
class DigestItem:
    """One entity that is new or finished. `change` is `new` or the finishing
    status itself. `title` is None for memory: record text never leaves the
    memory operations (ADR-064 D3)."""

    change: str
    kind: str
    entity_id: str
    title: str | None
    at: str


def _change_of(kind: str, verb: str, payload: dict) -> str | None:
    if verb in _NEW_VERBS:
        return NEW
    status = payload.get("status")
    if verb == "updated" and status in _FINISHED_STATUSES.get(kind, ()):
        return status
    return None


def _item(envelope: EventEnvelope) -> DigestItem | None:
    kind, _, verb = envelope.type.partition(".")
    change = _change_of(kind, verb, envelope.payload)
    if change is None:
        return None
    return DigestItem(
        change=change,
        kind=kind,
        entity_id=envelope.payload["id"],
        title=envelope.payload.get("title") or envelope.payload.get("name"),
        at=envelope.occurred_at,
    )


def build_digest(newest_first: Iterable[StoredEvent]) -> list[DigestItem]:
    """The new and finished items among `newest_first`, in that order, one
    per entity. The newest notable fact wins, so a task created and finished
    in the same window reads `done` once."""
    items: dict[tuple[str, str], DigestItem] = {}
    for stored in newest_first:
        item = _item(stored.envelope)
        if item is not None:
            items.setdefault((item.kind, item.entity_id), item)
    return list(items.values())

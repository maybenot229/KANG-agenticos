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


def _title(payload: dict) -> str | None:
    return payload.get("title") or payload.get("name")


def _item(envelope: EventEnvelope, title: str | None) -> DigestItem | None:
    kind, _, verb = envelope.type.partition(".")
    change = _change_of(kind, verb, envelope.payload)
    if change is None:
        return None
    return DigestItem(
        change=change,
        kind=kind,
        entity_id=envelope.payload["id"],
        title=title,
        at=envelope.occurred_at,
    )


def build_digest(newest_first: Iterable[StoredEvent]) -> list[DigestItem]:
    """The new and finished items among `newest_first`, in that order, one
    per entity. The newest notable fact wins, so a task created and finished
    in the same window reads `done` once. The title is the entity's newest
    one, which may come from a later edit that is not itself notable: Kang
    looks for a task under the name it has now (ADR-060's edits)."""
    items: dict[tuple[str, str], DigestItem] = {}
    titles: dict[tuple[str, str | None], str | None] = {}
    for stored in newest_first:
        envelope = stored.envelope
        key = (envelope.type.partition(".")[0], envelope.payload.get("id"))
        title = titles.setdefault(key, _title(envelope.payload))
        item = _item(envelope, title)
        if item is not None:
            items.setdefault((item.kind, item.entity_id), item)
    return list(items.values())

"""Request/response schemas for `digest.get` (ADR-010 Ruling 1, ADR-064).

Layer: api.
Constitutional home: 09_UI §4 zone 3 ("What changed?"), 12_API §6 (client
resume by cursor within the event log's retention).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, field_validator

__all__ = [
    "MAX_EVENTS",
    "DigestAgentRuns",
    "DigestGetRequest",
    "DigestGetResponse",
    "DigestItemView",
    "DigestMarker",
]

MAX_EVENTS = 500  # 12_API §15's standing maximum page


class DigestMarker(BaseModel):
    """How far Kang has looked: the newest event he saw, and when. The client
    keeps it and sends it back unchanged (ADR-064 D1). `event_id` is null
    when the log was empty at that moment."""

    event_id: str | None
    at: str


class DigestGetRequest(BaseModel):
    """`digest.get` params. No marker means nothing was marked as seen yet:
    the digest covers what the log holds."""

    marker_event_id: str | None = None
    marker_at: str | None = None

    @field_validator("marker_at")
    @classmethod
    def _marker_at_names_an_instant(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            offset = datetime.fromisoformat(value).tzinfo
        except ValueError as exc:
            raise ValueError("marker_at must be ISO-8601") from exc
        if offset is None:
            raise ValueError("marker_at must carry a UTC offset")
        return value


class DigestItemView(BaseModel):
    """One new or finished item. `title` is null for memory records."""

    change: str
    kind: str
    entity_id: str
    title: str | None
    at: str


class DigestAgentRuns(BaseModel):
    """Runs under an `agent:{id}` principal since the marker."""

    total: int
    failed: int


class DigestGetResponse(BaseModel):
    """`digest.get` result. `truncated` means more than MAX_EVENTS events
    followed the marker and only the newest were read. `marker_found` is
    false when the marked event is no longer in the log."""

    items: list[DigestItemView]
    agent_runs: DigestAgentRuns
    marker: DigestMarker
    marker_found: bool
    truncated: bool

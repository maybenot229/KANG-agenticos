"""A crash between the event append and the state commit never loses a
transition (15 EB-003/EB-004, crash 2-3; ADR-018).

The event is already durable when the process dies, so the next boot must
re-apply it. Run through a real Core and its real boot recovery; the crash is
the state commit dying before it writes.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from kang.adapters.sqlite.connection import open_connection
from kang.adapters.sqlite.deadline_store import SqliteDeadlineStore
from kang.adapters.sqlite.goal_store import SqliteGoalStore
from kang.adapters.sqlite.milestone_store import SqliteMilestoneStore
from kang.adapters.sqlite.project_store import SqliteProjectStore
from kang.api.dispatch import ApiRequest
from kang.kernel.runtime.composition import build_core

DEFAULTS = Path(__file__).resolve().parents[3] / "config" / "defaults"


class _Killed(BaseException):
    """Not an `Exception`: nothing in the Core may catch and tidy up after it."""


@pytest.fixture
def home(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "permissions.toml").write_text(
        (DEFAULTS / "permissions.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    return tmp_path


def _command(core, operation: str, **params) -> dict:
    session = core.mint_first_party_session()
    response = core.dispatcher.dispatch(
        ApiRequest(operation, params, session.token, idempotency_key=core.new_id())
    )
    assert response["ok"] is True, response
    return response["result"]


def _killed_at_commit(core, monkeypatch, store: type, operation: str, **params) -> None:
    def killed(self, entity):
        raise _Killed

    with monkeypatch.context() as patch:
        patch.setattr(store, "update", killed)
        with pytest.raises(_Killed):
            _command(core, operation, **params)
    core.close()


def _after_reboot(home: Path, store: type, entity_id: str):
    core = build_core(home)
    conn = open_connection(home / "kang.db")
    try:
        return store(conn, core.clock).get(entity_id)
    finally:
        conn.close()
        core.close()


@pytest.mark.parametrize(
    ("operation", "status"),
    [
        ("project.complete", "completed"),
        ("milestone.reach", "reached"),
        ("milestone.miss", "missed"),
        ("milestone.drop", "dropped"),
        ("goal.achieve", "achieved"),
        ("goal.revise", "revised"),
        ("goal.retire", "retired"),
    ],
)
def test_a_transition_killed_before_its_commit_is_applied_on_the_next_boot(
    home, monkeypatch, operation, status
):
    core = build_core(home)
    ids = {"project": _command(core, "project.create", name="p")["project_id"]}
    ids["milestone"] = _command(
        core, "milestone.create", project_id=ids["project"], title="m"
    )["milestone_id"]
    ids["goal"] = _command(core, "goal.create", title="g", horizon="year")["goal_id"]
    kind = operation.partition(".")[0]
    store = {
        "project": SqliteProjectStore,
        "milestone": SqliteMilestoneStore,
        "goal": SqliteGoalStore,
    }[kind]

    _killed_at_commit(core, monkeypatch, store, operation, id=ids[kind])

    entity = _after_reboot(home, store, ids[kind])
    assert (entity.status, entity.revision) == (status, 2)


def test_a_deadline_alert_killed_before_its_commit_is_raised_by_the_next_sweep(
    home, monkeypatch
):
    """Deadlines differ on purpose. `deadline.approaching`, the notification,
    is published only after the alert commits. Re-applying the alert at boot
    would leave the deadline `alerted` with that notification never sent; left
    `tracked`, the next sweep raises it in full."""
    core = build_core(home)
    soon = (core.clock.now() + timedelta(hours=12)).isoformat()
    deadline_id = _command(core, "deadline.create", title="d", at=soon)["deadline_id"]

    _killed_at_commit(core, monkeypatch, SqliteDeadlineStore, "deadline.sweep")

    core = build_core(home)
    try:
        assert _command(core, "deadline.sweep")["alerted"] == [deadline_id]
    finally:
        core.close()

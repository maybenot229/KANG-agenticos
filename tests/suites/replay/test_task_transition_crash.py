"""A crash between the event append and the state commit never loses a task
change (15 EB-003/EB-004, crash 2-3; ADR-059, ADR-060).

The event is already durable when the process dies, so the next boot must
re-apply it, and "What changed?" (ADR-064) must agree with the task row. Run
through a real Core and its real boot recovery; the crash is the state commit
dying before it writes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kang.adapters.sqlite.connection import open_connection
from kang.adapters.sqlite.task_store import SqliteTaskStore
from kang.api.dispatch import ApiRequest
from kang.domain.ports.clock import Clock
from kang.kernel.runtime.composition import build_core

DEFAULTS = Path(__file__).resolve().parents[3] / "config" / "defaults"


class _Killed(BaseException):
    """Not an `Exception`: nothing in the Core may catch and tidy up after it."""


def _command(core, operation: str, **params) -> dict:
    session = core.mint_first_party_session()
    response = core.dispatcher.dispatch(
        ApiRequest(operation, params, session.token, idempotency_key=core.new_id())
    )
    assert response["ok"] is True, response
    return response["result"]


def _row(home: Path, clock: Clock, task_id: str):
    conn = open_connection(home / "kang.db")
    try:
        return SqliteTaskStore(conn, clock).get(task_id)
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("operation", "params", "expected"),
    [
        ("task.complete", {}, {"status": "done"}),
        ("task.defer", {"until": "2999-01-01"}, {"plan_date": "2999-01-01"}),
        ("task.update", {"expected_revision": 1, "title": "b"}, {"title": "b"}),
    ],
)
def test_a_change_killed_before_its_commit_is_applied_on_the_next_boot(
    tmp_path, monkeypatch, operation, params, expected
):
    config = tmp_path / "config"
    config.mkdir()
    (config / "permissions.toml").write_text(
        (DEFAULTS / "permissions.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    core = build_core(tmp_path)
    task_id = _command(core, "task.create", title="a")["task_id"]

    def killed(self, task):
        raise _Killed

    with monkeypatch.context() as patch:
        patch.setattr(SqliteTaskStore, "update", killed)
        with pytest.raises(_Killed):
            _command(core, operation, id=task_id, **params)
    core.close()

    core = build_core(tmp_path)
    try:
        task = _row(tmp_path, core.clock, task_id)
        assert {name: getattr(task, name) for name in expected} == expected
        assert task.revision == 2
        (item,) = _command(core, "digest.get")["items"]
        assert item["title"] == task.title
        assert item["change"] == ("done" if task.status == "done" else "new")
    finally:
        core.close()

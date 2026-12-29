"""Editing a task end to end through a real Core (FR-002, ADR-060).

The claim: Kang can find a task he deferred, edit it, and the next plan uses
the edit, while the deferral itself is untouched. Both reads go through the
read pool's own handler, as a client's would.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kang.adapters.sqlite.connection import open_connection
from kang.api.dispatch import ApiRequest, HandlerContext
from kang.kernel.runtime.composition import build_core

DEFAULTS = Path(__file__).resolve().parents[3] / "config" / "defaults"


@pytest.fixture
def kang(tmp_path):
    """`command(operation, **params)` and `listed()` over one real Core."""
    config = tmp_path / "config"
    config.mkdir()
    for name in ("permissions.toml", "kang.toml"):
        (config / name).write_text(
            (DEFAULTS / name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    core = build_core(tmp_path)
    session = core.mint_first_party_session()
    keys = iter(range(1000))

    def command(operation, **params):
        response = core.dispatcher.dispatch(
            ApiRequest(
                operation, params, session.token, idempotency_key=f"k{next(keys)}"
            )
        )
        assert response["ok"] is True, response
        return response["result"]

    def listed():
        context = HandlerContext(
            principal="kang", correlation_id="c", trigger="ui", first_party=True
        )
        conn = open_connection(tmp_path / "kang.db")
        try:
            result = core.dispatcher.run_query_handler("task.list", conn, context, {})
        finally:
            conn.close()
        return {t["id"]: t for t in result["tasks"]}

    yield command, listed
    core.close()


def test_a_deferred_task_can_be_found_edited_and_planned_with_the_edit(kang):
    command, listed = kang
    away = command("task.create", title="Olympiad dril", priority=5)["task_id"]
    until = command("task.defer", id=away)["deferred_until"]
    others = [
        command("task.create", title=f"t{n}", priority=2)["task_id"] for n in range(5)
    ]

    found = listed()[away]
    command(
        "task.update",
        id=away,
        expected_revision=found["revision"],
        title="Olympiad drill",
        priority=1,
    )

    edited = listed()[away]
    assert (edited["title"], edited["priority"]) == ("Olympiad drill", 1)
    assert (edited["status"], edited["plan_date"]) == ("deferred", until)
    assert away not in command("plan.generate")["quest_ids"]
    # priority 5 would not have fitted a five-quest day; the edited 1 leads it
    assert command("plan.generate", plan_date=until)["quest_ids"][0] == away

    command("task.complete", id=others[0])
    assert others[0] not in listed()

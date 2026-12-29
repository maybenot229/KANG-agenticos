"""The dashboard's "What changed?" zone over a real Core (09_UI §4, §14 "the
UI MUST make overnight autonomy legible after the fact"; ADR-064): real
operations publish the facts, `digest.get` reads them back from the real
event log through the dispatcher, and no memory text comes with them.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kang.api.dispatch import ApiRequest
from kang.domain.ports.session import Session
from kang.kernel.runtime.composition import build_core

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def core(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    for name in ("memory.toml", "permissions.toml"):
        (config / name).write_text(
            (REPO_ROOT / "config" / "defaults" / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    built = build_core(tmp_path)
    yield built
    built.close()


def _call(core, token, operation, params):
    return core.dispatcher.dispatch(
        ApiRequest(operation, params, token, idempotency_key=core.new_id())
    )


def test_the_digest_follows_real_operations_and_the_marker(core):
    kang = core.mint_first_party_session().token
    task = _call(core, kang, "task.create", {"title": "Essay"})["result"]["task_id"]
    _call(core, kang, "project.create", {"name": "Robot"})
    saved = _call(
        core,
        kang,
        "memory.propose",
        dict(
            type="fact",
            content="CANARY-TEXT",
            trust_tier=2,
            source_kind="stated",
            source_detail="conversation",
            reason="Kang said so",
        ),
    )
    assert saved["ok"] is True, saved

    first = _call(core, kang, "digest.get", {})["result"]
    assert [(i["change"], i["kind"], i["title"]) for i in first["items"]] == [
        ("new", "memory", None),
        ("new", "project", "Robot"),
        ("new", "task", "Essay"),
    ]
    assert "CANARY-TEXT" not in json.dumps(first)

    _call(core, kang, "task.complete", {"id": task})
    core.sessions.create(Session("tok-sweep", "agent:deadline_sweep", False, ""))
    assert _call(core, "tok-sweep", "deadline.sweep", {})["ok"] is True
    marker = first["marker"]
    params = {"marker_event_id": marker["event_id"], "marker_at": marker["at"]}
    second = _call(core, kang, "digest.get", params)["result"]
    assert [(i["change"], i["title"]) for i in second["items"]] == [("done", "Essay")]
    assert second["agent_runs"] == {"total": 1, "failed": 0}


def test_an_agent_cannot_read_the_digest(core):
    core.sessions.create(Session("tok-agent", "agent:chat", False, ""))
    refused = _call(core, "tok-agent", "digest.get", {})
    assert refused["error"]["code"] == "permission_denied"

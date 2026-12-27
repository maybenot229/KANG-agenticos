"""The budget cap holds through a real Core (AG-008, 05 §13, ADR-061): with
the shipped `providers.toml` and a ledger already at chat's cap, `chat.send`
answers with the one-sentence reason, marked degraded, and the paid provider
is never called.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from kang.adapters.anthropic.provider import AnthropicProvider
from kang.adapters.sqlite.connection import open_connection
from kang.adapters.sqlite.model_call_store import SqliteModelCallStore
from kang.api.dispatch import ApiRequest
from kang.domain.ports.model_call import ModelCall
from kang.kernel.runtime.composition import build_core

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def paid_calls(monkeypatch) -> list:
    """Every attempt to reach the paid provider; none may leave the machine."""
    attempts: list = []

    def refuse(self, spec, model, prompt, response_schema=None):
        attempts.append(model)
        raise AssertionError("the paid provider was called")

    monkeypatch.setattr(AnthropicProvider, "call", refuse)
    return attempts


@pytest.fixture
def core(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    for name in ("memory.toml", "permissions.toml", "providers.toml"):
        (config / name).write_text(
            (REPO_ROOT / "config" / "defaults" / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    built = build_core(tmp_path)
    yield built, tmp_path
    built.close()


def test_chat_at_its_cap_says_so_and_spends_nothing(core, paid_calls):
    built, home = core
    conn = open_connection(home / "kang.db")
    try:
        SqliteModelCallStore(conn).record(
            ModelCall(
                provider="anthropic",
                model="claude-opus-5-6",
                task_class="deep_reasoning",
                tokens_in=1,
                tokens_out=1,
                cost_usd=30.0,
                latency_ms=1,
                outcome="ok",
                at=datetime.now(timezone.utc).isoformat(),
            )
        )
    finally:
        conn.close()

    token = built.mint_first_party_session().token
    sent = built.dispatcher.dispatch(
        ApiRequest(
            "chat.send", {"message": "hello"}, token, idempotency_key=built.new_id()
        )
    )

    assert sent["ok"] is True, sent
    assert sent["result"]["degraded"] is True
    assert "$30.00" in sent["result"]["reply"]
    assert "providers.toml" in sent["result"]["reply"]
    assert paid_calls == []

"""A chat turn waiting on its model never holds the Core (ADR-063; 07 DB-001;
NFR-011 "capture < 5 s"), and two turns never wait on a paid call at once
(05 AG-008: the budget check and the call it allows must not interleave with
another). A real Core behind the real executors, routed exactly as `serve`
routes it; only the provider is fake, and it blocks until released.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kang.adapters.anthropic.provider import AnthropicProvider
from kang.adapters.sqlite.connection import (
    open_connection,
    open_read_only_connection,
)
from kang.adapters.sqlite.connection_pool import ModelLane, ReadPool, WriteExecutor
from kang.adapters.sqlite.model_call_store import SqliteModelCallStore
from kang.api.dispatch import ApiRequest
from kang.domain.ports.model_call import ModelCall
from kang.domain.ports.model_provider import ModelResult, ProviderRefused
from kang.kernel.runtime.composition import build_core
from kang.kernel.runtime.query_routing import _make_dispatch

REPO_ROOT = Path(__file__).resolve().parents[3]
WAIT_S = 10  # a hang guard, never an expected duration


class _BlockingModel:
    """Each call reports that it started, then waits to be released."""

    def __init__(self) -> None:
        self.started = threading.Semaphore(0)
        self.release = threading.Semaphore(0)
        self.active = 0
        self.most_active = 0
        self.calls = 0
        self.outcome: Exception | None = None
        self.cost_usd = 0.0

    def call(self, spec, model, prompt, response_schema=None) -> ModelResult:
        self.calls += 1
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        self.started.release()
        assert self.release.acquire(timeout=WAIT_S)
        self.active -= 1
        if self.outcome is not None:
            raise self.outcome
        return ModelResult("a reply", None, 1, 1, self.cost_usd, 1)


@pytest.fixture
def model(monkeypatch):
    fake = _BlockingModel()
    monkeypatch.setattr(
        AnthropicProvider, "call", lambda self, *args, **kw: fake.call(*args, **kw)
    )
    return fake


def _run(home, scenario):
    """`scenario(send)` against a Core wired the way `serve` wires it."""
    config = home / "config"
    config.mkdir()
    for name in ("memory.toml", "permissions.toml", "providers.toml"):
        text = (REPO_ROOT / "config" / "defaults" / name).read_text(encoding="utf-8")
        (config / name).write_text(text, encoding="utf-8")

    async def main():
        writer = WriteExecutor(
            lambda: build_core(home, run_on_writer=writer.run_blocking)
        )
        core = await writer.start()
        reads = ReadPool(lambda: open_read_only_connection(home / "kang.db"))
        lane = ModelLane()
        dispatch = _make_dispatch(core, writer, reads, lane)
        session = await writer.submit(lambda core: core.mint_first_party_session())

        def send(operation, params, key=None):
            request = ApiRequest(
                operation,
                params,
                session.token,
                idempotency_key=key or core.new_id(),
            )
            return asyncio.wait_for(dispatch(request), WAIT_S)

        try:
            return await scenario(send)
        finally:
            await lane.stop()
            await reads.stop()
            await writer.submit(lambda core: core.close())
            await writer.stop()

    return asyncio.run(main())


def _record_spend(home: Path, cost_usd: float) -> None:
    conn = open_connection(home / "kang.db")
    try:
        SqliteModelCallStore(conn).record(
            ModelCall(
                provider="anthropic",
                model="claude-opus-5-6",
                task_class="deep_reasoning",
                tokens_in=1,
                tokens_out=1,
                cost_usd=cost_usd,
                latency_ms=1,
                outcome="ok",
                at=datetime.now(timezone.utc).isoformat(),
            )
        )
    finally:
        conn.close()


async def _until_called(model) -> None:
    assert await asyncio.to_thread(model.started.acquire, timeout=WAIT_S)


def test_commands_and_queries_finish_while_a_chat_turn_waits(tmp_path, model):
    async def scenario(send):
        turn = asyncio.create_task(send("chat.send", {"message": "hi"}))
        await _until_called(model)

        captured = await send("task.create", {"title": "captured mid-chat"})
        listed = await send("conversation.list", {})
        # A query served by the writer itself, not the read pool (ADR-064 D5).
        digest = await send("digest.get", {})
        assert not turn.done()  # all answered while the model still had not

        model.release.release()
        return captured, listed, digest, await turn

    captured, listed, digest, turn = _run(tmp_path, scenario)
    assert captured["ok"] is True
    assert [i["title"] for i in digest["result"]["items"]] == ["captured mid-chat"]
    # Kang's own message is already recorded: a crash now would keep it.
    assert listed["result"]["conversations"][0]["message_count"] == 1
    assert turn["result"]["reply"] == "a reply"


def test_two_turns_never_wait_on_the_model_together(tmp_path, model):
    async def scenario(send):
        first = asyncio.create_task(send("chat.send", {"message": "one"}))
        second = asyncio.create_task(send("chat.send", {"message": "two"}))
        await _until_called(model)
        await send("task.create", {"title": "gives the second turn time to start"})
        assert model.calls == 1

        model.release.release()
        model.release.release()
        return await asyncio.gather(first, second)

    responses = _run(tmp_path, scenario)
    assert [r["ok"] for r in responses] == [True, True]
    assert model.calls == 2
    assert model.most_active == 1


def test_two_overlapping_turns_cannot_both_spend_the_last_of_the_budget(
    tmp_path, model
):
    """ADR-061 D2 with ADR-063 D3: either turn fits under chat's $30 cap, both
    do not, so the second must see what the first one cost."""
    model.cost_usd = 0.30

    async def scenario(send):
        _record_spend(tmp_path, 29.50)
        first = asyncio.create_task(send("chat.send", {"message": "one"}))
        second = asyncio.create_task(send("chat.send", {"message": "two"}))
        await _until_called(model)
        # The first is allowed but not yet in the ledger: the moment a second
        # check would pass on spend that is out of date.
        await send("task.create", {"title": "gives the second turn time to start"})
        model.release.release()
        model.release.release()
        return await asyncio.gather(first, second)

    results = [r["result"] for r in _run(tmp_path, scenario)]
    assert sorted(r["degraded"] for r in results) == [False, True]
    (refused,) = [r for r in results if r["degraded"]]
    assert "$30.00" in refused["reply"]
    assert "$29.80 used" in refused["reply"]
    assert model.calls == 1


def test_a_repeated_key_during_the_wait_is_replayed_not_paid_twice(tmp_path, model):
    async def scenario(send):
        params = {"message": "once"}
        first = asyncio.create_task(send("chat.send", params, key="same"))
        await _until_called(model)
        again = asyncio.create_task(send("chat.send", params, key="same"))
        model.release.release()
        model.release.release()
        return await first, await again

    first, again = _run(tmp_path, scenario)
    assert again == first
    assert model.calls == 1


def test_a_refused_turn_still_closes_its_invocation(tmp_path, model):
    model.outcome = ProviderRefused("no")

    async def scenario(send):
        model.release.release()
        refused = await send("chat.send", {"message": "hi"})
        correlation_id = refused["error"]["correlation_id"]
        return await send("explain.invocation", {"correlation_id": correlation_id})

    assert _run(tmp_path, scenario)["result"]["outcome"] == "failed"

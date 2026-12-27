# ADR-063 — The model lane: a chat turn waits off the write executor

**Status:** proposed (2026-12-27) — awaiting Kang's ruling. Implemented on the same draft PR, so the ruling can be made on working code. Merging the PR is not itself acceptance.
**Date:** 2026-12-27
**Supersedes:** none. Fires the trigger ADR-036 D6 reserved: "a single existing command needs to interleave a store write with an in-flight, multi-second external `await` mid-handler". `chat.send` is that command.
**Affected documents:** ADR-036 (dated note at D6); ADR-044 (dated note at D6); 12_API API-007 (the dated exception gains a line); `tests/suites/CLAIMS.md`.
**Cites:** 07_DATABASE DB-001 (one write connection, one executor); NFR-011 (capture < 5 s); API-007; 05_AGENTS AG-008 (budget caps); 12_API API-004 (idempotency); 11_CODING §12 (threads only in adapters); ADR-055/056 D7 (local model calls on the writer); ADR-061 (the budget gate, proposed in its own PR).

---

## Context

The write executor is one thread that runs every command from start to finish, and the bookkeeping of every query. `chat.send` is a command, so it held that thread for the whole model call.

Measured over real HTTP with a fake provider that takes 6 s: `task.create` and `project.list`, both sent 1 s into the wait, each took 5.0 s. The call is allowed 60 s, so quick capture, the dashboard and the scheduler could all stop for up to a minute per message.

SQLite does not need this. Each store call in a chat turn is already its own transaction, and none is open while the model runs.

## Decision

### D1 — `chat.send` is dispatched on its own thread, the model lane

`query_routing._make_dispatch` now decides where every operation runs: queries in three hops (ADR-036 D4, unchanged), commands named in `MODEL_LANE_OPERATIONS` on the `ModelLane`, and every other command on the write executor. `Dispatcher.dispatch()` is unchanged.

- *Alternative: the async agent runtime of ADR-036 D5.* The better long-term shape, and still the plan once agents stream or call tools. Rejected here because it means rewriting the executor, the Router and the provider port as async for one operation.
- *Alternative: the invocation resource API-007 asks for (return an id, report progress by event).* It needs the event channel, which is not built. It would also still need this decision, because something has to wait for the model somewhere.
- *Alternative: let the writer run other queued work while it waits.* The smallest diff. Rejected: commands would run nested inside a half-finished one, and the first turn could not finish until everything nested in it had.
- *Alternative: three phases, as queries have.* Rejected: a chat turn touches the database between and after model attempts, so three phases do not fit it.

### D2 — The lane reaches the database only through the writer

The lane owns no connection. The stores a chat turn uses are wrapped by `bind_to_writer`, which queues each call on the write executor and waits for its result. DB-001 therefore holds as written: one write connection, touched by one thread. The audit log's hash chain stays safe for the same reason. A call that is already on the writer runs directly, so other commands behave as before, as does a Core built without `serve`, as most tests do.

Bound: sessions, idempotency, invocations, audit, conversations and the model-call ledger. Context assembly runs as one hop. A store missed here fails loudly if it uses SQLite, because the connection refuses other threads. The audit log is a file and would not refuse, which is why it is bound explicitly.

- *Trade-off:* a chat turn is no longer one uninterrupted unit, so other commands can run between its steps. That is the purpose. Nothing relied on the old behaviour: a crash mid-call already left Kang's message without a reply (ADR-046 D5).

### D3 — The lane has exactly one thread, and that is a safety property

The budget gate checks spend and then allows a call. If two paid calls overlapped, both could pass the check before either was recorded. With one thread, the second turn's check runs only after the first turn's cost is in the ledger. The same holds for API-004: a repeated idempotency key waits, then replays the first result instead of paying twice.

- *Alternative: several threads plus a reservation in the budget gate.* Needed only for parallel paid calls. One person typing in one chat box does not produce them.
- *Cost:* a second chat message sent during a wait queues behind the first. The Chat screen already allows only one at a time.

This replaces the reason ADR-061 D1 gives for needing no lock, "both run on the single write executor". Once both ADRs land, that sentence should point here.

## Limits

- **The rule covers paid calls only if they all use the lane.** `memory.search` and the embedding job still call a model on the writer. Those calls are local and cost nothing. **Trigger:** any second operation that can make a paid call MUST join the lane, or the gate MUST gain a reservation.
- **Local embedding can still stall the Core.** Context assembly embeds Kang's message through Ollama, on the writer, before the paid call. This is ADR-056 D7's existing trade-off, and its trigger is unchanged.
- **The circuit breaker's counters are now touched by two threads.** They are kept per provider, and chat and embeddings use different providers. If that changes, the worst case is a miscounted failure.
- **Chat still blocks its own request.** No streaming and no cancel (ADR-044 D6).
- **Shutdown waits for a turn in flight,** as it did before.

## Consequences

- Quick capture, the dashboard and the scheduler keep working during a chat turn.
- `composition.py` was at its size limit, so `_build_backup_service` moved to `scheduler_wiring.py`, beside the backup jobs. The function is unchanged.

## Verification

`suites/contract/test_chat_leaves_the_core_free.py` runs a real Core behind the real executors, with a provider that blocks until released. A command and a query finish during the wait; two turns never reach the provider together; a repeated key is not paid twice; a refused turn still closes its invocation. With `chat.send` routed the old way, the suite fails by timeout.

The measurement above, repeated with this change: `task.create` took 0.01 s and `project.list` 0.02 s, while the chat turn still took 6.0 s.

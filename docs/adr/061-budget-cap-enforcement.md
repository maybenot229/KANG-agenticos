# ADR-061 — The budget cap, enforced: check every paid call before it is made

**Status:** proposed (2026-12-27) — awaiting Kang's ruling. Implemented on the same draft PR, so the ruling can be made on working code. Merging the PR is not itself acceptance.
**Date:** 2026-12-27
**Supersedes:** none. Fires the trigger ADR-038 D4 reserved ("a real caller exists to generate real spend to threshold against"): `chat.send` (ADR-044) is that caller.
**Affected documents:** 05_AGENTS §12 AG-008 (dated note: what is built); ADR-038 D4 (dated note); `config/defaults/providers.toml` (model ids, `[budget]` comment); `src/kang/agents/definitions/chat/chat.toml` (degradation text); `tests/suites/CLAIMS.md`.
**Cites:** 05_AGENTS §12 AG-008 (hierarchy, 80/95/100% ladder, reserve), §13 (a refusal names its constraint in one sentence with a pointer), AGP-8; 18 §3 M7 (gate: "budget cap enforcement tested"); 10_SECURITY SEC-009 and its fail-open/closed table ("Budget exhaustion: degrade by ladder"); 04_ARCHITECTURE D010; 11 §9; ADR-038 D4/D5; ADR-039 D3 (the price snapshot); ADR-044 D2; ADR-055/056 (callers that degrade without a provider).

---

## Context

`providers.toml` has carried a $50 monthly cap since ADR-038, and nothing read it. The chat screen is about to make `chat.send` the first operation that spends money routinely. Reading the code found four things:

1. **The ledger could under-count, so a cap built on it alone would leak.** The Anthropic adapter records `cost_usd = 0.0` for any model missing from its price table. An unpriced model would spend without limit while the ledger read zero.
2. **The configured models no longer work.** `claude-opus-4` is retired on Anthropic's API and `claude-haiku-4` does not appear on Anthropic's model or deprecation pages (read 2026-12-27). Chat could not have answered with either.
3. **`deep_reasoning` has its own cap of $30.** Chat uses that class, so chat stops at $30 a month, not $50. This is AG-008's hierarchy working as written.
4. **The 80% rung cannot be reached by chat today.** It applies to `deep_reasoning` at $40, but that class stops at $30, and no other class has a paid caller.

## Decision

### D1 — The Router checks the budget before every paid call

`kernel/router/budget.py` (`BudgetGate`) decides per chain entry, just before the provider is called. AG-008 names the Router as the enforcer, and the Router is the only door to a provider (05 §9), so no caller can skip it. An entry the budget refuses is passed over, and a later free or cheaper entry may still serve.

- *Alternative: check in the chat handler or the executor.* Rejected: each new caller would have to remember.
- *Alternative: rely on a spend limit set at the provider.* Rejected as the mechanism: it is outside KANG, cannot apply per task class, and surfaces as an opaque provider error. It is still a sensible second line of defense.

Check-then-spend is safe without a lock because paid calls cannot overlap: `chat.send`, the only operation that makes them, runs on the one-thread model lane (ADR-063 D3). Search and the embedding job run on the write executor (ADR-056 D7), but they call only the local model, which costs nothing.

### D2 — A call must fit under the cap at its worst-case cost

A call is made only if `spent this month + worst case <= cap`, for the monthly and the task-class cap. `ModelProvider` gains `worst_case_cost_usd(model, input_text)`. The Anthropic adapter bounds input by the prompt's UTF-8 byte length (a token is at least one byte) plus a framing allowance, and output by `MAX_TOKENS`. A local provider answers 0.0 and is never refused. A model with no price answers None and is refused.

- *Alternative: refuse once `spent >= cap`.* Simpler, but every month could end one call over, and "cap" would mean "roughly".
- *Trade-off:* chat stops slightly early. One Opus 5.6 call reserves $0.32 of output plus its input bound, so the last few tens of cents of a cap go unused.

`ModelCallStore` gains `spent_since`. Spend is counted per UTC calendar month, matching the ledger's UTC timestamps. In Malaysia the budget resets at 08:00 on the 1st.

### D3 — A refusal is a degraded result that names the limit

The Router raises `BudgetRefused`, a `NoProviderAvailable`, so search and the embedding pass degrade as they already do. The chat executor catches it first and returns the refusal's own sentence as the reply, with `degraded: true`. **`chat.send`'s response shape does not change.**

- *Alternative: return the `budget_exhausted` error envelope.* Rejected for chat: Kang's message is already stored and the conversation continues, and the security document classes budget exhaustion as degradation. The code stays in the API-006 enum for operations with nothing to degrade to.

### D4 — Missing or meaningless caps fail closed

No `monthly_cap_usd` means no paid calls, not unlimited ones. A cap of `nan`, `inf` or below zero, or a cap on a misspelled task class, refuses the whole file. `spent > nan` is always false, so without this a typo would remove the limit silently. The two checks differ on purpose: an absent section still parses, so local embeddings keep working.

### D5 — Current models and prices, and what the new models require

| Class | Was | Now | $ per million tokens, in / out |
|---|---|---|---|
| `deep_reasoning` | `claude-opus-4` | `claude-opus-5-6` | 4 / 20 |
| `routine`, `classification` | `claude-haiku-4` | `claude-haiku-5-5` | 0.10 / 0.50 (0.50 / 2.50 when the prompt passes 100,000 tokens) |

Source: Anthropic's models overview and pricing pages, read 2026-12-27. Neither model was called: this slice made no paid requests.

- *Alternative: `claude-opus-5-5`.* Same price. Anthropic requires 30-day data retention for Opus 5.6, and names Opus 5.5 as the choice for organizations that cannot accept that. It is priced in the adapter, so switching is a one-word edit.
- **Always-on thinking.** Opus 5.6 thinks before every answer and thinking counts against `max_tokens`. `MAX_TOKENS` rises from 4,096 to 16,000 so thinking is less likely to use the whole allowance.
- **Empty and refused answers are failures.** An answer with no visible text, or one the model's safety system refused, raises `ProviderUnavailable` instead of reaching Kang as a blank reply. The exception carries `billed`, so its cost is still recorded.
- Chat's degradation text now says "no model gave an answer", because "could be reached" would be false in these cases.

### D6 — What of AG-008 is not built, and when it should be

| Part | Trigger |
|---|---|
| 80% rung: `deep_reasoning` needs confirmation | A second paid class can push the month past 80%, or Kang raises the `deep_reasoning` cap to $40 or more |
| Emergency reserve (10%) | A deadline-critical competition agent makes paid calls, or a "spend it" override is designed. Until then 100% is a hard stop |
| Per-invocation call caps | An agent makes more than one model call per invocation (a tool loop) |
| Orchestrator admission precheck | The Orchestrator gains admission (M7's remaining work). The Router check stays the authority |
| Spend on the health panel and budget pulse; SEC-009's event and notification for a budget halt | The next UI slice that touches the system screen. Today a refusal writes a warning to the log |

### D7 — One attempt per call, and a timeout is recorded at its worst case

The Anthropic client now gets `timeout=60` and `max_retries=0`. ADR-044 D6 already required the 60-second bound for chat; nothing enforced it. The chat-screen PR makes the identical change, and it is needed here too: the SDK's default of two silent retries would add attempts that neither the check nor the ledger sees.

When a call times out, KANG cannot know whether Anthropic charged for it. The ledger row gets the outcome `timeout`, zero tokens, and the call's worst-case cost (about $0.32 or more for Opus 5.6). ADR-038 reserved that outcome for exactly this distinction.

- *Alternative: record zero.* Rejected: repeated timeouts could spend past the cap unseen.
- *Trade-off:* the ledger can overstate real spend after timeouts. Those rows are identifiable by their outcome, so the bias is visible and errs toward stopping early.

## Limits

- **A connection that drops mid-answer is recorded as free.** It looks the same to KANG as being offline, and charging every offline attempt against the budget would be wrong. A spend limit in the Anthropic Console covers this gap.
- **Long answers may hit the 60-second limit.** Opus 5.6 thinks first, and no live call has been made to measure how long it takes. If timeouts are common, lower the model's effort setting or revisit ADR-044's bound.
- **Prices are a snapshot.** If Anthropic raises a price, the ledger under-counts until the table is updated.

## Consequences

- M7's "budget cap enforcement tested" gate has its test. M7 itself is still open.
- Adding a paid model now takes two edits, `providers.toml` and the adapter's price table. A test fails if the shipped default names an unpriced model.
- **Existing homes need an edit.** `%KANG_HOME%\config\providers.toml` is Kang's own copy and is not updated by a merge. With the old model names, chat replies that KANG has no price for the model and spends nothing.

## Verification

Tests only, with fakes and a real Core over a temporary home; no network. The claim and its test files are in `tests/suites/CLAIMS.md`.

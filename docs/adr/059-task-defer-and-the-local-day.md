# ADR-059 — `task.defer`: a deferral always carries its return day, and "today" is Kang's local day

**Status:** proposed (2026-12-27). Drafted and implemented together, in one pull request, so that Kang rules on the decision and the code at once. Kang chose the work itself on 2026-12-27 ("Build defer, pause Phase 2"); the design below is not yet ruled on. Merging the pull request accepts it.
**Date:** 2026-12-27
**Supersedes:** none.
**Affected documents:** 07_DATABASE §5.2 (dated note: what `task.plan_date` means on a deferred row); 12_API §11 (dated note: `quest.defer` is built as `task.defer`); `tests/suites/CLAIMS.md`.
**Cites:** FR-002 (Critical, 0.1: "completed, deferred, or edited during the day"); FR-006 (0.3+, repeated deferral); 01_PRINCIPLES P6 (human authority); 09_UI §3 and UI-P1; ADR-004 (`task.updated`, recovery-grade); ADR-006 (the morning trigger's timezone); ADR-018 (transitions publish `.updated`); ADR-023/037 (composition-root files)

---

## Context

FR-002 is a Critical v0.1 requirement and one third of it exists: a task can be completed, not deferred and not edited. The schema has had a `deferred` status since migration 0001, and the Planner has always skipped it as Kang's explicit "not now". No operation ever sets it. Today the only way to get a quest off the list is to mark it done, which writes a false record.

Three findings shaped the decision.

**Finding 1 — a bare `deferred` status is a trap.** The Planner excludes `deferred` with no end date, and there is no task list screen and no edit operation. A task deferred by status alone would leave the plan and never be seen again. For a system whose value is trustworthy memory, that is worse than having no defer.

**Finding 2 — "today" was the UTC day.** `plan.generate` dated its plan with `clock.now().date()`, and the clock is UTC. Kang's timezone is `Asia/Kuching` (UTC+8), so from midnight to 08:00 local the plan carried yesterday's date. The morning trigger fires at 05:45 local (ADR-006), so *every automatic morning plan was dated one day early*. It went unnoticed because nothing depended on the date. Deferral does: "tomorrow", chosen at 07:00, would have come back at 08:00 the same morning.

**Finding 3 — the UI already uses the word for something else.** The plan's `deferred_count` is the number of eligible tasks beyond the five-quest cap, and the dashboard printed it as "3 deferred". Nobody deferred those. With a real Defer button beside it, that text would be false.

---

## Options

**1 — How a deferral ends.**
- **1A — Every deferral carries a return day; `plan_date` holds it. (Chosen.)** *For:* no task can be lost, and no migration is needed: `plan_date` already means "the day this task is for", and a deferred task is for its return day. *Against:* the column reads slightly differently by status, which the schema note must say.
- **1B — A new `deferred_until` column.** *For:* one column, one meaning. *Against:* a migration, a payload change and a recovery-applier change, to store a value that `plan_date` cannot hold at the same time as anything else: a deferred task is in no plan.
- **1C — Status `scheduled` with a future `plan_date`.** *Against:* the Planner treats `scheduled` as eligible on any day, so this changes that status's meaning; and it erases the fact that Kang said "not now", which FR-006 will need.
- **1D — Defer with no end; Kang brings it back by hand.** *Against:* Finding 1. It needs a list and a resume operation first.

**2 — What happens on the return day.**
- **2A — The Planner may choose it from that day on, and choosing it reopens it. (Chosen.)** *For:* no job, no sweep, and nothing that fails if the PC was off that day. *Against:* the row stays `deferred` until it is picked.
- **2B — A scheduled sweep that reopens due tasks.** *Against:* a second moving part and a missed-run case, for the same result.

---

## Decision

### D1 — `task.defer {id, until?}`

A command, scope `task.write` (the entity's existing write scope; no new grant). It sets `status = 'deferred'` and `plan_date = until`, publishes the already-registered `task.updated` under `kernel:tasks`, and commits inside that publish (EB-004), through the path `task.complete` uses. It returns `{task_id, revision, deferred_until}`. `quest.defer` in 12_API §11 is this operation: a quest is a task the Planner chose, and one concept keeps one name.

### D2 — The return day

`until` is an ISO date strictly after today. Omitted, it is tomorrow, computed by the Core so that no client does date arithmetic (UI-P1). Today, a past day or a malformed date is `invalid_request`. A `done` or `dropped` task cannot be deferred. An already-deferred task can be, which moves its return day. There is no maximum.

### D3 — The Planner's rule

A deferred task is eligible for a plan when its `plan_date` is on or before the plan's day. When it is chosen, the stamp that already sets `plan_date` also sets `status = 'open'`. One that is eligible but does not fit stays eligible on every later day, so a crowded return day cannot lose it. It gets no priority boost for having been away: ranking stays priority, then due date.

`TaskStore.plannable` takes the plan's day. A `deferred` row with no `plan_date` stays excluded; no operation can create one. The new branch is outside the partial index `idx_task_plan`, so the read becomes a table scan. Measured on the year-10 corpus (5,625 tasks, 1,036 plannable), same machine, median of 30: 2.52 ms before, 2.79 ms after, against a 20 ms budget. The corpus's 277 deferred rows carry no return day, so this measures the scan and not a large batch of returning tasks. The index is left alone: widening it is a migration to save a quarter of a millisecond.

### D4 — "Today" is the day in `kang.toml`'s timezone

`plan.generate`'s default date and `task.defer` share one injected `today`, built in `scheduler_wiring.make_planning_day` from the timezone the morning trigger already uses. This fixes Finding 2 for every plan, not only for deferral. An explicit `plan_date` is unchanged, and so are stored timestamps, which stay UTC. With `kang.toml` missing or invalid the day is the UTC one, as before; the scheduler already audits that condition as `automation.unconfigured`. Like the triggers, the timezone is read at boot. Past rows are not rewritten.

### D5 — The button and the word

Each quest in Zone 1 gets a Defer button that opens an inline choice: Tomorrow, or a date. It is not a modal (09_UI §3: a deferral undoes itself). A refusal is shown there, in the Core's words, without replacing the quest list. The overflow count now reads "didn't fit today" on the dashboard and the Plan screen. The API field stays `deferred_count`: renaming it would break the contract for a label.

---

## Consequences

- Deferring a quest frees its place, and the plan is fetched again, so the next-ranked task may take it. The list refills; it does not only shrink.
- FR-006 gets its raw material free: each deferral is a `task.updated` event with `status = 'deferred'`. No counter is added now.
- **Not solved here:** a deferred task cannot be seen or brought back early until its day, because no task list exists. Editing a task, the last third of FR-002, is still unbuilt.
- The first plan after this ships may carry a different date from the one the old code would have given it. That is the fix.

**Reversal cost:** low. No migration, event, scope or dependency is added. Removing the operation leaves at most some `deferred` rows with a return day, which the old Planner would skip.

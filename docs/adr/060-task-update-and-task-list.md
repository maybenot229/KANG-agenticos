# ADR-060 — `task.update` and `task.list`: editing a task, and finding one to edit

**Status:** proposed (2026-12-28). Drafted and implemented together in one pull request, stacked on ADR-059's, so that Kang rules on the decision and the code at once. Kang gave open-ended time for the work; the design below is not yet ruled on. Merging the pull request accepts it. It depends on ADR-059, which is also still proposed.
**Date:** 2026-12-28
**Supersedes:** none.
**Affected documents:** 12_API §8 and §11 (dated notes); `tests/suites/CLAIMS.md`.
**Cites:** FR-002 (Critical, 0.1: "completed, deferred, or edited during the day"); 12_API §4 (expected revision), API-005, API-008 and §15 (cursors, page sizes); 11_CODING §15 (no unbounded reads); 09_UI §3 and UI-P1; ADR-004 (`task.updated`); ADR-037 (read-pool routing); ADR-053 (`memory.update`); ADR-059 (`task.defer`)

---

## Context

With ADR-059 a task can be completed and deferred. It still cannot be edited, which is the last third of FR-002. The gap is wider than a typo. Quick capture records a title and nothing else, so every captured task has priority 3 and no due date, and nothing in the product can change either. The Planner ranks by exactly those two fields.

An edit also needs something to edit. The only tasks on screen are the day's quests, at most five. A task that did not fit today, or one that was deferred, cannot be seen at all, which ADR-059 recorded as unsolved.

---

## Options

**1 — The name.**
- **1A — `task.update`. (Chosen.)** `memory.update` is already the operation that edits a record's content against an expected revision. One concept keeps one name. The button still says "Edit".
- **1B — `task.edit`.** *For:* FR-002's own word. *Against:* a second verb for what `memory.update` does.

**2 — The shape of an edit.**
- **2A — Only the fields given change. (Chosen.)** *For:* a client that does not know about a field cannot erase it, so a field can be added later without breaking the contract (API-005). *Against:* absent and null mean different things, which the schema must say.
- **2B — Every editable field, every time.** *For:* simpler to read. *Against:* a future field would have to be required, which breaks old clients, or optional, which lets them clear it by accident.

**3 — Two changes at once.**
- **3A — The client names the revision it edited from; a stale one is refused. (Chosen.)** 12_API §4 already asks for this. It matters more here than for `task.complete`, because a form can stay open for an hour, and planning changes a task's revision too.
- **3B — Last write wins.** *Against:* silently loses a change.

**4 — What the list shows.**
- **4A — Every unfinished task, paged, last changed first. (Chosen.)** *For:* nothing is hidden, and the order is API-008's default. *Against:* not sorted by priority or by return day.
- **4B — Filters, search and sort orders.** *Against:* no evidence yet of which one Kang would use. They can be added as optional parameters.
- **4C — Deferred tasks only.** *Against:* a task that did not fit today would still be invisible.

**5 — Where the Edit button lives.**
- **5A — In a Tasks section on the Plan screen only. (Chosen.)** Quests are in that list too, so one place reaches every task.
- **5B — Also on each dashboard quest.** *Against:* a third control on every quest row, and it needs `task.get` to return more fields. Worth adding if the extra step turns out to be a nuisance.

---

## Decision

### D1 — `task.update {id, expected_revision, title?, priority?, due?, notes?}`

A command under the existing scope `task.write`. It changes the fields given and returns `{task_id, revision}`. It publishes the already-registered `task.updated` under `kernel:tasks`, through the path `task.complete` and `task.defer` use (EB-004).

- An explicit null clears `due` or `notes`. `title` and `priority` cannot be null.
- `due` is a day. Any ISO form is accepted and stored as `YYYY-MM-DD`, because the Planner ranks due dates as text. A past day is allowed: an overdue task is a fact.
- An edit with no field in it is `invalid_request`.
- `status` and `plan_date` are not editable. They move only through a transition, so an edit cannot get around ADR-059's rule that a deferral carries a return day. A deferred task can be edited and stays deferred.
- A `done` or `dropped` task cannot be edited. It is a record.

### D2 — A stale edit is refused

If `expected_revision` is not the task's current revision, the result is `conflict` with the current revision, and nothing is published. The form shows the Core's message, keeps what Kang typed on screen, disables Save, and offers to reload the tasks. It does not merge the two versions.

### D3 — `task.list {limit?, cursor?}`

A query under the existing scope `task.read`, served by the read pool. It returns tasks that are `open`, `scheduled` or `deferred`, ordered by `updated_at desc, id desc`, with `next_cursor`, which is null on the last page. The page size is 50 by default and 500 at most (12_API §15). Each item carries every editable field, its revision, and `plan_date`, which on a deferred task is its return day (ADR-059 D1).

This is the first operation to implement API-008's cursor. The older lists return a fixed number of recent rows or everything, and are unchanged. A silent cut-off here would hide tasks, which is the fault being fixed.

On the year-10 corpus the largest page took 3.65 ms warm, against the 20 ms budget for P0 reads. No index is added.

### D4 — Wiring

`make_task_command_handlers` builds the entity's four commands, so `composition.py` wires tasks in one line and shrinks from 796 lines to 792, against a hard limit of 800. The permission panel's plain-language text for `task.write` and `task.read` now says what those scopes allow; it had said only "create" and "by id". No grant changes.

---

## Consequences

- FR-002 is complete once this and ADR-059 are merged.
- An edit can change today's plan. The Plan screen re-fetches the plan after a save.
- A saved task moves to the top of the list, and the list returns to its first page.
- **Not solved here:** a deferred task can now be seen and edited, but still not brought back before its day. Nothing sets `estimate_min`, so the plan still reads "0 min estimated"; that belongs to FR-005 (0.4). A task cannot be dropped from the UI, only completed or deferred.

**Reversal cost:** low. No migration, event, scope or dependency is added. Removing both operations leaves ordinary task rows.

# ADR-064 — "What changed?": a digest query over the event log, resumed from a marker Kang moves

**Status:** proposed (2026-12-27) — built on a draft PR so Kang can judge it running; his ruling decides whether it merges
**Affected documents:** 09_UI §4 (dated note), 12_API §6 (dated note)
**Numbering:** 059 to 063 are taken by other open work.

---

## Context

Zone 3 of the Dashboard has been a placeholder since M6. 09_UI §4 gives it two parts: a digest of completed and new items since the last visit, and one line on agent activity with a link to §12. 12_API §6 and 15_EVENT_BUS §12 say how: the zone is a cursor resume of the event log.

Three things were open. No operation reads the event log for a client. No document says what ends a "visit". The log's payloads carry full rows, memory text included, so exposing them as they are would open a second path to memory content beside `memory.search`.

## Decision

### D1 — The client keeps a marker, and only Kang moves it

`digest.get {marker_event_id?, marker_at?}` returns the digest and a new `marker {event_id, at}`. The UI stores the marker in the webview's local storage and replaces it only when Kang presses **Mark as seen**.

`event_id` resumes the events, as 12_API §6 states. `at` exists because agent runs are ledger rows, not events, so they need a time to count from.

- *Move the marker when the Dashboard opens* (rejected): the desktop app opens at login and returns to the Dashboard after each screen, so items would vanish before being read. It would also make two renders of the same Core state differ (UI-P5).
- *End a visit after some idle time* (rejected for now): fewer clicks, but it guesses, and a wrong guess hides a change.
- *Keep the marker in the Core, with a `digest.mark_seen` command* (rejected for now): right once a second client exists. Today it adds a command and stored state for one reader. The marker is a reading position; losing it shows more, never less.

**Trade-off.** Kang has one button to press. If he never presses it the list grows to the page limit, then says it is cut.

### D2 — "Completed/new" is decided in the domain, from a closed table

`domain/change_digest.py` lists an entity when it was created or saved, or when an update left it in a finished status. Everything else (edits, plan dates, alerts) is left out: Zones 1 and 2 already show those. One line per entity; the newest notable fact wins, under the newest title, so a task renamed after it was created is listed by the name it has now.

It is a root module of `domain/`, not a new area: 17 §6 ties areas to PRD capability clusters, and this reads across all of them.

*Returning raw events and letting the UI pick* was rejected: which change counts is a domain rule, and UI-P1 keeps those out of the UI.

### D3 — No payload leaves; a memory record shows no text

An item carries its kind, id, title, change and time. For memory the title is null. 06_MEMORY's sensitivity rules are enforced in the memory operations, and the event log also still holds the text of records deleted since. The digest says that a record was saved, and no more.

### D4 — The agent line counts runs in the invocation ledger

`InvocationStore.agent_run_counts` counts rows under an `agent:{id}` principal since `at`, and how many failed. `deadline_sweep` runs every five minutes, so the number is large by design; the failed count is the part worth reading. Chat turns run under Kang's principal and are not counted. The link opens System, which lists the runs.

### D5 — A new read scope, and the write-executor

The operation declares `digest.read`. No principal is granted it; Kang holds `*`. `invocations.read` would have described the wrong thing.

It needs both `kang.db` and `eventlog.db`, and a read-pool worker opens only one, so it runs on the write-executor beside `system.health` (ADR-036 D4's named gap). `composition.py` was seven lines under its 800-line limit, so the wiring of both queries moved to `query_routing.py`.

## Consequences

- The Dashboard answers three of its four questions with real data. Zone 4 stays empty until something finds opportunities.
- `digest.get` waits while another operation holds the write-executor. A chat turn does not hold it (ADR-063).
- At most 500 events are read per call (12_API §15). Beyond that the response says `truncated`. There is no second page.
- If the marked event is gone, the response says `marker_found: false` and covers what the log holds.
- A new entity kind appears when created without further work. Its finishing statuses must be added to the table in `change_digest.py`.
- Not built: a why-link per item (UI-P4). The other zones lack one too, and the System link is the nearest path today.

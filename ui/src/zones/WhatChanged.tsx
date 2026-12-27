import { useEffect, useState } from "react";
import { callOperation, ApiError } from "../api/client";
import type { DigestGetResponse, DigestItemView } from "../generated/digest";
import { readMarker, writeMarker } from "./changeMarker";
import "./WhatChanged.css";

/**
 * Zone 3 — "What changed?" (09_UI §4): new and finished items since Kang
 * last marked the zone as seen, and one line on what the agents ran, with
 * the way to System (§12) where each run is listed.
 *
 * The digest itself is the Core's (`digest.get`, ADR-064); this component
 * only renders it. The marker moves when Kang presses "Mark as seen" and at
 * no other time: opening the Dashboard is not proof that he read it.
 */
type LoadState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; digest: DigestGetResponse };

const KIND_LABELS: Record<string, string> = { memory: "memory record" };

function localTime(at: string): string {
  return new Date(at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

function describe(item: DigestItemView): string {
  const kind = KIND_LABELS[item.kind] ?? item.kind;
  return item.change === "new" ? `New ${kind}` : `${kind} ${item.change}`;
}

function agentLine({ total, failed }: DigestGetResponse["agent_runs"]): string {
  if (total === 0) return "No agent runs.";
  const runs = total === 1 ? "1 agent run" : `${total} agent runs`;
  return failed === 0 ? `${runs}, none failed.` : `${runs}, ${failed} failed.`;
}

export default function WhatChanged({ onOpenSystem }: { onOpenSystem: () => void }) {
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [marker, setMarker] = useState(readMarker);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const digest = await callOperation<DigestGetResponse>(
          "digest.get",
          marker ? { marker_event_id: marker.event_id, marker_at: marker.at } : {},
        );
        if (!cancelled) setState({ status: "ready", digest });
      } catch (err) {
        if (cancelled) return;
        const message = err instanceof ApiError ? err.envelope.message : String(err);
        setState({ status: "error", message });
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [marker]);

  function markSeen(seen: DigestGetResponse["marker"]) {
    writeMarker(seen);
    setMarker(seen); // re-fetch: only what came after this digest remains
  }

  return (
    <section aria-label="What Changed" className="changes">
      <h2 className="changes__heading">What Changed</h2>

      {state.status === "loading" && <p className="changes__status">Loading…</p>}
      {state.status === "error" && (
        // 09_UI §13: the one honest sentence, verbatim, never synthesized.
        <p className="changes__status changes__status--error">{state.message}</p>
      )}

      {state.status === "ready" && (
        <>
          <p className="changes__since">
            {marker
              ? `Since ${localTime(marker.at)}`
              : "Everything in the event log. Nothing is marked as seen yet."}
          </p>
          {!state.digest.marker_found && (
            <p className="changes__status">
              The last event you saw is no longer in the log, so this shows
              everything the log still holds.
            </p>
          )}
          {state.digest.items.length === 0 ? (
            <p className="changes__status">Nothing new or finished.</p>
          ) : (
            <ul className="changes__list">
              {state.digest.items.map((item) => (
                <li key={`${item.kind}:${item.entity_id}`} className="changes__item">
                  {item.title && <span className="changes__title">{item.title}</span>}
                  <span className="changes__meta">
                    {describe(item)} · {localTime(item.at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {state.digest.truncated && (
            <p className="changes__status">
              Older changes are not listed: only the newest events were read.
            </p>
          )}
          <p className="changes__agents">
            {agentLine(state.digest.agent_runs)}{" "}
            <button type="button" className="changes__link" onClick={onOpenSystem}>
              See System
            </button>
          </p>
          <button
            type="button"
            className="changes__seen"
            onClick={() => markSeen(state.digest.marker)}
          >
            Mark as seen
          </button>
        </>
      )}
    </section>
  );
}

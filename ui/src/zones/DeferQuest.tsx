import { useState } from "react";
import { callOperation, newIdempotencyKey, ApiError } from "../api/client";
import "./DeferQuest.css";

/**
 * "Defer" (FR-002, ADR-059): sets one quest aside until a day. Inline and
 * non-modal, like `DeadlineForm`: 09_UI §3 keeps modals for consequential
 * confirmations, and a deferral comes back by itself.
 *
 * "Tomorrow" sends no date. The Core works out which day that is, so this
 * screen does no date arithmetic (UI-P1). A date the Core refuses, such as
 * a past one, is shown here with its own message, and the quest list stays.
 */
export default function DeferQuest({
  taskId,
  title,
  onDeferred,
  onClose,
}: {
  taskId: string;
  title: string;
  onDeferred: () => Promise<void>;
  onClose: () => void;
}) {
  const [until, setUntil] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function defer(params: { id: string; until?: string }) {
    setSubmitting(true);
    setError(null);
    try {
      await callOperation("task.defer", params, newIdempotencyKey());
    } catch (err) {
      setError(err instanceof ApiError ? err.envelope.message : String(err));
      setSubmitting(false);
      return;
    }
    onClose();
    await onDeferred();
  }

  return (
    <div
      className="defer-quest"
      role="region"
      aria-label={`Defer "${title}"`}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
    >
      <button
        type="button"
        autoFocus
        className="defer-quest__button"
        disabled={submitting}
        onClick={() => defer({ id: taskId })}
      >
        Tomorrow
      </button>
      <input
        type="date"
        className="defer-quest__date"
        aria-label="Bring back on"
        value={until}
        disabled={submitting}
        onChange={(e) => setUntil(e.target.value)}
      />
      <button
        type="button"
        className="defer-quest__button"
        disabled={submitting || !until}
        onClick={() => defer({ id: taskId, until })}
      >
        Defer to date
      </button>
      <button type="button" className="defer-quest__button" onClick={onClose}>
        Cancel
      </button>
      {error && <p className="defer-quest__error">{error}</p>}
    </div>
  );
}

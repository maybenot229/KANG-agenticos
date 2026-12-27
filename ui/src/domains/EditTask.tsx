import { useState } from "react";
import { callOperation, newIdempotencyKey, ApiError } from "../api/client";
import type { TaskListResponse } from "../generated/task";
import "./EditTask.css";

/**
 * Edit one task (FR-002, `task.update`, ADR-060). Inline and non-modal, like
 * `DeferQuest`: 09_UI §3 keeps modals for consequential confirmations.
 *
 * Only the fields Kang changed are sent, with the revision he was looking
 * at. If the task changed since, the Core refuses the edit. The form then
 * shows why and offers a reload, because saving over a change he has not
 * seen would lose it.
 */

type Task = TaskListResponse["tasks"][number];

const PRIORITIES = [1, 2, 3, 4, 5];

function changedFields(task: Task, form: Pick<Task, "title" | "priority" | "due" | "notes">) {
  return Object.fromEntries(
    Object.entries(form).filter(([name, value]) => value !== task[name as keyof Task]),
  );
}

export default function EditTask({
  task,
  onChanged,
  onClose,
}: {
  task: Task;
  onChanged: () => Promise<void>;
  onClose: () => void;
}) {
  const [title, setTitle] = useState(task.title);
  const [priority, setPriority] = useState(task.priority);
  const [due, setDue] = useState(task.due);
  const [notes, setNotes] = useState(task.notes);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<{ message: string; stale: boolean } | null>(null);

  const changes = changedFields(task, { title, priority, due, notes });
  const canSave =
    !submitting &&
    !error?.stale &&
    title.trim() !== "" &&
    Object.keys(changes).length > 0;

  async function save() {
    setSubmitting(true);
    setError(null);
    try {
      await callOperation(
        "task.update",
        { id: task.id, expected_revision: task.revision, ...changes },
        newIdempotencyKey(),
      );
    } catch (err) {
      setError(
        err instanceof ApiError
          ? { message: err.envelope.message, stale: err.envelope.code === "conflict" }
          : { message: String(err), stale: false },
      );
      setSubmitting(false);
      return;
    }
    await onChanged();
  }

  return (
    <form
      className="edit-task"
      aria-label={`Edit "${task.title}"`}
      onSubmit={(e) => {
        e.preventDefault();
        if (canSave) save();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
    >
      <label className="edit-task__field edit-task__field--wide">
        Title
        <input
          autoFocus
          className="edit-task__input"
          value={title}
          disabled={submitting}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label className="edit-task__field">
        Priority (1 is highest)
        <select
          className="edit-task__input"
          value={priority}
          disabled={submitting}
          onChange={(e) => setPriority(Number(e.target.value))}
        >
          {PRIORITIES.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </label>
      <label className="edit-task__field">
        Due
        <input
          type="date"
          className="edit-task__input"
          value={due ?? ""}
          disabled={submitting}
          onChange={(e) => setDue(e.target.value || null)}
        />
      </label>
      <label className="edit-task__field edit-task__field--wide">
        Notes
        <textarea
          className="edit-task__input"
          rows={3}
          value={notes ?? ""}
          disabled={submitting}
          onChange={(e) => setNotes(e.target.value || null)}
        />
      </label>
      <button type="submit" className="edit-task__button" disabled={!canSave}>
        Save
      </button>
      <button type="button" className="edit-task__button" onClick={onClose}>
        Cancel
      </button>
      {error && (
        <p className="edit-task__error" role="alert">
          {error.message}
        </p>
      )}
      {error?.stale && (
        <button type="button" className="edit-task__button" onClick={onChanged}>
          Reload tasks
        </button>
      )}
    </form>
  );
}

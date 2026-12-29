import { useEffect, useState } from "react";
import { callOperation, ApiError } from "../api/client";
import type { TaskListResponse } from "../generated/task";
import EditTask from "./EditTask";
import "./TaskList.css";

/**
 * Every unfinished task (`task.list`, ADR-060), deferred ones included, so
 * any of them can be found and edited. The quests above it are only the few
 * the Planner chose. Last changed first is the Core's order (API-008), so a
 * saved edit moves to the top.
 *
 * After a save the plan is re-fetched first and this list second. Planning
 * can stamp a task, which changes its revision, and a list read before that
 * would hand the next edit a stale one.
 */

type Task = TaskListResponse["tasks"][number];

type LoadState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; tasks: Task[]; nextCursor: string | null };

function describe(task: Task): string {
  const status =
    task.status === "deferred" && task.plan_date
      ? `deferred until ${task.plan_date}`
      : task.status;
  return `priority ${task.priority} · ${status}${task.due ? ` · due ${task.due}` : ""}`;
}

export default function TaskList({ onChanged }: { onChanged: () => Promise<void> }) {
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [editingId, setEditingId] = useState<string | null>(null);

  async function load(
    cancelledRef: { current: boolean },
    shown: Task[] = [],
    cursor: string | null = null,
  ) {
    try {
      const page = await callOperation<TaskListResponse>("task.list", { cursor });
      if (cancelledRef.current) return;
      setState({
        status: "ready",
        tasks: [...shown, ...page.tasks],
        nextCursor: page.next_cursor,
      });
    } catch (err) {
      if (cancelledRef.current) return;
      const message = err instanceof ApiError ? err.envelope.message : String(err);
      setState({ status: "error", message });
    }
  }

  useEffect(() => {
    const cancelledRef = { current: false };
    load(cancelledRef);
    return () => {
      cancelledRef.current = true;
    };
  }, []);

  async function refresh() {
    setEditingId(null);
    await onChanged();
    await load({ current: false });
  }

  if (state.status === "loading") {
    return <p className="task-list__status">Loading…</p>;
  }
  if (state.status === "error") {
    return (
      <p className="task-list__status task-list__status--error">{state.message}</p>
    );
  }
  if (state.tasks.length === 0) {
    return <p className="task-list__status">No unfinished tasks.</p>;
  }

  const { tasks, nextCursor } = state;
  return (
    <>
      <ul className="task-list" aria-label="Unfinished tasks">
        {tasks.map((task) => (
          <li key={task.id} className="task-list__item">
            <span className="task-list__title">{task.title}</span>
            <span className="task-list__meta">{describe(task)}</span>
            <button
              type="button"
              className="task-list__button"
              aria-expanded={editingId === task.id}
              aria-label={`Edit "${task.title}"`}
              onClick={() => setEditingId(editingId === task.id ? null : task.id)}
            >
              Edit
            </button>
            {editingId === task.id && (
              <EditTask
                task={task}
                onChanged={refresh}
                onClose={() => setEditingId(null)}
              />
            )}
          </li>
        ))}
      </ul>
      {nextCursor && (
        <button
          type="button"
          className="task-list__button task-list__more"
          onClick={() => load({ current: false }, tasks, nextCursor)}
        >
          Show more
        </button>
      )}
    </>
  );
}

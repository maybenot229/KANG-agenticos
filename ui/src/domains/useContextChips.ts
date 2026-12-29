import { useEffect, useState } from "react";
import { callOperation, newIdempotencyKey, ApiError } from "../api/client";
import type { PlanGenerateResponse } from "../generated/plan";
import type { ProjectListResponse } from "../generated/project";
import type { TaskGetResponse } from "../generated/task";

/**
 * Chat's "basic context" (09_UI §5, ADR-044 D4): the client reads what a
 * chip shows and sends that same text, so the chip Kang sees is exactly
 * the context KANG gets. Two chips — today's plan and the active projects,
 * the two PRD §10.13 names. "Active entity" has no chip: Chat is its own
 * domain, so no entity is open while it is on screen.
 *
 * `plan.generate` is a command, and is called here for the same reason
 * Zone 1 calls it: no plan query exists (ADR-044 finding 4), and the
 * Planner is deterministic, so the same day yields the same plan.
 */
export interface ContextChips {
  chips: string[];
  /** Sources that could not be read — said out loud, never sent as empty. */
  problems: string[];
  loading: boolean;
  remove: (chip: string) => void;
  /** Re-reads every source, which also brings back removed chips. */
  refresh: () => void;
}

async function planChip(): Promise<string> {
  const plan = await callOperation<PlanGenerateResponse>(
    "plan.generate",
    {},
    newIdempotencyKey(),
  );
  const quests = await Promise.all(
    plan.quest_ids.map((id) => callOperation<TaskGetResponse>("task.get", { id })),
  );
  const titles = quests.map((quest) => quest.title).join("; ");
  return `Today's plan (${plan.plan_date}): ${titles || "no quests"}`;
}

async function projectsChip(): Promise<string> {
  const { projects } = await callOperation<ProjectListResponse>("project.list", {});
  const names = projects.filter((p) => p.status === "active").map((p) => p.name);
  return `Active projects: ${names.join("; ") || "none"}`;
}

const SOURCES = [
  { name: "Today's plan", read: planChip },
  { name: "Active projects", read: projectsChip },
];

export function useContextChips(): ContextChips {
  const [chips, setChips] = useState<string[]>([]);
  const [problems, setProblems] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    Promise.allSettled(SOURCES.map((source) => source.read())).then((outcomes) => {
      if (cancelled) return;
      const read: string[] = [];
      const failed: string[] = [];
      outcomes.forEach((outcome, i) => {
        if (outcome.status === "fulfilled") {
          read.push(outcome.value);
          return;
        }
        const err: unknown = outcome.reason;
        const why = err instanceof ApiError ? err.envelope.message : String(err);
        failed.push(`${SOURCES[i].name} could not be read: ${why}`);
      });
      setChips(read);
      setProblems(failed);
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [generation]);

  return {
    chips,
    problems,
    loading,
    remove: (chip) => setChips((current) => current.filter((c) => c !== chip)),
    refresh: () => setGeneration((g) => g + 1),
  };
}

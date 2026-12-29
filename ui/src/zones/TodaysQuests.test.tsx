import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TodaysQuests from "./TodaysQuests";
import { ApiError, callOperation } from "../api/client";

// task.complete's UI entry point (added 2026-08-09) — Zone 1's "Done"
// button, the first place completing anything is possible in the app.
vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>(
    "../api/client",
  );
  return {
    ...actual,
    callOperation: vi.fn(),
  };
});

const PLAN_WITH_ONE_QUEST = {
  plan_date: "2026-08-09",
  quest_ids: ["task-1"],
  deadline_ids: [],
  calendar_event_ids: [],
  estimated_minutes: 30,
  deferred_count: 0,
};

const QUEST_TASK = {
  id: "task-1",
  title: "Ship the goal domain",
  status: "open",
  priority: 2,
  revision: 1,
};

const EMPTY_PLAN = { ...PLAN_WITH_ONE_QUEST, quest_ids: [] };

describe("TodaysQuests", () => {
  beforeEach(() => {
    vi.mocked(callOperation).mockReset();
  });

  it("renders a Done button per quest", async () => {
    vi.mocked(callOperation).mockImplementation(async (op: string) => {
      if (op === "plan.generate") return PLAN_WITH_ONE_QUEST;
      if (op === "task.get") return QUEST_TASK;
      throw new Error(`unexpected op ${op}`);
    });
    render(<TodaysQuests />);

    await waitFor(() => {
      expect(screen.getByText("Ship the goal domain")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: 'Mark "Ship the goal domain" done' }),
    ).toBeInTheDocument();
  });

  it("clicking Done calls task.complete with a fresh idempotency key, then re-fetches", async () => {
    const user = userEvent.setup();
    let planCallCount = 0;
    vi.mocked(callOperation).mockImplementation(
      async (op: string, params?: unknown) => {
        if (op === "plan.generate") {
          planCallCount += 1;
          return planCallCount === 1 ? PLAN_WITH_ONE_QUEST : EMPTY_PLAN;
        }
        if (op === "task.get") return QUEST_TASK;
        if (op === "task.complete") {
          return { task_id: "task-1", revision: 2, completed_at: "2026-08-09T00:00:00Z" };
        }
        throw new Error(`unexpected op ${op} ${JSON.stringify(params)}`);
      },
    );
    render(<TodaysQuests />);

    await waitFor(() => {
      expect(screen.getByText("Ship the goal domain")).toBeInTheDocument();
    });
    await user.click(
      screen.getByRole("button", { name: 'Mark "Ship the goal domain" done' }),
    );

    await waitFor(() => {
      expect(callOperation).toHaveBeenCalledWith(
        "task.complete",
        { id: "task-1" },
        expect.any(String),
      );
    });
    // The completed quest no longer matches plannable() — re-fetch reflects that.
    await waitFor(() => {
      expect(screen.getByText("No quests scheduled today.")).toBeInTheDocument();
    });
  });

  // task.defer's UI entry point (ADR-059).
  async function openDefer(deferResult: () => unknown) {
    const user = userEvent.setup();
    let planCallCount = 0;
    vi.mocked(callOperation).mockImplementation(async (op: string) => {
      if (op === "plan.generate") {
        planCallCount += 1;
        return planCallCount === 1 ? PLAN_WITH_ONE_QUEST : EMPTY_PLAN;
      }
      if (op === "task.get") return QUEST_TASK;
      if (op === "task.defer") return deferResult();
      throw new Error(`unexpected op ${op}`);
    });
    render(<TodaysQuests />);
    await user.click(
      await screen.findByRole("button", { name: 'Defer "Ship the goal domain"' }),
    );
    return user;
  }

  const DEFERRED = { task_id: "task-1", revision: 2, deferred_until: "2026-08-10" };

  it("Defer, Tomorrow sends no date and re-fetches", async () => {
    const user = await openDefer(() => DEFERRED);
    await user.click(screen.getByRole("button", { name: "Tomorrow" }));

    expect(await screen.findByText("No quests scheduled today.")).toBeInTheDocument();
    expect(callOperation).toHaveBeenCalledWith(
      "task.defer",
      { id: "task-1" },
      expect.any(String),
    );
  });

  it("Defer to a picked date sends that date", async () => {
    const user = await openDefer(() => DEFERRED);
    expect(screen.getByRole("button", { name: "Defer to date" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Bring back on"), {
      target: { value: "2026-08-20" },
    });
    await user.click(screen.getByRole("button", { name: "Defer to date" }));

    expect(await screen.findByText("No quests scheduled today.")).toBeInTheDocument();
    expect(callOperation).toHaveBeenCalledWith(
      "task.defer",
      { id: "task-1", until: "2026-08-20" },
      expect.any(String),
    );
  });

  it("a refused deferral shows the Core's message and keeps the quests", async () => {
    const user = await openDefer(() => {
      throw new ApiError({
        code: "invalid_request",
        message: "until must be after today",
      } as ConstructorParameters<typeof ApiError>[0]);
    });
    await user.click(screen.getByRole("button", { name: "Tomorrow" }));

    expect(await screen.findByText("until must be after today")).toBeInTheDocument();
    expect(screen.getByText("Ship the goal domain")).toBeInTheDocument();
  });

  it("Cancel closes the choice without calling task.defer", async () => {
    const user = await openDefer(() => DEFERRED);
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("button", { name: "Tomorrow" })).toBeNull();
    expect(callOperation).not.toHaveBeenCalledWith(
      "task.defer",
      expect.anything(),
      expect.anything(),
    );
  });

  it("tasks the Planner had no room for are not called deferred", async () => {
    vi.mocked(callOperation).mockImplementation(async (op: string) =>
      op === "plan.generate" ? { ...PLAN_WITH_ONE_QUEST, deferred_count: 3 } : QUEST_TASK,
    );
    render(<TodaysQuests />);
    expect(await screen.findByText(/3 didn't fit today/)).toBeInTheDocument();
  });
});

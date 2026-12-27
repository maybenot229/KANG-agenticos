import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TaskList from "./TaskList";
import { callOperation, ApiError } from "../api/client";

// task.list and task.update's UI entry point (ADR-060).
vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>(
    "../api/client",
  );
  return {
    ...actual,
    callOperation: vi.fn(),
  };
});

const TASK = {
  id: "task-1",
  title: "Olympiad dril",
  status: "open",
  priority: 3,
  due: null,
  notes: null,
  plan_date: null,
  updated_at: "2026-12-27T00:00:00+00:00",
  revision: 4,
};
const AWAY = {
  ...TASK,
  id: "task-2",
  title: "Clean desk",
  status: "deferred",
  plan_date: "2027-01-04",
};

function mockCore(
  list: (params: { cursor: string | null }) => unknown,
  update: () => unknown = () => ({ task_id: "task-1", revision: 5 }),
) {
  vi.mocked(callOperation).mockImplementation(async (operation, params) => {
    if (operation === "task.list") return list(params as { cursor: string | null });
    if (operation === "task.update") return update();
    throw new Error(`unexpected operation ${operation}`);
  });
}

function updateCalls() {
  return vi.mocked(callOperation).mock.calls.filter(([op]) => op === "task.update");
}

describe("TaskList", () => {
  const onChanged = vi.fn(async () => {});

  beforeEach(() => {
    vi.mocked(callOperation).mockReset();
    onChanged.mockClear();
  });

  async function openEditor() {
    const user = userEvent.setup();
    render(<TaskList onChanged={onChanged} />);
    await user.click(await screen.findByRole("button", { name: 'Edit "Olympiad dril"' }));
    return user;
  }

  it("shows a deferred task with the day it returns", async () => {
    mockCore(() => ({ tasks: [TASK, AWAY], next_cursor: null }));
    render(<TaskList onChanged={onChanged} />);
    expect(
      await screen.findByText("priority 3 · deferred until 2027-01-04"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("Show more adds the next page below the first", async () => {
    mockCore(({ cursor }) =>
      cursor === "c1"
        ? { tasks: [AWAY], next_cursor: null }
        : { tasks: [TASK], next_cursor: "c1" },
    );
    const user = userEvent.setup();
    render(<TaskList onChanged={onChanged} />);
    await user.click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Clean desk")).toBeInTheDocument();
    expect(screen.getByText("Olympiad dril")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("sends only the changed fields with the revision shown, then re-fetches", async () => {
    let saved = false;
    mockCore(
      () => ({
        tasks: [saved ? { ...TASK, title: "Olympiad drill" } : TASK],
        next_cursor: null,
      }),
      () => {
        saved = true;
        return { task_id: "task-1", revision: 5 };
      },
    );
    const user = await openEditor();
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled(); // nothing changed yet

    await user.type(screen.getByLabelText("Title"), "l");
    await user.selectOptions(screen.getByLabelText(/Priority/), "1");
    await user.click(save);

    expect(updateCalls()).toEqual([
      [
        "task.update",
        { id: "task-1", expected_revision: 4, title: "Olympiad drill", priority: 1 },
        expect.any(String),
      ],
    ]);
    expect(await screen.findByText("Olympiad drill")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });

  it("emptying the notes clears them with null", async () => {
    mockCore(() => ({ tasks: [{ ...TASK, notes: "old" }], next_cursor: null }));
    const user = await openEditor();
    await user.clear(screen.getByLabelText("Notes"));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(updateCalls()[0][1]).toEqual({
      id: "task-1",
      expected_revision: 4,
      notes: null,
    });
  });

  it("a blank title cannot be saved", async () => {
    mockCore(() => ({ tasks: [TASK], next_cursor: null }));
    const user = await openEditor();
    await user.clear(screen.getByLabelText("Title"));
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("a stale edit shows the Core's reason, blocks saving and offers a reload", async () => {
    mockCore(
      () => ({ tasks: [TASK], next_cursor: null }),
      () => {
        throw new ApiError({
          code: "conflict",
          message: "task task-1 changed since it was read",
          correlation_id: "corr-1",
          retryable: false,
        });
      },
    );
    const user = await openEditor();
    await user.type(screen.getByLabelText("Title"), "l");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "task task-1 changed since it was read",
    );
    expect(screen.getByLabelText("Title")).toHaveValue("Olympiad drill");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Reload tasks" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  });

  it("Escape closes the editor without saving", async () => {
    mockCore(() => ({ tasks: [TASK], next_cursor: null }));
    const user = await openEditor();
    await user.type(screen.getByLabelText("Title"), "l{Escape}");
    expect(screen.queryByLabelText("Title")).not.toBeInTheDocument();
    expect(updateCalls()).toEqual([]);
  });
});

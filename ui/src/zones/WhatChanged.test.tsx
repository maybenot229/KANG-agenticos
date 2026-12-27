import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import WhatChanged from "./WhatChanged";
import { callOperation, ApiError } from "../api/client";
import type { DigestGetResponse } from "../generated/digest";

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>(
    "../api/client",
  );
  return { ...actual, callOperation: vi.fn() };
});

const DIGEST: DigestGetResponse = {
  items: [
    { change: "done", kind: "task", entity_id: "t1", title: "Essay", at: "2026-01-02T00:00:00+00:00" },
    { change: "new", kind: "memory", entity_id: "m1", title: null, at: "2026-01-01T00:00:00+00:00" },
  ],
  agent_runs: { total: 12, failed: 1 },
  marker: { event_id: "e2", at: "2026-01-02T01:00:00+00:00" },
  marker_found: true,
  truncated: false,
};
const CAUGHT_UP: DigestGetResponse = {
  ...DIGEST,
  items: [],
  agent_runs: { total: 0, failed: 0 },
};

function renderZone(onOpenSystem = vi.fn()) {
  return render(<WhatChanged onOpenSystem={onOpenSystem} />);
}

describe("WhatChanged", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.mocked(callOperation).mockReset();
  });

  it("lists new and finished items and the agent line", async () => {
    vi.mocked(callOperation).mockResolvedValue(DIGEST);
    renderZone();
    expect(await screen.findByText("Essay")).toBeInTheDocument();
    expect(screen.getByText(/^task done/)).toBeInTheDocument();
    expect(screen.getByText(/^New memory record/)).toBeInTheDocument();
    expect(screen.getByText(/12 agent runs, 1 failed\./)).toBeInTheDocument();
    expect(callOperation).toHaveBeenCalledWith("digest.get", {});
  });

  it("opening the zone does not mark it as seen; the button does", async () => {
    vi.mocked(callOperation).mockResolvedValueOnce(DIGEST).mockResolvedValue(CAUGHT_UP);
    const { unmount } = renderZone();
    await screen.findByText("Essay");
    expect(localStorage.length).toBe(0);

    await userEvent.click(screen.getByRole("button", { name: "Mark as seen" }));
    expect(await screen.findByText("Nothing new or finished.")).toBeInTheDocument();
    expect(screen.getByText(/No agent runs\./)).toBeInTheDocument();

    // The marker outlives the component: the next visit resumes from it.
    unmount();
    renderZone();
    await screen.findByText("Nothing new or finished.");
    expect(callOperation).toHaveBeenLastCalledWith("digest.get", {
      marker_event_id: "e2",
      marker_at: "2026-01-02T01:00:00+00:00",
    });
  });

  it("says when the marker is lost and when the page was cut", async () => {
    vi.mocked(callOperation).mockResolvedValue({
      ...DIGEST,
      marker_found: false,
      truncated: true,
    });
    renderZone();
    expect(await screen.findByText(/no longer in the log/)).toBeInTheDocument();
    expect(screen.getByText(/only the newest events were read/)).toBeInTheDocument();
  });

  it("leads to System, where each run is listed", async () => {
    vi.mocked(callOperation).mockResolvedValue(DIGEST);
    const onOpenSystem = vi.fn();
    renderZone(onOpenSystem);
    await userEvent.click(await screen.findByRole("button", { name: "See System" }));
    expect(onOpenSystem).toHaveBeenCalledOnce();
  });

  it("shows the API's own sentence on failure", async () => {
    vi.mocked(callOperation).mockRejectedValue(
      new ApiError({
        code: "internal",
        message: "the log is unreadable",
        correlation_id: "c",
        retryable: false,
      }),
    );
    renderZone();
    expect(await screen.findByText("the log is unreadable")).toBeInTheDocument();
  });
});

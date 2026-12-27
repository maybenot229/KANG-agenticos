import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ChatScreen from "./ChatScreen";

// Faked at the wire, not at `callOperation`: refusals, the correlation id
// and a dead Core are envelope-level facts, so the real client runs here.
vi.mock("../api/session", () => ({
  getSession: () => Promise.resolve({ host: "127.0.0.1", port: 1, token: "t" }),
}));

type Reply = { result: unknown } | { error: Record<string, unknown> } | Error;
type Responder = Reply | ((params: Record<string, unknown>) => Reply | Promise<Reply>);

let sent: { operation: string; params: Record<string, unknown> }[];

const BASE: Record<string, Responder> = {
  "conversation.list": { result: { conversations: [] } },
  "plan.generate": { result: { plan_date: "2026-12-28", quest_ids: ["t1"] } },
  "task.get": { result: { id: "t1", title: "Write the essay" } },
  "project.list": {
    result: {
      projects: [
        { id: "p1", name: "Robotics", status: "active" },
        { id: "p2", name: "Old site", status: "completed" },
      ],
    },
  },
};

function core(overrides: Record<string, Responder> = {}) {
  const responders = { ...BASE, ...overrides };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init: RequestInit) => {
      const { operation, params } = JSON.parse(String(init.body));
      sent.push({ operation, params });
      const responder = responders[operation];
      if (!responder) throw new Error(`unexpected operation ${operation}`);
      const reply = typeof responder === "function" ? await responder(params) : responder;
      if (reply instanceof Error) throw reply;
      const body =
        "error" in reply
          ? { ok: false, error: { correlation_id: "corr-9", retryable: false, ...reply.error } }
          : { ok: true, result: reply.result, correlation_id: "corr-1" };
      return { json: async () => body };
    }),
  );
}

const answered = (reply: string, degraded = false): Reply => ({
  result: { reply, degraded, conversation_id: "conv-1" },
});

const chatSends = () => sent.filter((s) => s.operation === "chat.send").map((s) => s.params);

async function openAndSend(text: string) {
  const user = userEvent.setup();
  render(<ChatScreen />);
  await screen.findByText(/Active projects/);
  await user.type(screen.getByLabelText("Message"), `${text}{Enter}`);
  return user;
}

describe("ChatScreen", () => {
  beforeEach(() => {
    sent = [];
  });
  afterEach(() => vi.unstubAllGlobals());

  it("sends exactly the chips on screen, and continues the same conversation", async () => {
    core({ "chat.send": () => answered("Start with the essay.") });
    const user = await openAndSend("What first?");

    await screen.findByText("Start with the essay.");
    await user.type(screen.getByLabelText("Message"), "Why?{Enter}");
    await waitFor(() => expect(chatSends()).toHaveLength(2));

    expect(chatSends()[0]).toEqual({
      message: "What first?",
      context_chips: [
        "Today's plan (2026-12-28): Write the essay",
        "Active projects: Robotics",
      ],
      conversation_id: null,
    });
    expect(chatSends()[1].conversation_id).toBe("conv-1");
  });

  it("never sends a chip Kang removed", async () => {
    core({ "chat.send": answered("ok") });
    const user = userEvent.setup();
    render(<ChatScreen />);
    await user.click(await screen.findByRole("button", { name: /Remove "Active projects/ }));
    await user.type(screen.getByLabelText("Message"), "hi{Enter}");

    await screen.findByText("ok");
    expect(chatSends()[0].context_chips).toEqual([
      "Today's plan (2026-12-28): Write the essay",
    ]);
  });

  it("says when a context source could not be read, and still sends the rest", async () => {
    core({
      "plan.generate": { error: { code: "internal", message: "planner broke" } },
      "chat.send": answered("ok"),
    });
    await openAndSend("hi");

    expect(
      screen.getByText("Today's plan could not be read: planner broke"),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(chatSends()[0].context_chips).toEqual(["Active projects: Robotics"]),
    );
  });

  it("marks a degraded turn as no AI reply, never as KANG speaking", async () => {
    core({ "chat.send": answered("Chat is unavailable right now.", true) });
    await openAndSend("hi");

    await screen.findByText("Chat is unavailable right now.");
    expect(screen.getByText("Degraded: no AI reply")).toBeInTheDocument();
    expect(screen.queryByText("KANG")).not.toBeInTheDocument();
  });

  it("shows a refusal in the Core's own words and gives the message back", async () => {
    core({
      "chat.send": {
        error: {
          code: "budget_exhausted",
          message: "The monthly model budget is used up.",
          remedy: "Raise the cap in kang.toml.",
        },
      },
    });
    const user = await openAndSend("Plan my week");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The monthly model budget is used up.");
    expect(alert).toHaveTextContent("Raise the cap in kang.toml.");
    expect(alert).toHaveTextContent("corr-9");
    expect(screen.getByLabelText("Message")).toHaveValue("Plan my week");
    expect(chatSends()).toHaveLength(1); // never retried on its own

    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says so when the Core does not answer at all", async () => {
    core({ "chat.send": new TypeError("Failed to fetch") });
    await openAndSend("hi");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No answer came back from KANG's Core (Failed to fetch).",
    );
  });

  it("blocks a second send while one is waiting", async () => {
    let finish: (reply: Reply) => void = () => {};
    core({ "chat.send": () => new Promise<Reply>((resolve) => (finish = resolve)) });
    const user = await openAndSend("one");

    await screen.findByText(/Waiting for the model/);
    await user.type(screen.getByLabelText("Message"), "two{Enter}");
    expect(chatSends()).toHaveLength(1);

    finish(answered("done"));
    await screen.findByText("done");
    expect(screen.getByLabelText("Message")).toHaveValue("two");
  });

  it("resumes the latest conversation, and can start a new one", async () => {
    core({
      "conversation.list": { result: { conversations: [{ id: "conv-7", message_count: 80 }] } },
      "message.list": {
        result: {
          messages: [
            { id: "m1", role: "kang", content: "earlier question" },
            { id: "m2", role: "agent", content: "earlier answer" },
          ],
        },
      },
      "chat.send": answered("fresh"),
    });
    const user = userEvent.setup();
    render(<ChatScreen />);

    await screen.findByText("earlier answer");
    expect(screen.getByText("Only the most recent messages are shown.")).toBeInTheDocument();
    // No stored link from an old message to its invocation, so none offered.
    expect(screen.queryByRole("button", { name: "Why?" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "New conversation" }));
    expect(screen.queryByText("earlier answer")).not.toBeInTheDocument();
    await screen.findByText(/Active projects/);
    await user.type(screen.getByLabelText("Message"), "hi{Enter}");
    await screen.findByText("fresh");
    expect(chatSends()[0].conversation_id).toBeNull();
  });

  it("says when the last message has no recorded reply", async () => {
    core({
      "conversation.list": { result: { conversations: [{ id: "conv-7", message_count: 1 }] } },
      "message.list": { result: { messages: [{ id: "m1", role: "kang", content: "lost?" }] } },
    });
    render(<ChatScreen />);
    expect(
      await screen.findByText(/No reply is recorded for this message/),
    ).toBeInTheDocument();
  });

  it("'Why?' on a reply opens that turn's own explanation", async () => {
    core({
      "chat.send": answered("Because."),
      "explain.invocation": {
        result: { manifest: '{"agent":"chat"}', chain: [], reconstructed_from: "invocation + audit" },
      },
    });
    const user = await openAndSend("hi");
    await user.click(await screen.findByRole("button", { name: "Why?" }));

    await screen.findByText('{"agent":"chat"}');
    expect(sent[sent.length - 1]).toEqual({
      operation: "explain.invocation",
      params: { correlation_id: "corr-1" },
    });
  });
});

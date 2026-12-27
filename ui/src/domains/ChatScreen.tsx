import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import InvocationExplain from "../common/InvocationExplain";
import { useChat, type ChatEntry, type ChatFailure } from "./useChat";
import { useContextChips, type ContextChips } from "./useContextChips";
import "./ChatScreen.css";

/**
 * Chat domain (09_UI §5, PRD §10.13), depth 1: one conversation over
 * `chat.send` (ADR-044/046). `chat.send` blocks for one model call and does
 * not stream, so waiting is a plain sentence (§5 bars typing indicators
 * for non-streaming work) and there is no cancel to offer.
 *
 * A degraded turn renders with its content and a marker; a refused or
 * failed one renders the failure (§13). The two never look alike, and
 * neither looks like a reply.
 */
const SPEAKER: Record<ChatEntry["role"], string> = {
  kang: "You",
  agent: "KANG",
  kang_system: "Degraded: no AI reply",
};

function Entry({ entry }: { entry: ChatEntry }) {
  const [whyOpen, setWhyOpen] = useState(false);
  return (
    <li className={`chat__entry chat__entry--${entry.role}`}>
      <p className="chat__speaker">{SPEAKER[entry.role]}</p>
      <p className="chat__content">{entry.content}</p>
      {entry.correlationId && (
        <>
          <button
            type="button"
            className="chat__quiet-button"
            aria-expanded={whyOpen}
            onClick={() => setWhyOpen((open) => !open)}
          >
            Why?
          </button>
          {whyOpen && <InvocationExplain correlationId={entry.correlationId} />}
        </>
      )}
    </li>
  );
}

function Failure({
  failure,
  onDismiss,
}: {
  failure: ChatFailure;
  onDismiss: () => void;
}) {
  return (
    <div role="alert" className="chat__failure">
      <p className="chat__failure-message">{failure.message}</p>
      {failure.remedy && <p className="chat__note">{failure.remedy}</p>}
      {failure.correlationId && (
        <p className="chat__note">Reference: {failure.correlationId}</p>
      )}
      <button type="button" className="chat__quiet-button" onClick={onDismiss}>
        Dismiss
      </button>
    </div>
  );
}

function Context({ context }: { context: ContextChips }) {
  return (
    <section aria-label="Context sent with your message" className="chat__context">
      {context.loading && <p className="chat__note">Reading today's context…</p>}
      {!context.loading && context.chips.length > 0 && (
        <ul className="chat__chips">
          {context.chips.map((chip) => (
            <li key={chip} className="chat__chip">
              <span>{chip}</span>
              <button
                type="button"
                className="chat__chip-remove"
                aria-label={`Remove "${chip}"`}
                onClick={() => context.remove(chip)}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      {!context.loading && context.chips.length === 0 && (
        <p className="chat__note">No plan or project context will be sent.</p>
      )}
      {context.problems.map((problem) => (
        <p key={problem} className="chat__note">
          {problem}
        </p>
      ))}
      <button
        type="button"
        className="chat__quiet-button"
        disabled={context.loading}
        onClick={context.refresh}
      >
        Refresh context
      </button>
    </section>
  );
}

export default function ChatScreen() {
  const chat = useChat();
  const context = useContextChips();
  const [draft, setDraft] = useState("");
  const end = useRef<HTMLDivElement>(null);

  const { entries, phase, failure } = chat;
  const unanswered =
    phase === "idle" && !failure && entries[entries.length - 1]?.role === "kang";
  const canSend = phase === "idle" && !context.loading && draft.trim() !== "";

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [entries, phase, failure]);

  async function submit() {
    if (!canSend) return;
    const message = draft;
    setDraft("");
    const recorded = await chat.send(message, context.chips);
    // Give the words back, unless Kang has already started typing new ones.
    if (!recorded) setDraft((current) => current || message);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submit();
    }
  }

  return (
    <section aria-label="Chat" className="chat">
      <header className="chat__header">
        <h2 className="chat__heading">Chat</h2>
        <button
          type="button"
          className="chat__quiet-button"
          disabled={phase !== "idle" || entries.length === 0}
          onClick={chat.startNew}
        >
          New conversation
        </button>
      </header>

      <div className="chat__transcript">
        {phase === "loading" && <p className="chat__note">Loading conversation…</p>}
        {phase === "idle" && entries.length === 0 && !failure && (
          <p className="chat__note">No messages yet.</p>
        )}
        {chat.truncated && (
          <p className="chat__note">Only the most recent messages are shown.</p>
        )}
        <ol role="log" aria-label="Conversation" className="chat__entries">
          {entries.map((entry) => (
            <Entry key={entry.id} entry={entry} />
          ))}
        </ol>
        {phase === "waiting" && (
          <p role="status" className="chat__note">
            Waiting for the model. This can take up to a minute.
          </p>
        )}
        {unanswered && (
          <p className="chat__note">
            No reply is recorded for this message.{" "}
            <button type="button" className="chat__quiet-button" onClick={chat.reload}>
              Check again
            </button>
          </p>
        )}
        {failure && <Failure failure={failure} onDismiss={chat.dismissFailure} />}
        <div ref={end} />
      </div>

      <Context context={context} />

      <form
        className="chat__composer"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <textarea
          aria-label="Message"
          className="chat__input"
          rows={2}
          autoFocus
          placeholder="Enter sends, Shift+Enter adds a line"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button type="submit" className="chat__send" disabled={!canSend}>
          Send
        </button>
      </form>
    </section>
  );
}

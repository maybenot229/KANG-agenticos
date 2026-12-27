import { useCallback, useEffect, useRef, useState } from "react";
import {
  callOperation,
  callOperationTraced,
  newIdempotencyKey,
  ApiError,
} from "../api/client";
import type { ChatSendResponse } from "../generated/chat";
import type { ConversationListResponse } from "../generated/conversation";
import type { MessageListResponse } from "../generated/message";

/**
 * One chat conversation as the Core records it (ADR-046). The Core owns the
 * transcript; this hook holds only what is on screen. Opening Chat resumes
 * the most recent conversation, because the screen unmounts whenever Kang
 * visits another domain and UI-P1 forbids keeping a local copy.
 */
export type ChatRole = "kang" | "agent" | "kang_system";

export interface ChatEntry {
  id: string;
  /** `kang_system` is a degraded turn: a system notice, not a reply (ADR-046 D3). */
  role: ChatRole;
  content: string;
  /** Only for replies received on this visit — the Core stores no link from
   *  a message to its invocation, so none is guessed for older ones. */
  correlationId?: string;
}

export interface ChatFailure {
  message: string;
  remedy?: string;
  correlationId?: string;
}

/** A refusal or failure in API-006's own words; anything that is not an
 *  envelope means no answer came back from the Core at all. */
function describeFailure(err: unknown): ChatFailure {
  if (err instanceof ApiError) {
    const { message, remedy, correlation_id } = err.envelope;
    return { message, remedy, correlationId: correlation_id };
  }
  const detail = err instanceof Error ? err.message : String(err);
  return {
    message: `No answer came back from KANG's Core (${detail}).`,
    remedy: "Check that the Core is running, then send the message again.",
  };
}

interface Transcript {
  conversationId: string | null;
  entries: ChatEntry[];
  /** The Core returned only the newest page of a longer conversation. */
  truncated: boolean;
}

const NEW_CONVERSATION: Transcript = {
  conversationId: null,
  entries: [],
  truncated: false,
};

async function readLatest(): Promise<Transcript> {
  const { conversations } = await callOperation<ConversationListResponse>(
    "conversation.list",
    { limit: 1 },
  );
  if (conversations.length === 0) return NEW_CONVERSATION;
  const [latest] = conversations;
  const { messages } = await callOperation<MessageListResponse>("message.list", {
    conversation_id: latest.id,
  });
  return {
    conversationId: latest.id,
    entries: messages.map(({ id, role, content }) => ({
      id,
      role: role as ChatRole,
      content,
    })),
    truncated: latest.message_count > messages.length,
  };
}

export function useChat() {
  const [transcript, setTranscript] = useState<Transcript>(NEW_CONVERSATION);
  const [phase, setPhase] = useState<"loading" | "idle" | "waiting">("loading");
  const [failure, setFailure] = useState<ChatFailure | null>(null);
  const mounted = useRef(true);

  const reload = useCallback(async () => {
    setPhase("loading");
    setFailure(null);
    try {
      const latest = await readLatest();
      if (mounted.current) setTranscript(latest);
    } catch (err) {
      if (mounted.current) setFailure(describeFailure(err));
    } finally {
      if (mounted.current) setPhase("idle");
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void reload();
    return () => {
      mounted.current = false;
    };
  }, [reload]);

  function append(entry: ChatEntry) {
    setTranscript((current) => ({ ...current, entries: [...current.entries, entry] }));
  }

  /** Resolves true once a turn is recorded, false when it was refused or failed. */
  async function send(message: string, contextChips: string[]): Promise<boolean> {
    setPhase("waiting");
    setFailure(null);
    append({ id: crypto.randomUUID(), role: "kang", content: message });
    try {
      const { result, correlationId } = await callOperationTraced<ChatSendResponse>(
        "chat.send",
        {
          message,
          context_chips: contextChips,
          conversation_id: transcript.conversationId,
        },
        newIdempotencyKey(),
      );
      setTranscript((current) => ({
        ...current,
        conversationId: result.conversation_id,
      }));
      append({
        id: crypto.randomUUID(),
        role: result.degraded ? "kang_system" : "agent",
        content: result.reply,
        correlationId,
      });
      return true;
    } catch (err) {
      setFailure(describeFailure(err));
      return false;
    } finally {
      setPhase("idle");
    }
  }

  return {
    ...transcript,
    phase,
    failure,
    send,
    reload,
    startNew: () => {
      setTranscript(NEW_CONVERSATION);
      setFailure(null);
    },
    dismissFailure: () => setFailure(null),
  };
}

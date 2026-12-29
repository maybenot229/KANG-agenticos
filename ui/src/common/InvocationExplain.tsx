import { useEffect, useState } from "react";
import { callOperation, ApiError } from "../api/client";
import type { ExplainInvocationResponse } from "../generated/explain";
import "./InvocationExplain.css";

/**
 * The `kang explain` view of one invocation (09_UI §11): what
 * `explain.invocation` reconstructed from permanent storage — its context
 * manifest and audit chain — never a narrative composed here. Extracted
 * from `InvocationsPanel.tsx` when Chat became its second caller.
 */
type LoadState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; explain: ExplainInvocationResponse };

export default function InvocationExplain({ correlationId }: { correlationId: string }) {
  const [state, setState] = useState<LoadState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });
    callOperation<ExplainInvocationResponse>("explain.invocation", {
      correlation_id: correlationId,
    }).then(
      (explain) => {
        if (!cancelled) setState({ status: "ready", explain });
      },
      (err: unknown) => {
        if (cancelled) return;
        const message = err instanceof ApiError ? err.envelope.message : String(err);
        setState({ status: "error", message });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [correlationId]);

  return (
    <div className="explain">
      {state.status === "loading" && <p className="explain__status">Reconstructing…</p>}
      {state.status === "error" && (
        <p className="explain__status explain__status--error">{state.message}</p>
      )}
      {state.status === "ready" && (
        <>
          <p className="explain__source">
            Reconstructed from {state.explain.reconstructed_from}.
          </p>
          {state.explain.manifest && (
            <pre className="explain__manifest">{state.explain.manifest}</pre>
          )}
          {state.explain.chain.length === 0 ? (
            <p className="explain__status">No audit entries for this correlation.</p>
          ) : (
            <ul className="explain__chain">
              {state.explain.chain.map((entry, i) => (
                <li key={i} className="explain__chain-entry">
                  <span className="explain__at">{entry.at}</span>
                  <span className="explain__line">
                    {entry.principal} · {entry.action}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}

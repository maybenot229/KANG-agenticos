import type { DigestGetResponse } from "../generated/digest";

/**
 * How far Kang has looked in Zone 3 (ADR-064 D1): the cursor 12_API §6 gives
 * a client to resume from. It is a reading position, not truth (UI-P1).
 * Losing it shows the digest from the start of the log again and loses
 * nothing.
 */
export type ChangeMarker = DigestGetResponse["marker"];

const KEY = "kang.whatChanged.marker";

export function readMarker(): ChangeMarker | null {
  const stored = localStorage.getItem(KEY);
  return stored === null ? null : (JSON.parse(stored) as ChangeMarker);
}

export function writeMarker(marker: ChangeMarker): void {
  localStorage.setItem(KEY, JSON.stringify(marker));
}

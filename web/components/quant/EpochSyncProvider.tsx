"use client";

// One epoch bus per page (Step 3 (a), S3-G1; lifted from Pair Trading UI spec 6.3).
// Components read it through `useEpochSync()`; nothing here is React state, so a cursor
// moving over a chart or island renders nothing.
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import {
  createEpochSync,
  type EpochSource,
  type EpochSync,
  type FrameScheduler,
} from "@/lib/quant/epoch-sync";

const EpochSyncContext = createContext<EpochSync | null>(null);

export function EpochSyncProvider({ children, frames }: { children: ReactNode; frames?: FrameScheduler }) {
  const [bus] = useState(() => createEpochSync({}, frames));
  useEffect(() => () => bus.dispose(), [bus]);
  return <EpochSyncContext.Provider value={bus}>{children}</EpochSyncContext.Provider>;
}

/** The page's bus, or null outside an `EpochSyncProvider`. */
export function useEpochSync(): EpochSync | null {
  return useContext(EpochSyncContext);
}

/** An island handle with the cursor half of the contract (6.3). */
export type CursorHandle = (() => void) & { setCursor?: (ms: number | null) => void };

/**
 * Subscribe an island handle to the bus's cursor; returns the unsubscribe.
 * When `selfSource` is given, updates published with that same source are skipped
 * so an island never echoes its own cursor back into a feedback loop.
 */
export function subscribeCursor(
  bus: EpochSync | null,
  handle: { current: CursorHandle | null },
  selfSource?: EpochSource,
): () => void {
  if (!bus) return () => undefined;
  let last: number | null | undefined;
  return bus.subscribe((s, source) => {
    if (s.cursorMs === last) return;
    last = s.cursorMs;
    if (selfSource !== undefined && source === selfSource) return;
    handle.current?.setCursor?.(s.cursorMs);
  });
}

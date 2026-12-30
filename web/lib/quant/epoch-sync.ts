// Site-wide UTC epoch bus (Step 3 (a), S3-G1; lifted from Pair Trading UI spec 6.3, 9.1).
// One bus per page carries shared range, cursor, anchor, "as known on" instant and brush window
// as integer UTC milliseconds, delivering changes to subscribers in one animation frame.
// It is not React state: pointer-driven values never cause a render.

export type EpochSource = "pointer" | "keyboard" | "url" | `island:${string}`;

export interface EpochState {
  /** [start, end] of the shared range, or null before a view sets it. */
  rangeMs: readonly [number, number] | null;
  cursorMs: number | null;
  anchorMs: number | null;
  asofMs: number | null;
  /** Optional [start, end] brush selection; omitted from snapshots until explicitly set. */
  brushMs?: readonly [number, number] | null;
}

export type EpochListener = (state: Readonly<EpochState>, source?: EpochSource) => void;

export interface EpochSync {
  get: () => Readonly<EpochState>;
  /** Change some fields; subscribers hear once, in the next frame, however many sets came before it. */
  set: (change: Partial<EpochState>, source?: EpochSource) => void;
  subscribe: (listener: EpochListener) => () => void;
  dispose: () => void;
}

export interface FrameScheduler {
  request: (cb: () => void) => number;
  cancel: (id: number) => void;
}

const RAF: FrameScheduler = {
  request: (cb) => requestAnimationFrame(cb),
  cancel: (id) => cancelAnimationFrame(id),
};

function checkMs(name: string, v: number | null): void {
  if (v !== null && !Number.isSafeInteger(v)) {
    throw new RangeError(`${name} must be integer UTC milliseconds, got ${v}`);
  }
}

export function getBrush(state: Readonly<EpochState>): readonly [number, number] | null {
  return state.brushMs ?? null;
}

export function createEpochSync(initial: Partial<EpochState> = {}, frames: FrameScheduler = RAF): EpochSync {
  const state: EpochState = { rangeMs: null, cursorMs: null, anchorMs: null, asofMs: null };
  const listeners = new Set<EpochListener>();
  let frame = 0;
  let source: EpochSource | undefined;
  let mixed = false;

  const flush = () => {
    frame = 0;
    const from = mixed ? undefined : source;
    source = undefined;
    mixed = false;
    const snapshot = { ...state };
    if (from !== undefined) {
      listeners.forEach((l) => l(snapshot, from));
    } else {
      listeners.forEach((l) => l(snapshot));
    }
  };

  const set = (change: Partial<EpochState>, from?: EpochSource) => {
    if (change.rangeMs !== undefined && change.rangeMs !== null) {
      checkMs("rangeMs[0]", change.rangeMs[0]);
      checkMs("rangeMs[1]", change.rangeMs[1]);
    }
    if (change.cursorMs !== undefined) checkMs("cursorMs", change.cursorMs);
    if (change.anchorMs !== undefined) checkMs("anchorMs", change.anchorMs);
    if (change.asofMs !== undefined) checkMs("asofMs", change.asofMs);
    if (change.brushMs !== undefined && change.brushMs !== null) {
      checkMs("brushMs[0]", change.brushMs[0]);
      checkMs("brushMs[1]", change.brushMs[1]);
    }
    Object.assign(state, change);
    if (listeners.size) {
      mixed ||= frame !== 0 && from !== source;
      source = from;
      if (!frame) frame = frames.request(flush);
    }
  };

  set(initial);
  return {
    get: () => ({ ...state }),
    set,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    dispose() {
      if (frame) frames.cancel(frame);
      frame = 0;
      source = undefined;
      mixed = false;
      listeners.clear();
    },
  };
}

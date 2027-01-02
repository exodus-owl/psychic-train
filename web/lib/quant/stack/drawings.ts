/**
 * Pure drawing geometry, cross-scale interpolation, hit-testing, Alt-snap,
 * timeframe filtering, undo/redo, and unsaved-edit state (Step F, F-3 PR 3, D9, N4).
 */

import type {
  DrawingCreate,
  DrawingFields,
  DrawingMutationResponse,
  DrawingPoint,
  DrawingRecord,
  DrawingScale,
  DrawingTarget,
  StudyResponse,
  Timeframe,
} from "@/lib/api/observations";

export interface ScreenPoint {
  readonly x: number;
  readonly y: number;
}

export interface PaneCoordMapper {
  readonly scaleMode: DrawingScale;
  readonly width: number;
  readonly height: number;
  readonly timeToX: (ms: number) => number | null;
  readonly xToTime: (px: number) => number | null;
  readonly priceToY: (value: number) => number | null;
  readonly yToPrice: (px: number) => number | null;
}

export interface OhlcSnapBar {
  readonly timeMs: number;
  readonly open: number;
  readonly high: number;
  readonly low: number;
  readonly close: number;
}

export interface LineSnapPoint {
  readonly timeMs: number;
  readonly value: number;
}

export interface SnapResult {
  readonly tMs: number;
  readonly v: number;
  readonly field: "high" | "low" | "close" | "value";
}

export type ProjectedDrawing =
  | { readonly kind: "line"; readonly handles: readonly [ScreenPoint, ScreenPoint]; readonly polyline: readonly ScreenPoint[] }
  | { readonly kind: "vline"; readonly x: number; readonly handle: ScreenPoint }
  | { readonly kind: "text"; readonly point: ScreenPoint; readonly text: string }
  | { readonly kind: "ellipse"; readonly handles: readonly [ScreenPoint, ScreenPoint]; readonly cx: number; readonly cy: number; readonly rx: number; readonly ry: number }
  | { readonly kind: "price_range"; readonly handles: readonly [ScreenPoint, ScreenPoint]; readonly left: number; readonly top: number; readonly width: number; readonly height: number; readonly delta: number; readonly pctChange: number | null };

export interface HitTestResult {
  readonly drawingId: string;
  readonly handleIndex: number | null;
  readonly distancePx: number;
}

export type DrawingSyncStatus = "saved" | "saving" | "unsaved";
export type DrawingPendingOp = "create" | "update" | "delete" | null;

export interface DrawingItem {
  readonly localId: string;
  readonly serverRecord: DrawingRecord | null;
  readonly draft: DrawingRecord;
  readonly syncStatus: DrawingSyncStatus;
  readonly pendingOp: DrawingPendingOp;
  readonly saveError: string | null;
}

export interface DrawingEditorState {
  readonly study: string;
  readonly revision: number;
  readonly items: readonly DrawingItem[];
  readonly past: readonly (readonly DrawingItem[])[];
  readonly future: readonly (readonly DrawingItem[])[];
  readonly nearLimit: boolean;
  readonly conflictDetected: boolean;
}

const MAX_UNDO_DEPTH = 50;
const CURVE_TOLERANCE_PX = 0.25;
const MAX_SUBDIV_DEPTH = 10;
const VIEWPORT_MARGIN_PX = 16;
let nextLocalSeq = 0;

const isFin = (v: number | null | undefined): v is number => typeof v === "number" && Number.isFinite(v);

export function parsePointTimeMs(tUtc: string): number | null {
  const ms = Date.parse(tUtc);
  return Number.isFinite(ms) ? ms : null;
}

export function formatPointTimeUtc(ms: number): string {
  return new Date(Math.round(ms)).toISOString();
}

/** §2.4 visibility: price drawings cross 1d <-> 1w; RSI drawings stay on their own timeframe; deleted are hidden. */
export function filterDrawingsForPane<T extends Pick<DrawingRecord, "deleted" | "target" | "timeframe">>(
  drawings: readonly T[],
  paneTarget: DrawingTarget,
  paneTimeframe: Timeframe,
): T[] {
  return drawings.filter(
    (d) => !d.deleted && d.target === paneTarget && (paneTarget === "price" || d.timeframe === paneTimeframe),
  );
}

/** Evaluate a 2-point line at `tMs` along its saved `scale` (D9, F-G3). */
export function interpolateLineValue(
  p0: { readonly tMs: number; readonly v: number },
  p1: { readonly tMs: number; readonly v: number },
  drawingScale: DrawingScale,
  tMs: number,
): number | null {
  const dt = p1.tMs - p0.tMs;
  if (!Number.isFinite(dt) || dt === 0) return null;
  const u = (tMs - p0.tMs) / dt;
  if (!Number.isFinite(u)) return null;
  if (drawingScale === "log") {
    if (p0.v <= 0 || p1.v <= 0) return null;
    const lnV = Math.log(p0.v) + u * (Math.log(p1.v) - Math.log(p0.v));
    if (!Number.isFinite(lnV) || lnV > 700 || lnV < -700) return null;
    const v = Math.exp(lnV);
    return Number.isFinite(v) && v > 0 ? v : null;
  }
  const v = p0.v + u * (p1.v - p0.v);
  return Number.isFinite(v) ? v : null;
}

function pointToScreen(point: DrawingPoint, mapper: PaneCoordMapper): ScreenPoint | null {
  const tMs = parsePointTimeMs(point.t_utc);
  if (tMs === null || !Number.isFinite(point.v) || (mapper.scaleMode === "log" && point.v <= 0)) return null;
  const x = mapper.timeToX(tMs);
  const y = mapper.priceToY(point.v);
  return isFin(x) && isFin(y) ? { x, y } : null;
}

/** Clamp `extend_right` before vertical viewport exit (prevents exp overflow and log v <= 0). */
function clampExtendedEndTime(
  left: { tMs: number; v: number },
  right: { tMs: number; v: number },
  drawingScale: DrawingScale,
  tEnd: number,
  mapper: PaneCoordMapper,
): number {
  const dt = right.tMs - left.tMs;
  if (dt <= 0 || tEnd <= right.tMs) return right.tMs;
  const pTop = mapper.yToPrice(-VIEWPORT_MARGIN_PX) ?? mapper.yToPrice(0);
  const pBot = mapper.yToPrice(mapper.height + VIEWPORT_MARGIN_PX) ?? mapper.yToPrice(mapper.height);
  const pHigh = isFin(pTop) && isFin(pBot) ? Math.max(pTop, pBot) : Number.POSITIVE_INFINITY;
  const pLow = isFin(pTop) && isFin(pBot) ? Math.min(pTop, pBot) : Number.NEGATIVE_INFINITY;

  let clamped = tEnd;
  if (drawingScale === "log") {
    if (left.v <= 0 || right.v <= 0) return right.tMs;
    const slope = (Math.log(right.v) - Math.log(left.v)) / dt;
    if (slope !== 0) {
      const bound = slope > 0
        ? (Number.isFinite(pHigh) && pHigh > 0 ? Math.min(650, Math.log(pHigh)) : 650)
        : (Number.isFinite(pLow) && pLow > 0 ? Math.max(-650, Math.log(pLow)) : -650);
      const tExit = left.tMs + (bound - Math.log(left.v)) / slope;
      if (Number.isFinite(tExit)) clamped = Math.min(clamped, Math.max(right.tMs, tExit));
    }
  } else {
    const slope = (right.v - left.v) / dt;
    const eps = Math.min(Math.abs(left.v), Math.abs(right.v)) * 1e-4 || 1e-6;
    const bound = slope > 0 ? pHigh : (mapper.scaleMode === "log" ? Math.max(Number.isFinite(pLow) ? pLow : eps, eps) : pLow);
    if (slope !== 0 && Number.isFinite(bound)) {
      const tExit = left.tMs + (bound - left.v) / slope;
      if (Number.isFinite(tExit)) clamped = Math.min(clamped, Math.max(right.tMs, tExit));
    }
  }
  return clamped;
}

function sampleCrossScale(
  left: { tMs: number; v: number },
  right: { tMs: number; v: number },
  drawingScale: DrawingScale,
  tStart: number,
  tStop: number,
  mapper: PaneCoordMapper,
): ScreenPoint[] {
  const evalAt = (tMs: number): ScreenPoint | null => {
    const v = interpolateLineValue(left, right, drawingScale, tMs);
    if (v === null || (mapper.scaleMode === "log" && v <= 0)) return null;
    const x = mapper.timeToX(tMs);
    const y = mapper.priceToY(v);
    return isFin(x) && isFin(y) ? { x, y } : null;
  };
  const pStart = evalAt(tStart);
  const pStop = evalAt(tStop);
  if (!pStart || !pStop) return [];

  const out: ScreenPoint[] = [pStart];
  const subdivide = (tA: number, sA: ScreenPoint, tB: number, sB: ScreenPoint, depth: number): void => {
    if (depth >= MAX_SUBDIV_DEPTH || (Math.abs(sB.x - sA.x) <= 1 && Math.abs(sB.y - sA.y) <= 1)) {
      out.push(sB);
      return;
    }
    const tM = (tA + tB) / 2;
    const sM = evalAt(tM);
    if (!sM || Math.abs(sM.y - (sA.y + sB.y) / 2) <= CURVE_TOLERANCE_PX) {
      out.push(sB);
      return;
    }
    subdivide(tA, sA, tM, sM, depth + 1);
    subdivide(tM, sM, tB, sB, depth + 1);
  };
  subdivide(tStart, pStart, tStop, pStop, 0);
  return out;
}

/** Project any of the 5 drawing kinds into screen geometry; returns `null` when unmeasurable. */
export function projectDrawing(
  drawing: Pick<DrawingRecord, "kind" | "scale" | "points" | "extend_right" | "text">,
  mapper: PaneCoordMapper,
): ProjectedDrawing | null {
  if (drawing.kind === "vline") {
    if (drawing.points.length !== 1) return null;
    const tMs = parsePointTimeMs(drawing.points[0].t_utc);
    const x = tMs === null ? null : mapper.timeToX(tMs);
    if (!isFin(x)) return null;
    const rawY = mapper.scaleMode === "log" && drawing.points[0].v <= 0 ? null : mapper.priceToY(drawing.points[0].v);
    return { kind: "vline", x, handle: { x, y: isFin(rawY) ? rawY : mapper.height / 2 } };
  }
  if (drawing.kind === "text") {
    if (drawing.points.length !== 1) return null;
    const point = pointToScreen(drawing.points[0], mapper);
    return point ? { kind: "text", point, text: drawing.text } : null;
  }
  if (drawing.points.length !== 2) return null;
  const h0 = pointToScreen(drawing.points[0], mapper);
  const h1 = pointToScreen(drawing.points[1], mapper);
  if (!h0 || !h1) return null;

  if (drawing.kind === "ellipse") {
    return { kind: "ellipse", handles: [h0, h1], cx: (h0.x + h1.x) / 2, cy: (h0.y + h1.y) / 2, rx: Math.abs(h1.x - h0.x) / 2, ry: Math.abs(h1.y - h0.y) / 2 };
  }
  if (drawing.kind === "price_range") {
    const delta = drawing.points[1].v - drawing.points[0].v;
    return {
      kind: "price_range",
      handles: [h0, h1],
      left: Math.min(h0.x, h1.x),
      top: Math.min(h0.y, h1.y),
      width: Math.abs(h1.x - h0.x),
      height: Math.abs(h1.y - h0.y),
      delta,
      pctChange: drawing.points[0].v !== 0 ? (delta / drawing.points[0].v) * 100 : null,
    };
  }

  const t0 = parsePointTimeMs(drawing.points[0].t_utc);
  const t1 = parsePointTimeMs(drawing.points[1].t_utc);
  if (t0 === null || t1 === null || (drawing.scale === "log" && (drawing.points[0].v <= 0 || drawing.points[1].v <= 0))) return null;
  if (t0 === t1) return { kind: "line", handles: [h0, h1], polyline: [h0, h1] };

  const a = { tMs: t0, v: drawing.points[0].v, s: h0 };
  const b = { tMs: t1, v: drawing.points[1].v, s: h1 };
  const [left, right] = t0 <= t1 ? [a, b] : [b, a];

  let tEnd: number | null = null;
  if (drawing.extend_right) {
    const edgeTime = mapper.xToTime(mapper.width);
    if (isFin(edgeTime) && edgeTime > right.tMs) tEnd = clampExtendedEndTime(left, right, drawing.scale, edgeTime, mapper);
  }

  if (drawing.scale === mapper.scaleMode) {
    const polyline: ScreenPoint[] = [left.s, right.s];
    if (tEnd !== null && tEnd > right.tMs) {
      const vEnd = interpolateLineValue(left, right, drawing.scale, tEnd);
      if (vEnd !== null && (mapper.scaleMode !== "log" || vEnd > 0)) {
        const xEnd = mapper.timeToX(tEnd);
        const yEnd = mapper.priceToY(vEnd);
        if (isFin(xEnd) && isFin(yEnd)) polyline.push({ x: xEnd, y: yEnd });
      }
    }
    return { kind: "line", handles: [h0, h1], polyline };
  }

  const tStop = tEnd !== null && tEnd > right.tMs ? tEnd : right.tMs;
  const visLeft = mapper.xToTime(-VIEWPORT_MARGIN_PX);
  const visRight = mapper.xToTime(mapper.width + VIEWPORT_MARGIN_PX);
  const clipStart = isFin(visLeft) ? Math.max(left.tMs, visLeft) : left.tMs;
  const clipStop = isFin(visRight) ? Math.min(tStop, visRight) : tStop;
  if (clipStop < clipStart) return { kind: "line", handles: [h0, h1], polyline: [] };

  let polyline: ScreenPoint[];
  if (right.tMs > clipStart && right.tMs < clipStop) {
    const p1 = sampleCrossScale(left, right, drawing.scale, clipStart, right.tMs, mapper);
    const p2 = sampleCrossScale(left, right, drawing.scale, right.tMs, clipStop, mapper);
    polyline = p1.length > 0 && p2.length > 0 ? [...p1, ...p2.slice(1)] : p1.length > 0 ? p1 : p2;
  } else {
    polyline = sampleCrossScale(left, right, drawing.scale, clipStart, clipStop, mapper);
  }
  return { kind: "line", handles: [h0, h1], polyline };
}

function pointToSegmentDist(px: number, py: number, a: ScreenPoint, b: ScreenPoint): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const lenSq = dx * dx + dy * dy;
  if (lenSq === 0) return Math.hypot(px - a.x, py - a.y);
  const t = Math.max(0, Math.min(1, ((px - a.x) * dx + (py - a.y) * dy) / lenSq));
  return Math.hypot(px - (a.x + t * dx), py - (a.y + t * dy));
}

function hitTestProjected(p: ProjectedDrawing, px: number, py: number, height: number, tol: number): { handleIndex: number | null; distancePx: number } | null {
  if (p.kind === "vline") {
    const dh = Math.hypot(px - p.handle.x, py - p.handle.y);
    if (dh <= tol) return { handleIndex: 0, distancePx: dh };
    return py >= 0 && py <= height && Math.abs(px - p.x) <= tol ? { handleIndex: null, distancePx: Math.abs(px - p.x) } : null;
  }
  if (p.kind === "text") {
    const da = Math.hypot(px - p.point.x, py - p.point.y);
    if (da <= tol) return { handleIndex: 0, distancePx: da };
    const boxW = Math.max(40, p.text.length * 7);
    return px >= p.point.x - tol && px <= p.point.x + boxW + tol && py >= p.point.y - 18 - tol && py <= p.point.y + tol
      ? { handleIndex: null, distancePx: 0 }
      : null;
  }
  let bestH: { index: number; dist: number } | null = null;
  for (let i = 0; i < p.handles.length; i++) {
    const d = Math.hypot(px - p.handles[i].x, py - p.handles[i].y);
    if (d <= tol && (!bestH || d < bestH.dist)) bestH = { index: i, dist: d };
  }
  if (bestH) return { handleIndex: bestH.index, distancePx: bestH.dist };

  if (p.kind === "line") {
    let minD = Number.POSITIVE_INFINITY;
    for (let i = 1; i < p.polyline.length; i++) minD = Math.min(minD, pointToSegmentDist(px, py, p.polyline[i - 1], p.polyline[i]));
    return minD <= tol ? { handleIndex: null, distancePx: minD } : null;
  }
  if (p.kind === "ellipse") {
    if (p.rx < 1 || p.ry < 1) {
      const d = pointToSegmentDist(px, py, p.handles[0], p.handles[1]);
      return d <= tol ? { handleIndex: null, distancePx: d } : null;
    }
    const d = Math.abs(Math.hypot((px - p.cx) / p.rx, (py - p.cy) / p.ry) - 1) * Math.min(p.rx, p.ry);
    return d <= tol ? { handleIndex: null, distancePx: d } : null;
  }
  const tl = { x: p.left, y: p.top }, tr = { x: p.left + p.width, y: p.top };
  const br = { x: p.left + p.width, y: p.top + p.height }, bl = { x: p.left, y: p.top + p.height };
  const d = Math.min(pointToSegmentDist(px, py, tl, tr), pointToSegmentDist(px, py, tr, br), pointToSegmentDist(px, py, br, bl), pointToSegmentDist(px, py, bl, tl));
  return d <= tol ? { handleIndex: null, distancePx: d } : null;
}

/** Hit-test drawings in reverse (topmost) order, preferring drag handles over bodies. */
export function hitTestDrawings(
  drawings: readonly Pick<DrawingRecord, "drawing_id" | "kind" | "scale" | "points" | "extend_right" | "text">[],
  mapper: PaneCoordMapper,
  px: number,
  py: number,
  tolerancePx = 8,
): HitTestResult | null {
  for (let i = drawings.length - 1; i >= 0; i--) {
    const projected = projectDrawing(drawings[i], mapper);
    if (!projected) continue;
    const hit = hitTestProjected(projected, px, py, mapper.height, tolerancePx);
    if (hit) return { drawingId: drawings[i].drawing_id, ...hit };
  }
  return null;
}

function snapNearest<T extends { readonly timeMs: number }>(
  px: number,
  py: number,
  items: readonly T[],
  mapper: PaneCoordMapper,
  maxXDistancePx: number,
  candidates: (item: T) => ReadonlyArray<{ field: SnapResult["field"]; v: number }>,
): SnapResult | null {
  if (items.length === 0) return null;
  const targetMs = mapper.xToTime(px);
  if (!isFin(targetMs)) return null;
  let lo = 0, hi = items.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (items[mid].timeMs < targetMs) lo = mid + 1;
    else hi = mid;
  }
  const center = lo > 0 && Math.abs(items[lo - 1].timeMs - targetMs) < Math.abs(items[lo].timeMs - targetMs) ? lo - 1 : lo;

  let best: { result: SnapResult; dist: number } | null = null;
  for (let idx = Math.max(0, center - 1); idx <= Math.min(items.length - 1, center + 1); idx++) {
    const item = items[idx];
    const bx = mapper.timeToX(item.timeMs);
    if (!isFin(bx) || Math.abs(bx - px) > maxXDistancePx) continue;
    for (const c of candidates(item)) {
      if (!Number.isFinite(c.v) || (mapper.scaleMode === "log" && c.v <= 0)) continue;
      const by = mapper.priceToY(c.v);
      if (!isFin(by)) continue;
      const dist = Math.hypot(bx - px, by - py);
      if (!best || dist < best.dist) best = { result: { tMs: item.timeMs, v: c.v, field: c.field }, dist };
    }
  }
  return best ? best.result : null;
}

/** Alt-snap to the nearest OHLC bar's high, low, or close (D10). */
export function snapToOhlc(px: number, py: number, bars: readonly OhlcSnapBar[], mapper: PaneCoordMapper, maxXDistancePx = 24): SnapResult | null {
  return snapNearest(px, py, bars, mapper, maxXDistancePx, (b) => [
    { field: "high", v: b.high },
    { field: "low", v: b.low },
    { field: "close", v: b.close },
  ]);
}

/** Alt-snap to the nearest line series point (e.g. RSI-14, D10). */
export function snapToLine(px: number, py: number, points: readonly LineSnapPoint[], mapper: PaneCoordMapper, maxXDistancePx = 24): SnapResult | null {
  return snapNearest(px, py, points, mapper, maxXDistancePx, (p) => [{ field: "value", v: p.value }]);
}

// ---------------------------------------------------------------------------
// Editor state, undo/redo, and Note N4 unsaved-edit preservation
// ---------------------------------------------------------------------------

/** Project a working `DrawingRecord` to the strict `DrawingCreate`/`DrawingUpdate` payload (`extra="forbid"`). */
export function toDrawingPayload(draft: DrawingRecord, revision: number): DrawingCreate {
  return {
    revision,
    chart_max_date_seen: draft.chart_max_date_seen,
    instrument: draft.instrument,
    source_id: draft.source_id,
    timeframe: draft.timeframe,
    target: draft.target,
    scale: draft.scale,
    kind: draft.kind,
    points: draft.points.map((p) => ({ t_utc: p.t_utc, v: p.v })),
    extend_right: draft.extend_right,
    role: draft.role,
    leg_number: draft.leg_number,
    text: draft.text,
    retrospective_reference: draft.retrospective_reference,
  };
}

export function createDrawingEditorState(study: string): DrawingEditorState {
  return { study, revision: 0, items: [], past: [], future: [], nearLimit: false, conflictDetected: false };
}

function pushUndo(past: readonly (readonly DrawingItem[])[], snap: readonly DrawingItem[]): readonly (readonly DrawingItem[])[] {
  const next = [...past, snap];
  return next.length > MAX_UNDO_DEPTH ? next.slice(next.length - MAX_UNDO_DEPTH) : next;
}

/** Sync server study state while optionally preserving local unsaved edits (N4). */
export function hydrateStudy(
  state: DrawingEditorState,
  response: StudyResponse,
  options: { preserveUnsaved?: boolean; conflictDetected?: boolean } = {},
): DrawingEditorState {
  const preserveUnsaved = options.preserveUnsaved ?? true;
  const unsavedById = new Map<string, DrawingItem>();
  const unsavedCreates: DrawingItem[] = [];
  if (preserveUnsaved && state.study === response.study) {
    for (const item of state.items) {
      if (item.syncStatus !== "unsaved") continue;
      if (item.serverRecord === null) unsavedCreates.push(item);
      else unsavedById.set(item.localId, item);
    }
  }
  const nextItems: DrawingItem[] = response.drawings.map((rec) => {
    const unsaved = unsavedById.get(rec.drawing_id);
    if (unsaved) {
      unsavedById.delete(rec.drawing_id);
      return { ...unsaved, serverRecord: rec };
    }
    return { localId: rec.drawing_id, serverRecord: rec, draft: rec, syncStatus: "saved", pendingOp: null, saveError: null };
  });
  for (const leftover of unsavedById.values()) nextItems.push({ ...leftover, serverRecord: null, pendingOp: "create" });
  for (const created of unsavedCreates) nextItems.push(created);

  return {
    ...state,
    study: response.study,
    revision: response.revision,
    items: nextItems,
    nearLimit: response.near_limit,
    conflictDetected: options.conflictDetected ?? false,
    ...(state.study !== response.study ? { past: [], future: [] } : {}),
  };
}

export function stageCreate(
  state: DrawingEditorState,
  input: DrawingFields,
  createdUtc = new Date().toISOString(),
): { state: DrawingEditorState; localId: string } {
  const localId = `local-${++nextLocalSeq}`;
  const draft: DrawingRecord = {
    chart_max_date_seen: input.chart_max_date_seen,
    instrument: input.instrument,
    source_id: input.source_id,
    timeframe: input.timeframe,
    target: input.target,
    scale: input.scale,
    kind: input.kind,
    points: input.points.map((p) => ({ t_utc: p.t_utc, v: p.v })),
    extend_right: input.extend_right ?? false,
    role: input.role ?? "other",
    leg_number: input.leg_number ?? null,
    text: input.text ?? "",
    retrospective_reference: input.retrospective_reference ?? false,
    drawing_id: localId,
    rev: 1,
    prev_sha256: null,
    sha256: "",
    deleted: false,
    created_utc: createdUtc,
    running_bar_at_save: null,
    study: state.study,
  };
  const item: DrawingItem = { localId, serverRecord: null, draft, syncStatus: "saving", pendingOp: "create", saveError: null };
  return { localId, state: { ...state, items: [...state.items, item], past: pushUndo(state.past, state.items), future: [] } };
}

export function stageUpdate(state: DrawingEditorState, localId: string, patch: Partial<DrawingFields>): DrawingEditorState {
  const idx = state.items.findIndex((it) => it.localId === localId);
  if (idx === -1) return state;
  const target = state.items[idx];
  const nextDraft: DrawingRecord = {
    ...target.draft,
    ...patch,
    points: patch.points ? patch.points.map((p) => ({ t_utc: p.t_utc, v: p.v })) : target.draft.points,
  };
  const nextItems = state.items.slice();
  nextItems[idx] = { ...target, draft: nextDraft, syncStatus: "saving", pendingOp: target.serverRecord ? "update" : "create", saveError: null };
  return { ...state, items: nextItems, past: pushUndo(state.past, state.items), future: [] };
}

export function stageDelete(state: DrawingEditorState, localId: string): DrawingEditorState {
  const idx = state.items.findIndex((it) => it.localId === localId);
  if (idx === -1) return state;
  const target = state.items[idx];
  const past = pushUndo(state.past, state.items);
  if (target.serverRecord === null) {
    return { ...state, items: state.items.filter((_, i) => i !== idx), past, future: [] };
  }
  const nextItems = state.items.slice();
  nextItems[idx] = { ...target, syncStatus: "saving", pendingOp: "delete", saveError: null };
  return { ...state, items: nextItems, past, future: [] };
}

/** Mark an edit that failed to save as `"unsaved"` in its exact place in state (N4). */
export function markSaveFailed(
  state: DrawingEditorState,
  localId: string,
  errorMessage: string,
  options: { conflictDetected?: boolean } = {},
): DrawingEditorState {
  const idx = state.items.findIndex((it) => it.localId === localId);
  if (idx === -1) return options.conflictDetected ? { ...state, conflictDetected: true } : state;
  const nextItems = state.items.slice();
  nextItems[idx] = { ...nextItems[idx], syncStatus: "unsaved", saveError: errorMessage };
  return { ...state, items: nextItems, conflictDetected: options.conflictDetected ? true : state.conflictDetected };
}

/** Mark an unsaved item as `"saving"` again when the owner retries saving (N4). */
export function beginRetrySave(state: DrawingEditorState, localId: string): DrawingEditorState {
  const idx = state.items.findIndex((it) => it.localId === localId);
  if (idx === -1 || state.items[idx].syncStatus !== "unsaved") return state;
  const nextItems = state.items.slice();
  nextItems[idx] = { ...nextItems[idx], syncStatus: "saving", saveError: null };
  return { ...state, items: nextItems };
}

/** Commit a confirmed server mutation response back into state, keeping item position intact. */
export function markSaveSucceeded(state: DrawingEditorState, localId: string, response: DrawingMutationResponse): DrawingEditorState {
  const idx = state.items.findIndex((it) => it.localId === localId);
  const base = { ...state, revision: response.study.revision, nearLimit: response.study.near_limit, conflictDetected: false };
  if (idx === -1) return base;
  if (response.drawing.deleted) return { ...base, items: state.items.filter((_, i) => i !== idx) };
  const nextItems = state.items.slice();
  nextItems[idx] = { localId: response.drawing.drawing_id, serverRecord: response.drawing, draft: response.drawing, syncStatus: "saved", pendingOp: null, saveError: null };
  return { ...base, items: nextItems };
}

/** Discard an unsaved edit: removes an unsaved new drawing, or restores the last saved server version (N4). */
export function discardUnsaved(state: DrawingEditorState, localId: string): DrawingEditorState {
  const idx = state.items.findIndex((it) => it.localId === localId);
  if (idx === -1 || state.items[idx].syncStatus === "saved") return state;
  const target = state.items[idx];
  if (target.serverRecord === null) return { ...state, items: state.items.filter((_, i) => i !== idx) };
  const nextItems = state.items.slice();
  nextItems[idx] = { localId: target.serverRecord.drawing_id, serverRecord: target.serverRecord, draft: target.serverRecord, syncStatus: "saved", pendingOp: null, saveError: null };
  return { ...state, items: nextItems };
}

export function undoDrawingState(state: DrawingEditorState): DrawingEditorState {
  if (state.past.length === 0) return state;
  return { ...state, items: state.past[state.past.length - 1], past: state.past.slice(0, -1), future: [state.items, ...state.future] };
}

export function redoDrawingState(state: DrawingEditorState): DrawingEditorState {
  if (state.future.length === 0) return state;
  const [next, ...rest] = state.future;
  return { ...state, items: next, past: pushUndo(state.past, state.items), future: rest };
}

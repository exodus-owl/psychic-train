/**
 * Pure URL state codec for `/workbench` (Step 3 PR 4).
 *
 * Encodes pane definitions as base64url UTF-8 JSON under `panes` (capped at 2,048 bytes)
 * and integer UTC ms bounds under `from`, `to`, and `asof`.
 * Plain-HTTP / Tailscale safe (F8): zero use of `crypto.subtle` or `navigator.clipboard`.
 */

import type { Scale } from "@/lib/quant/catalog-client";

export const MAX_PANES_URL_BYTES = 2048;

export interface WorkbenchSeriesSpec {
  refId: string;
  kind: "line" | "ohlc";
  seriesId?: string;
  ohlcGroup?: string;
  label?: string;
  unit?: string;
}

export interface WorkbenchPaneSpec {
  paneId: string;
  stretch?: number;
  scale?: Scale;
  series: WorkbenchSeriesSpec[];
}

export interface WorkbenchUrlState {
  panes: WorkbenchPaneSpec[];
  fromMs: number | null;
  toMs: number | null;
  asOfMs: number | null;
}

export interface EncodeResult {
  queryString: string;
  panesBytes: number;
  exceededLimit: boolean;
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function base64UrlToBytes(input: string): Uint8Array | null {
  if (!input || !/^[A-Za-z0-9_-]+$/.test(input)) return null;
  const padded = input.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (input.length % 4)) % 4);
  try {
    const binary = atob(padded);
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      out[i] = binary.charCodeAt(i);
    }
    return out;
  } catch {
    return null;
  }
}

function parseIntMs(raw: string | null): number | null {
  if (!raw || !/^-?\d+$/.test(raw.trim())) return null;
  const n = Number(raw.trim());
  return Number.isSafeInteger(n) ? n : null;
}

const VALID_SCALES: ReadonlySet<string> = new Set(["linear", "log", "percent", "bps", "zscore", "rank_0_100"]);

function sanitizePanes(raw: unknown): WorkbenchPaneSpec[] {
  if (!Array.isArray(raw)) return [];
  const panes: WorkbenchPaneSpec[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const obj = item as Record<string, unknown>;
    const paneId = typeof obj.paneId === "string" && obj.paneId.trim() ? obj.paneId.trim() : null;
    if (!paneId || !Array.isArray(obj.series)) continue;
    const series: WorkbenchSeriesSpec[] = [];
    for (const s of obj.series) {
      if (!s || typeof s !== "object") continue;
      const so = s as Record<string, unknown>;
      const refId = typeof so.refId === "string" && so.refId.trim() ? so.refId.trim() : null;
      const kind = so.kind === "ohlc" ? "ohlc" : so.kind === "line" ? "line" : null;
      if (!refId || !kind) continue;
      const entry: WorkbenchSeriesSpec = { refId, kind };
      if (typeof so.seriesId === "string" && so.seriesId.trim()) entry.seriesId = so.seriesId.trim();
      if (typeof so.ohlcGroup === "string" && so.ohlcGroup.trim()) entry.ohlcGroup = so.ohlcGroup.trim();
      if (typeof so.label === "string" && so.label.trim()) entry.label = so.label.trim();
      if (typeof so.unit === "string" && so.unit.trim()) entry.unit = so.unit.trim();
      if (entry.seriesId || entry.ohlcGroup) series.push(entry);
    }
    if (series.length === 0) continue;
    const pane: WorkbenchPaneSpec = { paneId, series };
    if (typeof obj.stretch === "number" && Number.isFinite(obj.stretch)) {
      pane.stretch = Math.max(0.5, Math.min(4, obj.stretch));
    }
    if (typeof obj.scale === "string" && VALID_SCALES.has(obj.scale)) {
      pane.scale = obj.scale as Scale;
    }
    panes.push(pane);
  }
  return panes;
}

export function encodeWorkbenchUrl(state: WorkbenchUrlState): EncodeResult {
  const params = new URLSearchParams();
  let panesBytes = 0;
  let exceededLimit = false;

  if (state.panes.length > 0) {
    const json = JSON.stringify(state.panes);
    const encoded = bytesToBase64Url(new TextEncoder().encode(json));
    panesBytes = encoded.length;
    if (panesBytes > MAX_PANES_URL_BYTES) {
      exceededLimit = true;
    } else {
      params.set("panes", encoded);
    }
  }

  if (state.fromMs !== null && Number.isSafeInteger(state.fromMs)) {
    params.set("from", String(state.fromMs));
  }
  if (state.toMs !== null && Number.isSafeInteger(state.toMs)) {
    params.set("to", String(state.toMs));
  }
  if (state.asOfMs !== null && Number.isSafeInteger(state.asOfMs)) {
    params.set("asof", String(state.asOfMs));
  }

  return {
    queryString: params.toString(),
    panesBytes,
    exceededLimit,
  };
}

export function decodeWorkbenchUrl(search: string | URLSearchParams): WorkbenchUrlState {
  const params = typeof search === "string" ? new URLSearchParams(search.startsWith("?") ? search.slice(1) : search) : search;
  let panes: WorkbenchPaneSpec[] = [];
  const rawPanes = params.get("panes");
  if (rawPanes && rawPanes.length <= MAX_PANES_URL_BYTES) {
    const bytes = base64UrlToBytes(rawPanes);
    if (bytes) {
      try {
        const parsed = JSON.parse(new TextDecoder().decode(bytes)) as unknown;
        panes = sanitizePanes(parsed);
      } catch {
        panes = [];
      }
    }
  }
  return {
    panes,
    fromMs: parseIntMs(params.get("from")),
    toMs: parseIntMs(params.get("to")),
    asOfMs: parseIntMs(params.get("asof")),
  };
}

/** Collects all unique `seriesId`s referenced across panes for batch resolution (`GET /api/catalog/series?ids=...`). */
export function collectPaneSeriesIds(panes: readonly WorkbenchPaneSpec[]): string[] {
  const ids = new Set<string>();
  for (const p of panes) {
    for (const s of p.series) {
      if (s.seriesId) ids.add(s.seriesId);
    }
  }
  return [...ids];
}

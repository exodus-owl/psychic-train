/**
 * Builds `CatalogQuery` payloads and decides when zoom/pan requires a refetch
 * (Step 3 PR 2, S3-G2).
 */

import type { CatalogQuery, CatalogScope, PaneQuestion, SeriesQuestion } from "@/lib/quant/catalog-client";
import type { PaneDef } from "@/lib/quant/stack/types";

const MIN_VIEWPORT_PX = 50;
const MAX_VIEWPORT_PX = 4096;

export interface BuildQueryInput {
  fromMs: number;
  toMs: number;
  viewportPx: number;
  scope: CatalogScope;
  asOfMs?: number | null;
  ingestCutoff?: number | null;
  panes: readonly PaneDef[];
}

export function buildCatalogQuery(input: BuildQueryInput): CatalogQuery {
  const viewportPx = Math.max(MIN_VIEWPORT_PX, Math.min(MAX_VIEWPORT_PX, Math.round(input.viewportPx)));
  const panes: PaneQuestion[] = input.panes.map((pane) => ({
    pane_id: pane.paneId,
    series: pane.series.map((s): SeriesQuestion => {
      const q: SeriesQuestion = {
        ref_id: s.refId,
        kind: s.kind,
        series_id: s.kind === "line" ? (s.seriesId ?? null) : null,
        ohlc_group: s.kind === "ohlc" ? (s.ohlcGroup ?? null) : null,
        availability: s.availability ?? "observed",
        transforms: s.transforms ? [...s.transforms] : [],
        decimation: s.decimation ?? "auto",
      };
      return q;
    }),
  }));

  return {
    from_ms: Math.trunc(input.fromMs),
    to_ms: Math.trunc(input.toMs),
    viewport_px: viewportPx,
    scope: input.scope,
    as_of_ms: input.asOfMs ?? null,
    ingest_cutoff: input.ingestCutoff ?? null,
    panes,
  };
}

export interface VisibleRange {
  fromMs: number;
  toMs: number;
}

export interface LoadedCoverage {
  loadedFromMs: number;
  loadedToMs: number;
  hasDecimatedSeries: boolean;
  /** Optional 1-grid-step slack (ms) at each side so fitContent's half-slot padding never causes spurious refetches. */
  gridStepMs?: number;
}

/**
 * Returns true iff the visible window leaves `[loadedFromMs - slack, loadedToMs + slack]`
 * OR any visible series is decimated and the visible span shrunk to <= 50% of the loaded span.
 */
export function shouldRefetch(visible: VisibleRange, loaded: LoadedCoverage): boolean {
  const slack = Math.max(0, loaded.gridStepMs ?? 0);
  if (visible.fromMs < loaded.loadedFromMs - slack || visible.toMs > loaded.loadedToMs + slack) {
    return true;
  }
  if (!loaded.hasDecimatedSeries) return false;
  const loadedSpan = loaded.loadedToMs - loaded.loadedFromMs;
  if (loadedSpan <= 0) return false;
  return visible.toMs - visible.fromMs <= 0.5 * loadedSpan;
}

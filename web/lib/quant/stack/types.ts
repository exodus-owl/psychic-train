/**
 * Shared types for the synchronized chart stack and F-3 drawing-layer slot
 * (Step 3 PR 2, C3, C6, C7).
 */

import type { TransformStep } from "@/lib/quant/catalog-client";

export type ScaleMode = "log" | "linear";

export interface SeriesDef {
  refId: string;
  kind: "line" | "ohlc";
  seriesId?: string;
  ohlcGroup?: string;
  label: string;
  unit?: string;
  color?: string;
  area?: boolean;
  availability?: "observed" | "exchange_close";
  transforms?: TransformStep[];
  decimation?: "auto" | "minmax" | "ohlc" | "lttb" | "none";
}

export interface PaneDef {
  paneId: string;
  stretch?: number;
  scaleMode?: ScaleMode;
  series: SeriesDef[];
}

export interface PaneSlotHandle {
  readonly paneId: string;
  readonly paneIndex: number;
  readonly paneElement: HTMLElement | null;
  readonly chart: unknown;
  readonly primarySeries: unknown;
  readonly scaleMode: ScaleMode;
  readonly timeframe: string;
  readonly setInteractive: (interactive: boolean) => void;
  /** Exact x coordinate in CSS px for any UTC ms (off-grid or extend_right), or null if not measurable (C3). */
  readonly timeToX: (ms: number) => number | null;
  /** Exact UTC ms for any CSS px coordinate, or null if not measurable (C3). */
  readonly xToTime: (px: number) => number | null;
  /** Subscribes to visible-range, plot-size, grid-step, and scale-mode changes; returns unsubscribe. */
  readonly onViewChange: (cb: () => void) => () => void;
}

export type DrawingLayerSlot = (handle: PaneSlotHandle) => (() => void) | void;

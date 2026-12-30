/**
 * Canvas chart theme tokens for Lightweight Charts and other canvas plots
 * (Step 3 audit fix / Step Q Q-D3).
 *
 * Mirrors the Paper (`:root`) and Dusk (`:root[data-palette="dusk"] [data-board-surface="comparison"]`)
 * plot tokens in `web/app/globals.css`, and delegates palette observation to `web/lib/palette.ts`.
 */

import { readPalette, subscribePalette, type Palette } from "@/lib/palette";

export type ChartSeriesColors = readonly [
  string,
  string,
  string,
  string,
  string,
  string,
  string,
  string,
];

export interface ChartTheme {
  readonly palette: Palette;
  readonly bg: string;
  readonly panel: string;
  readonly grid: string;
  readonly axis: string;
  readonly ink1: string;
  readonly ink2: string;
  readonly ink3: string;
  readonly crosshair: string;
  readonly marker: string;
  readonly series: ChartSeriesColors;
}

const PAPER_THEME: ChartTheme = {
  palette: "paper",
  bg: "#fffdf8",
  panel: "#fffdf8",
  grid: "#ded5c8",
  axis: "#857361",
  ink1: "#27211c",
  ink2: "#55483d",
  ink3: "#65594d",
  crosshair: "#857361",
  marker: "#65594d",
  series: [
    "#2463a0",
    "#a34221",
    "#247452",
    "#514391",
    "#a34971",
    "#355b2b",
    "#8a6000",
    "#a33438",
  ],
};

const DUSK_THEME: ChartTheme = {
  palette: "dusk",
  bg: "#1d1b18",
  panel: "#1d1b18",
  grid: "#332e29",
  axis: "#9d9284",
  ink1: "#f6eee3",
  ink2: "#d7ccbe",
  ink3: "#b8aa98",
  crosshair: "#9d9284",
  marker: "#b8aa98",
  series: [
    "#6db3f2",
    "#f29368",
    "#59cc96",
    "#a598f2",
    "#f08db8",
    "#84cc74",
    "#eab849",
    "#f27c80",
  ],
};

export function resolveChartTheme(palette: Palette = typeof document === "undefined" ? "paper" : readPalette()): ChartTheme {
  return palette === "dusk" ? DUSK_THEME : PAPER_THEME;
}

export function subscribeChartTheme(onChange: (theme: ChartTheme) => void): () => void {
  if (typeof document === "undefined" || typeof MutationObserver === "undefined") {
    return () => undefined;
  }
  let current = readPalette();
  return subscribePalette(() => {
    const next = readPalette();
    if (next === current) return;
    current = next;
    onChange(resolveChartTheme(next));
  });
}

/**
 * Canvas chart theme tokens for Lightweight Charts and other canvas plots
 * (Step 3 audit fix / Step Q Q-D3).
 *
 * Mirrors the Paper (`:root`) and Dusk (`:root[data-palette="dusk"] [data-board-surface="comparison"]`)
 * plot tokens in `web/app/globals.css`, and observes `data-palette` mutations on `<html>`.
 */

export type ChartPalette = "paper" | "dusk";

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
  readonly palette: ChartPalette;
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

function readToken(style: CSSStyleDeclaration | null, name: string, fallback: string): string {
  if (!style) return fallback;
  const val = style.getPropertyValue(name).trim();
  return val.length > 0 ? val : fallback;
}

export function getCurrentPalette(): ChartPalette {
  if (typeof document === "undefined") return "paper";
  return document.documentElement.getAttribute("data-palette") === "dusk" ? "dusk" : "paper";
}

export function resolveChartTheme(palette: ChartPalette = getCurrentPalette(), element?: Element | null): ChartTheme {
  const base = palette === "dusk" ? DUSK_THEME : PAPER_THEME;
  if (!element || typeof window === "undefined" || typeof window.getComputedStyle !== "function") {
    return base;
  }
  const style = window.getComputedStyle(element);
  const axis = readToken(style, "--an-axis", base.axis);
  const ink3 = readToken(style, "--an-ink-3", base.ink3);
  return {
    palette,
    bg: readToken(style, "--an-bg", base.bg),
    panel: readToken(style, "--an-panel", base.panel),
    grid: readToken(style, "--an-grid", base.grid),
    axis,
    ink1: readToken(style, "--an-ink-1", base.ink1),
    ink2: readToken(style, "--an-ink-2", base.ink2),
    ink3,
    crosshair: axis,
    marker: ink3,
    series: [
      readToken(style, "--series-1", base.series[0]),
      readToken(style, "--series-2", base.series[1]),
      readToken(style, "--series-3", base.series[2]),
      readToken(style, "--series-4", base.series[3]),
      readToken(style, "--series-5", base.series[4]),
      readToken(style, "--series-6", base.series[5]),
      readToken(style, "--series-7", base.series[6]),
      readToken(style, "--series-8", base.series[7]),
    ],
  };
}

export function subscribeChartTheme(
  onChange: (theme: ChartTheme) => void,
  element?: Element | null,
): () => void {
  if (typeof document === "undefined" || typeof MutationObserver === "undefined") {
    return () => undefined;
  }
  let current = getCurrentPalette();
  const observer = new MutationObserver(() => {
    const next = getCurrentPalette();
    if (next === current) return;
    current = next;
    onChange(resolveChartTheme(next, element));
  });
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-palette"],
  });
  return () => observer.disconnect();
}

import fs from "node:fs";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resolveChartTheme, subscribeChartTheme, type ChartTheme } from "@/lib/chart-theme";

const GLOBALS_CSS = fs.readFileSync(path.resolve(__dirname, "../../app/globals.css"), "utf8");

function extractBlock(css: string, selector: string): Record<string, string> {
  const start = css.indexOf(selector);
  if (start === -1) throw new Error(`Selector not found in globals.css: ${selector}`);
  const open = css.indexOf("{", start);
  const close = css.indexOf("}", open);
  const body = css.slice(open + 1, close);
  const vars: Record<string, string> = {};
  for (const match of body.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/g)) {
    vars[match[1]] = match[2].trim();
  }
  return vars;
}

function expectMatchesBlock(theme: ChartTheme, vars: Record<string, string>) {
  expect(theme.bg).toBe(vars["--an-bg"]);
  expect(theme.panel).toBe(vars["--an-panel"]);
  expect(theme.grid).toBe(vars["--an-grid"]);
  expect(theme.axis).toBe(vars["--an-axis"]);
  expect(theme.ink1).toBe(vars["--an-ink-1"]);
  expect(theme.ink2).toBe(vars["--an-ink-2"]);
  expect(theme.ink3).toBe(vars["--an-ink-3"]);
  expect(theme.crosshair).toBe(vars["--an-axis"]);
  expect(theme.marker).toBe(vars["--an-ink-3"]);
  expect(theme.series).toEqual([
    vars["--series-1"],
    vars["--series-2"],
    vars["--series-3"],
    vars["--series-4"],
    vars["--series-5"],
    vars["--series-6"],
    vars["--series-7"],
    vars["--series-8"],
  ]);
}

afterEach(() => {
  document.documentElement.removeAttribute("data-palette");
});

describe("chart-theme (Step 3 audit fix / Q-D3)", () => {
  it("matches every --an-* and --series-* token in globals.css for Paper", () => {
    const paperVars = extractBlock(GLOBALS_CSS, ":root {");
    const theme = resolveChartTheme("paper");
    expect(theme.palette).toBe("paper");
    expectMatchesBlock(theme, paperVars);
  });

  it("matches every --an-* and --series-* token in globals.css for Dusk", () => {
    const duskVars = extractBlock(GLOBALS_CSS, ':root[data-palette="dusk"] [data-board-surface="comparison"] {');
    const theme = resolveChartTheme("dusk");
    expect(theme.palette).toBe("dusk");
    expectMatchesBlock(theme, duskVars);
  });

  it("defaults to current documentElement data-palette when called without args", () => {
    expect(resolveChartTheme().palette).toBe("paper");
    document.documentElement.setAttribute("data-palette", "dusk");
    expect(resolveChartTheme().palette).toBe("dusk");
  });

  it("notifies subscribers once per real palette change and stops after unsubscribe", async () => {
    const seen: ChartTheme[] = [];
    const onChange = vi.fn((t: ChartTheme) => seen.push(t));
    const off = subscribeChartTheme(onChange);

    document.documentElement.setAttribute("data-palette", "dusk");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(seen[0]?.palette).toBe("dusk");

    // Setting same palette again does not re-notify
    document.documentElement.setAttribute("data-palette", "dusk");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(1);

    // Toggling back to paper fires once
    document.documentElement.setAttribute("data-palette", "paper");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(2);
    expect(seen[1]?.palette).toBe("paper");

    // Unsubscribe stops future notifications
    off();
    document.documentElement.setAttribute("data-palette", "dusk");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(2);
  });
});

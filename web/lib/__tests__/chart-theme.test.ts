import { afterEach, describe, expect, it, vi } from "vitest";
import {
  getCurrentPalette,
  resolveChartTheme,
  subscribeChartTheme,
  type ChartTheme,
} from "@/lib/chart-theme";

afterEach(() => {
  document.documentElement.removeAttribute("data-palette");
});

describe("chart-theme (Step 3 audit fix / Q-D3)", () => {
  it("resolves exact Paper tokens matching globals.css", () => {
    const theme = resolveChartTheme("paper");
    expect(theme.palette).toBe("paper");
    expect(theme.bg).toBe("#fffdf8");
    expect(theme.panel).toBe("#fffdf8");
    expect(theme.grid).toBe("#ded5c8");
    expect(theme.axis).toBe("#857361");
    expect(theme.ink1).toBe("#27211c");
    expect(theme.ink2).toBe("#55483d");
    expect(theme.ink3).toBe("#65594d");
    expect(theme.series).toEqual([
      "#2463a0",
      "#a34221",
      "#247452",
      "#514391",
      "#a34971",
      "#355b2b",
      "#8a6000",
      "#a33438",
    ]);
  });

  it("resolves exact Dusk dark-plot tokens matching globals.css", () => {
    const theme = resolveChartTheme("dusk");
    expect(theme.palette).toBe("dusk");
    expect(theme.bg).toBe("#1d1b18");
    expect(theme.panel).toBe("#1d1b18");
    expect(theme.grid).toBe("#332e29");
    expect(theme.axis).toBe("#9d9284");
    expect(theme.ink1).toBe("#f6eee3");
    expect(theme.ink2).toBe("#d7ccbe");
    expect(theme.ink3).toBe("#b8aa98");
    expect(theme.series).toEqual([
      "#6db3f2",
      "#f29368",
      "#59cc96",
      "#a598f2",
      "#f08db8",
      "#84cc74",
      "#eab849",
      "#f27c80",
    ]);
  });

  it("detects current palette from documentElement data-palette", () => {
    expect(getCurrentPalette()).toBe("paper");
    document.documentElement.setAttribute("data-palette", "dusk");
    expect(getCurrentPalette()).toBe("dusk");
    document.documentElement.setAttribute("data-palette", "paper");
    expect(getCurrentPalette()).toBe("paper");
  });

  it("notifies subscribers once per palette toggle and stops after unsubscribe", async () => {
    const seen: ChartTheme[] = [];
    const onChange = vi.fn((t: ChartTheme) => seen.push(t));
    const off = subscribeChartTheme(onChange);

    document.documentElement.setAttribute("data-palette", "dusk");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(seen[0]?.palette).toBe("dusk");
    expect(seen[0]?.bg).toBe("#1d1b18");

    // Setting same palette again does not re-notify
    document.documentElement.setAttribute("data-palette", "dusk");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(1);

    // Toggling back to paper fires once
    document.documentElement.setAttribute("data-palette", "paper");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(2);
    expect(seen[1]?.palette).toBe("paper");
    expect(seen[1]?.bg).toBe("#fffdf8");

    // Unsubscribe stops future notifications
    off();
    document.documentElement.setAttribute("data-palette", "dusk");
    await Promise.resolve();
    expect(onChange).toHaveBeenCalledTimes(2);
  });
});

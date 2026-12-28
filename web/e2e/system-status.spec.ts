import { expect, test } from "./test-base";

const BANNED_STANCE = /\b(?:aggressive|delta-neutral|delta\s+neutral|passive|bullish|bearish)\b/i;

test.describe("/system live operations view", () => {
  test("navigates from AppNav, renders heartbeats/datasets/budgets/retention, disables observe-only retry, and emits zero banned stance words", async ({
    page,
  }) => {
    const errors: string[] = [];
    page.on("pageerror", (err) => errors.push(`pageerror: ${err.message}`));
    page.on("console", (msg) => {
      if (msg.type() === "error") errors.push(`console.error: ${msg.text()}`);
    });

    await page.goto("/screener");
    const nav = page.getByRole("navigation", { name: "Main" });
    await nav.getByTestId("nav-link-system").click();
    await expect(page).toHaveURL(/\/system$/);

    const view = page.getByTestId("system-status-view");
    await expect(view).toBeVisible();
    await expect(page.getByTestId("freshness-strip")).toBeVisible();

    await expect(page.getByTestId("system-summary")).toBeVisible();
    await expect(page.getByTestId("system-auto-healed")).toHaveText("2");
    await expect(page.getByTestId("system-heartbeat-freshness-supervisor")).toBeVisible();
    await expect(page.getByTestId("system-dataset-screener_ohlcv")).toBeVisible();
    await expect(page.getByTestId("system-dataset-pair_trading_collector")).toBeVisible();
    await expect(page.getByTestId("system-budget-bg-etf")).toBeVisible();
    await expect(page.getByTestId("system-retention")).toBeVisible();

    // Pair Trading datasets remain observe-only and blocked from manual retry.
    await expect(page.getByTestId("system-retry-pair_trading_collector")).toBeDisabled();

    // Filter by domain and verify non-matching rows disappear cleanly.
    await page.getByTestId("system-domain-filter").selectOption("pair_trading");
    await expect(page.getByTestId("system-dataset-pair_trading_collector")).toBeVisible();
    await expect(page.getByTestId("system-dataset-screener_ohlcv")).toHaveCount(0);

    // Zero banned stance/verdict tokens anywhere on /system.
    const text = (await view.textContent()) ?? "";
    expect(text).not.toMatch(BANNED_STANCE);
    expect(errors).toEqual([]);
  });

  test("datasets table fits at 1440 px, scrolls at 375 px, and never splits a word across two lines (SYS-01)", async ({ page }) => {
    // Inject realistic live-like long dataset names, providers, and reasons so word-breaking or squeezing is exposed.
    await page.route("**/api/system/status", async (route) => {
      const resp = await route.fetch();
      const body = await resp.json();
      if (Array.isArray(body.datasets) && body.datasets.length > 0) {
        body.datasets = body.datasets.map((ds: Record<string, unknown>, idx: number) =>
          idx === 0
            ? {
                ...ds,
                display_name: "Hyperliquid perpetual funding and positioning snapshots",
                reason: "Provider answered slowly after scheduled restart; retaining last verified bars until next cycle",
                serves_sections: ["Screener", "Perp", "Pair Trading", "Bitcoin Context"],
              }
            : ds,
        );
      }
      await route.fulfill({ response: resp, json: body });
    });

    const inspectTable = async () => {
      const region = page.getByRole("region", { name: "Registered datasets" });
      await expect(region).toBeVisible();
      return region.evaluate((el) => {
        const table = el.querySelector("table")!;
        const lastTh = table.querySelector("thead th:last-child")!;
        const box = el.getBoundingClientRect();
        const thBox = lastTh.getBoundingClientRect();
        const brokenWords: string[] = [];
        for (const cell of table.querySelectorAll("th, td")) {
          const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            const text = node.textContent ?? "";
            const re = /[A-Za-z0-9_]+/g;
            let m: RegExpExecArray | null;
            while ((m = re.exec(text)) !== null) {
              const range = document.createRange();
              range.setStart(node, m.index);
              range.setEnd(node, m.index + m[0].length);
              const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0 && r.height > 0);
              const lines = new Set(rects.map((r) => Math.round(r.top)));
              if (lines.size > 1) brokenWords.push(m[0]);
            }
          }
        }
        return {
          scrollWidth: table.scrollWidth,
          clientWidth: el.clientWidth,
          thRight: thBox.right,
          boxRight: box.right,
          brokenWords,
        };
      });
    };

    // Desktop 1440 px: fits inside container with zero horizontal clipping and zero broken words.
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/system");
    const desktop = await inspectTable();
    expect(desktop.brokenWords).toEqual([]);
    expect(desktop.scrollWidth).toBeLessThanOrEqual(desktop.clientWidth + 1);
    expect(desktop.thRight).toBeLessThanOrEqual(desktop.boxRight + 1);

    // Phone 375 px: scrolls horizontally inside its container instead of squeezing words onto two lines.
    await page.setViewportSize({ width: 375, height: 812 });
    const phone = await inspectTable();
    expect(phone.brokenWords).toEqual([]);
    expect(phone.scrollWidth).toBeGreaterThan(phone.clientWidth);
  });
});

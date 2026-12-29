import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DirectionWorkbench } from "@/components/direction/DirectionWorkbench";

const api = vi.hoisted(() => ({ fetchDirection: vi.fn(), fetchDirectionComputed: vi.fn(), fetchDirectionStartModel: vi.fn(), fetchFastSettings: vi.fn() }));
vi.mock("@/lib/api/direction", () => api);
vi.mock("@/lib/api/perp", () => ({ fetchPerpHandover: () => Promise.resolve({ status: "no confirmed perp reading", entries: [] }) }));
vi.mock("@/components/screener/LiveProvider", () => ({ useLiveData: () => ({ dataVersion: 0 }) }));

const LANES = ["cycle", "htf", "mtf", "ltf"];
const lanes = Object.fromEntries(LANES.map((lane) => [lane, {
  reading: null, status: "insufficient", reason: "An explicit owner reading is required", baseline: null, balance: null,
  data_day: null, cycle_context: null, contributions: [],
}]));
const snapshot = {
  revision: "r", history_status: "ok", generated_utc: "2026-12-29T01:00:00Z", config: { name: "Mine" }, config_version: "v1",
  catalogue: [], inputs: [], lanes, prior_readings: {},
};
const computed = (over: object = {}) => ({
  enabled: true, evaluated_for_utc: "2026-12-29T00:00:00+00:00", config_version: "v1",
  lanes: {
    cycle: { reading: null, word: "open", blocked_by: [], data_day: null }, htf: { reading: -1, word: "calculated", blocked_by: [], data_day: "2026-12-28" },
    mtf: { reading: 1, word: "calculated", blocked_by: [], data_day: "2026-12-27" }, ltf: { reading: null, word: "late", blocked_by: ["x"], data_day: null },
  }, ...over,
});

/** The calculated line of every lane, top to bottom. There are always four: nothing moves when the answer differs. */
async function lines() {
  render(<DirectionWorkbench />);
  await screen.findByText(/Mine · source observations/);
  return LANES.map((lane) => {
    const row = screen.getAllByRole("button").find((b) => within(b).queryByText(new RegExp(`${lane.toUpperCase()}$`)))!;
    return within(row).getByText(/^Calculated:/).textContent;
  });
}

describe("DirectionWorkbench, calculated readings", () => {
  beforeEach(() => {
    api.fetchDirection.mockResolvedValue(snapshot);
    api.fetchFastSettings.mockReturnValue(new Promise(() => {}));
    api.fetchDirectionStartModel.mockReturnValue(new Promise(() => {}));
  });

  it("shows them beside the confirmed ones, with their word and time", async () => {
    api.fetchDirectionComputed.mockResolvedValue(computed());
    const at = " · 12-29 00:00 UTC";
    expect(await lines()).toEqual([`Calculated: open${at}`, `Calculated: Bearish${at}`, `Calculated: Bullish${at}`, `Calculated: late${at}`]);
    expect(screen.getAllByText("No current reading").length).toBeGreaterThanOrEqual(4);
  });

  it.each([
    ["switched off", () => Promise.resolve(computed({ enabled: false, lanes: {} })), "Calculated: off"],
    ["failed", () => Promise.reject(new Error("503")), "Calculated: not available"],
    ["of older rules", () => Promise.resolve(computed({ config_version: "v0" })), "Calculated: not yet for these rules"],
    ["never made", () => Promise.resolve(computed({ evaluated_for_utc: null, lanes: {} })), "Calculated: not yet for these rules"],
  ])("keeps the line and the rest of the page when it is %s", async (_name, answer, text) => {
    api.fetchDirectionComputed.mockImplementation(answer);
    expect(await lines()).toEqual([text, text, text, text]);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

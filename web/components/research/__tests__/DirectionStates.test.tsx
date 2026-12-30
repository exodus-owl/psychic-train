import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DirectionStates } from "@/components/research/DirectionStates";
import type { Occurrence, ResearchDirection } from "@/lib/types/research-direction";

const api = vi.hoisted(() => ({ fetchResearchDirection: vi.fn(), askForReplay: vi.fn() }));
vi.mock("@/lib/api/research-direction", () => api);
vi.mock("@/components/chart/ChartStatus", () => ({ ChartStatus: () => null }));

const state = (id: string, share: number) => ({ state: id, name: `name ${id}`, share, stretches: 9, typical_days: 0.5, by_year: { "2025": share, "2026": 0.002 } });
const lane = { from: "2021-01-01T00:00:00+00:00", up: 0.5, middle: 0.2, down: 0.3, missing: 0 };
const result: Occurrence = {
  profile_id: "p", config_version: "v", state_map: "v2", long_rule: "both", from: "2021-01-01T00:00:00+00:00", to: "2026-12-30T08:00:00+00:00",
  evaluations: 13137, calculated_at_utc: "2026-12-30T09:00:00+00:00", lanes: { cycle: lane, htf: lane, mtf: lane, ltf: lane, fast: lane },
  inputs: [{ id: "a", source_id: "liqtide.1m.stables", first: null, missing_share: null }],
  rules: { both: { changes_a_year: 90.4, states: [state("RG1", 0.25)] }, no_objection: { changes_a_year: 80, states: [state("RG1", 0.4)] } },
};
const answer = (change: Partial<ResearchDirection>): ResearchDirection => ({
  set_up: true, profile_id: "p", worker_on: true, job: null, result: null, live: null, chart_health: { state: "current", reasons: [] } as unknown as ResearchDirection["chart_health"], ...change });

beforeEach(() => { vi.clearAllMocks(); });

describe("DirectionStates", () => {
  it("shows the table under the saved rule and under the other one", async () => {
    api.fetchResearchDirection.mockResolvedValue(answer({ result, live: { shared: 10, same: 9, different: ["2026-12-29T04:00:00+00:00"] } }));
    render(<DirectionStates />);
    const row = await screen.findByTestId("state-RG1");
    expect(within(row).getAllByRole("cell").map((c) => c.textContent)).toEqual(["25 %", "9", "< 1 day", "25 %", "< 1 %"]);
    fireEvent.click(screen.getByRole("radio", { name: "One up, the other not down" }));
    expect(within(screen.getByTestId("state-RG1")).getAllByRole("cell")[0]).toHaveTextContent("40 %");
    expect(screen.getByText(/No past: liqtide.1m.stables/)).toBeInTheDocument();
    expect(screen.getByTestId("live-check")).toHaveTextContent("Same answer as the live calculation at 9 of 10 moments. Different, for example: 2026-12-29 04:00 UTC.");
  });

  it("speaks of no result: only its own warning names the price", async () => {
    api.fetchResearchDirection.mockResolvedValue(answer({ result, live: { shared: 10, same: 10, different: [] } }));
    const { container } = render(<DirectionStates />);
    await screen.findByTestId("state-RG1");
    const warning = "it says nothing about what the price did next";
    expect(container).toHaveTextContent(warning);
    expect(container.textContent!.replace(warning, "")).not.toMatch(/\b(returns?|profits?|pnl|sharpe|drawdowns?|prices?|gains?|performance)\b/i);
  });

  it("asks once, and says why it waits when the research program is off", async () => {
    const asked = answer({ worker_on: false, job: { status: "queued", error_code: null } });
    api.fetchResearchDirection.mockResolvedValueOnce(answer({ worker_on: false })).mockResolvedValue(asked);
    api.askForReplay.mockResolvedValue(asked);
    render(<DirectionStates />);
    fireEvent.click(await screen.findByRole("button", { name: "Calculate the past" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("The research program is switched off"));
    expect(screen.getByRole("button", { name: "Calculate the past" })).toBeDisabled();
    expect(api.askForReplay).toHaveBeenCalledTimes(1);
  });

  it("says that there is no model, and shows a failed request", async () => {
    api.fetchResearchDirection.mockResolvedValueOnce(answer({ set_up: false }));
    const { unmount } = render(<DirectionStates />);
    expect(await screen.findByText(/no saved direction model yet/)).toBeInTheDocument();
    unmount();
    api.fetchResearchDirection.mockRejectedValueOnce(new Error("The answer could not be read (503)"));
    render(<DirectionStates />);
    expect(await screen.findByRole("alert")).toHaveTextContent("503");
  });
});

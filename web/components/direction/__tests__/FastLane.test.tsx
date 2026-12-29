import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FastLane } from "@/components/direction/FastLane";
import type { FastSettings } from "@/lib/types/direction";

const api = vi.hoisted(() => ({ fetchFastSettings: vi.fn(), fetchDirectionStartModel: vi.fn(), saveFastSettings: vi.fn() }));
vi.mock("@/lib/api/direction", () => api);

const fast: FastSettings = {
  boundary: 1,
  inputs: [{ id: "start-fast", source_id: "fast.move_24h_vol", contribute: true, weight: 1, suggestion: { lower: -0.5, upper: 0.5, higher_is_positive: true } }],
};

describe("FastLane", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.fetchDirectionStartModel.mockResolvedValue({ config: {}, fast, reasons: { "start-fast": "The hours." } });
  });

  it("saves the starting settings only after a click, against the version it showed", async () => {
    api.fetchFastSettings.mockResolvedValue({ version: "empty", settings: null });
    api.saveFastSettings.mockResolvedValue({ version: "v1", settings: fast });
    const onSaved = vi.fn();
    render(<FastLane calculated="Calculated: not set up" onSaved={onSaved} />);
    const button = await screen.findByRole("button", { name: "Use the starting settings", hidden: true });
    expect(api.saveFastSettings).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(api.saveFastSettings).toHaveBeenCalledWith("empty", fast);
    expect(screen.getByText(/below -0.5 or above 0.5/)).toBeInTheDocument();
  });

  it("says why when another view was first, and keeps what it showed", async () => {
    api.fetchFastSettings.mockResolvedValue({ version: "v1", settings: fast });
    api.saveFastSettings.mockRejectedValue(new Error("changed in another view"));
    render(<FastLane calculated="Calculated: Bullish" onSaved={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Empty the fast lane", hidden: true }));
    expect(await screen.findByText(/changed in another view/)).toBeInTheDocument();
    expect(screen.getByText(/below -0.5 or above 0.5/)).toBeInTheDocument();
  });
});

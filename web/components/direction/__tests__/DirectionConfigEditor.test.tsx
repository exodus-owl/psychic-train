import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { DirectionConfigEditor } from "@/components/direction/DirectionConfigEditor";
import type { DirectionConfig, DirectionLane, DirectionSnapshot, DirectionSource } from "@/lib/types/direction";
import start from "../../../../api/analytics/direction_state/start_model.json";

const api = vi.hoisted(() => ({ fetchDirectionStartModel: vi.fn() }));
vi.mock("@/lib/api/direction", () => api);

const source = (id: string, lane: DirectionLane): DirectionSource => ({
  id, label: id, period: "1d", period_label: "Daily UTC", lanes: [lane], unit: "%", transform: "", value: 1, data_day: "2026-12-28",
  source: "fixture", source_version: "x", status: "ok", staleness_limit_days: 3, reason: null, token: "t",
});
const config = start.config as DirectionConfig;
const snapshot = {
  revision: "empty", config: null, catalogue: config.inputs.map((i) => source(i.source_id, i.lane)),
} as unknown as DirectionSnapshot;

function open(shown = snapshot) {
  const onSave = vi.fn(async () => true);
  render(<DirectionConfigEditor snapshot={shown} busy={false} onSave={onSave} onCancel={vi.fn()} />);
  return onSave;
}

describe("DirectionConfigEditor, starting model", () => {
  it("fills the draft with the reasons, saves nothing, and saves what the owner changed", async () => {
    api.fetchDirectionStartModel.mockResolvedValue({ config, reasons: start.reasons });
    const onSave = open();
    fireEvent.click(screen.getByRole("button", { name: "Fill in the starting model" }));
    expect(await screen.findByText(start.reasons["start-htf"])).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
    fireEvent.change(screen.getAllByLabelText("Upper threshold")[1], { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save model configuration" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const expected = structuredClone(config);
    expected.inputs[1].suggestion!.upper = 4;
    expect(onSave).toHaveBeenCalledWith("empty", expected);
  });

  it("keeps the draft and says why when the starting model cannot be read", async () => {
    api.fetchDirectionStartModel.mockRejectedValue(new Error("Direction request failed (503)"));
    open();
    fireEvent.change(screen.getByLabelText("Model name"), { target: { value: "Mine" } });
    fireEvent.click(screen.getByRole("button", { name: "Fill in the starting model" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("503");
    expect(screen.getByLabelText("Model name")).toHaveValue("Mine");
  });
});

describe("DirectionConfigEditor, reviewed sources", () => {
  it("says why one could matter and offers a retired one only to a model that has it", () => {
    const saved = structuredClone(config);
    saved.inputs[0].source_id = "macro.old";
    const catalogue = [...snapshot.catalogue,
      { ...source("macro.old", saved.inputs[0].lane), retired: true, mechanism: "Lenders ask more when they fear losses." }];
    open({ ...snapshot, config: saved, catalogue } as DirectionSnapshot);
    expect(screen.getByText("Why it could matter: Lenders ask more when they fear losses.")).toBeInTheDocument();
    expect(screen.getAllByRole("option", { name: /macro\.old/ })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Remove input 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Add source input" }));
    const lanes = screen.getAllByLabelText("Temporal lane");
    fireEvent.change(lanes[lanes.length - 1], { target: { value: saved.inputs[0].lane } });
    expect(screen.queryByRole("option", { name: /macro\.old/ })).toBeNull();
  });
});

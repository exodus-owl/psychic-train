"use client";

import type { RegimeComponentsResponse } from "@/lib/types/regime";
import type { RegimeGridModel } from "@/lib/regime-view-model";
import { formatContribution, formatCoverage, formatRegimeRaw, formatRegimeValue } from "@/lib/format-regime-value";

export interface ReadoutProps {
  model: RegimeGridModel;
  composite: RegimeComponentsResponse["composite"];
  /** Hovered grid index; null = not hovering → latest grid date. */
  hoverIndex: number | null;
}

interface Cell {
  id: string;
  label: string;
  lines: string[];
}

const DAY_MS = 86_400_000;

function daysBetween(olderIso: string, newerIso: string): number {
  return Math.round((Date.parse(`${newerIso}T00:00:00Z`) - Date.parse(`${olderIso}T00:00:00Z`)) / DAY_MS);
}

/**
 * Single row above the stack, 8 cells (6 components + reproduced +
 * published). Values are shown for the exact grid date; when a component has
 * no reading on `date` but has a prior observation still within `fresh_days`
 * (the same window the composite uses), that observation is shown with its
 * date, plus `"none for <date> yet"` only on the newest grid day. Older
 * observations are never shown as in use — they read `"no value"`.
 */
export function Readout({ model, composite, hoverIndex }: ReadoutProps) {
  const n = model.gridDates.length;
  if (n === 0) return null;
  const index = hoverIndex !== null && hoverIndex >= 0 && hoverIndex < n ? hoverIndex : n - 1;
  const date = model.gridDates[index];
  const isLatest = index === n - 1;

  const cells: Cell[] = model.components.map(({ component, values, raws, contributions }) => {
    if (values[index] !== null) {
      return {
        id: component.id,
        label: component.label,
        lines: [
          formatRegimeValue(values[index], component.unit),
          `level ${formatRegimeRaw(raws[index], component.unit)}`,
          `contribution ${formatContribution(contributions[index])}`,
        ],
      };
    }
    const freshDays = component.fresh_days ?? 0;
    let prior = -1;
    if (freshDays > 0) {
      for (let k = index - 1; k >= 0; k -= 1) {
        if (values[k] !== null) {
          const gap = daysBetween(model.gridDates[k], date);
          if (gap > 0 && gap <= freshDays) prior = k;
          break;
        }
      }
    }
    if (prior >= 0) {
      const priorDate = model.gridDates[prior];
      return {
        id: component.id,
        label: component.label,
        lines: [
          formatRegimeValue(values[prior], component.unit),
          `level ${formatRegimeRaw(raws[prior], component.unit)}`,
          `contribution ${formatContribution(contributions[prior])}`,
          `from ${priorDate}`,
          ...(isLatest ? [`none for ${date} yet`] : []),
        ],
      };
    }
    return { id: component.id, label: component.label, lines: ["no value"] };
  });

  const reproduced = model.reproduced.values[index];
  cells.push({
    id: "reproduced",
    label: composite.reproduced.label,
    lines:
      reproduced === null
        ? ["no value"]
        : [formatRegimeValue(reproduced, "index"), `coverage ${formatCoverage(model.reproduced.coverage[index])}`],
  });

  const published = model.published.values[index];
  const liqtideLabel = model.published.labels[index];
  cells.push({
    id: "published",
    label: composite.published.label,
    lines:
      published === null
        ? ["no value"]
        : [formatRegimeValue(published, "index"), ...(liqtideLabel ? [`LiqTide's label: ${liqtideLabel}`] : [])],
  });

  return (
    <div
      data-testid="regime-readout"
      data-hovering={hoverIndex !== null ? "true" : "false"}
      style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 110px), 1fr))", gap: 8, fontSize: 12 }}
    >
      {cells.map((cell) => (
        <div key={cell.id} data-testid={`regime-readout-cell-${cell.id}`}>
          <div style={{ color: "var(--ink-2)" }}>{cell.label}</div>
          {cell.lines.map((line) => (
            <div key={line}>{line}</div>
          ))}
          <div data-testid={`regime-readout-date-${cell.id}`} style={{ color: "var(--ink-2)" }}>
            as of {date}
          </div>
        </div>
      ))}
    </div>
  );
}

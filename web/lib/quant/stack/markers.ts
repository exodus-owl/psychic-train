/**
 * Partitions catalog markers per pane:
 * - `kind === "user"` fans out to every pane.
 * - `change_point` and `event` route strictly to their `ref_id`'s pane.
 */

import type { CatalogMarker, PaneAnswer } from "@/lib/quant/catalog-client";

export function partitionMarkers(
  markers: readonly CatalogMarker[],
  panes: readonly PaneAnswer[],
): Record<string, CatalogMarker[]> {
  const byPane: Record<string, CatalogMarker[]> = {};
  const refToPane = new Map<string, string>();

  for (const pane of panes) {
    byPane[pane.pane_id] = [];
    for (const s of pane.series) {
      refToPane.set(s.ref_id, pane.pane_id);
    }
  }

  for (const marker of markers) {
    if (marker.kind === "user") {
      for (const pane of panes) {
        byPane[pane.pane_id].push(marker);
      }
    } else if (marker.ref_id) {
      const target = refToPane.get(marker.ref_id);
      if (target) byPane[target].push(marker);
    }
  }

  return byPane;
}

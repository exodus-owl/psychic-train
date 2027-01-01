"use client";

/**
 * Actions bar for an active brush selection (`brushMs`) on a synchronized chart stack
 * (Step 3 PR 3, PT 8.8 feature-detected route links).
 */

import { useEffect, useState } from "react";
import type { CatalogScope } from "@/lib/quant/catalog-client";
import { formatUtcTimestamp } from "@/lib/quant/stack/readout";

export interface BrushActionsProps {
  brushMs: readonly [number, number] | null;
  scope: CatalogScope;
  onZoomToSelection: (range: readonly [number, number]) => void;
  onClear: () => void;
  openInWorkbenchHref?: string;
  eventStudyHref?: string;
  backtestHref?: string;
  /** Test seam for route availability check; defaults to HTTP HEAD check. */
  probeRoute?: (href: string) => Promise<boolean>;
}

async function defaultProbeRoute(href: string): Promise<boolean> {
  try {
    const res = await fetch(href, { method: "HEAD" });
    return res.ok;
  } catch {
    return false;
  }
}

export function BrushActions({
  brushMs,
  scope,
  onZoomToSelection,
  onClear,
  openInWorkbenchHref,
  eventStudyHref = "/research/event-study",
  backtestHref = "/backtest",
  probeRoute = defaultProbeRoute,
}: BrushActionsProps) {
  const [hasEventStudy, setHasEventStudy] = useState(false);
  const [hasBacktest, setHasBacktest] = useState(false);

  useEffect(() => {
    if (scope !== "research" || !brushMs) {
      setHasEventStudy(false);
      setHasBacktest(false);
      return;
    }
    let alive = true;
    void probeRoute(eventStudyHref).then((ok) => {
      if (alive) setHasEventStudy(ok);
    });
    void probeRoute(backtestHref).then((ok) => {
      if (alive) setHasBacktest(ok);
    });
    return () => {
      alive = false;
    };
  }, [scope, brushMs, eventStudyHref, backtestHref, probeRoute]);

  if (!brushMs) return null;

  const lo = Math.min(brushMs[0], brushMs[1]);
  const hi = Math.max(brushMs[0], brushMs[1]);

  return (
    <div className="quant-brush-actions" data-testid="quant-brush-actions" role="toolbar" aria-label="Selection actions">
      <span className="quant-brush-actions__range" data-testid="quant-brush-range">
        {formatUtcTimestamp(lo)} &ndash; {formatUtcTimestamp(hi)}
      </span>
      <button
        type="button"
        className="quant-brush-actions__btn"
        data-testid="quant-brush-zoom"
        onClick={() => onZoomToSelection([lo, hi])}
      >
        Zoom to selection
      </button>
      <button
        type="button"
        className="quant-brush-actions__btn"
        data-testid="quant-brush-clear"
        onClick={onClear}
      >
        Clear
      </button>
      {scope === "monitoring" && openInWorkbenchHref && (
        <a
          className="quant-brush-actions__link"
          data-testid="quant-brush-workbench"
          href={openInWorkbenchHref}
        >
          Open in workbench
        </a>
      )}
      {scope === "research" && hasEventStudy && (
        <a
          className="quant-brush-actions__link"
          data-testid="quant-brush-event-study"
          href={`${eventStudyHref}?from=${lo}&to=${hi}`}
        >
          Event study
        </a>
      )}
      {scope === "research" && hasBacktest && (
        <a
          className="quant-brush-actions__link"
          data-testid="quant-brush-backtest"
          href={`${backtestHref}?from=${lo}&to=${hi}`}
        >
          Backtest
        </a>
      )}
    </div>
  );
}

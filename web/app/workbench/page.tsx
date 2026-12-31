"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { FreshnessStrip } from "@/components/screener/FreshnessStrip";
import { SyncedStack } from "@/components/quant/SyncedStack";
import { SeriesPicker } from "@/components/quant/SeriesPicker";
import { EpochSyncProvider, useEpochSync } from "@/components/quant/EpochSyncProvider";
import { fetchCatalogSeries, type Scale, type SeriesMeta } from "@/lib/quant/catalog-client";
import type { PaneDef } from "@/lib/quant/stack/types";
import {
  collectPaneSeriesIds,
  decodeWorkbenchUrl,
  encodeWorkbenchUrl,
  type WorkbenchPaneSpec,
} from "@/lib/quant/workbench-url";
import "./workbench.css";

const DAY_MS = 86_400_000;
const DEFAULT_LOOKBACK_DAYS = 180;

function defaultRange(): { fromMs: number; toMs: number } {
  const nowDay = Math.floor(Date.now() / DAY_MS) * DAY_MS;
  return { fromMs: nowDay - DEFAULT_LOOKBACK_DAYS * DAY_MS, toMs: nowDay + DAY_MS };
}

function toUtcInputValue(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return "";
  return new Date(ms).toISOString().slice(0, 16);
}

function fromUtcInputValue(raw: string): number | null {
  if (!raw.trim()) return null;
  const parsed = Date.parse(raw.endsWith("Z") ? raw : `${raw}:00Z`);
  return Number.isFinite(parsed) ? Math.trunc(parsed) : null;
}

function toPaneDefs(specs: readonly WorkbenchPaneSpec[], metaMap: ReadonlyMap<string, SeriesMeta>): PaneDef[] {
  return specs.map((p) => ({
    paneId: p.paneId,
    stretch: p.stretch,
    scaleMode: p.scale === "log" ? "log" : "linear",
    series: p.series.map((s) => {
      const meta = s.seriesId ? metaMap.get(s.seriesId) : undefined;
      return {
        refId: s.refId,
        kind: s.kind,
        seriesId: s.seriesId,
        ohlcGroup: s.ohlcGroup,
        label: s.label ?? meta?.display_name ?? s.seriesId ?? s.ohlcGroup ?? s.refId,
        unit: s.unit ?? meta?.unit ?? "",
      };
    }),
  }));
}

function WorkbenchInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const bus = useEpochSync();

  const initial = useMemo(() => {
    const decoded = decodeWorkbenchUrl(searchParams.toString());
    const fallback = defaultRange();
    return {
      panes: decoded.panes,
      fromMs: decoded.fromMs ?? fallback.fromMs,
      toMs: decoded.toMs ?? fallback.toMs,
      asOfMs: decoded.asOfMs,
    };
    // Parse initial URL once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [paneSpecs, setPaneSpecs] = useState<WorkbenchPaneSpec[]>(initial.panes);
  const [fromMs, setFromMs] = useState<number>(initial.fromMs);
  const [toMs, setToMs] = useState<number>(initial.toMs);
  const [asOfMs, setAsOfMs] = useState<number | null>(initial.asOfMs);
  const [metaMap, setMetaMap] = useState<Map<string, SeriesMeta>>(() => new Map());
  const [missingIds, setMissingIds] = useState<string[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [urlLimitExceeded, setUrlLimitExceeded] = useState(false);
  const [sharePath, setSharePath] = useState("");
  const initializedDefaultRef = useRef(initial.panes.length > 0);
  const seqRef = useRef(initial.panes.length + 1);

  // Sync asOfMs onto the epoch bus
  useEffect(() => {
    bus?.set({ asofMs: asOfMs }, "url");
  }, [asOfMs, bus]);

  // Batch-resolve URL series ids (R2) or load one default series if URL had none
  useEffect(() => {
    const controller = new AbortController();
    const ids = collectPaneSeriesIds(initial.panes);
    if (ids.length > 0) {
      void fetchCatalogSeries({ ids }, { signal: controller.signal })
        .then((res) => {
          if (controller.signal.aborted) return;
          setMetaMap((prev) => {
            const next = new Map(prev);
            for (const s of res.series) next.set(s.series_id, s);
            return next;
          });
          setMissingIds(res.missing ?? []);
        })
        .catch(() => {
          // Handled by chart empty/error state
        });
    } else if (!initializedDefaultRef.current) {
      initializedDefaultRef.current = true;
      void fetchCatalogSeries({ limit: 4 }, { signal: controller.signal })
        .then((res) => {
          if (controller.signal.aborted || res.series.length === 0) return;
          const first = res.series[0];
          setMetaMap((prev) => {
            const next = new Map(prev);
            for (const s of res.series) next.set(s.series_id, s);
            return next;
          });
          setPaneSpecs([
            {
              paneId: "pane-1",
              stretch: 1,
              scale: first.default_scale === "log" ? "log" : "linear",
              series: [
                first.ohlc_group
                  ? {
                      refId: "s-1",
                      kind: "ohlc",
                      ohlcGroup: first.ohlc_group,
                      seriesId: first.series_id,
                      label: first.display_name,
                      unit: first.unit,
                    }
                  : {
                      refId: "s-1",
                      kind: "line",
                      seriesId: first.series_id,
                      label: first.display_name,
                      unit: first.unit,
                    },
              ],
            },
          ]);
        })
        .catch(() => {
          // Leave empty stack prompt
        });
    }
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Sync URL state cleanly (≤ 2 KB cap for panes)
  useEffect(() => {
    const encoded = encodeWorkbenchUrl({ panes: paneSpecs, fromMs, toMs, asOfMs });
    setUrlLimitExceeded(encoded.exceededLimit);
    const nextUrl = encoded.queryString ? `/workbench?${encoded.queryString}` : "/workbench";
    setSharePath(nextUrl);
    if (!encoded.exceededLimit) {
      router.replace(nextUrl, { scroll: false });
    }
  }, [paneSpecs, fromMs, toMs, asOfMs, router]);

  const paneDefs = useMemo(() => toPaneDefs(paneSpecs, metaMap), [paneSpecs, metaMap]);

  const handleAddSeries = useCallback((meta: SeriesMeta, mode: "line" | "ohlc", targetPaneId: string | null) => {
    const n = ++seqRef.current;
    setMetaMap((prev) => {
      const next = new Map(prev);
      next.set(meta.series_id, meta);
      return next;
    });
    const newSeries =
      mode === "ohlc" && meta.ohlc_group
        ? {
            refId: `s-${n}`,
            kind: "ohlc" as const,
            ohlcGroup: meta.ohlc_group,
            seriesId: meta.series_id,
            label: meta.display_name,
            unit: meta.unit,
          }
        : {
            refId: `s-${n}`,
            kind: "line" as const,
            seriesId: meta.series_id,
            label: meta.display_name,
            unit: meta.unit,
          };

    setPaneSpecs((prev) => {
      if (targetPaneId) {
        return prev.map((p) => (p.paneId === targetPaneId ? { ...p, series: [...p.series, newSeries] } : p));
      }
      return [
        ...prev,
        {
          paneId: `pane-${n}`,
          stretch: 1,
          scale: meta.default_scale === "log" ? "log" : "linear",
          series: [newSeries],
        },
      ];
    });
  }, []);

  const handleRemovePane = useCallback((paneId: string) => {
    setPaneSpecs((prev) => prev.filter((p) => p.paneId !== paneId));
  }, []);

  const handleMovePane = useCallback((index: number, delta: -1 | 1) => {
    setPaneSpecs((prev) => {
      const nextIndex = index + delta;
      if (nextIndex < 0 || nextIndex >= prev.length) return prev;
      const copy = [...prev];
      const [item] = copy.splice(index, 1);
      copy.splice(nextIndex, 0, item);
      return copy;
    });
  }, []);

  const handleStretchChange = useCallback((paneId: string, stretch: number) => {
    const clamped = Math.max(0.5, Math.min(4, stretch));
    setPaneSpecs((prev) => prev.map((p) => (p.paneId === paneId ? { ...p, stretch: clamped } : p)));
  }, []);

  const handleScaleChange = useCallback((paneId: string, scale: Scale) => {
    setPaneSpecs((prev) => prev.map((p) => (p.paneId === paneId ? { ...p, scale } : p)));
  }, []);

  const handlePresetDays = useCallback((days: number) => {
    const end = Math.floor(Date.now() / DAY_MS) * DAY_MS + DAY_MS;
    setFromMs(end - days * DAY_MS);
    setToMs(end);
  }, []);

  return (
    <div className="wb-page" data-testid="workbench-page">
      <FreshnessStrip />

      <header className="wb-header">
        <div>
          <h1 className="wb-header__title">Workbench</h1>
          <p className="wb-header__subtitle" data-testid="workbench-subtitle">
            Research workspace: data and transforms, no signals.
          </p>
        </div>
        <button
          type="button"
          className="wb-btn wb-btn--primary"
          onClick={() => setPickerOpen((v) => !v)}
          data-testid="workbench-toggle-picker"
          aria-expanded={pickerOpen}
        >
          {pickerOpen ? "Hide series catalog" : "Add series"}
        </button>
      </header>

      <div className="wb-controls" data-testid="workbench-controls">
        <div className="wb-field">
          <span>Window</span>
          <div style={{ display: "flex", gap: 4 }}>
            {[30, 90, 180, 365].map((d) => (
              <button
                key={d}
                type="button"
                className="wb-btn"
                onClick={() => handlePresetDays(d)}
                data-testid={`wb-range-${d}d`}
              >
                {d}d
              </button>
            ))}
          </div>
        </div>

        <label className="wb-field">
          <span>As known on (UTC)</span>
          <div style={{ display: "flex", gap: 4 }}>
            <input
              type="datetime-local"
              value={toUtcInputValue(asOfMs)}
              onChange={(e) => setAsOfMs(fromUtcInputValue(e.target.value))}
              data-testid="workbench-asof-input"
            />
            {asOfMs !== null && (
              <button
                type="button"
                className="wb-btn wb-btn--secondary"
                onClick={() => setAsOfMs(null)}
                data-testid="workbench-asof-clear"
              >
                Latest
              </button>
            )}
          </div>
        </label>

        <label className="wb-field">
          <span>Workspace URL</span>
          <input
            type="text"
            readOnly
            value={sharePath}
            onFocus={(e) => e.currentTarget.select()}
            className="wb-share-input"
            data-testid="workbench-share-url"
            aria-label="Workspace URL"
          />
        </label>
      </div>

      {missingIds.length > 0 && (
        <div className="wb-notice" role="status" data-testid="workbench-missing-notice">
          Saved series not found in catalog: {missingIds.join(", ")}
        </div>
      )}

      {urlLimitExceeded && (
        <div className="wb-notice" role="status" data-testid="workbench-url-limit-notice">
          This layout exceeds the 2 KB URL limit; changes stay in memory for this session.
        </div>
      )}

      {pickerOpen && (
        <SeriesPicker
          onAddSeries={handleAddSeries}
          paneIds={paneSpecs.map((p) => p.paneId)}
        />
      )}

      <div className="wb-stack-wrap" data-testid="workbench-stack-container">
        {paneDefs.length > 0 ? (
          <SyncedStack panes={paneDefs} fromMs={fromMs} toMs={toMs} scope="research" asOfMs={asOfMs} />
        ) : (
          <div className="wb-empty" data-testid="workbench-empty">
            No panes yet. Click “Add series” to build a synced chart stack.
          </div>
        )}
      </div>

      {paneSpecs.length > 0 && (
        <section className="wb-pane-bar" aria-label="Pane settings" data-testid="workbench-pane-controls">
          {paneSpecs.map((pane, idx) => (
            <div key={pane.paneId} className="wb-pane-row" data-testid={`wb-pane-ctrl-${pane.paneId}`}>
              <span className="wb-pane-row__label">
                Pane {idx + 1}: {pane.series.map((s) => s.label ?? s.seriesId ?? s.ohlcGroup).join(", ")}
              </span>
              <label className="wb-pane-row__ctrl">
                <span>Stretch</span>
                <input
                  type="number"
                  min={0.5}
                  max={4}
                  step={0.5}
                  value={pane.stretch ?? 1}
                  onChange={(e) => handleStretchChange(pane.paneId, Number(e.target.value) || 1)}
                  data-testid={`wb-stretch-${pane.paneId}`}
                />
              </label>
              <label className="wb-pane-row__ctrl">
                <span>Scale</span>
                <select
                  value={pane.scale ?? "linear"}
                  onChange={(e) => handleScaleChange(pane.paneId, e.target.value as Scale)}
                  data-testid={`wb-scale-${pane.paneId}`}
                >
                  <option value="linear">Linear</option>
                  <option value="log">Log</option>
                </select>
              </label>
              <button
                type="button"
                className="wb-btn"
                disabled={idx === 0}
                onClick={() => handleMovePane(idx, -1)}
                data-testid={`wb-move-up-${pane.paneId}`}
              >
                Up
              </button>
              <button
                type="button"
                className="wb-btn"
                disabled={idx === paneSpecs.length - 1}
                onClick={() => handleMovePane(idx, 1)}
                data-testid={`wb-move-down-${pane.paneId}`}
              >
                Down
              </button>
              <button
                type="button"
                className="wb-btn wb-btn--secondary"
                onClick={() => handleRemovePane(pane.paneId)}
                data-testid={`wb-remove-${pane.paneId}`}
              >
                Remove
              </button>
            </div>
          ))}
        </section>
      )}

      <footer className="wb-footer" data-testid="workbench-attribution">
        <span>
          Charts powered by{" "}
          <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
            TradingView Lightweight Charts
          </a>
        </span>
        <a href="/licenses/lightweight-charts-LICENSE.txt" target="_blank" rel="noreferrer">
          Apache-2.0 License
        </a>
        <a href="/licenses/lightweight-charts-NOTICE.txt" target="_blank" rel="noreferrer">
          NOTICE
        </a>
      </footer>
    </div>
  );
}

export default function WorkbenchPage() {
  return (
    <EpochSyncProvider>
      <Suspense fallback={<div className="wb-page"><div className="wb-empty">Loading workbench…</div></div>}>
        <WorkbenchInner />
      </Suspense>
    </EpochSyncProvider>
  );
}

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
  maxIdNumber,
  MIN_URL_EPOCH_MS,
  MAX_URL_EPOCH_MS,
  type WorkbenchPaneSpec,
} from "@/lib/quant/workbench-url";
import "./workbench.css";

const DAY_MS = 86_400_000;
const DEFAULT_LOOKBACK_DAYS = 180;
const MAX_PANES = 8;
const MAX_SERIES_PER_PANE = 6;
const MAX_TOTAL_SERIES = 24;

function defaultRange(): { fromMs: number; toMs: number } {
  const nowDay = Math.floor(Date.now() / DAY_MS) * DAY_MS;
  return { fromMs: nowDay - DEFAULT_LOOKBACK_DAYS * DAY_MS, toMs: nowDay + DAY_MS };
}

function toUtcInputValue(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms) || ms < MIN_URL_EPOCH_MS || ms > MAX_URL_EPOCH_MS) return "";
  try {
    return new Date(ms).toISOString().slice(0, 16);
  } catch {
    return "";
  }
}

function fromUtcInputValue(raw: string): number | null {
  if (!raw.trim()) return null;
  const parsed = Date.parse(raw.endsWith("Z") ? raw : `${raw}:00Z`);
  if (!Number.isFinite(parsed) || parsed < MIN_URL_EPOCH_MS || parsed > MAX_URL_EPOCH_MS) return null;
  return Math.trunc(parsed);
}

function toPaneDefs(specs: readonly WorkbenchPaneSpec[], metaMap: ReadonlyMap<string, SeriesMeta>): PaneDef[] {
  return specs.map((p) => ({
    paneId: p.paneId,
    stretch: p.stretch,
    scaleMode: p.scale === "log" ? "log" : "linear",
    series: p.series.map((s) => {
      const lookupId = s.seriesId ?? (s.ohlcGroup ? `${s.ohlcGroup}:close` : undefined);
      const meta = lookupId ? metaMap.get(lookupId) : undefined;
      return {
        refId: s.refId,
        kind: s.kind,
        seriesId: s.kind === "line" ? s.seriesId : undefined,
        ohlcGroup: s.kind === "ohlc" ? s.ohlcGroup : undefined,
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
    // R1-7: use default window when from >= to or either is missing
    const validRange =
      decoded.fromMs !== null && decoded.toMs !== null && decoded.fromMs < decoded.toMs
        ? { fromMs: decoded.fromMs, toMs: decoded.toMs }
        : fallback;
    return {
      panes: decoded.panes,
      fromMs: validRange.fromMs,
      toMs: validRange.toMs,
      asOfMs: decoded.asOfMs,
    };
    // Parse initial URL once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [paneSpecs, setPaneSpecs] = useState<WorkbenchPaneSpec[]>(initial.panes);
  const [fromMs, setFromMs] = useState<number>(initial.fromMs);
  const [toMs, setToMs] = useState<number>(initial.toMs);
  const [rangeResetSeq, setRangeResetSeq] = useState<number>(0);
  const [asOfMs, setAsOfMs] = useState<number | null>(initial.asOfMs);
  const [metaMap, setMetaMap] = useState<Map<string, SeriesMeta>>(() => new Map());
  const [missingIds, setMissingIds] = useState<string[]>([]);
  const [catalogInitError, setCatalogInitError] = useState<string | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [urlLimitExceeded, setUrlLimitExceeded] = useState(false);
  const [sharePath, setSharePath] = useState("");
  const [origin, setOrigin] = useState("");
  const initializedDefaultRef = useRef(initial.panes.length > 0);
  // R1-3: start sequence above any existing pane-N / s-N in the URL
  const seqRef = useRef(maxIdNumber(initial.panes));

  useEffect(() => {
    if (typeof window !== "undefined") setOrigin(window.location.origin);
  }, []);

  // Sync asOfMs onto the epoch bus
  useEffect(() => {
    bus?.set({ asofMs: asOfMs }, "url");
  }, [asOfMs, bus]);

  // Batch-resolve URL series ids (R2) or load BTC candles (or first available series) if URL had none
  useEffect(() => {
    const controller = new AbortController();
    const ids = collectPaneSeriesIds(initial.panes);
    if (ids.length > 0) {
      void fetchCatalogSeries({ ids }, { signal: controller.signal })
        .then((res) => {
          if (controller.signal.aborted) return;
          setCatalogInitError(null);
          setMetaMap((prev) => {
            const next = new Map(prev);
            for (const s of res.series) next.set(s.series_id, s);
            return next;
          });
          setMissingIds(res.missing ?? []);
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setCatalogInitError("The catalog did not answer while loading saved series.");
          }
        });
    } else if (!initializedDefaultRef.current) {
      initializedDefaultRef.current = true;
      void (async () => {
        // Low: prefer BTC daily candles when the catalog has them, else fall back to first available series
        let res = await fetchCatalogSeries({ q: ":BTC:1d:close", limit: 10 }, { signal: controller.signal });
        let chosen = res.series.find((s) => Boolean(s.ohlc_group)) ?? res.series[0];
        if (!chosen && !controller.signal.aborted) {
          res = await fetchCatalogSeries({ q: "BTC", limit: 20 }, { signal: controller.signal });
          chosen = res.series.find((s) => Boolean(s.ohlc_group)) ?? res.series[0];
        }
        if (!chosen && !controller.signal.aborted) {
          res = await fetchCatalogSeries({ limit: 4 }, { signal: controller.signal });
          chosen = res.series[0];
        }
        if (controller.signal.aborted || !chosen) return;
        setCatalogInitError(null);
        setMetaMap((prev) => {
          const next = new Map(prev);
          for (const s of res.series) next.set(s.series_id, s);
          return next;
        });
        const idNum = ++seqRef.current;
        setPaneSpecs([
          {
            paneId: `pane-${idNum}`,
            stretch: 1,
            scale: chosen.default_scale === "log" ? "log" : "linear",
            series: [
              // R1-1: OHLC sets only ohlcGroup, never seriesId
              chosen.ohlc_group
                ? {
                    refId: `s-${idNum}`,
                    kind: "ohlc",
                    ohlcGroup: chosen.ohlc_group,
                    label: chosen.display_name,
                    unit: chosen.unit,
                  }
                : {
                    refId: `s-${idNum}`,
                    kind: "line",
                    seriesId: chosen.series_id,
                    label: chosen.display_name,
                    unit: chosen.unit,
                  },
            ],
          },
        ]);
      })().catch(() => {
        if (!controller.signal.aborted) {
          setCatalogInitError("The catalog did not answer.");
        }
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

  const totalSeriesCount = useMemo(
    () => paneSpecs.reduce((acc, p) => acc + p.series.length, 0),
    [paneSpecs],
  );
  const canAddNewPane = paneSpecs.length < MAX_PANES && totalSeriesCount < MAX_TOTAL_SERIES;
  const canAddToPane = useCallback(
    (paneId: string) => {
      if (totalSeriesCount >= MAX_TOTAL_SERIES) return false;
      const pane = paneSpecs.find((p) => p.paneId === paneId);
      return pane ? pane.series.length < MAX_SERIES_PER_PANE : false;
    },
    [paneSpecs, totalSeriesCount],
  );
  const limitNotice = useMemo(() => {
    if (totalSeriesCount >= MAX_TOTAL_SERIES) {
      return `Maximum of ${MAX_TOTAL_SERIES} series reached; remove a series or pane to add another.`;
    }
    if (paneSpecs.length >= MAX_PANES) {
      return `Maximum of ${MAX_PANES} panes reached; add to an existing pane or remove one.`;
    }
    return null;
  }, [paneSpecs.length, totalSeriesCount]);

  const handleAddSeries = useCallback(
    (meta: SeriesMeta, mode: "line" | "ohlc", targetPaneId: string | null) => {
      setMetaMap((prev) => {
        const next = new Map(prev);
        next.set(meta.series_id, meta);
        return next;
      });
      setPaneSpecs((prev) => {
        const count = prev.reduce((acc, p) => acc + p.series.length, 0);
        if (count >= MAX_TOTAL_SERIES) return prev;
        if (!targetPaneId && prev.length >= MAX_PANES) return prev;
        if (targetPaneId) {
          const target = prev.find((p) => p.paneId === targetPaneId);
          if (!target || target.series.length >= MAX_SERIES_PER_PANE) return prev;
        }
        const n = ++seqRef.current;
        // R1-1: OHLC sets only ohlcGroup, never seriesId
        const newSeries =
          mode === "ohlc" && meta.ohlc_group
            ? {
                refId: `s-${n}`,
                kind: "ohlc" as const,
                ohlcGroup: meta.ohlc_group,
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
    },
    [],
  );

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
    setRangeResetSeq((n) => n + 1);
  }, []);

  const handleVisibleRangeChange = useCallback((nextFrom: number, nextTo: number) => {
    if (nextFrom < nextTo) {
      setFromMs(nextFrom);
      setToMs(nextTo);
    }
  }, []);

  const fullShareUrl = origin ? `${origin}${sharePath}` : sharePath;

  return (
    <div className="wb-page" data-testid="workbench-page">
      <header className="wb-header">
        <div className="wb-header__left">
          <h1 className="wb-header__title">Workbench</h1>
          <span className="wb-header__subtitle" data-testid="workbench-subtitle">
            Research workspace: data and transforms, no signals.
          </span>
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
        <div className="wb-ctrl-inline">
          <span className="wb-ctrl-label">Window</span>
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

        <label className="wb-ctrl-inline">
          <span className="wb-ctrl-label">As known on (UTC)</span>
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
        </label>
      </div>

      {catalogInitError && (
        <div className="wb-notice wb-notice--error" role="alert" data-testid="workbench-init-error">
          {catalogInitError}
        </div>
      )}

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
          canAddNewPane={canAddNewPane}
          canAddToPane={canAddToPane}
          limitNotice={limitNotice}
        />
      )}

      <div className="wb-stack-wrap" data-testid="workbench-stack-container">
        {paneDefs.length > 0 ? (
          <SyncedStack
            panes={paneDefs}
            fromMs={fromMs}
            toMs={toMs}
            scope="research"
            asOfMs={asOfMs}
            rangeResetSeq={rangeResetSeq}
            onVisibleRangeChange={handleVisibleRangeChange}
          />
        ) : (
          <div className="wb-empty" data-testid="workbench-empty">
            {catalogInitError ?? "No panes yet. Click “Add series” to build a synced chart stack."}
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

      {/* Below the chart: it grows when its answer comes in, and would push the chart down */}
      <FreshnessStrip />

      <footer className="wb-footer" data-testid="workbench-attribution">
        <label className="wb-ctrl-inline">
          <span className="wb-ctrl-label">Share URL</span>
          <input
            type="text"
            readOnly
            value={fullShareUrl}
            onFocus={(e) => e.currentTarget.select()}
            className="wb-share-input"
            data-testid="workbench-share-url"
            aria-label="Workspace URL"
          />
        </label>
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

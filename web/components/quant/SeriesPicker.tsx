"use client";

import { useEffect, useState } from "react";
import {
  CatalogClientError,
  fetchCatalogSeries,
  type SeriesMeta,
  type VintageClass,
} from "@/lib/quant/catalog-client";

export const CATALOG_DOMAINS = [
  "screener",
  "regime",
  "bitcoin_context",
  "onchain",
  "perp",
  "research_lake",
  "narrative",
  "pair_trading",
] as const;

export const CATALOG_CADENCES = ["15m", "1h", "2h", "4h", "8h", "1d", "1w", "event"] as const;

const PAGE_LIMIT = 60;
const CADENCE_SCAN_PAGE_LIMIT = 500;
const MAX_CURSOR_PAGES = 32;

export interface SeriesPickerProps {
  onAddSeries: (meta: SeriesMeta, mode: "line" | "ohlc", targetPaneId: string | null) => void;
  paneIds: readonly string[];
  canAddNewPane?: boolean;
  canAddToPane?: (paneId: string) => boolean;
  limitNotice?: string | null;
  fetchImpl?: typeof fetch;
}

const VINTAGE_OPTIONS: readonly { value: "" | VintageClass; label: string }[] = [
  { value: "", label: "All vintages" },
  { value: "bitemporal_alfred", label: "Bitemporal (ALFRED)" },
  { value: "immutable_snapshot", label: "Immutable snapshot" },
  { value: "raw_exchange", label: "Raw exchange" },
  { value: "mutable_warning", label: "Mutable (may be revised)" },
];

const VINTAGE_LABELS: Record<VintageClass, string> = {
  bitemporal_alfred: "Bitemporal",
  immutable_snapshot: "Immutable",
  raw_exchange: "Exchange",
  mutable_warning: "Mutable",
};

export function SeriesPicker({
  onAddSeries,
  paneIds,
  canAddNewPane = true,
  canAddToPane,
  limitNotice = null,
  fetchImpl,
}: SeriesPickerProps) {
  const [q, setQ] = useState("");
  const [domain, setDomain] = useState("");
  const [family, setFamily] = useState("");
  const [vintageClass, setVintageClass] = useState<"" | VintageClass>("");
  const [cadence, setCadence] = useState("");
  const [targetPane, setTargetPane] = useState<string>("");
  const [items, setItems] = useState<SeriesMeta[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [scannedCount, setScannedCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setLoading(true);
      setError(null);
      const needle = cadence.toLowerCase();

      void (async () => {
        const collected: SeriesMeta[] = [];
        let cursor: string | undefined = undefined;
        let more = false;
        let scanned = 0;
        const maxPages = needle ? MAX_CURSOR_PAGES : 1;
        const pageLimit = needle ? CADENCE_SCAN_PAGE_LIMIT : PAGE_LIMIT;

        for (let page = 0; page < maxPages; page += 1) {
          const res = await fetchCatalogSeries(
            {
              q: q.trim() || undefined,
              domain: domain || undefined,
              family: family.trim() || undefined,
              vintage_class: vintageClass || undefined,
              limit: pageLimit,
              cursor,
            },
            { signal: controller.signal, fetchImpl },
          );
          if (controller.signal.aborted) return;

          for (let i = 0; i < res.series.length; i += 1) {
            const s = res.series[i];
            scanned += 1;
            if (!needle || s.cadence.toLowerCase() === needle) {
              collected.push(s);
              if (collected.length >= PAGE_LIMIT) {
                more = Boolean(res.next_cursor) || i + 1 < res.series.length;
                break;
              }
            }
          }
          if (collected.length >= PAGE_LIMIT) break;
          if (!res.next_cursor) {
            more = false;
            break;
          }
          cursor = res.next_cursor;
          more = true;
        }

        if (!controller.signal.aborted) {
          setItems(collected);
          setHasMore(more);
          setScannedCount(scanned);
        }
      })()
        .catch((err) => {
          if (controller.signal.aborted) return;
          const msg = err instanceof CatalogClientError ? err.userMessage : "Could not load catalog series.";
          setError(msg);
          setItems([]);
          setHasMore(false);
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 120);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [q, domain, family, vintageClass, cadence, fetchImpl]);

  const effectiveTarget = targetPane && paneIds.includes(targetPane) ? targetPane : "";
  const addDisabled = effectiveTarget
    ? canAddToPane
      ? !canAddToPane(effectiveTarget)
      : false
    : !canAddNewPane;

  return (
    <section className="wb-picker" data-testid="series-picker" aria-label="Series catalog">
      <div className="wb-picker__filters">
        <label className="wb-field">
          <span>Search</span>
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="BTC, WALCL, funding…"
            data-testid="picker-search"
          />
        </label>
        <label className="wb-field">
          <span>Domain</span>
          <select value={domain} onChange={(e) => setDomain(e.target.value)} data-testid="picker-domain">
            <option value="">All domains</option>
            {CATALOG_DOMAINS.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </label>
        <label className="wb-field">
          <span>Family</span>
          <input
            type="text"
            value={family}
            onChange={(e) => setFamily(e.target.value)}
            placeholder="ohlcv, macro…"
            data-testid="picker-family"
          />
        </label>
        <label className="wb-field">
          <span>Vintage</span>
          <select
            value={vintageClass}
            onChange={(e) => setVintageClass(e.target.value as "" | VintageClass)}
            data-testid="picker-vintage"
          >
            {VINTAGE_OPTIONS.map((opt) => (
              <option key={opt.value || "all"} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>
        <label className="wb-field">
          <span>Cadence</span>
          <select value={cadence} onChange={(e) => setCadence(e.target.value)} data-testid="picker-cadence">
            <option value="">All cadences</option>
            {CATALOG_CADENCES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <label className="wb-field">
          <span>Add to</span>
          <select value={effectiveTarget} onChange={(e) => setTargetPane(e.target.value)} data-testid="picker-target-pane">
            <option value="" disabled={!canAddNewPane}>
              New pane
            </option>
            {paneIds.map((pid, i) => (
              <option key={pid} value={pid} disabled={canAddToPane ? !canAddToPane(pid) : false}>
                Pane {i + 1} ({pid})
              </option>
            ))}
          </select>
        </label>
      </div>

      {limitNotice && (
        <div className="wb-notice" role="status" data-testid="picker-limit-notice">
          {limitNotice}
        </div>
      )}

      {error && (
        <div className="wb-notice wb-notice--error" role="alert" data-testid="picker-error">
          {error}
        </div>
      )}

      <div className="wb-picker__list" data-testid="picker-results">
        {loading && items.length === 0 ? (
          <div className="wb-picker__empty">Loading catalog…</div>
        ) : items.length === 0 ? (
          <div className="wb-picker__empty">No matching series found.</div>
        ) : (
          items.map((meta) => (
            <div key={meta.series_id} className="wb-picker__row" data-testid="picker-row">
              <div className="wb-picker__info">
                <div className="wb-picker__title">
                  <strong>{meta.display_name}</strong>
                  <span className="wb-badge wb-badge--cadence">{meta.cadence}</span>
                  <span className={`wb-badge wb-badge--freshness wb-badge--${meta.freshness.state}`}>
                    {meta.freshness.state}
                  </span>
                  <span className="wb-badge wb-badge--vintage">{VINTAGE_LABELS[meta.vintage_class]}</span>
                  {meta.vintage_class === "mutable_warning" && (
                    <span className="wb-badge wb-badge--mutable" data-testid="series-mutable-badge">
                      may be revised
                    </span>
                  )}
                </div>
                <div className="wb-picker__id">{meta.series_id}</div>
              </div>
              <div className="wb-picker__actions">
                <button
                  type="button"
                  className="wb-btn"
                  disabled={addDisabled}
                  onClick={() => onAddSeries(meta, "line", effectiveTarget || null)}
                  data-testid={`picker-add-line-${meta.series_id}`}
                >
                  Add line
                </button>
                {meta.ohlc_group && (
                  <button
                    type="button"
                    className="wb-btn wb-btn--secondary"
                    disabled={addDisabled}
                    onClick={() => onAddSeries(meta, "ohlc", effectiveTarget || null)}
                    data-testid={`picker-add-ohlc-${meta.series_id}`}
                  >
                    Add OHLC
                  </button>
                )}
              </div>
            </div>
          ))
        )}
      </div>

      {hasMore && (
        <div className="wb-picker__more" data-testid="picker-has-more">
          Showing first {items.length} matches (looked at {scannedCount} series) — refine your search or filters.
        </div>
      )}
    </section>
  );
}

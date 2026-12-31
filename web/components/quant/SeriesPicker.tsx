"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CatalogClientError,
  fetchCatalogSeries,
  type SeriesMeta,
  type VintageClass,
} from "@/lib/quant/catalog-client";

export interface SeriesPickerProps {
  onAddSeries: (meta: SeriesMeta, mode: "line" | "ohlc", targetPaneId: string | null) => void;
  paneIds: readonly string[];
  fetchImpl?: typeof fetch;
}

const DOMAIN_OPTIONS = ["", "market", "macro", "onchain", "perp", "narrative", "pairs"] as const;
const VINTAGE_OPTIONS: readonly { value: "" | VintageClass; label: string }[] = [
  { value: "", label: "All vintages" },
  { value: "bitemporal_alfred", label: "Bitemporal (ALFRED)" },
  { value: "immutable_snapshot", label: "Immutable snapshot" },
  { value: "raw_exchange", label: "Raw exchange" },
  { value: "mutable_warning", label: "Mutable (may be revised)" },
];
const CADENCE_OPTIONS = ["", "15m", "1h", "4h", "1d", "1w", "1m"] as const;

const VINTAGE_LABELS: Record<VintageClass, string> = {
  bitemporal_alfred: "Bitemporal",
  immutable_snapshot: "Immutable",
  raw_exchange: "Exchange",
  mutable_warning: "Mutable",
};

export function SeriesPicker({ onAddSeries, paneIds, fetchImpl }: SeriesPickerProps) {
  const [q, setQ] = useState("");
  const [domain, setDomain] = useState("");
  const [family, setFamily] = useState("");
  const [vintageClass, setVintageClass] = useState<"" | VintageClass>("");
  const [cadence, setCadence] = useState("");
  const [targetPane, setTargetPane] = useState<string>("");
  const [items, setItems] = useState<SeriesMeta[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setLoading(true);
      setError(null);
      void fetchCatalogSeries(
        {
          q: q.trim() || undefined,
          domain: domain || undefined,
          family: family.trim() || undefined,
          vintage_class: vintageClass || undefined,
          limit: 60,
        },
        { signal: controller.signal, fetchImpl },
      )
        .then((res) => {
          if (!controller.signal.aborted) {
            setItems(res.series);
          }
        })
        .catch((err) => {
          if (controller.signal.aborted) return;
          const msg = err instanceof CatalogClientError ? err.userMessage : "Could not load catalog series.";
          setError(msg);
          setItems([]);
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 120);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [q, domain, family, vintageClass, fetchImpl]);

  // D2: client-side cadence filter
  const visibleItems = useMemo(() => {
    if (!cadence) return items;
    const needle = cadence.toLowerCase();
    return items.filter((s) => s.cadence.toLowerCase() === needle);
  }, [items, cadence]);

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
            {DOMAIN_OPTIONS.filter(Boolean).map((d) => (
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
            {CADENCE_OPTIONS.filter(Boolean).map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <label className="wb-field">
          <span>Add to</span>
          <select value={targetPane} onChange={(e) => setTargetPane(e.target.value)} data-testid="picker-target-pane">
            <option value="">New pane</option>
            {paneIds.map((pid, i) => (
              <option key={pid} value={pid}>
                Pane {i + 1} ({pid})
              </option>
            ))}
          </select>
        </label>
      </div>

      {error && (
        <div className="wb-notice wb-notice--error" role="alert" data-testid="picker-error">
          {error}
        </div>
      )}

      <div className="wb-picker__list" data-testid="picker-results">
        {loading && visibleItems.length === 0 ? (
          <div className="wb-picker__empty">Loading catalog…</div>
        ) : visibleItems.length === 0 ? (
          <div className="wb-picker__empty">No matching series found.</div>
        ) : (
          visibleItems.map((meta) => (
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
                  onClick={() => onAddSeries(meta, "line", targetPane || null)}
                  data-testid={`picker-add-line-${meta.series_id}`}
                >
                  Add line
                </button>
                {meta.ohlc_group && (
                  <button
                    type="button"
                    className="wb-btn wb-btn--secondary"
                    onClick={() => onAddSeries(meta, "ohlc", targetPane || null)}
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
    </section>
  );
}

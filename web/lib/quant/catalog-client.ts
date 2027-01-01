/**
 * Typed client for Step 2's `/api/catalog/series` and `/api/catalog/query` endpoints
 * (Step 3 PR 2, D1, D3, R7).
 */

import type { ChartHealth } from "@/lib/types/screener";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

export type VintageClass =
  | "bitemporal_alfred"
  | "immutable_snapshot"
  | "raw_exchange"
  | "mutable_warning";

export type AvailabilityRule =
  | "as_of_knowledge_ts"
  | "exchange_close_backfill_opt_in"
  | "not_causal_mutable";

export type Scale = "linear" | "log" | "percent" | "bps" | "zscore" | "rank_0_100";

export type CatalogScope = "monitoring" | "research";

export type ErrorCode =
  | "validation-error"
  | "body-too-large"
  | "unknown-series"
  | "unknown-op"
  | "invalid-params"
  | "kind-mismatch"
  | "role-missing"
  | "terminal-op-order"
  | "cadence-mismatch"
  | "ohlc-group-incomplete"
  | "availability-not-allowed"
  | "cutoff-without-as-of"
  | "decimation-not-allowed"
  | "budget-exceeded"
  | "op-not-allowed-in-scope"
  | "series-not-allowed-in-scope"
  | "unknown-domain"
  | "invalid-cursor"
  | "ids-with-filter"
  | "too-many-ids"
  | "invalid-job-id"
  | "unknown-job";

export const ALL_ERROR_CODES: readonly ErrorCode[] = [
  "validation-error",
  "body-too-large",
  "unknown-series",
  "unknown-op",
  "invalid-params",
  "kind-mismatch",
  "role-missing",
  "terminal-op-order",
  "cadence-mismatch",
  "ohlc-group-incomplete",
  "availability-not-allowed",
  "cutoff-without-as-of",
  "decimation-not-allowed",
  "budget-exceeded",
  "op-not-allowed-in-scope",
  "series-not-allowed-in-scope",
  "unknown-domain",
  "invalid-cursor",
  "ids-with-filter",
  "too-many-ids",
  "invalid-job-id",
  "unknown-job",
] as const;

/** Fixed plain-English messages for every catalog ErrorCode (never exposes raw codes). */
export const ERROR_MESSAGES: Readonly<Record<ErrorCode, string>> = {
  "validation-error": "The chart request has an invalid setting.",
  "body-too-large": "The chart request is too large to send.",
  "unknown-series": "One of the requested series is no longer in the catalog.",
  "unknown-op": "One of the requested transforms is not available.",
  "invalid-params": "A transform setting is outside its allowed range.",
  "kind-mismatch": "This series cannot be drawn in the selected chart style.",
  "role-missing": "A required input for this transform is missing.",
  "terminal-op-order": "This transform must be the last step in its chain.",
  "cadence-mismatch": "These series do not share a compatible time step.",
  "ohlc-group-incomplete": "Open, high, low, and close data are incomplete for this instrument.",
  "availability-not-allowed": "This availability mode is not supported for the selected series.",
  "cutoff-without-as-of": "An ingest cutoff requires an as-known-on date.",
  "decimation-not-allowed": "This downsampling option cannot be used with the selected series.",
  "budget-exceeded": "Too many panes or series were requested at once.",
  "op-not-allowed-in-scope": "This transform is only available in the research workspace.",
  "series-not-allowed-in-scope": "This series is only available in the research workspace.",
  "unknown-domain": "The selected data domain is not recognised.",
  "invalid-cursor": "The catalog page position is invalid; try reloading the list.",
  "ids-with-filter": "Cannot combine explicit series lookup with search filters.",
  "too-many-ids": "Too many saved series were requested in one batch.",
  "invalid-job-id": "The background calculation identifier is not valid.",
  "unknown-job": "That background calculation could not be found or has expired.",
};

const FALLBACK_ERROR_MESSAGE = "The chart data could not be loaded right now.";

export function mapCatalogErrorMessage(code: string | null | undefined): string {
  if (code && Object.hasOwn(ERROR_MESSAGES, code)) {
    return ERROR_MESSAGES[code as ErrorCode];
  }
  return FALLBACK_ERROR_MESSAGE;
}

export interface SeriesMeta {
  series_id: string;
  domain: string;
  display_name: string;
  unit: string;
  cadence: string;
  native_step_ms: number | null;
  default_scale: Scale;
  vintage_class: VintageClass;
  causal_availability_rule: AvailabilityRule;
  first_event_ms: number | null;
  last_event_ms: number | null;
  dataset_id: string;
  freshness: ChartHealth;
  source_kind: "lake" | "cache" | "page_analytics";
  ohlc_group: string | null;
}

export interface CatalogSeriesList {
  generated_at: string;
  series: SeriesMeta[];
  next_cursor: string | null;
  missing: string[];
  problems: Record<string, string>;
}

export interface TransformStep {
  op: string;
  inputs?: Record<string, string> | null;
  [param: string]: unknown;
}

export interface SeriesQuestion {
  ref_id: string;
  kind: "line" | "ohlc";
  series_id?: string | null;
  ohlc_group?: string | null;
  availability?: "observed" | "exchange_close";
  transforms?: TransformStep[];
  decimation?: "auto" | "minmax" | "ohlc" | "lttb" | "none";
}

export interface PaneQuestion {
  pane_id: string;
  series: SeriesQuestion[];
}

export interface CatalogQuery {
  from_ms: number;
  to_ms: number;
  viewport_px: number;
  scope?: CatalogScope;
  as_of_ms?: number | null;
  ingest_cutoff?: number | null;
  panes: PaneQuestion[];
}

export interface OhlcValues {
  open: Array<number | null>;
  high: Array<number | null>;
  low: Array<number | null>;
  close: Array<number | null>;
  volume: Array<number | null>;
}

export interface DoneStep {
  op: string;
  version: number;
  op_class: string;
  inputs: Record<string, string>;
  params: Record<string, unknown>;
}

export interface Decimation {
  method: "none" | "ohlc" | "minmax" | "lttb";
  bucket_ms: number | null;
  native_points: number;
  output_points: number;
  loaded_from_ms: number;
  loaded_to_ms: number;
}

export interface Extras {
  aligned: Record<string, Array<number | null>>;
  static: Record<string, unknown>;
}

export type SeriesState = "ok" | "empty" | "unavailable" | "refused_mutable" | "queued" | "failed";

export interface SeriesAnswer {
  ref_id: string;
  series_id: string | null;
  ohlc_group: string | null;
  kind: "line" | "ohlc";
  cadence: string;
  native_step_ms: number | null;
  state: SeriesState;
  job_id: string | null;
  timestamps_ms: number[];
  values: Array<number | null> | null;
  ohlc: OhlcValues | null;
  gap_flags: boolean[];
  as_of_dates: Array<string | null>;
  transform_chain: DoneStep[];
  causal: boolean;
  badge: string | null;
  decimation: Decimation | null;
  extras: Extras | null;
  anchor_ms: number | null;
  chart_health: ChartHealth;
}

export interface PaneAnswer {
  pane_id: string;
  series: SeriesAnswer[];
}

export interface CatalogMarker {
  timestamp_ms: number;
  kind: "user" | "change_point" | "event";
  label: string | null;
  ref_id: string | null;
  op: string | null;
}

export interface CatalogQueryResponse {
  generated_at: string;
  request_sha256: string;
  as_of_mode: "as_of" | "latest";
  as_of_ms: number | null;
  ingest_cutoff: number | null;
  panes: PaneAnswer[];
  markers: CatalogMarker[];
  problems: Record<string, string>;
}

export class CatalogClientError extends Error {
  readonly status: number;
  readonly code: string | null;
  readonly field: string | null;
  readonly userMessage: string;

  constructor(status: number, code: string | null, field: string | null) {
    const userMessage = mapCatalogErrorMessage(code);
    super(userMessage);
    this.name = "CatalogClientError";
    this.status = status;
    this.code = code;
    this.field = field;
    this.userMessage = userMessage;
  }
}

export interface FetchOptions {
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

export interface SeriesListParams {
  q?: string;
  domain?: string;
  family?: string;
  vintage_class?: VintageClass;
  limit?: number;
  cursor?: string;
  ids?: readonly string[];
}

async function parseError(res: Response): Promise<CatalogClientError> {
  let code: string | null = null;
  let field: string | null = null;
  try {
    const raw = (await res.json()) as { detail?: { code?: string; field?: string }; code?: string; field?: string };
    const body = raw?.detail && typeof raw.detail === "object" ? raw.detail : raw;
    if (typeof body?.code === "string") code = body.code;
    if (typeof body?.field === "string") field = body.field;
  } catch {
    // Non-JSON error body; keep fallback message
  }
  return new CatalogClientError(res.status, code, field);
}

export async function fetchCatalogSeries(
  params: SeriesListParams = {},
  options: FetchOptions = {},
): Promise<CatalogSeriesList> {
  const qs = new URLSearchParams();
  if (params.ids && params.ids.length > 0) {
    qs.set("ids", params.ids.join(","));
  } else {
    if (params.q) qs.set("q", params.q);
    if (params.domain) qs.set("domain", params.domain);
    if (params.family) qs.set("family", params.family);
    if (params.vintage_class) qs.set("vintage_class", params.vintage_class);
    if (params.limit !== undefined) qs.set("limit", String(params.limit));
    if (params.cursor) qs.set("cursor", params.cursor);
  }
  const query = qs.toString();
  const url = query ? `${API_BASE_URL}/api/catalog/series?${query}` : `${API_BASE_URL}/api/catalog/series`;
  const fetcher = options.fetchImpl ?? fetch;
  const res = await fetcher(url, { method: "GET", signal: options.signal });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as CatalogSeriesList;
}

export async function fetchCatalogQuery(
  query: CatalogQuery,
  options: FetchOptions = {},
): Promise<CatalogQueryResponse> {
  const fetcher = options.fetchImpl ?? fetch;
  const res = await fetcher(`${API_BASE_URL}/api/catalog/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(query),
    signal: options.signal,
  });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as CatalogQueryResponse;
}

function isAbortError(err: unknown): boolean {
  return (
    err instanceof Error &&
    (err.name === "AbortError" || err.name === "CanceledError")
  );
}

export interface QueryCoordinator {
  /** Sends a query, aborting any prior in-flight request; returns null if aborted or superseded. */
  run: (query: CatalogQuery) => Promise<CatalogQueryResponse | null>;
  cancel: () => void;
}

export function createQueryCoordinator(options: { fetchImpl?: typeof fetch } = {}): QueryCoordinator {
  let controller: AbortController | null = null;
  let seq = 0;

  return {
    async run(query) {
      if (controller) controller.abort();
      const mySeq = ++seq;
      const myController = new AbortController();
      controller = myController;
      try {
        const result = await fetchCatalogQuery(query, {
          signal: myController.signal,
          fetchImpl: options.fetchImpl,
        });
        if (mySeq !== seq || myController.signal.aborted) return null;
        return result;
      } catch (err) {
        if (mySeq !== seq || myController.signal.aborted || isAbortError(err)) {
          return null;
        }
        throw err;
      } finally {
        if (controller === myController) controller = null;
      }
    },
    cancel() {
      seq += 1;
      if (controller) {
        controller.abort();
        controller = null;
      }
    },
  };
}

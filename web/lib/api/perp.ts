import { notifyMutation } from "@/lib/api/freshness";
import type {
  PerpDecisionRequest, PerpHandoverResponse, PerpHistoryEntry, PerpMarkerRule,
  PerpMarkersResponse, PerpModelsResponse, PerpMutationResponse,
  PerpSeriesResponse, PerpSymbol, PerpVersionRequest,
} from "@/lib/types/perp";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";
const DEFAULT_TIMEOUT_MS = 10_000;
// Validating multi-year local archives can exceed the short control-request budget.
const HISTORY_TIMEOUT_MS = 30_000;
export const BUSY_RETRY_DELAYS_MS = [1_000, 2_000, 4_000] as const;

export interface PerpFetchOptions {
  onRetry?: (attempt: number, totalAttempts: number, status: number) => void;
  sleep?: (ms: number) => Promise<void>;
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const isBusyStatus = (status: number) => status === 503 || status === 429;

type RetryListener = NonNullable<PerpFetchOptions["onRetry"]>;

interface InFlightGet {
  promise: Promise<unknown>;
  listeners: Set<RetryListener>;
}

const inFlightGets = new Map<string, InFlightGet>();

async function requestJson<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  options?: PerpFetchOptions,
): Promise<T> {
  const isGet = !init?.method || init.method.toUpperCase() === "GET";
  if (isGet) {
    const existing = inFlightGets.get(path);
    if (existing) {
      if (options?.onRetry) existing.listeners.add(options.onRetry);
      return existing.promise as Promise<T>;
    }
  } else {
    // Invalidate any pre-mutation in-flight GETs so post-mutation callers never receive stale data.
    inFlightGets.clear();
  }
  const sleep = options?.sleep ?? defaultSleep;
  const maxAttempts = isGet ? BUSY_RETRY_DELAYS_MS.length + 1 : 1;
  const listeners = new Set<RetryListener>();
  if (options?.onRetry) listeners.add(options.onRetry);
  const run = (async (): Promise<T> => {
    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      let response: Response;
      try {
        response = await fetch(`${API_BASE_URL}${path}`, {
          ...init,
          signal: AbortSignal.timeout(timeoutMs),
        });
      } catch (error) {
        // Timeouts and network errors go straight to the caller's Retry button (never auto-retried).
        if (error instanceof Error && error.name === "TimeoutError") {
          throw new Error(`API request timed out after ${timeoutMs}ms: ${path}`);
        }
        throw error;
      }
      if (isGet && isBusyStatus(response.status) && attempt < maxAttempts) {
        const delayMs = BUSY_RETRY_DELAYS_MS[attempt - 1];
        for (const listener of listeners) listener(attempt + 1, maxAttempts, response.status);
        await sleep(delayMs);
        continue;
      }
      if (!response.ok) throw new Error(`API request failed: ${path} -> ${response.status}`);
      if (init?.method && init.method.toUpperCase() !== "GET") {
        notifyMutation(response.headers);
      }
      return (await response.json()) as T;
    }
    throw new Error(`API request failed: ${path}`);
  })();
  if (!isGet) {
    return run.finally(() => {
      inFlightGets.clear();
    });
  }
  const entry: InFlightGet = { promise: run, listeners };
  inFlightGets.set(path, entry);
  return run.finally(() => {
    if (inFlightGets.get(path) === entry) inFlightGets.delete(path);
  });
}

function dateParams(symbol: PerpSymbol, start?: string, end?: string): URLSearchParams {
  const params = new URLSearchParams({ symbol });
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  return params;
}

export function fetchPerpSeries(
  symbol: PerpSymbol,
  start?: string,
  end?: string,
  options?: PerpFetchOptions,
): Promise<PerpSeriesResponse> {
  return requestJson(`/api/perp/series?${dateParams(symbol, start, end)}`, undefined, HISTORY_TIMEOUT_MS, options);
}

export function fetchPerpMarkers(
  symbol: PerpSymbol, venue: string, seriesId: string, rule: PerpMarkerRule,
  start?: string, end?: string, options?: PerpFetchOptions,
): Promise<PerpMarkersResponse> {
  const params = dateParams(symbol, start, end);
  params.set("venue", venue);
  params.set("series_id", seriesId);
  params.set("rule", rule);
  return requestJson(`/api/perp/markers?${params}`, undefined, HISTORY_TIMEOUT_MS, options);
}

export function fetchPerpModels(options?: PerpFetchOptions): Promise<PerpModelsResponse> {
  return requestJson("/api/perp/models", undefined, DEFAULT_TIMEOUT_MS, options);
}
export function fetchPerpHistory(options?: PerpFetchOptions): Promise<PerpHistoryEntry[]> {
  return requestJson("/api/perp/history", undefined, DEFAULT_TIMEOUT_MS, options);
}
export function fetchPerpHandover(options?: PerpFetchOptions): Promise<PerpHandoverResponse> {
  return requestJson("/api/perp/handover", undefined, DEFAULT_TIMEOUT_MS, options);
}

function postDecision(modelId: string, action: string, body: PerpVersionRequest): Promise<PerpMutationResponse> {
  return requestJson(`/api/perp/models/${encodeURIComponent(modelId)}/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function confirmPerpModel(modelId: string, body: PerpDecisionRequest): Promise<PerpMutationResponse> {
  return postDecision(modelId, "confirm", body);
}
export function rejectPerpModel(modelId: string, body: PerpDecisionRequest): Promise<PerpMutationResponse> {
  return postDecision(modelId, "reject", body);
}
export function approvePerpModel(modelId: string, body: PerpVersionRequest): Promise<PerpMutationResponse> {
  return postDecision(modelId, "approve", body);
}
export function withdrawPerpModel(modelId: string, body: PerpVersionRequest): Promise<PerpMutationResponse> {
  return postDecision(modelId, "withdraw", body);
}

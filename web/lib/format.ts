/**
 * Shared number formatting helpers (Step Q E-2 PR 3, D-51 rule 4).
 *
 * Always uses a fixed English locale ("en-US") so decimal points are "."
 * regardless of the user's browser or OS locale, normalizes -0 so "-0.0 %"
 * never appears, and handles null / non-finite inputs explicitly.
 */

const FIXED_LOCALE = "en-US";

function isFiniteNumber(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function normalizeZero(value: number, decimals: number): number {
  const factor = 10 ** decimals;
  const rounded = Math.round(value * factor) / factor;
  return Object.is(rounded, -0) || rounded === 0 ? 0 : value;
}

export interface FormatNumberOptions {
  maxDecimals?: number;
  minDecimals?: number;
  fallback?: string;
}

export function formatNumber(
  value: number | null | undefined,
  options: FormatNumberOptions = {},
): string {
  const { maxDecimals = 2, minDecimals, fallback = "Unavailable" } = options;
  if (!isFiniteNumber(value)) return fallback;
  const normalized = normalizeZero(value, maxDecimals);
  return new Intl.NumberFormat(FIXED_LOCALE, {
    maximumFractionDigits: maxDecimals,
    ...(minDecimals !== undefined ? { minimumFractionDigits: minDecimals } : {}),
  }).format(normalized);
}

export function formatCompactNumber(
  value: number | null | undefined,
  maxSignificantDigits = 3,
  fallback = "Unavailable",
): string {
  if (!isFiniteNumber(value)) return fallback;
  const normalized = Object.is(value, -0) ? 0 : value;
  return new Intl.NumberFormat(FIXED_LOCALE, {
    notation: "compact",
    maximumSignificantDigits: maxSignificantDigits,
  }).format(normalized);
}

export function formatUsd(
  value: number | null | undefined,
  fallback = "Unavailable",
): string {
  if (!isFiniteNumber(value)) return fallback;
  const maxDecimals = Math.abs(value) < 1 ? 6 : 2;
  const normalized = normalizeZero(value, maxDecimals);
  return new Intl.NumberFormat(FIXED_LOCALE, {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: maxDecimals,
  }).format(normalized);
}

/**
 * Signed percentage with `-0` normalization (SCR-02, EQ-01):
 * values that round to zero render as `"0.0 %"` with no minus sign.
 */
export function formatSignedPercent(
  value: number | null | undefined,
  decimals = 1,
  fallback = "N/A",
): string {
  if (!isFiniteNumber(value)) return fallback;
  const normalized = normalizeZero(value, decimals);
  if (normalized === 0) return `${(0).toFixed(decimals)}%`;
  const sign = normalized > 0 ? "+" : "";
  return `${sign}${normalized.toFixed(decimals)}%`;
}

/**
 * Daily sum of funding payments (fraction -> "% per day", PRP-03).
 * Never emits scientific notation such as "4.000e-4".
 */
export function formatFundingDailyPct(
  dailySumFraction: number | null | undefined,
  fallback = "no data",
): string {
  if (!isFiniteNumber(dailySumFraction)) return fallback;
  if (dailySumFraction === 0) return "0.000 % per day";
  const pct = dailySumFraction * 100;
  if (pct > 0 && pct < 0.001) return "<0.001 % per day";
  if (pct < 0 && pct > -0.001) return ">-0.001 % per day";
  return `${pct.toFixed(3)} % per day`;
}

/**
 * Annualized realised volatility (fraction -> "% per year", PRP-05).
 */
export function formatAnnualizedVolPct(
  annualizedFraction: number | null | undefined,
  fallback = "no data",
): string {
  if (!isFiniteNumber(annualizedFraction)) return fallback;
  const pct = normalizeZero(annualizedFraction * 100, 1);
  return `${pct.toFixed(1)} % per year`;
}

/**
 * Unlock size as percent of circulating supply (PT-26):
 * shows "<0.01 %" for positive unlocks below 0.01%, and "0 %" only for true zero.
 */
export function formatUnlockPct(
  pctOfCirculating: number | null | undefined,
  decimals = 2,
  fallback = "size unavailable",
): string {
  if (!isFiniteNumber(pctOfCirculating)) return fallback;
  if (pctOfCirculating === 0) return "0%";
  const threshold = 10 ** -decimals;
  if (pctOfCirculating > 0 && pctOfCirculating < threshold) {
    return `<${threshold.toFixed(decimals)}%`;
  }
  return `${pctOfCirculating.toFixed(decimals)}%`;
}

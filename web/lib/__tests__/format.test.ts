import { describe, expect, it, vi } from "vitest";
import {
  formatAnnualizedVolPct,
  formatCompactNumber,
  formatFundingDailyPct,
  formatNumber,
  formatSignedPercent,
  formatUnlockPct,
  formatUsd,
} from "../format";

describe("web/lib/format.ts (D-51 rule 4 — fixed locale, no -0, human units)", () => {
  it("formatNumber uses fixed '.' decimal point regardless of environment locale and handles null/non-finite", () => {
    expect(formatNumber(841.644277, { maxDecimals: 2 })).toBe("841.64");
    expect(formatNumber(841.644277, { maxDecimals: 1 })).toBe("841.6");
    expect(formatNumber(0, { maxDecimals: 2 })).toBe("0");
    expect(formatNumber(-0.0001, { maxDecimals: 2 })).toBe("0");
    expect(formatNumber(null)).toBe("Unavailable");
    expect(formatNumber(undefined)).toBe("Unavailable");
    expect(formatNumber(Number.NaN)).toBe("Unavailable");
    expect(formatNumber(Number.POSITIVE_INFINITY)).toBe("Unavailable");
    expect(formatNumber(null, { fallback: "—" })).toBe("—");
  });

  it("formatNumber does not depend on Number.prototype.toLocaleString(undefined)", () => {
    const spy = vi.spyOn(Number.prototype, "toLocaleString").mockReturnValue("841,64");
    try {
      expect(formatNumber(841.644277, { maxDecimals: 2 })).toBe("841.64");
      expect(formatUsd(841.644277)).toBe("$841.64");
      expect(formatCompactNumber(123_456, 3)).toBe("123K");
    } finally {
      spy.mockRestore();
    }
  });

  it("formatSignedPercent normalizes -0 and values rounding to zero to '0.0%' without minus sign (SCR-02, EQ-01)", () => {
    expect(formatSignedPercent(-0.0001, 1)).toBe("0.0%");
    expect(formatSignedPercent(-0.04, 1)).toBe("0.0%");
    expect(formatSignedPercent(-0, 1)).toBe("0.0%");
    expect(formatSignedPercent(0, 1)).toBe("0.0%");
    expect(formatSignedPercent(0.04, 1)).toBe("0.0%");
    expect(formatSignedPercent(1.25, 1)).toBe("+1.3%");
    expect(formatSignedPercent(-1.25, 1)).toBe("-1.3%");
    expect(formatSignedPercent(null)).toBe("N/A");
    expect(formatSignedPercent(Number.NaN)).toBe("N/A");
    expect(formatSignedPercent(Number.POSITIVE_INFINITY)).toBe("N/A");
  });

  it("formatFundingDailyPct formats daily funding fraction as '% per day', never scientific notation or false zero (PRP-03)", () => {
    expect(formatFundingDailyPct(0.0004)).toBe("0.040 % per day");
    expect(formatFundingDailyPct(-0.0004)).toBe("-0.040 % per day");
    expect(formatFundingDailyPct(0.000003)).toBe("<0.001 % per day");
    expect(formatFundingDailyPct(-0.000003)).toBe(">-0.001 % per day");
    expect(formatFundingDailyPct(0)).toBe("0.000 % per day");
    expect(formatFundingDailyPct(null)).toBe("no data");
    expect(formatFundingDailyPct(Number.NaN)).toBe("no data");
  });

  it("formatAnnualizedVolPct formats annualized fraction as '% per year' (PRP-05)", () => {
    expect(formatAnnualizedVolPct(0.4646994)).toBe("46.5 % per year");
    expect(formatAnnualizedVolPct(0)).toBe("0.0 % per year");
    expect(formatAnnualizedVolPct(null)).toBe("no data");
    expect(formatAnnualizedVolPct(Number.POSITIVE_INFINITY)).toBe("no data");
  });

  it("formatUnlockPct shows '<0.01%' (or '<0.001%' at 3 decimals) for small positive unlocks and '0%' only for true zero (PT-26)", () => {
    expect(formatUnlockPct(0.004)).toBe("<0.01%");
    expect(formatUnlockPct(0.0004)).toBe("<0.01%");
    expect(formatUnlockPct(0.0099)).toBe("<0.01%");
    expect(formatUnlockPct(0.01)).toBe("0.01%");
    expect(formatUnlockPct(0.25)).toBe("0.25%");
    expect(formatUnlockPct(0)).toBe("0%");
    expect(formatUnlockPct(0.004, 3)).toBe("0.004%");
    expect(formatUnlockPct(0.0004, 3)).toBe("<0.001%");
    expect(formatUnlockPct(0, 3)).toBe("0%");
    expect(formatUnlockPct(null)).toBe("size unavailable");
    expect(formatUnlockPct(Number.NaN)).toBe("size unavailable");
  });
});

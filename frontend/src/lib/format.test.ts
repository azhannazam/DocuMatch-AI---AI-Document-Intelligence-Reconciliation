import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  formatAmount,
  formatDate,
  formatDateTime,
  formatPeriod,
  formatScore,
  formatSize,
  formatWait,
} from "./format";

describe("dates", () => {
  beforeEach(() => {
    vi.stubEnv("TZ", "America/Los_Angeles");
  });
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("does not move a plain date to the previous day west of Greenwich", () => {
    // Shows that the time zone above is active, so that the next line means something.
    expect(new Date("2026-01-15").getDate()).toBe(14);
    expect(formatDate("2026-01-15")).toBe("15 Jan 2026");
  });

  it("shows instants in local time", () => {
    expect(formatDateTime("2026-01-15T08:30:00.000Z")).toBe("15 Jan 2026, 00:30");
  });

  it("describes complete, half-open and missing periods", () => {
    expect(formatPeriod("2026-01-01", "2026-01-31")).toBe("1 Jan 2026 – 31 Jan 2026");
    expect(formatPeriod("2026-01-01", null)).toBe("From 1 Jan 2026");
    expect(formatPeriod(null, "2026-01-31")).toBe("Until 31 Jan 2026");
    expect(formatPeriod(null, null)).toBe("Not set");
  });
});

it.each([
  [0, "0 B"],
  [1023, "1023 B"],
  [1024, "1 KB"],
  [1024 * 1024 - 1, "1.0 MB"],
  [25 * 1024 * 1024, "25.0 MB"],
])("formats %i bytes as %s", (bytes, text) => {
  expect(formatSize(bytes)).toBe(text);
});

it("formats waiting times", () => {
  expect(formatWait(9)).toBe("9 s");
  expect(formatWait(605)).toBe("10 min 05 s");
});

it.each([
  ["1080.00", "1,080.00"],
  ["999.5", "999.5"],
  ["-1234567.89", "−1,234,567.89"],
  // More digits than a floating point number can hold.
  ["12345678901234567.89", "12,345,678,901,234,567.89"],
  ["about 10", "about 10"],
])("writes the amount %s as %s", (value, text) => {
  expect(formatAmount(value)).toBe(text);
});

it.each([
  [89.5, "89.5"],
  [90, "90"],
  [89.96, "90"],
  [60.83, "60.8"],
])("writes the score %f as %s, like the rule texts of the backend", (value, text) => {
  expect(formatScore(value)).toBe(text);
});

import { describe, expect, it } from "vitest";
import { dayIso, endOfMonth, formatCents, parseDollarInputToCents } from "../src/utils/format";

describe("Amount entry", () => {
  it("keeps signed and grouped amounts exact to the cent", () => {
    for (const amount of [0, 1, -29, 101, -29001, 123456789, -123456789]) {
      expect(parseDollarInputToCents(formatCents(amount))).toBe(amount);
    }
    expect(parseDollarInputToCents(" $ 1,234.5 ")).toBe(123450);
    expect(parseDollarInputToCents("-.5")).toBe(-50);
    expect(parseDollarInputToCents("$-0.05")).toBe(-5);
  });
  it("does not concatenate stray fragments or round extra decimal places", () => {
    for (const text of [
      "",
      "$",
      "12,50",
      "1$2",
      "2 4",
      "10.123",
      "1e5",
      "-$-10",
      "9007199254740992.55",
    ]) {
      expect(parseDollarInputToCents(text)).toBeNull();
    }
  });
});
it("uses local calendar days and respects leap years and year boundaries", () => {
  expect(dayIso(new Date(2025, 0, 1, 23, 58))).toBe("2025-01-01");
  expect(endOfMonth("2024-02")).toBe("2024-02-29");
  expect(endOfMonth("2025-02")).toBe("2025-02-28");
  expect(endOfMonth("2025-12")).toBe("2025-12-31");
});

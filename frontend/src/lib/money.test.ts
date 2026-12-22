import { expect, it } from "vitest";
import { fromMinor, isAmountText, toMinor } from "./money";

it.each([
  ["12.5", 1250],
  ["0.05", 5],
  ["1080", 108000],
  [" 7.00 ", 700],
  ["1,080.00", null],
  ["-3", null],
  ["1.234", null],
  ["", null],
  ["abc", null],
])("reads %j as %j minor units", (text, minor) => {
  expect(toMinor(text)).toBe(minor);
});

it("writes minor units with two decimals and never loses a cent", () => {
  expect(fromMinor(108000)).toBe("1080.00");
  expect(fromMinor(5)).toBe("0.05");
  expect(fromMinor(-1050)).toBe("-10.50");
  expect(toMinor(fromMinor(123456789))).toBe(123456789);
});

it("accepts an empty filter", () => {
  expect(isAmountText("")).toBe(true);
  expect(isAmountText("12,5")).toBe(false);
});

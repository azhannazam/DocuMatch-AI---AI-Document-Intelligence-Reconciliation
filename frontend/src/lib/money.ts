/* Money moves as integer minor units (cents); text is only for people. Two decimals, as the server. */

const AMOUNT = /^\d{1,13}(\.\d{1,2})?$/;

/** "12.5" becomes 1250. Null for anything that is not a positive amount with at most 2 decimals. */
export function toMinor(text: string): number | null {
  const value = text.trim();
  if (!AMOUNT.test(value)) return null;
  const [whole = "0", decimals = ""] = value.split(".");
  return Number(whole) * 100 + Number(decimals.padEnd(2, "0"));
}

/** 1250 becomes "12.50"; -5 becomes "-0.05". */
export function fromMinor(minor: number): string {
  const sign = minor < 0 ? "-" : "";
  const absolute = Math.abs(Math.trunc(minor));
  return `${sign}${Math.floor(absolute / 100)}.${String(absolute % 100).padStart(2, "0")}`;
}

/** Whether text can be sent as an amount filter or setting. Empty counts as valid. */
export const isAmountText = (text: string): boolean => !text.trim() || toMinor(text) !== null;

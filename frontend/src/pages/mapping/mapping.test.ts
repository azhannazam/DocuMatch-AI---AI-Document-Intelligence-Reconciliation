import { expect, it } from "vitest";
import type { Mapping } from "../../api/types";
import { checkMapping, dateExample, readDate, toForm, toInput, type MappingForm } from "./mapping";

const form = (change: Partial<MappingForm> = {}): MappingForm => ({
  columns: { txn_date: "Booked", description: "Details", amount: "Sum" },
  date_format: "%d/%m/%Y",
  amount_style: "SIGNED",
  negative_is_debit: true,
  profile: "",
  saveProfile: false,
  ...change,
});

it("accepts a complete mapping", () => {
  expect(checkMapping(form())).toEqual({});
});

it("asks for what is missing and refuses one column for two meanings", () => {
  expect(
    Object.keys(checkMapping(form({ columns: {}, date_format: "", amount_style: "" }))),
  ).toEqual(["amount_style", "date_format", "txn_date", "description"]);
  const twice = form({ columns: { txn_date: "A", description: "B", amount: "B" } });
  expect(checkMapping(twice)).toEqual({ amount: "This column is already used for Description." });
  expect(checkMapping(form({ amount_style: "DEBIT_CREDIT_COLUMNS" }))).toHaveProperty("debit");
  expect(checkMapping(form({ saveProfile: true, profile: " " }))).toHaveProperty("profile");
});

it("leaves out columns of another amount style", () => {
  const input = toInput(
    form({ columns: { ...form().columns, debit: "Out", balance: "" } }),
    "S",
    4,
  );
  expect(input).toEqual({
    version: 4,
    sheet: "S",
    columns: { txn_date: "Booked", description: "Details", amount: "Sum" },
    date_format: "%d/%m/%Y",
    amount_style: "SIGNED",
    negative_is_debit: true,
  });
});

it.each([
  ["03/04/2026", "%d/%m/%Y", "2026-04-03"],
  ["03/04/2026", "%m/%d/%Y", "2026-03-04"],
  ["31/12/26", "%d/%m/%y", "2026-12-31"],
  ["26/01/05", "%y/%m/%d", "2026-01-05"],
  ["31/12/99", "%d/%m/%y", "1999-12-31"],
  ["5 jan 2026", "%d %b %Y", "2026-01-05"],
  ["31.12.2026", "%d.%m.%Y", "2026-12-31"],
  ["13/13/2026", "%d/%m/%Y", null],
  ["30/02/2026", "%d/%m/%Y", null],
  ["2026-01-05", "%d/%m/%Y", null],
])("reads %s as %s", (text, format, date) => {
  expect(readDate(text, format)).toBe(date);
});

it("shows how the first date is read, or nothing when that is not certain", () => {
  const mapping: Mapping = {
    sheets: ["S"],
    sheet: "S",
    header_row: 1,
    headers: ["Booked", "Details"],
    preview: [
      { row: 2, cells: ["", "x"] },
      { row: 3, cells: ["03/04/2026", "y"] },
    ],
    columns: { txn_date: "Booked", amount: "Gone" },
    date_format: null,
    amount_style: "NEW_STYLE",
    negative_is_debit: true,
    unclear: [],
    profile_name: null,
  };
  expect(dateExample(mapping, "Booked", "%d/%m/%Y")?.date).toBe("2026-04-03");
  expect(dateExample(mapping, "Booked", "%Y-%m-%d")).toBeNull();
  expect(toForm(mapping)).toMatchObject({ columns: { txn_date: "Booked" }, amount_style: "" });
});

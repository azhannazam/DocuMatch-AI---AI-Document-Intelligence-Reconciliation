import type { Mapping, MappingInput } from "../../api/types";

export type AmountStyle = "SIGNED" | "AMOUNT_PLUS_TYPE" | "DEBIT_CREDIT_COLUMNS";

export const amountStyles: Record<AmountStyle, string> = {
  SIGNED: "One column, with plus and minus amounts",
  AMOUNT_PLUS_TYPE: "One amount column, and one that says debit or credit",
  DEBIT_CREDIT_COLUMNS: "Two columns, one for debits and one for credits",
};

type Target = { key: string; label: string; required: boolean };

const amountTargets: Record<AmountStyle, Target[]> = {
  SIGNED: [{ key: "amount", label: "Amount", required: true }],
  AMOUNT_PLUS_TYPE: [
    { key: "amount", label: "Amount", required: true },
    { key: "type", label: "Debit or credit", required: true },
  ],
  DEBIT_CREDIT_COLUMNS: [
    { key: "debit", label: "Debit (money out)", required: true },
    { key: "credit", label: "Credit (money in)", required: true },
  ],
};

/** What can be read from a file whose amounts are written in this style. */
export function targetsFor(style: AmountStyle | ""): Target[] {
  return [
    { key: "txn_date", label: "Date", required: true },
    { key: "description", label: "Description", required: true },
    ...(style ? amountTargets[style] : []),
    { key: "reference", label: "Reference", required: false },
    { key: "value_date", label: "Value date", required: false },
    { key: "balance", label: "Balance", required: false },
  ];
}

export const dateFormats: Record<string, string> = {
  "%Y-%m-%d": "2026-12-31 (year-month-day)",
  "%d/%m/%Y": "31/12/2026 (day/month/year)",
  "%m/%d/%Y": "12/31/2026 (month/day/year)",
  "%d-%m-%Y": "31-12-2026 (day-month-year)",
  "%d %b %Y": "31 Dec 2026",
  "%d.%m.%Y": "31.12.2026 (day.month.year)",
  "%d/%m/%y": "31/12/26 (day/month/year)",
  "%m/%d/%y": "12/31/26 (month/day/year)",
  "%y/%m/%d": "26/12/31 (year/month/day)",
};

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const PARTS: Record<string, string> = {
  "%Y": "(?<year>\\d{4})",
  "%y": "(?<shortYear>\\d{2})",
  "%m": "(?<month>\\d{1,2})",
  "%d": "(?<day>\\d{1,2})",
  "%b": `(?<name>${MONTHS.join("|")})`,
};

/** Reads a date the way the server will, or returns null when the text does not fit the format. */
export function readDate(text: string, format: string): string | null {
  const pattern = format.replaceAll(".", "\\.").replace(/%[Yymdb]/g, (part) => PARTS[part] ?? part);
  const parts = new RegExp(`^${pattern}$`, "i").exec(text.trim())?.groups;
  if (!parts) return null;
  // The same rule as in the server: 69 to 99 belong to the last century.
  const century = Number(parts.shortYear) >= 69 ? "19" : "20";
  const year = Number(parts.year ?? century + parts.shortYear);
  const month = parts.name ? MONTHS.indexOf(parts.name.toLowerCase()) + 1 : Number(parts.month);
  const day = Number(parts.day);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  return date.toISOString().slice(0, 10);
}

/** The first date in the file and how the chosen format reads it. Null when that is not certain. */
export function dateExample(
  mapping: Mapping,
  header: string | undefined,
  format: string,
): { text: string; date: string } | null {
  if (!header || !format) return null;
  const index = mapping.headers.indexOf(header);
  const text = mapping.preview.map(({ cells }) => cells[index]?.trim()).find(Boolean);
  const date = text && readDate(text, format);
  return text && date ? { text, date } : null;
}

export type MappingForm = {
  columns: Record<string, string>;
  date_format: string;
  amount_style: AmountStyle | "";
  negative_is_debit: boolean;
  /** Empty when no profile is to be saved. */
  profile: string;
  saveProfile: boolean;
};

export function toForm(mapping: Mapping): MappingForm {
  const style = mapping.amount_style ?? "";
  return {
    // A header that is not in this sheet cannot be shown as a choice.
    columns: Object.fromEntries(
      Object.entries(mapping.columns).filter(([, header]) => mapping.headers.includes(header)),
    ),
    date_format: mapping.date_format ?? "",
    amount_style: style in amountStyles ? (style as AmountStyle) : "",
    negative_is_debit: mapping.negative_is_debit,
    profile: mapping.profile_name ?? "",
    saveProfile: false,
  };
}

/** Problems by target key, or by the name of the setting. */
export function checkMapping(form: MappingForm): Record<string, string> {
  const errors: Record<string, string> = {};
  const seen = new Map<string, string>();
  if (!form.amount_style) errors.amount_style = "Choose how amounts are written.";
  if (!form.date_format) errors.date_format = "Choose how dates are written.";
  if (form.saveProfile && !form.profile.trim()) errors.profile = "Enter a name for the profile.";
  for (const { key, label, required } of targetsFor(form.amount_style)) {
    const header = form.columns[key];
    if (!header) {
      if (required) errors[key] = "Choose a column.";
      continue;
    }
    const other = seen.get(header);
    if (other) errors[key] = `This column is already used for ${other}.`;
    else seen.set(header, label);
  }
  return errors;
}

/** The request body. Columns that do not belong to the amount style are left out. */
export function toInput(form: MappingForm, sheet: string, version: number): MappingInput {
  const columns = targetsFor(form.amount_style).flatMap(({ key }) => {
    const header = form.columns[key];
    return header ? [[key, header]] : [];
  });
  return {
    version,
    sheet,
    columns: Object.fromEntries(columns) as Record<string, string>,
    date_format: form.date_format,
    amount_style: form.amount_style,
    negative_is_debit: form.negative_is_debit,
    ...(form.saveProfile && { save_as_profile: form.profile.trim() }),
  };
}

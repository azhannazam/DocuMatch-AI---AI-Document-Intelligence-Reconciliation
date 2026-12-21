import { z } from "zod";

/** A date field that may be left empty. The API expects null for "no date". */
const optionalDate = z.string().transform((value) => value || null);

const batchFields = {
  name: z.string().trim().min(1, "Enter a name.").max(120, "Use at most 120 characters."),
  period_start: optionalDate,
  period_end: optionalDate,
  date_order: z.enum(["", "DMY", "MDY"]).transform((value) => value || null),
};

type Period = { period_start: string | null; period_end: string | null };
// YYYY-MM-DD sorts in date order.
const inOrder = ({ period_start: start, period_end: end }: Period) =>
  !start || !end || start <= end;
const orderMessage = {
  path: ["period_end"],
  message: "The end cannot be before the start.",
};

export const editBatchSchema = z.object(batchFields).refine(inOrder, orderMessage);

export const newBatchSchema = z
  .object({
    ...batchFields,
    currency: z
      .string()
      .trim()
      .regex(/^[A-Za-z]{3}$/, "Enter a three-letter currency code, such as EUR.")
      .transform((value) => value.toUpperCase()),
  })
  .refine(inOrder, orderMessage);

import type { FieldValues, Path, UseFormSetError } from "react-hook-form";
import { z } from "zod";
import { ApiError, errorMessage } from "../api/client";

/**
 * Puts the server's field errors on the matching form fields. Returns the text for a form-level
 * banner, or null when every problem is already shown beside a field.
 */
export function applyServerError<T extends FieldValues>(
  error: unknown,
  setError: UseFormSetError<T>,
  fields: readonly Path<T>[],
): string | null {
  if (!(error instanceof ApiError)) return errorMessage(error);

  const details = [...error.details];
  if (error.code === "USERNAME_TAKEN" && details.length === 0) {
    details.push({ field: "username", issue: error.message });
  }

  const unplaced: string[] = [];
  let placed = 0;
  for (const { field, issue } of details) {
    const target = fields.find((name) => name === field || field.endsWith(`.${name}`));
    if (target) {
      setError(target, { type: "server", message: issue }, { shouldFocus: placed === 0 });
      placed += 1;
    } else {
      unplaced.push(issue);
    }
  }
  if (unplaced.length > 0) return unplaced.join(" ");
  return placed > 0 ? null : error.message;
}

/* Field rules from docs/api-contract.md. */
export const username = z
  .string()
  .trim()
  .min(3, "Use at least 3 characters.")
  .max(50, "Use at most 50 characters.")
  .regex(/^[A-Za-z0-9._-]+$/, "Use only letters, numbers, dots, underscores and hyphens.");

export const displayName = z
  .string()
  .trim()
  .min(1, "Enter a name.")
  .max(100, "Use at most 100 characters.");

export const password = z
  .string()
  .min(10, "Use at least 10 characters.")
  .max(128, "Use at most 128 characters.");

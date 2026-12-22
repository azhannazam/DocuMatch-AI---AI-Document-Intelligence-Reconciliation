export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

/** Up to this many characters, a number or a file name counts as short. */
const SHORT_IDENTIFIER = 24;

/**
 * Classes for an identifier such as "INV-2026-0056" or "invoice-20.pdf". From tablet width up a
 * short one stays on one line, as "INV-" above "2026-0056" misreads; a long one, and any on a
 * phone, may still wrap wherever needed.
 */
export const identifierClass = (text: string | null | undefined): string =>
  (text ?? "").length <= SHORT_IDENTIFIER ? "wrap-anywhere md:whitespace-nowrap" : "wrap-anywhere";

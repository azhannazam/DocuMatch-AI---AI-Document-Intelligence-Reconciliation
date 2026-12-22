import { expect, it } from "vitest";
import { identifierClass } from "./cx";

it("keeps short identifiers on one line from tablet width up", () => {
  for (const text of ["INV-2026-0056", "invoice-20.pdf", "Demo Admin"]) {
    expect(identifierClass(text)).toBe("wrap-anywhere md:whitespace-nowrap");
  }
});

it("lets long identifiers wrap, so they never push a table wider than the screen", () => {
  expect(identifierClass("northwind-supplies-invoice-march-2026.pdf")).toBe("wrap-anywhere");
  expect(identifierClass(null)).toBe("wrap-anywhere md:whitespace-nowrap");
});

import { expect, it } from "vitest";
import { loginPath, safeNext } from "./redirect";

it("keeps paths inside the app", () => {
  expect(safeNext("/batches/7/documents?q=inv#x")).toBe("/batches/7/documents?q=inv#x");
});

it.each([
  null,
  "",
  "https://evil.example/",
  "//evil.example",
  "/\\evil.example",
  "/\t/evil.example",
  "/.//evil.example",
  "javascript:alert(1)",
  "/login?next=/login",
])("replaces %j with the batch list", (next) => {
  expect(safeNext(next)).toBe("/batches");
});

it("remembers the page and its filters", () => {
  const from = { pathname: "/batches/7/documents", search: "?status=FAILED", hash: "" };
  const next = new URLSearchParams(loginPath(from).split("?")[1]).get("next");
  expect(next).toBe("/batches/7/documents?status=FAILED");
  expect(loginPath({ pathname: "/batches", search: "", hash: "" })).toBe("/login");
});

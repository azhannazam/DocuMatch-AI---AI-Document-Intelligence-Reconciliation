import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Role } from "../../api/types";
import { formatDateTime } from "../../lib/format";
import { renderApp } from "../../test/renderApp";
import { FakeEventSource } from "../../test/fakeEventSource";
import { setViewport } from "../../test/viewport";
import {
  failure,
  fakeServer,
  makeBatchDetail,
  makeExport,
  makeUser,
  pageOf,
} from "../../test/server";

const exports = [
  makeExport({
    id: 43,
    format: "PDF",
    status: "PENDING",
    finished_at: null,
    file_size_bytes: null,
  }),
  makeExport({
    id: 42,
    format: "PDF",
    status: "FAILED",
    file_size_bytes: null,
    error_message: "The batch has more rows than a PDF can hold. Export Excel instead.",
  }),
  makeExport(),
];

const open = (role: Role = "reviewer", change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches": { body: pageOf([]) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/exports": { body: pageOf(exports) },
    ...change,
  });
  return { server, ...renderApp("/batches/7/exports") };
};

it("lists exports with status, size, who and when, and links ready ones for download", async () => {
  open();
  expect(await screen.findByRole("heading", { level: 1, name: "Exports" })).toBeVisible();
  const table = await screen.findByRole("table", { name: "Exports of this batch" });
  const rows = within(table).getAllByRole("row");
  expect(rows).toHaveLength(4);
  expect(within(rows[1]!).getByText("Being made")).toBeVisible();
  expect(within(rows[3]!).getByText("Ready")).toBeVisible();
  expect(within(rows[3]!).getByText("47 KB")).toBeVisible();
  expect(within(rows[3]!).getByText("Ada Okafor")).toBeVisible();
  const download = within(rows[3]!).getByRole("link", { name: /^Download/ });
  expect(download).toHaveAttribute("href", "/api/v1/exports/41/download");
  // Only ready exports can be downloaded.
  expect(screen.getAllByRole("link", { name: /^Download/ })).toHaveLength(1);
  // The visible word, and a name that tells one export's link from another's.
  expect(download).toHaveTextContent(/^Download$/);
  expect(download).toHaveAccessibleName(
    `Download Excel export of ${formatDateTime(makeExport().created_at)}`,
  );
});

it("starts an Excel or a PDF export", async () => {
  const { server, user } = open("reviewer", {
    "POST /batches/7/exports": { status: 202, body: makeExport({ id: 44, status: "PENDING" }) },
  });
  await user.click(await screen.findByRole("button", { name: "Export Excel" }));
  await waitFor(() =>
    expect(server.find("POST", "/batches/7/exports")[0]?.body).toEqual({ format: "XLSX" }),
  );
  expect(await screen.findByText("Excel export started")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Export PDF" }));
  await waitFor(() =>
    expect(server.find("POST", "/batches/7/exports")[1]?.body).toEqual({ format: "PDF" }),
  );
  // The list is reloaded to show the new export.
  await waitFor(() => expect(server.find("GET", "/batches/7/exports").length).toBeGreaterThan(1));
});

it("shows why an export failed and tries it again in the same format", async () => {
  const { server, user } = open("reviewer", {
    "POST /batches/7/exports": { status: 202, body: makeExport({ id: 44, status: "PENDING" }) },
  });
  expect(
    await screen.findByText(/more rows than a PDF can hold\. Export Excel instead\./),
  ).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() =>
    expect(server.find("POST", "/batches/7/exports")[0]?.body).toEqual({ format: "PDF" }),
  );
});

it("shows an error from the server when an export cannot start", async () => {
  const { user } = open("reviewer", {
    "POST /batches/7/exports": failure(403, "FORBIDDEN", "You may not export this batch."),
  });
  await user.click(await screen.findByRole("button", { name: "Export Excel" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("You may not export this batch.");
});

it("lets viewers download but not make exports", async () => {
  open("viewer");
  await screen.findByRole("table", { name: "Exports of this batch" });
  expect(screen.queryByRole("button", { name: "Export Excel" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Export PDF" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  expect(screen.getByText(/A reviewer or admin can make new exports/)).toBeVisible();
  expect(screen.getByRole("link", { name: /^Download/ })).toBeVisible();
});

it("says when there are no exports yet", async () => {
  open("reviewer", { "GET /batches/7/exports": { body: pageOf([]) } });
  expect(await screen.findByText("No exports yet")).toBeVisible();
  expect(screen.getByText(/Choose Export Excel or Export PDF/)).toBeVisible();
});

it("shows a loading error with a way to try again", async () => {
  const { server, user } = open("reviewer", {
    "GET /batches/7/exports": failure(500, "INTERNAL_ERROR", "Exports could not be loaded."),
  });
  expect(await screen.findByRole("alert")).toHaveTextContent("Exports could not be loaded.");
  server.on("GET /batches/7/exports", { body: pageOf(exports) });
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("table", { name: "Exports of this batch" })).toBeVisible();
});

it("reloads the list when the batch's event stream reports a change", async () => {
  const { server } = open("reviewer", {
    "GET /batches/7/exports": { body: pageOf([makeExport()]) },
  });
  await screen.findByRole("table", { name: "Exports of this batch" });
  const before = server.find("GET", "/batches/7/exports").length;
  const source = FakeEventSource.active[0]!;
  source.open();
  source.dispatchEvent(
    new MessageEvent("change", { data: JSON.stringify({ document_id: null, kind: "export" }) }),
  );
  await waitFor(() =>
    expect(server.find("GET", "/batches/7/exports").length).toBeGreaterThan(before),
  );
});

it("shows exports as cards on phones", async () => {
  setViewport(390);
  open();
  const list = await screen.findByRole("list", { name: "Exports of this batch" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(3);
  expect(within(list).getByRole("link", { name: /^Download/ })).toBeVisible();
});

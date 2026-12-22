import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { BatchStatus, Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  makeBatch,
  makeBatchDetail,
  makeDocument,
  makeSummary,
  neverMatched,
  makeUser,
  pageOf,
} from "../../test/server";

const open = (role: Role, status: BatchStatus, change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches": { body: pageOf([]) },
    "GET /batches/7": {
      body: makeBatchDetail({
        status,
        documents: { total: 3, by_type: { INVOICE: 2, UNKNOWN: 1 }, by_status: { UPLOADED: 3 } },
      }),
    },
    "GET /batches/7/documents": { body: pageOf([makeDocument()], 3) },
    "GET /batches/7/summary": { body: makeSummary() },
    ...change,
  });
  return { server, ...renderApp("/batches/7") };
};

const actions = ["Edit", "Close batch", "Reopen batch", "Delete", "Upload documents"];

it.each<[Role, BatchStatus, string[]]>([
  ["admin", "OPEN", ["Edit", "Close batch", "Delete", "Upload documents"]],
  ["admin", "CLOSED", ["Reopen batch", "Delete"]],
  ["reviewer", "OPEN", ["Edit", "Close batch", "Upload documents"]],
  ["reviewer", "CLOSED", []],
  ["viewer", "OPEN", []],
])("offers a %s the right actions on an %s batch", async (role, status, expected) => {
  open(role, status);
  await screen.findByRole("heading", { level: 1, name: "January invoices" });
  const shown = actions.filter(
    (name) => screen.queryByRole("button", { name }) ?? screen.queryByRole("link", { name }),
  );
  expect(shown).toEqual(expected);
  expect(screen.queryByText(/closed and read-only/) !== null).toBe(status === "CLOSED");
});

it("links the counts to the filtered document list", async () => {
  open("viewer", "OPEN");
  expect(await screen.findByRole("link", { name: "Invoice 2" })).toHaveAttribute(
    "href",
    "/batches/7/documents?doc_type=INVOICE",
  );
  expect(screen.getByRole("link", { name: "Uploaded 3" })).toHaveAttribute(
    "href",
    "/batches/7/documents?status=UPLOADED",
  );
});

it("clears a date with null when editing", async () => {
  const { server, user } = open("reviewer", "OPEN", {
    "PATCH /batches/7": { body: makeBatch() },
  });
  await user.click(await screen.findByRole("button", { name: "Edit" }));
  await user.clear(screen.getByLabelText("Period end"));
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(server.find("PATCH", "/batches/7")[0]?.body).toEqual({
    name: "January invoices",
    period_start: "2026-01-01",
    period_end: null,
    date_order: null,
  });
});

it("shows a conflict in the confirmation and returns focus when it is cancelled", async () => {
  const { user } = open("reviewer", "OPEN", {
    "POST /batches/7/close": failure(409, "INVALID_STATE_TRANSITION", "Processing is running."),
  });
  const trigger = await screen.findByRole("button", { name: "Close batch" });
  await user.click(trigger);
  const dialog = within(screen.getByRole("dialog", { name: "Close this batch?" }));
  await user.click(dialog.getByRole("button", { name: "Close batch" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("Processing is running.");
  await user.click(dialog.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

it("deletes only after confirmation and returns to the list", async () => {
  const { server, user, address } = open("admin", "OPEN", {
    "DELETE /batches/7": { status: 204 },
  });
  await user.click(await screen.findByRole("button", { name: "Delete" }));
  expect(screen.getByText(/also deletes 3 documents/)).toBeInTheDocument();
  expect(server.find("DELETE", "/batches/7")).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Delete batch" }));
  await waitFor(() => expect(address()).toBe("/batches"));
  expect(server.find("DELETE", "/batches/7")).toHaveLength(1);
  expect(await screen.findByText("Batch deleted")).toBeInTheDocument();
});

it("shows the reconciled value of the total once matching has run", async () => {
  open("viewer", "OPEN");
  const tiles = await screen.findByRole("list", { name: "Summary" });
  await waitFor(() => expect(tiles).toHaveTextContent(/1,?080\.00\s*of 2,?080\.00 EUR/));
  expect(within(tiles).getByRole("link", { name: /Open exceptions/ })).toHaveAttribute(
    "href",
    "/batches/7/exceptions",
  );
});

it("links each kind of open work once, with what it counts", async () => {
  const summary = makeSummary();
  open("reviewer", "OPEN", {
    "GET /batches/7/summary": {
      body: {
        ...summary,
        invoices: { ...summary.invoices, suggested: 6, unmatched: 1, partially_matched: 1 },
        matches: { ...summary.matches, suggested: 6 },
      },
    },
  });
  // Suggested invoices are only under "to approve", so the second link must not say "not paid".
  expect(await screen.findByRole("link", { name: "6 to approve" })).toHaveAttribute(
    "href",
    "/batches/7/reconciliation?tab=approval",
  );
  expect(screen.getByRole("link", { name: "2 invoices unmatched or partly paid" })).toHaveAttribute(
    "href",
    "/batches/7/reconciliation?tab=invoices",
  );
  expect(screen.getByRole("link", { name: "1 payment unmatched or partly used" })).toBeVisible();
});

it("says what to do instead of showing zeros before matching", async () => {
  open("reviewer", "OPEN", { "GET /batches/7/summary": { body: neverMatched() } });
  const tiles = await screen.findByRole("list", { name: "Summary" });
  expect(tiles).toHaveTextContent("Not matched yet");
  expect(tiles).toHaveTextContent("Not checked yet");
  expect(screen.getByText(/Matching has not run yet/)).toBeInTheDocument();
});

it("starts matching and shows its progress", async () => {
  const running = makeSummary({
    matching: {
      ...makeSummary().matching,
      job: {
        id: 5,
        job_type: "MATCHING",
        status: "RUNNING",
        progress: 0.4,
        attempts: 1,
        last_error: null,
        batch_id: 7,
      },
    },
  });
  let started = false;
  const { server, user } = open("reviewer", "OPEN", {
    "GET /batches/7/summary": () => ({ body: started ? running : neverMatched() }),
    "POST /batches/7/matching-runs": () => {
      started = true;
      return {
        status: 202,
        body: { id: 5, job_type: "MATCHING", status: "QUEUED", progress: 0 },
      };
    },
  });
  await user.click(await screen.findByRole("button", { name: "Run matching" }));
  await waitFor(() => expect(server.find("POST", "/batches/7/matching-runs")).toHaveLength(1));
  expect(await screen.findByRole("progressbar", { name: "Matching progress" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Run matching" })).toBeDisabled();
});

it("warns when results are out of date or the AI was not available", async () => {
  const base = makeSummary();
  const lastRun = base.matching.last_run!;
  open("viewer", "OPEN", {
    "GET /batches/7/summary": {
      body: makeSummary({
        matching: {
          ...base.matching,
          is_stale: true,
          last_run: { ...lastRun, stats: { ...lastRun.stats!, ai_available: false } },
        },
      }),
    },
  });
  expect(await screen.findByText(/Documents or settings have changed/)).toBeInTheDocument();
  expect(screen.getByText(/The AI model was not available/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Run matching" })).not.toBeInTheDocument();
});

it("asks again with the number before closing with open exceptions", async () => {
  const { server, user } = open("reviewer", "OPEN", {
    "GET /batches/7": { body: makeBatchDetail({ open_exceptions: 2 }) },
    "POST /batches/7/close": { body: makeBatch({ status: "CLOSED" }) },
  });
  await user.click(await screen.findByRole("button", { name: "Close batch" }));
  const dialog = within(screen.getByRole("dialog", { name: "Close this batch?" }));
  expect(dialog.getByText("2 exceptions are still open.")).toBeInTheDocument();
  await user.click(dialog.getByRole("button", { name: "Close anyway" }));
  await waitFor(() =>
    expect(server.find("POST", "/batches/7/close")[0]?.body).toEqual({
      acknowledge_open_exceptions: true,
    }),
  );
});

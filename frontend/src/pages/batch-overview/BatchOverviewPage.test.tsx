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

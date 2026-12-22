import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  makeBatchDetail,
  makeExceptionDetail,
  makeExceptionRow,
  makeSummary,
  makeUser,
  pageOf,
} from "../../test/server";

const rows = [
  makeExceptionRow(),
  makeExceptionRow({
    id: 34,
    exception_type: "MISSING_INVOICE",
    severity: "MEDIUM",
    message: "CARD PAYMENT ACME has no invoice.",
  }),
  makeExceptionRow({
    id: 35,
    exception_type: "MISSING_INVOICE",
    severity: "MEDIUM",
    message: "FABRIKAM has no invoice.",
  }),
];

const serve = (role: Role, change: Parameters<typeof fakeServer>[0] = {}) =>
  fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches": { body: pageOf([]) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/summary": { body: makeSummary() },
    "GET /batches/7/exceptions": { body: pageOf(rows) },
    ...change,
  });

const openList = (role: Role = "reviewer", change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = serve(role, change);
  return { server, ...renderApp("/batches/7/exceptions") };
};

it("groups open exceptions by priority", async () => {
  const { server } = openList();
  expect(await screen.findByRole("heading", { level: 1, name: "Exceptions" })).toBeVisible();
  const high = await screen.findByRole("region", { name: /High priority/ });
  const medium = screen.getByRole("region", { name: /Medium priority/ });
  expect(within(high).getAllByRole("checkbox")).toHaveLength(1);
  expect(within(medium).getAllByRole("checkbox")).toHaveLength(2);
  expect(server.find("GET", "/batches/7/exceptions")[0]?.query.getAll("status")).toEqual(["OPEN"]);
});

it("decides chosen exceptions together with one note", async () => {
  const { server, user } = openList("reviewer", {
    "POST /batches/7/exceptions/decide": { body: { decided: 2 } },
  });
  const medium = await screen.findByRole("region", { name: /Medium priority/ });
  for (const box of within(medium).getAllByRole("checkbox")) await user.click(box);
  expect(screen.getByText("2 chosen")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Approve" }));
  const dialog = screen.getByRole("dialog", { name: "Accept 2 exceptions as fine?" });
  await user.click(within(dialog).getByRole("button", { name: "Approve" }));
  expect(server.find("POST", "/batches/7/exceptions/decide")).toHaveLength(0);
  await user.type(within(dialog).getByRole("textbox", { name: "Note" }), "Card payments");
  await user.click(within(dialog).getByRole("button", { name: "Approve" }));
  await waitFor(() =>
    expect(server.find("POST", "/batches/7/exceptions/decide")[0]?.body).toEqual({
      ids: [34, 35],
      decision: "APPROVE",
      note: "Card payments",
    }),
  );
  expect(await screen.findByText("2 exceptions approved")).toBeInTheDocument();
});

it("chooses all open exceptions on the page", async () => {
  const { user } = openList();
  await user.click(await screen.findByRole("checkbox", { name: /Choose all 3 open exceptions/ }));
  expect(screen.getByText("3 chosen")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Clear choice" }));
  expect(screen.queryByText("3 chosen")).not.toBeInTheDocument();
});

it("shows a conflict when a chosen exception was decided by someone else", async () => {
  const { user } = openList("reviewer", {
    "POST /batches/7/exceptions/decide": failure(409, "STALE_STATE", "Exception 34 is not open."),
  });
  await user.click(await screen.findByRole("checkbox", { name: /Choose all 3/ }));
  await user.click(screen.getByRole("button", { name: "Reject" }));
  const dialog = screen.getByRole("dialog");
  await user.type(within(dialog).getByRole("textbox", { name: "Note" }), "Check");
  await user.click(within(dialog).getByRole("button", { name: "Reject" }));
  expect(await within(dialog).findByText(/Someone else may have decided first/)).toBeVisible();
});

it("lets viewers read but not choose", async () => {
  openList("viewer");
  await screen.findByRole("region", { name: /High priority/ });
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Check again" })).not.toBeInTheDocument();
});

const openOne = (role: Role = "reviewer", change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = serve(role, { "GET /exceptions/33": { body: makeExceptionDetail() }, ...change });
  return { server, ...renderApp("/exceptions/33") };
};

it("explains what Approve and Reject mean and shows the evidence side by side", async () => {
  openOne();
  expect(
    await screen.findByRole("heading", { level: 1, name: "Possible duplicate invoice" }),
  ).toBeVisible();
  expect(
    screen.getByText("Two invoices have the same supplier and the same invoice number."),
  ).toBeVisible();
  const table = screen.getByRole("table", { name: "The two invoices compared" });
  expect(within(table).getByRole("rowheader", { name: "Number" })).toBeInTheDocument();
  expect(within(table).getAllByText("Same").length).toBeGreaterThan(0);
});

it("rejects one exception with a note", async () => {
  const { server, user } = openOne("reviewer", {
    "POST /exceptions/33/reject": { body: makeExceptionDetail({ status: "REJECTED" }) },
  });
  await user.click(await screen.findByRole("button", { name: "Reject" }));
  const dialog = screen.getByRole("dialog", { name: "Confirm this as a problem?" });
  await user.type(within(dialog).getByRole("textbox", { name: "Note" }), "Paid twice");
  await user.click(within(dialog).getByRole("button", { name: "Reject" }));
  await waitFor(() =>
    expect(server.find("POST", "/exceptions/33/reject")[0]?.body).toEqual({ note: "Paid twice" }),
  );
});

it("moves keyboard focus to the outcome once a decision is stored", async () => {
  const rejected = makeExceptionDetail({
    status: "REJECTED",
    resolution_note: "Paid twice",
    resolved_by: { id: 1, display_name: "Ada Okafor" },
    resolved_at: "2026-02-03T10:00:00.000Z",
  });
  const { server, user } = openOne("reviewer", {
    "POST /exceptions/33/reject": () => {
      server.on("GET /exceptions/33", { body: rejected });
      return { body: rejected };
    },
  });
  await user.click(await screen.findByRole("button", { name: "Reject" }));
  const dialog = screen.getByRole("dialog", { name: "Confirm this as a problem?" });
  await user.type(within(dialog).getByRole("textbox", { name: "Note" }), "Paid twice");
  await user.click(within(dialog).getByRole("button", { name: "Reject" }));
  await waitFor(() => expect(screen.getByRole("region", { name: "Decision" })).toHaveFocus());
  expect(screen.queryByRole("region", { name: "Decide" })).not.toBeInTheDocument();
});

it("offers Reopen for a decided exception", async () => {
  const { server, user } = openOne("reviewer", {
    "GET /exceptions/33": {
      body: makeExceptionDetail({
        status: "APPROVED",
        resolution_note: "Two orders",
        resolved_by: { id: 1, display_name: "Ada Okafor" },
        resolved_at: "2026-02-03T10:00:00.000Z",
      }),
    },
    "POST /exceptions/33/reopen": { body: makeExceptionDetail() },
  });
  expect(await screen.findByText(/“Two orders”/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Reopen" }));
  const dialog = screen.getByRole("dialog", { name: "Reopen this exception?" });
  await user.type(within(dialog).getByRole("textbox", { name: "Note" }), "Look again");
  await user.click(within(dialog).getByRole("button", { name: "Reopen" }));
  await waitFor(() => expect(server.find("POST", "/exceptions/33/reopen")).toHaveLength(1));
});

it("hides decisions from viewers on the detail page", async () => {
  openOne("viewer");
  await screen.findByRole("heading", { level: 1, name: "Possible duplicate invoice" });
  expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
});

it("says plainly when an exception does not exist", async () => {
  openOne("reviewer", { "GET /exceptions/33": failure(404, "NOT_FOUND", "Not found.") });
  expect(
    await screen.findByRole("heading", { level: 1, name: "Exception not found" }),
  ).toBeVisible();
});

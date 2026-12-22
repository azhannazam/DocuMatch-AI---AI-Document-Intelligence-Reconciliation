import { screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  gate,
  makeBatchDetail,
  makeCandidate,
  makeInvoiceRow,
  makeMatch,
  makeSummary,
  makeUser,
  pageOf,
} from "../../test/server";

const open = (role: Role = "reviewer", change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches": { body: pageOf([]) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/summary": { body: makeSummary() },
    "GET /batches/7/invoices": { body: pageOf([makeInvoiceRow()]) },
    "GET /batches/7/transactions": { body: pageOf([]) },
    "GET /batches/7/receipts": { body: pageOf([]) },
    "GET /batches/7/candidates": { body: [makeCandidate()] },
    ...change,
  });
  return { server, ...renderApp("/batches/7/match/new?invoice=11") };
};

const usePayment = /^Use payment TRF NORTHWIND INV-1/;

it("starts from the invoice in the link and lists ranked payments with reasons", async () => {
  const { server } = open();
  expect(await screen.findByRole("heading", { level: 1, name: "Match by hand" })).toBeVisible();
  expect(await screen.findByRole("checkbox", { name: usePayment })).toBeInTheDocument();
  expect(server.find("GET", "/batches/7/candidates")[0]?.query.get("invoice_id")).toBe("11");
  expect(screen.getByRole("button", { name: "Create match" })).toBeDisabled();
});

it("creates a match with explicit allocations and opens it", async () => {
  const { server, user } = open("reviewer", {
    "POST /batches/7/matches": { status: 201, body: makeMatch({ id: 901, origin: "MANUAL" }) },
    "GET /batches/7/matches": { body: pageOf([]) },
    "GET /matches/901": { body: makeMatch({ id: 901, status: "APPROVED" }) },
  });
  await user.click(await screen.findByRole("checkbox", { name: usePayment }));
  await user.click(screen.getByRole("button", { name: "Create match" }));
  await waitFor(() => expect(server.find("POST", "/batches/7/matches")).toHaveLength(1));
  expect(server.find("POST", "/batches/7/matches")[0]?.body).toEqual({
    invoice_ids: [11],
    bank_transaction_ids: [505],
    receipt_ids: [],
    allocations: [{ invoice_id: 11, bank_transaction_id: 505, amount_minor: 108000 }],
  });
  expect(await screen.findByRole("heading", { level: 1, name: "Reconciliation" })).toBeVisible();
});

it("explains an amount above what is left", async () => {
  const { user } = open();
  await user.click(await screen.findByRole("checkbox", { name: usePayment }));
  const amount = screen.getByRole("textbox", { name: "Amount to match" });
  await user.clear(amount);
  await user.type(amount, "2000");
  expect(await screen.findByText(/Only 1,?080\.00 is left of this payment\./)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Create match" })).toBeDisabled();
});

it("asks for a justification at once when the pair breaks a rule", async () => {
  const { server, user } = open("reviewer", {
    "GET /batches/7/candidates": {
      body: [
        makeCandidate({
          checks: [gate("DATE_WINDOW", false, "95 days after the invoice date")],
          all_gates_passed: false,
        }),
      ],
    },
  });
  await user.click(await screen.findByRole("checkbox", { name: usePayment }));
  const box = screen.getByRole("textbox", { name: "Justification" });
  await user.click(screen.getByRole("button", { name: "Create match" }));
  expect(box).toHaveFocus();
  expect(server.find("POST", "/batches/7/matches")).toHaveLength(0);
});

it("turns a 422 answer into a justification and sends it", async () => {
  let calls = 0;
  const { server, user } = open("reviewer", {
    "POST /batches/7/matches": () =>
      ++calls === 1
        ? failure(422, "RULE_VIOLATION_REQUIRES_JUSTIFICATION", "Justify.", {
            details: [{ field: "AMOUNT_EQUAL", issue: "1080.00 ≠ 1077.50" }],
          })
        : { status: 201, body: makeMatch({ id: 901 }) },
    "GET /batches/7/matches": { body: pageOf([]) },
    "GET /matches/901": { body: makeMatch({ id: 901 }) },
  });
  await user.click(await screen.findByRole("checkbox", { name: usePayment }));
  await user.click(screen.getByRole("button", { name: "Create match" }));
  const box = await screen.findByRole("textbox", { name: "Justification" });
  await waitFor(() => expect(box).toHaveFocus());
  await user.type(box, "Bank fee");
  await user.click(screen.getByRole("button", { name: "Create match" }));
  await waitFor(() => expect(server.find("POST", "/batches/7/matches")).toHaveLength(2));
  expect(server.find("POST", "/batches/7/matches")[1]?.body).toMatchObject({
    justification: "Bank fee",
  });
});

it("explains an over-allocation refused by the server", async () => {
  const { user } = open("reviewer", {
    "POST /batches/7/matches": failure(409, "OVER_ALLOCATION", "Too much."),
  });
  await user.click(await screen.findByRole("checkbox", { name: usePayment }));
  await user.click(screen.getByRole("button", { name: "Create match" }));
  expect(await screen.findByText(/Less is left on the invoice or payment/)).toBeVisible();
});

it("tells viewers they cannot match", async () => {
  open("viewer");
  expect(await screen.findByText("Only reviewers and admins can match by hand.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Create match" })).not.toBeInTheDocument();
});

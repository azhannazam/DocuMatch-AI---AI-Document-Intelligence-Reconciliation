import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import { fakeServer, makeBatchDetail, makeTransaction, makeUser, pageOf } from "../../test/server";

const open = (path = "") => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser("viewer") },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/invoices": {
      body: pageOf([
        {
          id: 1,
          document_id: 101,
          filename: "inv-001.pdf",
          document_status: "NEEDS_REVIEW",
          invoice_number: null,
          supplier_name: "Northwind",
          invoice_date: "2026-01-20",
          due_date: null,
          currency: "EUR",
          total_minor: 123456789,
          total: "1234567.89",
        },
      ]),
    },
    "GET /batches/7/receipts": { body: pageOf([]) },
    "GET /batches/7/transactions": {
      body: pageOf([{ ...makeTransaction(), filename: "bank.pdf" }]),
    },
  });
  return { server, ...renderApp(`/batches/7/data${path}`) };
};

it("lists invoices with a link to their review, also without a number", async () => {
  open();
  const row = within(await screen.findByRole("row", { name: /Northwind/ }));
  expect(row.getByRole("link", { name: "No number" })).toHaveAttribute("href", "/documents/101");
  expect(row.getByText("1,234,567.89")).toBeInTheDocument();
});

it("moves between tabs with the arrow keys and says when one is empty", async () => {
  const { user, address } = open();
  await user.click(await screen.findByRole("tab", { name: "Invoices" }));
  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("tab", { name: "Receipts" })).toHaveFocus();
  expect(address()).toBe("/batches/7/data?tab=receipts");
  expect(await screen.findByText("No receipts yet")).toBeInTheDocument();
});

it("filters transactions on the server and keeps the tab when filters are cleared", async () => {
  const { server, user, address } = open("?tab=transactions&page=2");
  const row = within(await screen.findByRole("row", { name: /Northwind/ }));
  expect(row.getByText("Debit")).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("Type"), "CREDIT");
  await waitFor(() => {
    const query = server.find("GET", "/batches/7/transactions").at(-1)?.query;
    expect(query?.get("direction")).toBe("CREDIT");
    expect(query?.get("page")).toBe("1");
  });
  await user.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(address()).toBe("/batches/7/data?tab=transactions");
});

import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import {
  fakeServer,
  makeBatchDetail,
  makeInvoiceRow,
  makeTransactionRow,
  makeUser,
  pageOf,
} from "../../test/server";

const open = (path = "") => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser("viewer") },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/invoices": {
      body: pageOf([
        makeInvoiceRow({
          id: 1,
          document_status: "NEEDS_REVIEW",
          invoice_number: null,
          supplier_name: "Northwind",
          total_minor: 123456789,
          total: "1234567.89",
          reconciliation_status: "PARTIALLY_MATCHED",
          confidence: 0.55,
        }),
      ]),
    },
    "GET /batches/7/receipts": { body: pageOf([]) },
    "GET /batches/7/transactions": {
      body: pageOf([makeTransactionRow({ description: "Northwind", twin_of: 9 })]),
    },
  });
  return { server, ...renderApp(`/batches/7/data${path}`) };
};

it("lists invoices with a link to their review, also without a number", async () => {
  open();
  const row = within(await screen.findByRole("row", { name: /Northwind/ }));
  expect(row.getByRole("link", { name: "No number" })).toHaveAttribute("href", "/documents/101");
  expect(row.getByText("1,234,567.89")).toBeInTheDocument();
  expect(row.getByText("Partly paid")).toBeInTheDocument();
  expect(row.getByText("Needs review")).toBeInTheDocument();
  // The number is always there; the colour only repeats it.
  expect(row.getByText("55%")).toHaveTextContent("Confidence: 55%, low");
});

it("does not break short invoice numbers and file names at a hyphen or slash", async () => {
  fakeServer({
    "GET /auth/me": { body: makeUser("viewer") },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/invoices": {
      body: pageOf([
        makeInvoiceRow({ invoice_number: "INV-2026-0056", filename: "invoice-20.pdf" }),
        makeInvoiceRow({ id: 12, filename: "northwind-supplies-invoice-march-2026.pdf" }),
      ]),
    },
  });
  renderApp("/batches/7/data");
  expect(await screen.findByRole("link", { name: "INV-2026-0056" })).toHaveClass(
    "md:whitespace-nowrap",
  );
  expect(screen.getByText("invoice-20.pdf")).toHaveClass("md:whitespace-nowrap");
  // A long name may wrap, or it would push the table wider than the screen.
  expect(screen.getByText("northwind-supplies-invoice-march-2026.pdf")).not.toHaveClass(
    "md:whitespace-nowrap",
  );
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
    expect(query?.get("include_twins")).toBe("true");
  });
  expect(screen.getAllByText(/counted once/)[0]).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(address()).toBe("/batches/7/data?tab=transactions");
});

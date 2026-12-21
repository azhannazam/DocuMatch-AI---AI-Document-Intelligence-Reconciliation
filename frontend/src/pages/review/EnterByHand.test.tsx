import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { DocStatus, DocumentDetail, Role, Transaction } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  makeBatchDetail,
  makeDetail,
  makeDocument,
  makeField,
  makeTransaction,
  makeUser,
  pageOf,
} from "../../test/server";
import { setViewport } from "../../test/viewport";

type Handlers = Parameters<typeof fakeServer>[0];

const open = async (detail: Partial<DocumentDetail>, role: Role, handlers: Handlers = {}) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/documents": { body: pageOf([makeDocument()]) },
    "GET /documents/101": { body: makeDetail(detail) },
    ...handlers,
  });
  const view = renderApp("/documents/101");
  await screen.findByRole("heading", { level: 1, name: "inv-001.pdf" });
  return { server, ...view };
};

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const inDialog = () => within(screen.getByRole("dialog"));
const stale = failure(409, "INVALID_STATE_TRANSITION", "Someone else changed this document.");

const noData: Partial<DocumentDetail> = { fields: [], line_items: [], extraction: null };
const failed: Partial<DocumentDetail> = {
  ...noData,
  status: "FAILED",
  error_code: "SCHEMA_ERROR",
  error_message: "No usable answer.",
};
const waiting: Partial<DocumentDetail> = {
  ...noData,
  status: "QUEUED",
  job: {
    id: 1,
    status: "QUEUED",
    progress: 0,
    run_after: new Date(Date.now() + 60_000).toISOString(),
    attempts: 1,
    last_error: "Ollama does not answer.",
  },
};
const csv = { mime_type: "text/csv", pages: [] };
const statement = (change: Partial<DocumentDetail> = {}): Partial<DocumentDetail> => ({
  ...noData,
  doc_type: "BANK_STATEMENT",
  status: "NEEDS_REVIEW",
  transaction_count: 0,
  ...change,
});

describe("entering the data by hand", () => {
  const states: [string, Partial<DocumentDetail>][] = [
    ["failed", failed],
    ["waiting after a failed attempt", waiting],
    ["of an unknown type", { ...noData, doc_type: "UNKNOWN" }],
    ["without a column mapping", { ...noData, ...csv, status: "MAPPING_REQUIRED" }],
  ];

  it.each(states)("is offered for a document that is %s", async (_name, detail) => {
    await open(detail, "reviewer");
    expect(button("Enter the data by hand")).toBeEnabled();
  });

  it.each(states)("is not offered to viewers when it is %s", async (_name, detail) => {
    await open(detail, "viewer");
    expect(screen.queryByRole("button", { name: /by hand/ })).not.toBeInTheDocument();
  });

  it("is not offered in a closed batch, or while the document is processed", async () => {
    const closed = { ...makeDetail().batch, status: "CLOSED" as const };
    const { unmount } = await open({ ...failed, batch: closed }, "admin");
    expect(screen.queryByRole("button", { name: /by hand/ })).not.toBeInTheDocument();
    unmount();
    await open({ ...noData, status: "EXTRACTING" }, "admin");
    expect(screen.queryByRole("button", { name: /by hand/ })).not.toBeInTheDocument();
  });

  it.each([
    ["SCHEMA_ERROR", "Process again"],
    ["CORRUPT_FILE", "Enter the data by hand"],
  ])("after %s the main action is: %s", async (error_code, main) => {
    await open({ ...failed, error_code }, "reviewer");
    for (const name of ["Process again", "Enter the data by hand"]) {
      expect(button(name).classList.contains("bg-accent")).toBe(name === main);
    }
  });

  it("opens an empty form beside the page and focuses the first field", async () => {
    const { server, user } = await open({ ...failed, doc_type: "INVOICE" }, "reviewer", {
      "POST /documents/101/manual": {
        body: makeDetail({
          ...noData,
          version: 4,
          fields: [makeField("invoice_number", null), makeField("due_date", null)],
        }),
      },
    });
    await user.click(button("Enter the data by hand"));
    expect(inDialog().getByLabelText("Document type")).toHaveValue("INVOICE");
    await user.click(inDialog().getByRole("button", { name: "Start entering" }));
    await waitFor(() => expect(screen.getByLabelText("Invoice number")).toHaveFocus());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(server.find("POST", "/documents/101/manual")[0]?.body).toEqual({
      version: 3,
      doc_type: "INVOICE",
    });
    expect(screen.getByRole("img", { name: /Page 1/ })).toBeInTheDocument();
    // Nothing on the page may suggest that the AI read something.
    await user.type(screen.getByLabelText("Invoice number"), "X");
    expect(screen.queryByText(/AI found no value|read by AI|Not found/)).not.toBeInTheDocument();
    expect(button("Mark verified")).toBeDisabled();
  });

  it("shows the photo itself when there is no page image", async () => {
    await open(
      { ...noData, mime_type: "image/jpeg", pages: [], fields: [makeField("total", null)] },
      "reviewer",
    );
    expect(screen.getByRole("img", { name: /Original of/ })).toHaveAttribute(
      "src",
      "/api/v1/documents/101/file",
    );
  });

  it("offers a spreadsheet only as a list of transactions, then takes rows", async () => {
    const { user } = await open(
      { ...noData, ...csv, status: "MAPPING_REQUIRED", doc_type: "TRANSACTION_LISTING" },
      "reviewer",
      {
        "POST /documents/101/manual": {
          body: makeDetail(statement({ ...csv, version: 4, doc_type: "TRANSACTION_LISTING" })),
        },
        "GET /documents/101/transactions": { body: pageOf([]) },
      },
    );
    await user.click(button("Enter the data by hand"));
    const select = inDialog().getByLabelText("Document type");
    expect(select).toHaveValue("TRANSACTION_LISTING");
    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Bank statement", "Transaction listing"]);
    await user.click(inDialog().getByRole("button", { name: "Start entering" }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "0 transactions" })).toHaveFocus(),
    );
    expect(await screen.findByRole("button", { name: "Add transaction" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download the file" })).toBeInTheDocument();
  });

  it("asks for an unknown type, and takes the one already chosen", async () => {
    const { server, user } = await open({ ...noData, doc_type: "UNKNOWN" }, "admin");
    await user.click(button("Enter the data by hand"));
    await user.click(inDialog().getByRole("button", { name: "Start entering" }));
    expect(inDialog().getByLabelText("Document type")).toHaveAccessibleDescription(
      "Choose a type.",
    );
    expect(server.find("POST", "/documents/101/manual")).toHaveLength(0);
    await user.click(inDialog().getByRole("button", { name: "Cancel" }));
    await user.selectOptions(screen.getByLabelText("Document type"), "Receipt");
    await user.click(button("Enter the data by hand"));
    expect(inDialog().getByLabelText("Document type")).toHaveValue("RECEIPT");
  });

  it("explains a refusal and can be sent again with the new version", async () => {
    const { server, user } = await open(failed, "reviewer", {
      "POST /documents/101/manual": stale,
    });
    await user.click(button("Enter the data by hand"));
    server.on("GET /documents/101", { body: makeDetail({ ...failed, version: 5 }) });
    await user.click(inDialog().getByRole("button", { name: "Start entering" }));
    expect(await inDialog().findByRole("alert")).toHaveTextContent("Someone else changed");
    await waitFor(() => expect(server.find("GET", "/documents/101")).toHaveLength(2));
    server.on(
      "POST /documents/101/manual",
      failure(400, "VALIDATION_ERROR", "Not possible.", {
        details: [{ field: "doc_type", issue: "is not possible for a spreadsheet" }],
      }),
    );
    await user.click(inDialog().getByRole("button", { name: "Start entering" }));
    await waitFor(() =>
      expect(inDialog().getByLabelText("Document type")).toHaveAccessibleDescription(
        "Is not possible for a spreadsheet.",
      ),
    );
    expect(server.find("POST", "/documents/101/manual")[1]?.body).toMatchObject({ version: 5 });
  });
});

describe("rows of a statement", () => {
  const openRows = (
    rows: Transaction[],
    {
      role = "reviewer",
      handlers = {},
      ...change
    }: Partial<DocumentDetail> & {
      role?: Role;
      handlers?: Handlers;
    } = {},
  ) =>
    open(statement({ transaction_count: rows.length, ...change }), role, {
      "GET /documents/101/transactions": { body: pageOf(rows) },
      ...handlers,
    });
  const patches = (server: ReturnType<typeof fakeServer>) =>
    server.find("PATCH", "/documents/101/fields").map((call) => call.body);
  const saved = { body: makeDetail(statement({ version: 4, transaction_count: 1 })) };

  const fill = async (user: Awaited<ReturnType<typeof open>>["user"]) => {
    await user.type(inDialog().getByLabelText("Date"), "2026-01-22");
    await user.type(inDialog().getByLabelText("Description"), "Rent");
    await user.selectOptions(inDialog().getByLabelText("Type"), "DEBIT");
    await user.type(inDialog().getByLabelText("Amount (EUR)"), "900.00");
  };

  it("adds the first transaction of an empty statement", async () => {
    const { server, user } = await openRows([], {
      handlers: { "PATCH /documents/101/fields": saved },
    });
    await user.click(await screen.findByRole("button", { name: "Add transaction" }));
    await user.click(inDialog().getByRole("button", { name: "Save transaction" }));
    expect(inDialog().getByLabelText("Type")).toHaveAccessibleDescription(
      "Choose debit or credit.",
    );
    await waitFor(() => expect(inDialog().getByLabelText("Date")).toHaveFocus());
    await fill(user);
    await user.type(inDialog().getByLabelText("Balance (EUR)"), "-12.50");
    server.on("GET /documents/101/transactions", { body: pageOf([makeTransaction()]) });
    await user.click(inDialog().getByRole("button", { name: "Save transaction" }));
    expect(await screen.findByText("Transaction added")).toBeInTheDocument();
    expect(patches(server)).toEqual([
      {
        version: 3,
        new_transactions: [
          {
            txn_date: "2026-01-22",
            description: "Rent",
            direction: "DEBIT",
            amount: "900.00",
            balance: "-12.50",
          },
        ],
      },
    ]);
    // Ready for the next one.
    expect(button("Add transaction")).toHaveFocus();
    expect(await screen.findByRole("row", { name: /Northwind/ })).toBeInTheDocument();
  });

  it("adds a row above another, and puts the server's problem at its input", async () => {
    const refusal = failure(400, "VALIDATION_ERROR", "Some fields are not valid.", {
      details: [{ field: "new_transactions.0.amount", issue: "must be more than zero" }],
    });
    const { server, user } = await openRows([makeTransaction({ id: 55 })], {
      handlers: { "PATCH /documents/101/fields": refusal },
    });
    await user.click(
      await screen.findByRole("button", { name: "Add a row above Northwind, line 1" }),
    );
    expect(screen.getByRole("dialog", { name: "Add a row above line 1" })).toBeInTheDocument();
    await fill(user);
    await user.click(inDialog().getByRole("button", { name: "Save transaction" }));
    const amount = inDialog().getByLabelText("Amount (EUR)");
    await waitFor(() => expect(amount).toHaveAccessibleDescription("Must be more than zero."));
    await waitFor(() => expect(amount).toHaveFocus());
    expect(amount).toHaveValue("900.00");
    expect(patches(server)[0]).toMatchObject({ new_transactions: [{ before_id: 55 }] });
  });

  it("keeps a new row after a conflict", async () => {
    const { server, user } = await openRows([], {
      handlers: { "PATCH /documents/101/fields": stale },
    });
    await user.click(await screen.findByRole("button", { name: "Add transaction" }));
    await fill(user);
    server.on("GET /documents/101", { body: makeDetail(statement({ version: 8 })) });
    await user.click(inDialog().getByRole("button", { name: "Save transaction" }));
    await user.click(
      await inDialog().findByRole("button", { name: "Load the latest and keep my values" }),
    );
    expect(inDialog().getByLabelText("Description")).toHaveValue("Rent");
    server.on("PATCH /documents/101/fields", saved);
    await user.click(inDialog().getByRole("button", { name: "Save transaction" }));
    await screen.findByText("Transaction added");
    expect(patches(server)[1]).toMatchObject({ version: 8 });
  });

  it("edits the value date and the balance", async () => {
    const row = makeTransaction({ value_date: "2026-01-21", balance: "50.00" });
    const { server, user } = await openRows([row], {
      handlers: {
        "PATCH /documents/101/fields": failure(400, "VALIDATION_ERROR", "Some are not valid.", {
          details: [{ field: "transactions.1.value_date", issue: "must be a date" }],
        }),
      },
    });
    await user.click(await screen.findByRole("button", { name: "Edit Northwind, line 1" }));
    const balance = inDialog().getByLabelText("Balance (EUR)");
    await user.clear(balance);
    await user.type(balance, "-5.0.0");
    await user.click(inDialog().getByRole("button", { name: "Save corrections" }));
    expect(balance).toBeInvalid();
    await user.clear(balance);
    await user.type(balance, "-5.00");
    await user.clear(inDialog().getByLabelText("Value date"));
    await user.click(inDialog().getByRole("button", { name: "Save corrections" }));
    await waitFor(() => expect(inDialog().getByLabelText("Value date")).toBeInvalid());
    expect(patches(server)).toEqual([
      { version: 3, transactions: [{ id: 1, value_date: null, balance: "-5.00" }] },
    ]);
  });

  it("deletes a row only after a confirmation", async () => {
    const { server, user } = await openRows([makeTransaction()], {
      handlers: { "PATCH /documents/101/fields": saved },
    });
    const name = "Delete Northwind, line 1";
    await user.click(await screen.findByRole("button", { name }));
    await user.click(inDialog().getByRole("button", { name: "Cancel" }));
    expect(button(name)).toHaveFocus();
    expect(patches(server)).toHaveLength(0);
    await user.click(button(name));
    await user.click(inDialog().getByRole("button", { name: "Delete transaction" }));
    await screen.findByText("Transaction deleted");
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: /transaction$/ })).toHaveFocus(),
    );
    expect(patches(server)).toEqual([{ version: 3, deleted_transactions: [1] }]);
  });

  it("shows the last page when a row is added, and steps back when it disappears", async () => {
    const pages = {
      "GET /documents/101/transactions": ({ query }: { query: URLSearchParams }) => {
        const page = Number(query.get("page"));
        const row = makeTransaction({ id: page, description: `Row of page ${page}` });
        return { body: pageOf([row], 26, page) };
      },
    };
    const { user } = await openRows([], {
      transaction_count: 25,
      handlers: {
        ...pages,
        "PATCH /documents/101/fields": ({ body }) => ({
          body: makeDetail(
            statement({
              version: 4,
              transaction_count: "new_transactions" in (body as object) ? 26 : 25,
            }),
          ),
        }),
      },
    });
    await screen.findByText("Row of page 1");
    await user.click(button("Add transaction"));
    await fill(user);
    await user.click(inDialog().getByRole("button", { name: "Save transaction" }));
    await user.click(await screen.findByRole("button", { name: /^Delete Row of page 2/ }));
    await user.click(inDialog().getByRole("button", { name: "Delete transaction" }));
    expect(await screen.findByText("Row of page 1")).toBeInTheDocument();
  });

  it.each<[string, Role, DocumentDetail["batch"]["status"]]>([
    ["for viewers", "viewer", "OPEN"],
    ["in a closed batch", "admin", "CLOSED"],
  ])("cannot be changed %s", async (_name, role, status) => {
    await openRows([makeTransaction()], { role, batch: { ...makeDetail().batch, status } });
    await screen.findByRole("row", { name: /Northwind/ });
    expect(screen.queryByRole("button", { name: /^(Add|Edit|Delete)/ })).not.toBeInTheDocument();
  });

  it("says why an empty statement cannot be verified, until a row is added", async () => {
    const { user } = await openRows([], {
      handlers: {
        "POST /documents/101/verify": failure(400, "VALIDATION_ERROR", "Not complete.", {
          details: [{ field: "transactions", issue: "add at least one transaction" }],
        }),
        "PATCH /documents/101/fields": saved,
      },
    });
    await user.click(button("Mark verified"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Not complete. Add at least one transaction.",
    );
    await user.click(button("Add transaction"));
    await fill(user);
    await user.click(inDialog().getByRole("button", { name: "Save transaction" }));
    await screen.findByText("Transaction added");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([1440, 390])("marks another currency than the batch's at %i px", async (width) => {
    setViewport(width);
    await openRows([
      makeTransaction(),
      makeTransaction({ id: 2, line_no: 2, description: "Hotel", currency: "USD" }),
    ]);
    // On a phone, the rows are on the tab that is open first.
    expect(await screen.findByText("Hotel")).toBeInTheDocument();
    expect(screen.getAllByText("USD")).toHaveLength(1);
    expect(screen.getByText(/Amounts in EUR, unless marked otherwise/)).toBeInTheDocument();
  });

  it("does not claim that the AI made rows that were entered by hand", async () => {
    // The failed attempt to read the file is still on record.
    await openRows([makeTransaction()], { extraction: makeDetail().extraction });
    expect(screen.queryByText(/AI model put these rows/)).not.toBeInTheDocument();
  });
});

describe("a value that the app took from the page instead of the AI's", () => {
  const replaced = makeField("total", "1080.00", {
    ai_value: "1808.00",
    issue: "The AI read 1808.00, but the page says 1080.00.",
  });

  it("shows both, and that nobody corrected it", async () => {
    const { user } = await open({ fields: [replaced] }, "reviewer");
    expect(screen.getByLabelText("Total")).toHaveValue("1080.00");
    expect(screen.getByLabelText("Total")).toHaveAccessibleDescription(
      /From the page.*the page says 1080\.00.*AI read: 1,808\.00/,
    );
    expect(screen.queryByText("Corrected")).not.toBeInTheDocument();
    await user.click(button("Use AI value for Total"));
    expect(screen.getByLabelText("Total")).toHaveValue("1808.00");
  });

  it.each<[DocStatus, Role]>([
    ["VERIFIED", "reviewer"],
    ["NEEDS_REVIEW", "viewer"],
  ])("keeps the AI's answer in sight when %s, for a %s", async (status, role) => {
    await open({ status, fields: [replaced] }, role);
    expect(screen.getByText("AI read: 1,808.00")).toBeInTheDocument();
  });
});

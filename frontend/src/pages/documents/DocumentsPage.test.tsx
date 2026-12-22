import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { BatchDetail, Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import { fakeServer, makeBatchDetail, makeDocument, makeUser, pageOf } from "../../test/server";

const documents = [
  makeDocument(),
  makeDocument({
    id: 102,
    original_filename: "bank.csv",
    mime_type: "text/csv",
    doc_type: "BANK_STATEMENT",
    page_count: null,
  }),
];

const open = (role: Role = "reviewer", batch: Partial<BatchDetail> = {}, path = "") => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches/7": {
      body: makeBatchDetail({
        documents: {
          total: 2,
          by_type: { INVOICE: 1, BANK_STATEMENT: 1 },
          by_status: { UPLOADED: 2 },
        },
        ...batch,
      }),
    },
    "GET /batches/7/documents": { body: pageOf(documents) },
    "DELETE /documents/101": { status: 204 },
  });
  return { server, ...renderApp(`/batches/7/documents${path}`) };
};

it("opens PDFs in a new tab and only downloads spreadsheets", async () => {
  open();
  const pdf = within(await screen.findByRole("row", { name: /inv-001/ }));
  expect(pdf.getByRole("link", { name: "Open inv-001.pdf" })).toHaveAttribute(
    "href",
    "/api/v1/documents/101/file",
  );
  const csv = within(screen.getByRole("row", { name: /bank\.csv/ }));
  expect(csv.queryByRole("link", { name: "Open bank.csv" })).not.toBeInTheDocument();
  expect(csv.getByRole("link", { name: "Download bank.csv" })).toHaveAttribute(
    "href",
    "/api/v1/documents/102/file?download=1",
  );
});

it("keeps the file name and the uploader's name each on one line in the table", async () => {
  open();
  const row = within(await screen.findByRole("row", { name: /inv-001/ }));
  expect(row.getByRole("link", { name: "inv-001.pdf" })).toHaveClass("md:whitespace-nowrap");
  expect(row.getByText("by Ada Okafor")).toHaveClass("md:whitespace-nowrap");
});

it("applies filters from the address and offers only what the batch contains", async () => {
  const { server } = open("reviewer", {}, "?doc_type=INVOICE&status=NONSENSE");
  const type = await screen.findByLabelText("Type");
  expect(type).toHaveValue("INVOICE");
  expect(
    within(type)
      .getAllByRole("option")
      .map((option) => option.textContent),
  ).toEqual(["All", "Invoice (1)", "Bank statement (1)"]);
  const query = server.find("GET", "/batches/7/documents")[0]?.query;
  expect(query?.get("doc_type")).toBe("INVOICE");
  expect(query?.has("status")).toBe(false);
});

it("deletes a file after confirmation", async () => {
  const { server, user } = open();
  await user.click(await screen.findByRole("button", { name: "Delete inv-001.pdf" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText("inv-001.pdf")).toBeInTheDocument();
  expect(server.find("DELETE", "/documents/101")).toHaveLength(0);
  await user.click(dialog.getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(server.find("DELETE", "/documents/101")).toHaveLength(1);
});

it.each<[string, Role, Partial<BatchDetail>]>([
  ["for viewers", "viewer", {}],
  ["in a closed batch", "admin", { status: "CLOSED" }],
])("hides changes %s", async (_name, role, batch) => {
  open(role, batch);
  await screen.findByRole("row", { name: /inv-001/ });
  expect(screen.queryByRole("button", { name: /Delete/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Upload documents" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Download inv-001.pdf" })).toBeInTheDocument();
});

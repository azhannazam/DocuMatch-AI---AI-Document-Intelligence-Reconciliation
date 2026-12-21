import { screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  makeBatchDetail,
  makeDetail,
  makeUser,
  pageOf,
} from "../../test/server";

const listing = makeDetail({
  doc_type: "TRANSACTION_LISTING",
  status: "MAPPING_REQUIRED",
  original_filename: "bank.csv",
  mime_type: "text/csv",
  fields: [],
  line_items: [],
  pages: [],
});
const mapping = {
  sheets: ["bank"],
  sheet: "bank",
  header_row: 1,
  headers: ["Booked", "Details", "Sum"],
  preview: [{ row: 2, cells: ["03/04/2026", "Northwind", "-10.00"] }],
  columns: { txn_date: "Booked", description: "Details" },
  date_format: null,
  amount_style: "SIGNED",
  negative_is_debit: true,
  unclear: ["Day and month cannot be told apart."],
  profile_name: null,
};

const open = async (role: Role = "reviewer", change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/documents": { body: pageOf([]) },
    "GET /documents/101": { body: listing },
    "GET /documents/101/mapping": { body: mapping },
    "GET /documents/101/transactions": { body: pageOf([]) },
    ...change,
  });
  const view = renderApp("/documents/101/mapping");
  await screen.findByRole("heading", { level: 1, name: "Match columns" });
  await screen.findByText("Day and month cannot be told apart.");
  return { server, ...view };
};

it("asks for what is missing, then imports the rows", async () => {
  const imported = {
    ...listing,
    version: 4,
    status: "EXTRACTED",
    transaction_count: 1,
    import_report: { imported: 1, skipped: [] },
  };
  const { server, user, address } = await open("reviewer", {
    "PUT /documents/101/mapping": { body: imported },
  });
  await user.click(screen.getByRole("button", { name: "Import rows" }));
  expect(screen.getByText("Choose how dates are written.")).toBeInTheDocument();
  expect(screen.getByText("Choose a column.")).toBeInTheDocument();
  expect(server.find("PUT", "/documents/101/mapping")).toHaveLength(0);

  await user.selectOptions(screen.getByLabelText("Date format"), "%d/%m/%Y");
  expect(screen.getByText(/is read as 3 Apr 2026/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("Amount"), "Sum");
  await user.click(screen.getByRole("checkbox", { name: /Save as profile/ }));
  await user.type(screen.getByLabelText("Profile name"), "My bank");
  await user.click(screen.getByRole("button", { name: "Import rows" }));

  await waitFor(() => expect(address()).toBe("/documents/101"));
  expect(server.find("PUT", "/documents/101/mapping")[0]?.body).toEqual({
    version: 3,
    sheet: "bank",
    columns: { txn_date: "Booked", description: "Details", amount: "Sum" },
    date_format: "%d/%m/%Y",
    amount_style: "SIGNED",
    negative_is_debit: true,
    save_as_profile: "My bank",
  });
});

it("puts the server's problem beside the choice it is about", async () => {
  const { user } = await open("reviewer", {
    "PUT /documents/101/mapping": failure(400, "VALIDATION_ERROR", "Some fields are not valid.", {
      details: [{ field: "save_as_profile", issue: "a profile with this name already exists" }],
    }),
  });
  await user.selectOptions(screen.getByLabelText("Date format"), "%d/%m/%Y");
  await user.selectOptions(screen.getByLabelText("Amount"), "Sum");
  await user.click(screen.getByRole("checkbox", { name: /Save as profile/ }));
  await user.type(screen.getByLabelText("Profile name"), "My bank");
  await user.click(screen.getByRole("button", { name: "Import rows" }));
  expect(await screen.findByText("A profile with this name already exists.")).toBeInTheDocument();
  expect(screen.getByLabelText("Profile name")).toHaveAttribute("aria-invalid", "true");
});

it("only shows the file to viewers", async () => {
  await open("viewer");
  expect(screen.getByLabelText("Date format")).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Import rows" })).not.toBeInTheDocument();
});

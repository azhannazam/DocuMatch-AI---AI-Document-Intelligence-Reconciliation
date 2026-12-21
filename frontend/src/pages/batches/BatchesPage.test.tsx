import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  makeBatch,
  makeBatchDetail,
  makeUser,
  pageOf,
} from "../../test/server";

const open = (change: Parameters<typeof fakeServer>[0] = {}, path = "/batches") => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser() },
    "GET /batches": { body: pageOf([makeBatch({ document_count: 12 })]) },
    ...change,
  });
  return { server, ...renderApp(path) };
};

it("lists batches with their status, period and document count", async () => {
  open();
  const row = await screen.findByRole("row", { name: /January invoices/ });
  for (const text of ["Open", "12", "EUR", "1 Jan 2026 – 31 Jan 2026"]) {
    expect(within(row).getByText(text)).toBeInTheDocument();
  }
});

it("filters on the server and keeps the filters in the address", async () => {
  const { server, user, address } = open({}, "/batches?page=3");
  await screen.findByRole("row", { name: /January/ });
  await user.selectOptions(screen.getByLabelText("Status"), "CLOSED");
  await user.type(screen.getByLabelText("Search by name"), "jan");

  await waitFor(() => expect(address()).toBe("/batches?status=CLOSED&q=jan"));
  await waitFor(() => {
    const query = server.find("GET", "/batches").at(-1)?.query;
    expect(Object.fromEntries(query ?? [])).toEqual({
      page: "1",
      page_size: "25",
      status: "CLOSED",
      q: "jan",
    });
  });
});

it("moves between pages", async () => {
  const { server, user } = open({
    "GET /batches": ({ query }) => ({
      body: pageOf([makeBatch({ name: `Page ${query.get("page")}` })], 30),
    }),
  });
  await user.click(await screen.findByRole("button", { name: "Next" }));
  expect(await screen.findByRole("link", { name: "Page 2" })).toBeInTheDocument();
  expect(screen.getByText("26–30 of 30")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  expect(server.find("GET", "/batches")).toHaveLength(2);
});

it("shows a load error and tries again", async () => {
  const { server, user } = open({ "GET /batches": failure(500, "INTERNAL_ERROR", "It broke.") });
  expect(await screen.findByRole("alert")).toHaveTextContent("It broke.");
  server.on("GET /batches", { body: pageOf([makeBatch()]) });
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("link", { name: "January invoices" })).toBeInTheDocument();
});

it("does not offer viewers to create a batch", async () => {
  open({ "GET /auth/me": { body: makeUser("viewer") } });
  await screen.findByRole("row", { name: /January/ });
  expect(screen.queryByRole("button", { name: "New batch" })).not.toBeInTheDocument();
});

it("validates the new batch form in the browser", async () => {
  const { server, user } = open();
  await user.click(await screen.findByRole("button", { name: "New batch" }));
  await user.type(screen.getByLabelText("Currency"), "E1");
  await user.type(screen.getByLabelText("Period start"), "2026-02-01");
  await user.type(screen.getByLabelText("Period end"), "2026-01-01");
  await user.click(screen.getByRole("button", { name: "Create batch" }));

  expect(await screen.findByText("Enter a name.")).toBeInTheDocument();
  expect(screen.getByText(/Enter a three-letter currency code/)).toBeInTheDocument();
  expect(server.find("POST", "/batches")).toHaveLength(0);

  // The order of the dates can be checked once the fields themselves are valid.
  await user.type(screen.getByLabelText("Batch name"), "Feb");
  await user.clear(screen.getByLabelText("Currency"));
  await user.type(screen.getByLabelText("Currency"), "eur");
  await user.click(screen.getByRole("button", { name: "Create batch" }));
  expect(await screen.findByText("The end cannot be before the start.")).toBeInTheDocument();
  expect(server.find("POST", "/batches")).toHaveLength(0);
});

it("creates a batch and opens it", async () => {
  const { server, user, address } = open({
    "POST /batches": { status: 201, body: makeBatch({ id: 8, name: "Feb" }) },
    "GET /batches/8": { body: makeBatchDetail({ id: 8, name: "Feb" }) },
  });
  await user.click(await screen.findByRole("button", { name: "New batch" }));
  await user.type(screen.getByLabelText("Batch name"), " Feb ");
  await user.type(screen.getByLabelText("Currency"), "eur");
  await user.click(screen.getByRole("button", { name: "Create batch" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Feb" })).toBeInTheDocument();
  expect(address()).toBe("/batches/8");
  expect(server.find("POST", "/batches")[0]?.body).toEqual({
    name: "Feb",
    currency: "EUR",
    period_start: null,
    period_end: null,
    date_order: null,
  });
});

it("keeps the dialog open when the server refuses", async () => {
  const { user } = open({
    "POST /batches": failure(403, "FORBIDDEN", "Your role does not allow this."),
  });
  await user.click(await screen.findByRole("button", { name: "New batch" }));
  await user.type(screen.getByLabelText("Batch name"), "Feb");
  await user.type(screen.getByLabelText("Currency"), "EUR");
  await user.click(screen.getByRole("button", { name: "Create batch" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Your role does not allow this.");
  expect(screen.getByLabelText("Batch name")).toHaveValue("Feb");
});

import { screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import {
  failure,
  fakeServer,
  makeBatch,
  makeBatchDetail,
  makeUser,
  pageOf,
  signedOut,
} from "../test/server";
import { renderApp } from "../test/renderApp";

it("sends a new installation to setup, whatever the address", async () => {
  fakeServer({ "GET /auth/me": signedOut, "GET /setup/status": { body: { needs_setup: true } } });
  const { address } = renderApp("/batches/7");
  expect(await screen.findByRole("button", { name: "Create admin account" })).toBeInTheDocument();
  expect(address()).toBe("/setup");
});

it("does not show setup once an account exists", async () => {
  fakeServer({ "GET /auth/me": signedOut });
  const { address } = renderApp("/setup");
  expect(await screen.findByRole("button", { name: "Log in" })).toBeInTheDocument();
  expect(address()).toBe("/login");
});

it("returns to the requested page after login", async () => {
  const server = fakeServer({
    "GET /auth/me": signedOut,
    "POST /auth/login": { body: makeUser() },
    "GET /batches": { body: pageOf([makeBatch()]) },
  });
  const { user, address } = renderApp("/batches?q=jan");
  await user.type(await screen.findByLabelText("Username"), " ada ");
  await user.type(screen.getByLabelText("Password"), " secret with spaces ");
  await user.click(screen.getByRole("button", { name: "Log in" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Batches" })).toBeInTheDocument();
  expect(address()).toBe("/batches?q=jan");
  // The name is trimmed; the password must not be.
  expect(server.find("POST", "/auth/login")[0]?.body).toEqual({
    username: "ada",
    password: " secret with spaces ",
  });
});

it("ignores a next address on another site", async () => {
  fakeServer({ "GET /auth/me": { body: makeUser() }, "GET /batches": { body: pageOf([]) } });
  const { address } = renderApp("/login?next=//evil.example");
  expect(await screen.findByRole("heading", { level: 1, name: "Batches" })).toBeInTheDocument();
  expect(address()).toBe("/batches");
});

it("goes to login when the session ends during use, and says why", async () => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser() },
    "GET /batches/7": { body: makeBatchDetail() },
    "POST /batches/7/close": signedOut,
  });
  const { user, address } = renderApp("/batches/7");
  await user.click(await screen.findByRole("button", { name: "Close batch" }));
  server.on("GET /auth/me", signedOut);
  const dialog = screen.getByRole("dialog");
  await user.click(
    Array.from(dialog.querySelectorAll("button")).find((b) => b.textContent === "Close batch")!,
  );
  expect(await screen.findByText(/Your session has ended/)).toBeInTheDocument();
  expect(address()).toBe("/login?next=%2Fbatches%2F7");
});

it("logs out to a plain login page", async () => {
  fakeServer({
    "GET /auth/me": { body: makeUser() },
    "GET /batches/7": { body: makeBatchDetail() },
    "POST /auth/logout": { status: 204 },
  });
  const { user, address } = renderApp("/batches/7");
  await user.click(await screen.findByRole("button", { name: /Ada Okafor/ }));
  const item = screen.getByRole("menuitem", { name: "Log out" });
  expect(item).toHaveFocus();
  await user.click(item);
  expect(await screen.findByRole("button", { name: "Log in" })).toBeInTheDocument();
  expect(address()).toBe("/login");
  expect(screen.queryByText(/Your session has ended/)).not.toBeInTheDocument();
});

it("explains an unreachable server and recovers", async () => {
  const server = fakeServer({ "GET /auth/me": { status: 502 } });
  const { user } = renderApp("/batches");
  const alert = await screen.findByRole("alert", {}, { timeout: 3000 });
  expect(alert).toHaveTextContent("cannot reach its server");
  server.on("GET /auth/me", { body: makeUser() });
  server.on("GET /batches", { body: pageOf([]) });
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("No batches yet")).toBeInTheDocument();
});

it("shows a page for unknown addresses and unknown batches", async () => {
  fakeServer({
    "GET /auth/me": { body: makeUser() },
    "GET /batches/99": failure(404, "NOT_FOUND", "Batch not found."),
  });
  const first = renderApp("/no-such-page");
  expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  first.unmount();
  renderApp("/batches/99");
  await waitFor(() =>
    expect(screen.getByRole("heading", { name: "Batch not found" })).toBeInTheDocument(),
  );
});

it("turns the status red as soon as a request cannot reach the server", async () => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser() },
    "GET /batches": { body: pageOf([], 60) },
  });
  const { user } = renderApp("/batches");
  expect(await screen.findByRole("button", { name: /System status: ?Ready/ })).toBeInTheDocument();
  server.on("GET /batches", { status: 502 });
  server.on("GET /health", { status: 502 });
  await user.click(await screen.findByRole("button", { name: "Next" }));
  expect(
    await screen.findByRole("button", { name: /System status: ?Offline/ }, { timeout: 3000 }),
  ).toBeInTheDocument();
});

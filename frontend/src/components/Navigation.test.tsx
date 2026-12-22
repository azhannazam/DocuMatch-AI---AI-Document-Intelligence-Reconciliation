import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Role } from "../api/types";
import { renderApp } from "../test/renderApp";
import { fakeServer, makeBatchDetail, makeUser, pageOf } from "../test/server";
import { setViewport } from "../test/viewport";

const serve = (role: Role = "viewer") =>
  fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches": { body: pageOf([]) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /audit": { body: pageOf([]) },
    "GET /audit/actions": { body: { actions: [], entity_types: [] } },
    "GET /evaluation/runs": { body: pageOf([]) },
  });

it("puts Batches, Evaluation, Audit and Settings in the sidebar", async () => {
  serve();
  renderApp("/batches");
  const main = await screen.findByRole("navigation", { name: "Main" });
  expect(
    within(main)
      .getAllByRole("link")
      .map((link) => link.textContent),
  ).toEqual(["Batches", "Evaluation", "Audit", "Settings"]);
});

it("adds Exports to the batch's pages and an Export link to its overview", async () => {
  serve();
  const { user, address } = renderApp("/batches/7");
  await screen.findByRole("heading", { level: 1, name: "January invoices" });
  const main = screen.getByRole("navigation", { name: "Main" });
  expect(within(main).getByRole("link", { name: "Exports" })).toHaveAttribute(
    "href",
    "/batches/7/exports",
  );
  await user.click(within(screen.getByRole("main")).getByRole("link", { name: "Export" }));
  await waitFor(() => expect(address()).toBe("/batches/7/exports"));
});

it("on phones, reaches Evaluation, Audit and Settings through More", async () => {
  setViewport(390);
  serve();
  const { user, address } = renderApp("/batches");
  const bar = await screen.findByRole("navigation", { name: "Main" });
  const more = within(bar).getByRole("button", { name: "More" });
  expect(more).toHaveAttribute("aria-expanded", "false");
  expect(within(bar).queryByRole("list", { name: "More pages" })).not.toBeInTheDocument();
  await user.click(more);
  expect(more).toHaveAttribute("aria-expanded", "true");
  // A disclosure with ordinary links, not a menu.
  const list = within(bar).getByRole("list", { name: "More pages" });
  expect(more).toHaveAttribute("aria-controls", list.id);
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(
    within(list)
      .getAllByRole("link")
      .map((link) => link.textContent),
  ).toEqual(["Evaluation", "Audit", "Settings"]);
  await user.click(within(list).getByRole("link", { name: "Audit" }));
  await waitFor(() => expect(address()).toBe("/audit"));
  expect(within(bar).queryByRole("list", { name: "More pages" })).not.toBeInTheDocument();
  expect(within(bar).getByRole("button", { name: "More, Audit is open" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
});

it("on phones, closes More with Escape, back on its button, and on a click outside", async () => {
  setViewport(390);
  serve();
  const { user } = renderApp("/batches");
  const bar = await screen.findByRole("navigation", { name: "Main" });
  const more = within(bar).getByRole("button", { name: "More" });
  await user.click(more);
  await user.tab();
  expect(within(bar).getByRole("link", { name: "Evaluation" })).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(more).toHaveAttribute("aria-expanded", "false");
  expect(more).toHaveFocus();

  await user.click(more);
  expect(more).toHaveAttribute("aria-expanded", "true");
  await user.click(screen.getByRole("main"));
  expect(more).toHaveAttribute("aria-expanded", "false");
});

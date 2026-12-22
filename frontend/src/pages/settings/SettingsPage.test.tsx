import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Settings } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import { failure, fakeServer, makeUser, pageOf } from "../../test/server";

const settings: Settings = {
  review_confidence_threshold: 0.8,
  amount_tolerance_minor: 0,
  payment_window_days_before: 0,
  payment_window_days_after: 90,
  auto_match_min_score: 85,
  auto_match_min_margin: 10,
  supplier_similarity_min: 85,
  require_approval_for_auto_matches: false,
  expect_receipts: false,
  round_amount_threshold_minor: 100000,
  duplicate_payment_window_days: 7,
  suspicious_rules: ["SUS-1", "SUS-2", "SUS-3", "SUS-4", "SUS-5", "SUS-6", "SUS-7"],
};

const ben = makeUser("viewer", { id: 2, username: "ben", display_name: "Ben Ito" });

const open = (change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser() },
    "GET /users": { body: pageOf([makeUser(), ben]) },
    "GET /settings": { body: settings },
    ...change,
  });
  return { server, ...renderApp("/settings") };
};

it("shows other roles only their own account", async () => {
  const { server } = open({ "GET /auth/me": { body: makeUser("reviewer") } });
  expect(await screen.findByRole("heading", { name: "Your account" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Users" })).not.toBeInTheDocument();
  expect(server.find("GET", "/users")).toHaveLength(0);
});

it("adds a user and reports a name that is taken beside the field", async () => {
  const { server, user } = open({
    "POST /users": failure(409, "USERNAME_TAKEN", "This username is taken."),
  });
  await user.click(await screen.findByRole("button", { name: "Add user" }));
  const dialog = within(screen.getByRole("dialog"));
  await user.type(dialog.getByLabelText("Display name"), "Cy Moss");
  await user.type(dialog.getByLabelText("Username"), "ben");
  await user.selectOptions(dialog.getByLabelText("Role"), "Viewer");
  await user.type(dialog.getByLabelText("Password"), "long enough pw");
  await user.click(dialog.getByRole("button", { name: "Add user" }));
  expect(await dialog.findByText("This username is taken.")).toBeInTheDocument();
  expect(dialog.getByLabelText("Username")).toBeInvalid();

  server.on("POST /users", {
    status: 201,
    body: makeUser("viewer", { id: 3, username: "cy.moss" }),
  });
  await user.clear(dialog.getByLabelText("Username"));
  await user.type(dialog.getByLabelText("Username"), "cy.moss");
  await user.click(dialog.getByRole("button", { name: "Add user" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(server.find("POST", "/users").at(-1)?.body).toEqual({
    display_name: "Cy Moss",
    username: "cy.moss",
    role: "viewer",
    password: "long enough pw",
  });
});

it("deactivates someone else, but offers no such button for yourself", async () => {
  const { server, user } = open({ "PATCH /users/2": { body: { ...ben, is_active: false } } });
  await user.click(await screen.findByRole("button", { name: "Deactivate Ben Ito" }));
  expect(screen.queryByRole("button", { name: "Deactivate Ada Okafor" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Deactivate" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(server.find("PATCH", "/users/2")[0]?.body).toEqual({ is_active: false });
});

it("explains why the last admin cannot be demoted", async () => {
  const { user } = open({
    "PATCH /users/1": failure(409, "INVALID_STATE_TRANSITION", "One active admin must remain."),
  });
  await user.click(await screen.findByRole("button", { name: "Edit Ada Okafor" }));
  await user.selectOptions(screen.getByLabelText("Role"), "Viewer");
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("One active admin must remain.");
});

it("drops admin features as soon as your own role changes", async () => {
  const { server, user } = open({
    "PATCH /users/1": () => {
      server.on("GET /auth/me", { body: makeUser("viewer") });
      return { body: makeUser("viewer") };
    },
  });
  await user.click(await screen.findByRole("button", { name: "Edit Ada Okafor" }));
  await user.selectOptions(screen.getByLabelText("Role"), "Viewer");
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() =>
    expect(screen.queryByRole("heading", { name: "Users" })).not.toBeInTheDocument(),
  );
});

it("hides the matching rules from reviewers", async () => {
  const { server } = open({ "GET /auth/me": { body: makeUser("reviewer") } });
  await screen.findByRole("heading", { name: "Your account" });
  expect(screen.queryByRole("heading", { name: "Matching rules" })).not.toBeInTheDocument();
  expect(server.find("GET", "/settings")).toHaveLength(0);
});

it("saves matching rules in the server's units and warns about open batches", async () => {
  const { server, user } = open({
    "PUT /settings": ({ body }) => ({ body: { ...settings, ...(body as object) } }),
  });
  const section = within(
    (await screen.findByRole("heading", { name: "Matching rules" })).closest("section")!,
  );
  expect(await section.findByText(/open batch as out of date/)).toBeInTheDocument();
  const save = section.getByRole("button", { name: "Save settings" });
  expect(save).toBeDisabled();

  const tolerance = await section.findByLabelText("Allowed difference in amount");
  expect(tolerance).toHaveValue("0.00");
  await user.clear(tolerance);
  await user.type(tolerance, "1,50");
  await user.click(save);
  expect(await section.findByText(/Enter an amount like 0.50/)).toBeInTheDocument();
  expect(server.find("PUT", "/settings")).toHaveLength(0);

  await user.clear(tolerance);
  await user.type(tolerance, "1.50");
  await user.click(section.getByLabelText("Every payment should have a receipt"));
  await user.click(section.getByLabelText(/large round amount/));
  await user.click(save);
  expect(await screen.findByText(/Run matching again in open batches/)).toBeInTheDocument();
  expect(server.find("PUT", "/settings")[0]?.body).toEqual({
    amount_tolerance_minor: 150,
    expect_receipts: true,
    suspicious_rules: ["SUS-1", "SUS-2", "SUS-4", "SUS-5", "SUS-6", "SUS-7"],
  });
});

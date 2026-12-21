import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import { failure, fakeServer, makeUser, pageOf } from "../../test/server";

const ben = makeUser("viewer", { id: 2, username: "ben", display_name: "Ben Ito" });

const open = (change: Parameters<typeof fakeServer>[0] = {}) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser() },
    "GET /users": { body: pageOf([makeUser(), ben]) },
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

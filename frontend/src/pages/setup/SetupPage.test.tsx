import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import { failure, fakeServer, makeUser, pageOf, signedOut } from "../../test/server";

const start = (reply: Parameters<typeof fakeServer>[0][string]) => {
  const server = fakeServer({
    "GET /auth/me": signedOut,
    "GET /setup/status": { body: { needs_setup: true } },
    "POST /setup/admin": reply,
    "GET /batches": { body: pageOf([]) },
  });
  const view = renderApp("/setup");
  const fill = async (confirm: string) => {
    await view.user.type(await screen.findByLabelText("Display name"), "Ada Okafor");
    await view.user.type(screen.getByLabelText("Username"), "ada");
    await view.user.type(screen.getByLabelText("Password"), "long enough pw");
    await view.user.type(screen.getByLabelText("Confirm password"), confirm);
    await view.user.click(screen.getByRole("button", { name: "Create admin account" }));
  };
  return { ...view, server, fill };
};

it("refuses passwords that differ", async () => {
  const { fill, server } = start({ status: 201, body: makeUser() });
  await fill("something else");
  expect(await screen.findByText("The passwords do not match.")).toBeInTheDocument();
  expect(server.find("POST", "/setup/admin")).toHaveLength(0);
});

it("creates the account and opens the app", async () => {
  const { fill, server, address } = start({ status: 201, body: makeUser() });
  await fill("long enough pw");
  expect(await screen.findByText("No batches yet")).toBeInTheDocument();
  expect(address()).toBe("/batches");
  // The API rejects unknown fields, so the confirmation must stay in the browser.
  expect(server.find("POST", "/setup/admin")[0]?.body).toEqual({
    display_name: "Ada Okafor",
    username: "ada",
    password: "long enough pw",
  });
});

it("puts server field errors beside the field", async () => {
  const { fill } = start(
    failure(400, "VALIDATION_ERROR", "Check the form.", {
      details: [{ field: "username", issue: "This name is reserved." }],
    }),
  );
  await fill("long enough pw");
  expect(await screen.findByText("This name is reserved.")).toBeInTheDocument();
  expect(screen.getByLabelText("Username")).toBeInvalid();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

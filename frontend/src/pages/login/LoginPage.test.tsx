import { act, fireEvent, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { renderApp } from "../../test/renderApp";
import { failure, fakeServer, signedOut } from "../../test/server";

const fill = async (username: string, password: string) => {
  fireEvent.change(await screen.findByLabelText("Username"), { target: { value: username } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
};

it("asks for both fields without calling the server", async () => {
  const server = fakeServer({ "GET /auth/me": signedOut });
  renderApp("/login");
  await fill("", "");
  expect(await screen.findByText("Enter your username.")).toBeInTheDocument();
  expect(screen.getByLabelText("Password")).toHaveAccessibleDescription("Enter your password.");
  expect(server.find("POST", "/auth/login")).toHaveLength(0);
});

it("shows the server's message for a wrong password and keeps the username", async () => {
  fakeServer({
    "GET /auth/me": signedOut,
    "POST /auth/login": failure(401, "INVALID_CREDENTIALS", "Wrong username or password."),
  });
  renderApp("/login");
  await fill("ada", "not-the-password");
  expect(await screen.findByRole("alert")).toHaveTextContent("Wrong username or password.");
  expect(screen.getByLabelText("Username")).toHaveValue("ada");
  expect(screen.getByLabelText("Password")).toHaveValue("");
  expect(screen.getByLabelText("Password")).toHaveFocus();
});

it("blocks login during a lockout and allows it when the wait is over", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  fakeServer({
    "GET /auth/me": signedOut,
    "POST /auth/login": failure(429, "RATE_LIMITED", "Too many failed attempts.", {
      headers: { "Retry-After": "125" },
    }),
  });
  renderApp("/login");
  await fill("ada", "not-the-password");

  expect(await screen.findByRole("alert")).toHaveTextContent("Too many failed attempts.");
  expect(screen.getByText(/try again in 2 min 0\d s/)).toBeInTheDocument();
  const button = screen.getByRole("button", { name: "Log in" });
  expect(button).toBeDisabled();

  // The lockout belongs to one username.
  fireEvent.change(screen.getByLabelText("Username"), { target: { value: "grace" } });
  expect(button).toBeEnabled();
  fireEvent.change(screen.getByLabelText("Username"), { target: { value: "Ada" } });
  expect(button).toBeDisabled();

  await act(() => vi.advanceTimersByTimeAsync(126_000));
  expect(button).toBeEnabled();
  expect(screen.queryByText(/try again in/)).not.toBeInTheDocument();
});

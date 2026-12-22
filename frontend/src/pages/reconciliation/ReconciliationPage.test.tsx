import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  gate,
  makeBatchDetail,
  makeMatch,
  makeSummary,
  makeUser,
  pageOf,
  passingChecks,
} from "../../test/server";
import { setViewport } from "../../test/viewport";

const open = (
  path = "/batches/7/reconciliation?tab=approval",
  role: Role = "reviewer",
  change: Parameters<typeof fakeServer>[0] = {},
) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches": { body: pageOf([]) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/summary": { body: makeSummary() },
    "GET /batches/7/matches": { body: pageOf([makeMatch()]) },
    ...change,
  });
  return { server, ...renderApp(path) };
};

const failingMatch = makeMatch({
  rule_checks: [gate("CURRENCY_EQUAL"), gate("AMOUNT_EQUAL", false, "1080.00 ≠ 1077.50")],
  all_gates_passed: false,
});

it("shows the five tabs and asks the server for the suggested matches", async () => {
  const { server } = open();
  expect(await screen.findByRole("heading", { level: 1, name: "Reconciliation" })).toBeVisible();
  for (const name of [
    "Matched",
    "Needs approval",
    "Unmatched invoices",
    "Unmatched transactions",
    "Rejected",
  ]) {
    expect(screen.getByRole("tab", { name: new RegExp(name) })).toBeInTheDocument();
  }
  await screen.findByRole("button", { name: "Approve" });
  expect(server.find("GET", "/batches/7/matches")[0]?.query.getAll("status")).toEqual([
    "SUGGESTED",
  ]);
});

it("keeps filters in the address and sends them", async () => {
  const { server } = open("/batches/7/reconciliation?tab=matched&q=north&amount_min=10.50");
  await screen.findByRole("heading", { level: 1, name: "Reconciliation" });
  await waitFor(() => expect(server.find("GET", "/batches/7/matches").length).toBeGreaterThan(0));
  const query = server.find("GET", "/batches/7/matches").at(-1)?.query;
  expect(query?.get("q")).toBe("north");
  expect(query?.get("amount_min")).toBe("10.50");
});

it("approves a match only after the server agrees", async () => {
  const { server, user } = open("/batches/7/reconciliation?tab=approval", "reviewer", {
    "POST /matches/900/approve": { body: makeMatch({ status: "APPROVED" }) },
  });
  await user.click(await screen.findByRole("button", { name: "Approve" }));
  const dialog = screen.getByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Approve" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(server.find("POST", "/matches/900/approve")[0]?.body).toEqual({});
  expect(await screen.findByText("Match approved")).toBeInTheDocument();
});

it("asks for a justification at once when a rule failed", async () => {
  const { server, user } = open("/batches/7/reconciliation?tab=approval", "reviewer", {
    "GET /batches/7/matches": { body: pageOf([failingMatch]) },
    "POST /matches/900/approve": { body: makeMatch({ status: "APPROVED" }) },
  });
  await user.click(await screen.findByRole("button", { name: "Approve" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText("This match does not pass every rule:")).toBeVisible();
  await user.click(within(dialog).getByRole("button", { name: "Approve" }));
  expect(server.find("POST", "/matches/900/approve")).toHaveLength(0);
  await user.type(within(dialog).getByRole("textbox", { name: "Justification" }), "Bank fee");
  await user.click(within(dialog).getByRole("button", { name: "Approve" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(server.find("POST", "/matches/900/approve")[0]?.body).toEqual({ note: "Bank fee" });
});

it("turns a 422 answer into a justification request", async () => {
  const { user } = open("/batches/7/reconciliation?tab=approval", "reviewer", {
    "POST /matches/900/approve": failure(
      422,
      "RULE_VIOLATION_REQUIRES_JUSTIFICATION",
      "Justify this match.",
      { details: [{ field: "DATE_WINDOW", issue: "95 days after the invoice date" }] },
    ),
  });
  await user.click(await screen.findByRole("button", { name: "Approve" }));
  const dialog = screen.getByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Approve" }));
  expect(await within(dialog).findByRole("textbox", { name: "Justification" })).toHaveFocus();
  expect(within(dialog).getByText(/95 days after the invoice date/)).toBeVisible();
});

it("needs a note to reject", async () => {
  const { server, user } = open("/batches/7/reconciliation?tab=approval", "reviewer", {
    "POST /matches/900/reject": { body: makeMatch({ status: "REJECTED" }) },
  });
  await user.click(await screen.findByRole("button", { name: "Reject" }));
  const dialog = screen.getByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Reject" }));
  expect(server.find("POST", "/matches/900/reject")).toHaveLength(0);
  await user.type(within(dialog).getByRole("textbox", { name: "Note" }), "Other order");
  await user.click(within(dialog).getByRole("button", { name: "Reject" }));
  await waitFor(() =>
    expect(server.find("POST", "/matches/900/reject")[0]?.body).toEqual({ note: "Other order" }),
  );
});

it("unmatches an approved match", async () => {
  const { server, user } = open("/batches/7/reconciliation?tab=matched", "reviewer", {
    "GET /batches/7/matches": { body: pageOf([makeMatch({ status: "APPROVED" })]) },
    "DELETE /matches/900": { status: 204 },
  });
  await user.click(await screen.findByRole("button", { name: "Unmatch" }));
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Unmatch" }));
  await waitFor(() => expect(server.find("DELETE", "/matches/900")).toHaveLength(1));
  // The status seen is sent, so a match someone changed meanwhile is refused, not undone.
  expect(server.find("DELETE", "/matches/900")[0]?.query.get("status")).toBe("APPROVED");
  expect(await screen.findByText("Match removed")).toBeInTheDocument();
});

it("says so when the match changed before the unmatch arrived", async () => {
  const { user } = open("/batches/7/reconciliation?tab=matched", "reviewer", {
    "GET /batches/7/matches": { body: pageOf([makeMatch({ status: "AUTO_MATCHED" })]) },
    "DELETE /matches/900": failure(
      409,
      "INVALID_STATE_TRANSITION",
      "Someone changed this match meanwhile. Nothing was done; check it again.",
    ),
  });
  await user.click(await screen.findByRole("button", { name: "Unmatch" }));
  const dialog = screen.getByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Unmatch" }));
  expect(await within(dialog).findByText(/changed this match meanwhile/)).toBeVisible();
  expect(within(dialog).getByText(/Someone else may have decided first/)).toBeVisible();
  expect(screen.queryByText("Match removed")).not.toBeInTheDocument();
});

it("explains a conflict when someone decided first", async () => {
  const { user } = open("/batches/7/reconciliation?tab=approval", "reviewer", {
    "POST /matches/900/approve": failure(409, "STALE_STATE", "This match was already decided."),
  });
  await user.click(await screen.findByRole("button", { name: "Approve" }));
  const dialog = screen.getByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Approve" }));
  expect(await within(dialog).findByText(/Someone else may have decided first/)).toBeVisible();
  expect(within(dialog).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
});

it("hides decisions from viewers", async () => {
  open("/batches/7/reconciliation?tab=approval", "viewer");
  await screen.findByRole("button", { name: /Show details/ });
  for (const name of ["Approve", "Reject", "Match by hand", "Run matching"]) {
    expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  }
});

it("shows the rule checks in words when a match is opened", async () => {
  const { user } = open("/batches/7/reconciliation?tab=approval", "viewer", {
    "GET /batches/7/matches": {
      body: pageOf([makeMatch({ rule_checks: passingChecks, ai_rationale: "Same reference." })]),
    },
  });
  await user.click(await screen.findByRole("button", { name: /Show details/ }));
  expect(screen.getAllByText("Passed").length).toBeGreaterThan(0);
  expect(screen.getByText("AI explanation")).toBeVisible();
});

it("puts Reconciliation and Exceptions in the phone tab bar", async () => {
  setViewport(390);
  open("/batches/7/reconciliation?tab=approval", "reviewer");
  await screen.findByRole("heading", { level: 1, name: "Reconciliation" });
  const bar = screen.getByRole("navigation", { name: "Main" });
  const links = within(bar).getAllByRole("link");
  expect(links.map((link) => link.textContent)).toEqual([
    "Batches",
    "Reconciliation",
    "Exceptions",
  ]);
  expect(within(bar).getByRole("button", { name: "More" })).toBeVisible();
  expect(within(bar).getByRole("link", { name: "Reconciliation" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  // On a phone the decisions stay full width and single-key shortcuts are off.
  expect(await screen.findByRole("button", { name: "Approve" })).toBeVisible();
});

it("says in plain words why a match needs a person, with one rounding for the score", async () => {
  const { user } = open("/batches/7/reconciliation?tab=approval", "viewer", {
    "GET /batches/7/matches": {
      body: pageOf([
        { ...failingMatch, difference_minor: -1500, difference: "-15.00" },
        makeMatch({
          id: 901,
          score: 89.5,
          score_breakdown: {
            amount: 40,
            identifier: 35,
            supplier: 4.5,
            date: 10,
            receipt: 0,
            total: 89.5,
          },
        }),
      ]),
    },
  });
  expect(
    await screen.findByText("Does not fit: amounts do not agree · Difference 15.00"),
  ).toBeVisible();
  expect(screen.getByText("Needs a person: score too low")).toBeVisible();
  expect(screen.queryByText(/not met/)).not.toBeInTheDocument();
  expect(screen.getByText("Score 89.5")).toBeVisible();
  await user.click(screen.getAllByRole("button", { name: /Show details/ })[1]!);
  expect(screen.getByText("Score 89.5 of 100")).toBeVisible();
});

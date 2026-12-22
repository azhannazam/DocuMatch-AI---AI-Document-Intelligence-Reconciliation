import { screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import { setViewport } from "../../test/viewport";
import {
  failure,
  fakeServer,
  makeAuditEntry,
  makeChainCheck,
  makeUser,
  pageOf,
} from "../../test/server";

const entries = [
  makeAuditEntry(),
  makeAuditEntry({
    id: 119,
    occurred_at: "2026-02-02T09:00:00.000Z",
    actor_type: "AI",
    actor: null,
    action: "FIELDS_EXTRACTED",
    entity_type: "document",
    entity_id: 101,
    before: null,
    after: { invoice_number: "INV-1" },
    metadata: { model: "qwen2.5:7b" },
  }),
];

const open = (
  role: Role = "viewer",
  path = "/audit",
  change: Parameters<typeof fakeServer>[0] = {},
) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /audit": { body: pageOf(entries, 60) },
    "GET /audit/actions": {
      body: {
        actions: ["BATCH_UPDATED", "EXPORT_REQUESTED", "FIELDS_EXTRACTED"],
        entity_types: ["batch", "document", "export"],
      },
    },
    ...change,
  });
  return { server, ...renderApp(path) };
};

it("shows the timeline newest first, with who did what to which entity", async () => {
  open();
  expect(await screen.findByRole("heading", { level: 1, name: "Audit log" })).toBeVisible();
  const list = await screen.findByRole("list", { name: "Audit entries, newest first" });
  const items = within(list).getAllByRole("listitem");
  expect(items).toHaveLength(2);
  expect(within(items[0]!).getByText("Batch updated")).toBeVisible();
  expect(within(items[0]!).getByText("Person")).toBeVisible();
  expect(within(items[0]!).getByText("Ada Okafor")).toBeVisible();
  expect(within(items[0]!).getByRole("link", { name: "January invoices" })).toHaveAttribute(
    "href",
    "/batches/7",
  );
  expect(within(items[1]!).getByText("Fields extracted")).toBeVisible();
  expect(within(items[1]!).getByRole("link", { name: "Document #101" })).toHaveAttribute(
    "href",
    "/documents/101",
  );
  // Paged: 60 entries in all.
  expect(screen.getByText("1–25 of 60")).toBeVisible();
});

it("names an entry without a person once, with no empty slot before the dot", async () => {
  open("viewer", "/audit", {
    "GET /audit": {
      body: pageOf([
        makeAuditEntry({
          actor_type: "SYSTEM",
          actor: null,
          action: "MATCHING_RUN_COMPLETED",
          entity_type: "matching_run",
          entity_id: 2,
        }),
      ]),
    },
  });
  const list = await screen.findByRole("list", { name: "Audit entries, newest first" });
  const line = within(list).getByText("System").parentElement!;
  expect(within(line).getAllByText("System")).toHaveLength(1);
  // The kind stands in the name's place, as plain text and not as a badge.
  expect(line.firstElementChild).toHaveTextContent(/^System$/);
  expect(line.firstElementChild).not.toHaveClass("rounded-sm");
  expect(line.firstElementChild!.nextElementSibling).toHaveTextContent("·");
});

it("sends the filters to the server and keeps them in the address", async () => {
  const { server, user, address } = open();
  await screen.findByRole("list", { name: "Audit entries, newest first" });
  await user.selectOptions(screen.getByLabelText("Action"), "EXPORT_REQUESTED");
  await user.selectOptions(screen.getByLabelText("Actor"), "AI");
  await user.type(screen.getByLabelText("From"), "2026-02-01");
  await user.type(screen.getByLabelText("To"), "2026-02-28");
  await waitFor(() => {
    const query = server.find("GET", "/audit").at(-1)!.query;
    expect(query.get("action")).toBe("EXPORT_REQUESTED");
    expect(query.get("actor_type")).toBe("AI");
    // The user's own days, from the first to the last instant, in UTC.
    expect(query.get("occurred_from")).toBe(new Date(2026, 1, 1).toISOString());
    expect(query.get("occurred_to")).toBe(new Date(2026, 1, 28, 23, 59, 59, 999).toISOString());
  });
  expect(address()).toContain("action=EXPORT_REQUESTED");
  // The address and the fields keep the days as picked.
  expect(address()).toContain("occurred_from=2026-02-01");
  expect(screen.getByLabelText("From")).toHaveValue("2026-02-01");
});

it("sends the user's local days, so an early morning entry ahead of UTC is found", async () => {
  // Node applies a changed TZ at once. In UTC+8, 01:00 on 23 Dec is still 22 Dec in UTC.
  vi.stubEnv("TZ", "Asia/Singapore");
  try {
    const { server } = open("viewer", "/audit?occurred_from=2026-12-23&occurred_to=2026-12-23");
    await screen.findByRole("list", { name: "Audit entries, newest first" });
    const query = server.find("GET", "/audit")[0]!.query;
    expect(query.get("occurred_from")).toBe("2026-12-22T16:00:00.000Z");
    expect(query.get("occurred_to")).toBe("2026-12-23T15:59:59.999Z");
    expect(screen.getByLabelText("From")).toHaveValue("2026-12-23");
  } finally {
    vi.unstubAllEnvs();
  }
});

it("does not send a To date before the From date", async () => {
  const { server } = open("viewer", "/audit?occurred_from=2026-03-01&occurred_to=2026-02-01");
  expect(await screen.findByText("Must be on or after the From date.")).toBeVisible();
  await waitFor(() => expect(server.find("GET", "/audit").length).toBeGreaterThan(0));
  expect(server.find("GET", "/audit")[0]!.query.get("occurred_to")).toBeNull();
});

it("narrows to a batch and an entity from a link, and lets the user remove that", async () => {
  const { server, user } = open("viewer", "/audit?batch_id=7&entity_type=export&entity_id=41");
  await screen.findByRole("list", { name: "Audit entries, newest first" });
  const query = server.find("GET", "/audit")[0]!.query;
  expect(query.get("batch_id")).toBe("7");
  expect(query.get("entity_type")).toBe("export");
  expect(query.get("entity_id")).toBe("41");
  const scope = screen.getByRole("list", { name: "Also filtered by" });
  expect(within(scope).getByText("Batch: January invoices")).toBeVisible();
  await user.click(within(scope).getByRole("button", { name: "Remove filter Export #41" }));
  await waitFor(() => {
    const last = server.find("GET", "/audit").at(-1)!.query;
    expect(last.get("entity_type")).toBeNull();
    expect(last.get("entity_id")).toBeNull();
    expect(last.get("batch_id")).toBe("7");
  });
});

it("does not link to a deleted batch or to what belonged to it", async () => {
  open("viewer", "/audit", {
    "GET /audit": {
      body: pageOf([
        makeAuditEntry({ batch_name: null }),
        makeAuditEntry({
          id: 119,
          entity_type: "document",
          entity_id: 101,
          batch_name: null,
        }),
      ]),
    },
  });
  const list = await screen.findByRole("list", { name: "Audit entries, newest first" });
  const [batch, document] = within(list).getAllByRole("listitem");
  expect(within(batch!).getAllByText("Batch #7 (deleted)")).toHaveLength(1);
  expect(within(batch!).queryByRole("link")).not.toBeInTheDocument();
  expect(within(document!).getByText("Document #101")).toBeVisible();
  expect(within(document!).getByText("Batch #7 (deleted)")).toBeVisible();
  expect(within(document!).queryByRole("link")).not.toBeInTheDocument();
});

it("shows before and after side by side and marks the changed fields in words", async () => {
  const { user } = open();
  const list = await screen.findByRole("list", { name: "Audit entries, newest first" });
  const first = within(list).getAllByRole("listitem")[0]!;
  await user.click(within(first).getByRole("button", { name: /Show details/ }));
  const table = within(first).getByRole("table", { name: "Values before and after entry #120" });
  const [, nameRow, currencyRow] = within(table).getAllByRole("row");
  expect(within(nameRow!).getByText("Changed")).toBeVisible();
  expect(within(nameRow!).getByText("Jan")).toBeVisible();
  expect(within(nameRow!).getByText("January invoices")).toBeVisible();
  expect(within(currencyRow!).queryByText("Changed")).not.toBeInTheDocument();
  expect(within(first).getByText("1 changed", { exact: false })).toBeVisible();
});

it("shortens the hashes and shows them in full on demand", async () => {
  const { user } = open();
  const list = await screen.findByRole("list", { name: "Audit entries, newest first" });
  const first = within(list).getAllByRole("listitem")[0]!;
  await user.click(within(first).getByRole("button", { name: /Show details/ }));
  const hash = makeAuditEntry().entry_hash;
  expect(within(first).getByText(`${hash.slice(0, 12)}…`)).toBeVisible();
  expect(within(first).queryByText(hash)).not.toBeInTheDocument();
  await user.click(within(first).getByRole("button", { name: "Show full hashes" }));
  expect(within(first).getByText(hash)).toBeVisible();
});

it("lets only admins verify the chain", async () => {
  open("reviewer");
  await screen.findByRole("list", { name: "Audit entries, newest first" });
  expect(screen.queryByRole("button", { name: "Verify chain" })).not.toBeInTheDocument();
});

it("says in words that the chain is intact", async () => {
  const { user } = open("admin", "/audit", {
    "GET /audit/verify": { body: makeChainCheck() },
  });
  await user.click(await screen.findByRole("button", { name: "Verify chain" }));
  expect(await screen.findByText("The chain is intact:")).toBeVisible();
  expect(screen.getByText(/none of the 1,234 entries has been changed/)).toBeVisible();
  // It does not claim what it cannot know: the newest entries may have been removed.
  expect(screen.getByText(/Removing the newest entries cannot be detected/)).toBeVisible();
  expect(screen.queryByText(/No entry has been changed or removed/)).not.toBeInTheDocument();
  expect(screen.getByText(makeChainCheck().head_hash!)).toBeVisible();
});

it("copes with a chain check from an older backend", async () => {
  const { user } = open("admin", "/audit", {
    "GET /audit/verify": {
      body: { valid: true, entries: 3, first_invalid_id: null, checked_at: "2026-02-03T10:00:00Z" },
    },
  });
  await user.click(await screen.findByRole("button", { name: "Verify chain" }));
  expect(await screen.findByText(/none of the 3 entries has been changed/)).toBeVisible();
  expect(screen.queryByText(/fingerprint:/)).not.toBeInTheDocument();
});

it("says in words where the chain is broken", async () => {
  const { user } = open("admin", "/audit", {
    "GET /audit/verify": {
      body: makeChainCheck({ valid: false, entries: 56, first_invalid_id: 57 }),
    },
  });
  await user.click(await screen.findByRole("button", { name: "Verify chain" }));
  expect(await screen.findByText("The chain is broken at entry #57.")).toBeVisible();
  expect(screen.getByText(/The log has 1,234 entries/)).toBeVisible();
  expect(screen.queryByText(/\b56 entries/)).not.toBeInTheDocument();
});

it("shows the empty and the error state", async () => {
  open("viewer", "/audit", { "GET /audit": { body: pageOf([]) } });
  expect(await screen.findByText("No audit entries yet")).toBeVisible();
});

it("shows a loading error", async () => {
  open("viewer", "/audit", {
    "GET /audit": failure(500, "INTERNAL_ERROR", "The audit log could not be read."),
  });
  expect(await screen.findByText("The audit log could not be read.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
});

it("works on phones", async () => {
  setViewport(390);
  const { user } = open();
  const list = await screen.findByRole("list", { name: "Audit entries, newest first" });
  const first = within(list).getAllByRole("listitem")[0]!;
  await user.click(within(first).getByRole("button", { name: /Show details/ }));
  expect(within(first).getByRole("table")).toBeVisible();
});

it("keeps the dot before the batch with the batch, so a wrapped line never ends with it", async () => {
  open();
  const list = await screen.findByRole("list", { name: "Audit entries, newest first" });
  const batch = within(within(list).getAllByRole("listitem")[0]!).getByRole("link", {
    name: "January invoices",
  });
  const group = batch.parentElement!;
  expect(group.tagName).toBe("SPAN");
  expect(group.firstElementChild).toHaveTextContent("·");
  expect(group.children).toHaveLength(2);
});

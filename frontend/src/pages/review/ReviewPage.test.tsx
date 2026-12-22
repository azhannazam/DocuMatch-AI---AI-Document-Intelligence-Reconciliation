import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { DocumentDetail, Role } from "../../api/types";
import { FakeEventSource } from "../../test/fakeEventSource";
import { renderApp } from "../../test/renderApp";
import {
  failure,
  fakeServer,
  makeBatchDetail,
  makeDetail,
  makeExceptionRow,
  makeDocument,
  makeField,
  makeTransaction,
  makeUser,
  pageOf,
} from "../../test/server";
import { setViewport } from "../../test/viewport";

const open = async (
  detail: Partial<DocumentDetail> = {},
  role: Role = "reviewer",
  change: Parameters<typeof fakeServer>[0] = {},
) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/documents": {
      body: pageOf([100, 101, 102].map((id) => makeDocument({ id, status: "NEEDS_REVIEW" }))),
    },
    "GET /documents/101": { body: makeDetail(detail) },
    "GET /documents/100": { body: makeDetail({ id: 100, original_filename: "before.pdf" }) },
    "GET /documents/102": { body: makeDetail({ id: 102, original_filename: "after.pdf" }) },
    ...change,
  });
  const view = renderApp("/documents/101");
  await screen.findByRole("heading", { level: 1, name: "inv-001.pdf" });
  return { server, ...view };
};

const save = () => screen.getByRole("button", { name: "Save corrections" });
const verify = () => screen.getByRole("button", { name: "Mark verified" });
const stale = failure(409, "INVALID_STATE_TRANSITION", "This document has changed.");

describe("correcting", () => {
  it("saves only the changes, with the version", async () => {
    const saved = makeDetail({ version: 4 });
    const { server, user } = await open({}, "reviewer", {
      "PATCH /documents/101/fields": { body: saved },
    });
    expect(save()).toBeDisabled();
    const total = screen.getByLabelText("Total");
    await user.clear(total);
    await user.type(total, "1090.00");
    expect(verify()).toBeDisabled();
    await user.click(save());
    expect(await screen.findByText("Corrections saved")).toBeInTheDocument();
    expect(server.find("PATCH", "/documents/101/fields")[0]?.body).toEqual({
      version: 3,
      fields: [{ name: "total", value: "1090.00" }],
    });
    expect(save()).toBeDisabled();
  });

  it("does not send values that cannot be valid", async () => {
    const { server, user } = await open();
    await user.type(screen.getByLabelText("Total"), "x");
    await user.click(save());
    expect(await screen.findByText(/Enter an amount like/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Total")).toHaveFocus());
    expect(server.find("PATCH", "/documents/101/fields")).toHaveLength(0);
  });

  it("shows the AI value of a corrected field and restores it", async () => {
    const { server, user } = await open(
      {
        fields: [
          makeField("supplier_name", "Northw1nd", { final_value: "Mine", was_corrected: true }),
        ],
      },
      "reviewer",
      { "PATCH /documents/101/fields": { body: makeDetail({ version: 4 }) } },
    );
    expect(screen.getByText("AI read: Northw1nd")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Use AI value for Supplier" }));
    expect(screen.getByLabelText("Supplier")).toHaveValue("Northw1nd");
    await user.click(save());
    await waitFor(() =>
      expect(server.find("PATCH", "/documents/101/fields")[0]?.body).toEqual({
        version: 3,
        fields: [{ name: "supplier_name", value: "Northw1nd" }],
      }),
    );
  });

  it("adds and removes line items", async () => {
    const { server, user } = await open({}, "reviewer", {
      "PATCH /documents/101/fields": { body: makeDetail({ version: 4 }) },
    });
    await user.click(screen.getByRole("button", { name: "Add line" }));
    // An empty row is no change yet.
    expect(save()).toBeDisabled();
    await user.type(screen.getByLabelText("Description, line 2"), "Ink");
    await user.click(screen.getByRole("button", { name: "Remove line 1" }));
    await user.click(save());
    await waitFor(() =>
      expect(server.find("PATCH", "/documents/101/fields")[0]?.body).toEqual({
        version: 3,
        line_items: [{ description: "Ink", quantity: null, unit_price: null, amount: null }],
      }),
    );
  });

  it("asks before leaving with unsaved changes", async () => {
    const { user, address } = await open();
    await user.type(screen.getByLabelText("Supplier"), "!");
    await user.click(screen.getByRole("link", { name: "All documents" }));
    await user.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(address()).toBe("/documents/101");
    await user.click(screen.getByRole("link", { name: "All documents" }));
    await user.click(await screen.findByRole("button", { name: "Leave" }));
    await waitFor(() => expect(address()).toBe("/batches/7/documents"));
  });
});

describe("when someone else changed the document", () => {
  const theirs = makeDetail({
    version: 5,
    fields: makeDetail().fields.map((field) =>
      field.name === "total" ? { ...field, final_value: "1111.00" } : field,
    ),
  });
  const conflict = async () => {
    const view = await open({}, "reviewer", { "PATCH /documents/101/fields": stale });
    const total = screen.getByLabelText("Total");
    await view.user.clear(total);
    await view.user.type(total, "2222.00");
    view.server.on("GET /documents/101", { body: theirs });
    await view.user.click(save());
    await screen.findByText("Someone else changed this document");
    return view;
  };

  it("keeps what was typed and can save it on the latest version", async () => {
    const { server, user } = await conflict();
    expect(screen.getByLabelText("Total")).toHaveValue("2222.00");
    expect(screen.getByText(/they saved “1111.00”, you typed “2222.00”/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Load the latest and keep my values" }));
    expect(screen.getByLabelText("Total")).toHaveValue("2222.00");
    server.on("PATCH /documents/101/fields", { body: makeDetail({ version: 6 }) });
    await user.click(save());
    await screen.findByText("Corrections saved");
    expect(server.find("PATCH", "/documents/101/fields")[1]?.body).toEqual({
      version: 5,
      fields: [{ name: "total", value: "2222.00" }],
    });
  });

  it("can discard what was typed", async () => {
    const { user } = await conflict();
    await user.click(screen.getByRole("button", { name: "Discard my values" }));
    expect(screen.getByLabelText("Total")).toHaveValue("1111.00");
    expect(screen.queryByText("Someone else changed this document")).not.toBeInTheDocument();
  });
});

describe("verifying", () => {
  it("is blocked while a critical field is empty, and says which", async () => {
    await open({ fields: [makeField("invoice_date", null), makeField("total", "1.00")] });
    expect(verify()).toBeDisabled();
    expect(verify()).toHaveAccessibleDescription(/Invoice date/);
  });

  it("marks the document as verified", async () => {
    const { server, user } = await open({}, "reviewer", {
      "POST /documents/101/verify": {
        body: makeDetail({
          version: 4,
          status: "VERIFIED",
          verified_by: { id: 2, display_name: "Bo Lin" },
          verified_at: "2026-01-21T10:00:00.000Z",
        }),
      },
    });
    await user.click(verify());
    expect(await screen.findByText(/Checked by Bo Lin/)).toBeInTheDocument();
    expect(screen.getByText("Verified")).toBeInTheDocument();
    expect(server.find("POST", "/documents/101/verify")[0]?.body).toEqual({ version: 3 });
    expect(screen.getByRole("link", { name: "Next document to review" })).toHaveAttribute(
      "href",
      "/documents/100",
    );
  });
});

it.each<[string, Role, DocumentDetail["batch"]["status"]]>([
  ["for viewers", "viewer", "OPEN"],
  ["in a closed batch", "admin", "CLOSED"],
])("is read-only %s", async (_name, role, status) => {
  await open({ batch: { ...makeDetail().batch, status } }, role);
  expect(screen.getByLabelText("Total")).toHaveAttribute("readonly");
  for (const name of [
    "Save corrections",
    "Mark verified",
    "Process again",
    "Change type",
    "Add line",
  ]) {
    expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  }
});

describe("states", () => {
  const job = {
    id: 1,
    status: "RUNNING",
    progress: 0.4,
    run_after: "",
    attempts: 1,
    last_error: null,
  } as const;
  const empty = { fields: [], line_items: [], pages: [] };

  it("shows progress while running", async () => {
    await open({ ...empty, status: "OCR_RUNNING", job });
    expect(screen.getByRole("progressbar", { name: "Progress" })).toHaveAttribute("value", "0.4");
    expect(screen.getByText("Reading")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Process again" })).not.toBeInTheDocument();
  });

  it("explains a retry and what to do about it", async () => {
    const later = new Date(Date.now() + 60_000).toISOString();
    await open(
      {
        ...empty,
        status: "QUEUED",
        job: { ...job, status: "QUEUED", run_after: later, last_error: "Ollama does not answer." },
      },
      "reviewer",
      { "GET /health": { body: { status: "degraded", db: "ok", ollama: "unavailable" } } },
    );
    expect(await screen.findByRole("heading", { name: "Waiting for Ollama" })).toBeInTheDocument();
    expect(screen.getByText("Ollama does not answer.")).toBeInTheDocument();
    expect(screen.getByText(/Next attempt in/)).toBeInTheDocument();
    expect(screen.getByText(/Start the Ollama app/)).toBeInTheDocument();
  });

  it("says how to fix a failure and retries without a warning", async () => {
    const { server, user } = await open(
      { ...empty, status: "FAILED", error_code: "MODEL_NOT_FOUND", error_message: "No model." },
      "reviewer",
      {
        "GET /health": { body: { status: "degraded", db: "ok", ollama: "ok", model: "tiny:1b" } },
        "POST /documents/101/reprocess": { body: makeDetail({ ...empty, status: "QUEUED" }) },
      },
    );
    expect(await screen.findByText("ollama pull tiny:1b")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Process again" }));
    expect(await screen.findByText("Queued")).toBeInTheDocument();
    expect(server.find("POST", "/documents/101/reprocess")).toHaveLength(1);
  });

  it("links to the column mapping", async () => {
    await open({ ...empty, status: "MAPPING_REQUIRED" });
    expect(screen.getByRole("link", { name: "Match columns" })).toHaveAttribute(
      "href",
      "/documents/101/mapping",
    );
  });

  it("asks for an unknown type", async () => {
    const { server, user } = await open({ ...empty, doc_type: "UNKNOWN" }, "reviewer", {
      "PATCH /documents/101": { body: makeDetail({ ...empty, status: "QUEUED" }) },
    });
    await user.selectOptions(screen.getByLabelText("Document type"), "Receipt");
    await user.click(screen.getByRole("button", { name: "Read as this type" }));
    await waitFor(() =>
      expect(server.find("PATCH", "/documents/101")[0]?.body).toEqual({
        version: 3,
        doc_type: "RECEIPT",
      }),
    );
  });

  it("warns before replacing corrections", async () => {
    const { server, user } = await open({}, "reviewer", {
      "POST /documents/101/reprocess": { body: makeDetail({ ...empty, status: "QUEUED" }) },
    });
    await user.click(screen.getByRole("button", { name: "Process again" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/All corrections are replaced/)).toBeInTheDocument();
    expect(server.find("POST", "/documents/101/reprocess")).toHaveLength(0);
    await user.click(dialog.getByRole("button", { name: "Process again" }));
    expect(await screen.findByText("Queued")).toBeInTheDocument();
  });
});

describe("the page image", () => {
  const loadImage = () => fireEvent.load(screen.getByRole("img"));
  const box = (name: string) => document.querySelector(`[data-box=${name}]`);

  it("follows the selected field to its page, and a box selects its field", async () => {
    const { user } = await open();
    expect(screen.getAllByRole("img")).toHaveLength(1);
    await user.click(screen.getByLabelText("Total"));
    expect(screen.getByRole("img")).toHaveAttribute("src", "/api/v1/documents/101/pages/2/image");
    loadImage();
    expect(box("total")).toHaveAttribute("data-selected", "true");
    await user.click(screen.getByRole("button", { name: "Previous page" }));
    loadImage();
    await user.click(box("supplier_name")!);
    await waitFor(() => expect(screen.getByLabelText("Supplier")).toHaveFocus());
  });

  it("is on its own tab on a phone", async () => {
    setViewport(390);
    const { user } = await open();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show on page: Total" }));
    expect(screen.getByRole("tab", { name: "Image" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("img")).toHaveAttribute("src", "/api/v1/documents/101/pages/2/image");
    expect(screen.queryByLabelText("Total")).not.toBeInTheDocument();
    expect(screen.getByText("1,080.00")).toBeInTheDocument();
    await user.keyboard("{Tab}");
    await user.click(screen.getByRole("button", { name: "Edit field" }));
    await waitFor(() => expect(screen.getByLabelText("Total")).toHaveFocus());
  });
});

it("keeps typed values when the tab changes on a phone", async () => {
  setViewport(390);
  const { user } = await open();
  await user.type(screen.getByLabelText("Supplier"), "X");
  await user.click(screen.getByRole("tab", { name: "Image" }));
  await user.click(screen.getByRole("tab", { name: "Fields" }));
  expect(screen.getByLabelText("Supplier")).toHaveValue("Northwind LtdX");
});

it("moves with J and K, but not while typing", async () => {
  const { user, address } = await open();
  await screen.findByText("2 of 3");
  await user.click(screen.getByLabelText("Supplier"));
  await user.keyboard("j");
  expect(address()).toBe("/documents/101");
  await user.clear(screen.getByLabelText("Supplier"));
  await user.type(screen.getByLabelText("Supplier"), "Northwind Ltd");
  await user.click(screen.getByRole("heading", { level: 1 }));
  await user.keyboard("j");
  await screen.findByRole("heading", { level: 1, name: "after.pdf" });
  await user.keyboard("k");
  await waitFor(() => expect(address()).toBe("/documents/101"));
});

it("ignores J with a modifier key or an open dialog, and asks about unsaved changes", async () => {
  const { user, address } = await open();
  await screen.findByText("2 of 3");
  await user.keyboard("{Control>}j{/Control}{Shift>}J{/Shift}{Alt>}j{/Alt}");
  await user.click(screen.getByRole("button", { name: "Change type" }));
  screen.getByRole("dialog").focus();
  screen.getByRole("button", { name: "Cancel" }).focus();
  await user.keyboard("j");
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(address()).toBe("/documents/101");

  await user.type(screen.getByLabelText("Supplier"), "X");
  await user.click(screen.getByRole("heading", { level: 1 }));
  await user.keyboard("j");
  expect(screen.getByRole("dialog", { name: "Leave without saving?" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(address()).toBe("/documents/101");
  expect(screen.getByLabelText("Supplier")).toHaveValue("Northwind LtdX");
});

it.each([
  [1440, true],
  [390, false],
])("mentions J and K beside the pager at %i px: %s", async (width, shown) => {
  setViewport(width);
  await open();
  await screen.findByText("2 of 3");
  const pager = within(screen.getByRole("navigation", { name: "Documents of this batch" }));
  expect(pager.queryAllByText(/^[JK]$/)).toHaveLength(shown ? 2 : 0);
});

it("shows the raw model answer as text", async () => {
  const { user } = await open({}, "viewer", {
    "GET /documents/101/technical": {
      body: {
        pages: [{ number: 1, text: "page text" }],
        runs: [
          {
            attempt: 1,
            status: "SUCCESS",
            model_name: "m",
            prompt_version: "p",
            schema_version: "s",
            raw_response: "<img src=x onerror=alert(1)>",
            error_detail: null,
            duration_ms: 1200,
            is_current: true,
            created_at: "2026-01-20T08:31:00.000Z",
          },
        ],
      },
    },
  });
  await user.click(screen.getByText("Technical details"));
  expect(await screen.findByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
});

it("corrects a transaction and keeps the typed value after a conflict", async () => {
  const statement: Partial<DocumentDetail> = {
    doc_type: "BANK_STATEMENT",
    status: "EXTRACTED",
    fields: [],
    line_items: [],
    transaction_count: 1,
    import_report: { imported: 1, skipped: [{ row: 9, reason: "Closing balance" }] },
  };
  const { server, user } = await open(statement, "reviewer", {
    "GET /documents/101/transactions": { body: pageOf([makeTransaction()]) },
    "PATCH /documents/101/fields": stale,
  });
  expect(screen.getByText("Row 9: Closing balance")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Edit Northwind, line 1" }));
  const dialog = within(screen.getByRole("dialog"));
  await user.clear(dialog.getByLabelText("Amount (EUR)"));
  await user.type(dialog.getByLabelText("Amount (EUR)"), "99.50");
  server.on("GET /documents/101", { body: makeDetail({ ...statement, version: 8 }) });
  await user.click(dialog.getByRole("button", { name: "Save corrections" }));
  await user.click(
    await dialog.findByRole("button", { name: "Load the latest and keep my values" }),
  );
  expect(dialog.getByLabelText("Amount (EUR)")).toHaveValue("99.50");
  server.on("PATCH /documents/101/fields", { body: makeDetail({ ...statement, version: 9 }) });
  await user.click(dialog.getByRole("button", { name: "Save corrections" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(server.find("PATCH", "/documents/101/fields").map((call) => call.body)).toEqual([
    { version: 3, transactions: [{ id: 1, amount: "99.50" }] },
    { version: 8, transactions: [{ id: 1, amount: "99.50" }] },
  ]);
});

it("listens to the batch of the document and stops when the page is left", async () => {
  const { unmount } = await open();
  await waitFor(() => expect(FakeEventSource.active).toHaveLength(1));
  expect(FakeEventSource.active[0]?.url).toBe("/api/v1/batches/7/events");
  unmount();
  expect(FakeEventSource.active).toHaveLength(0);
});

describe("phase 3", () => {
  it("shows the confidence of AI values as a number and marks uncertain ones", async () => {
    await open({
      overall_confidence: 0.55,
      fields: [
        makeField("invoice_number", "INV-1", { confidence: 0.97 }),
        makeField("total", "1080.00", { confidence: 0.45 }),
        makeField("due_date", null),
      ],
    });
    expect(screen.getByTitle("Reading confidence: 55% (low)")).toHaveTextContent("55%");
    expect(screen.getByTitle("Confidence: 97% (high)")).toHaveTextContent("Confidence: 97%, high");
    expect(screen.getByTitle("Confidence: 45% (low)")).toBeInTheDocument();
    expect(screen.getAllByText(/The reading of this value is uncertain/)).toHaveLength(1);
  });

  it("lists open exceptions with links", async () => {
    await open({ open_exceptions: [makeExceptionRow()] });
    const section = screen.getByRole("region", { name: "1 open exception" });
    expect(
      within(section).getByRole("link", { name: "Possible duplicate invoice" }),
    ).toHaveAttribute("href", "/exceptions/33");
  });

  it("explains why a document in an approved match cannot change", async () => {
    await open({ is_in_approved_match: true });
    expect(screen.getByText(/part of an approved match/)).toBeInTheDocument();
    expect(screen.getByLabelText("Total")).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: "Process again" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change type" })).not.toBeInTheDocument();
  });
});

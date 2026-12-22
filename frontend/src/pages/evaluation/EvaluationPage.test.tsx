import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { EvalRun, Role } from "../../api/types";
import { renderApp } from "../../test/renderApp";
import { setViewport } from "../../test/viewport";
import { differingPart } from "./metrics";
import {
  failure,
  fakeServer,
  makeEvalItem,
  makeEvalRun,
  makeMetrics,
  makeUser,
  pageOf,
} from "../../test/server";

const older = makeEvalRun({
  id: 2,
  started_at: "2026-11-20T09:00:00.000Z",
  source: "CLI",
  metrics: makeMetrics({
    invoice_number: { value: 0.81, numerator: 81, denominator: 100 },
  }),
});

const open = (
  role: Role = "viewer",
  runs: EvalRun[] = [makeEvalRun(), older],
  change: Parameters<typeof fakeServer>[0] = {},
  path = "/evaluation",
) => {
  const server = fakeServer({
    "GET /auth/me": { body: makeUser(role) },
    "GET /evaluation/runs": { body: pageOf(runs) },
    "GET /evaluation/runs/3": { body: runs.find((run) => run.id === 3) ?? makeEvalRun() },
    "GET /evaluation/runs/2": { body: older },
    "GET /evaluation/runs/3/items": { body: pageOf([makeEvalItem()]) },
    "GET /evaluation/runs/2/items": { body: pageOf([]) },
    "GET /evaluation/datasets": { body: [{ version: "v1", documents: 122, available: true }] },
    ...change,
  });
  return { server, ...renderApp(path) };
};

const tile = (title: string) => screen.getByRole("heading", { name: title }).closest("li")!;

it("shows each headline figure as a percentage with what it was counted from", async () => {
  open();
  expect(await screen.findByRole("heading", { level: 1, name: "Evaluation" })).toBeVisible();
  await screen.findByRole("heading", { name: "Results of run #3" });
  expect(within(tile("Invoice number accuracy")).getByText("92%")).toBeVisible();
  expect(within(tile("Invoice number accuracy")).getByText(/92 of 100/)).toBeVisible();
  expect(within(tile("Total amount accuracy")).getByText("95%")).toBeVisible();
  expect(within(tile("Duplicate precision")).getByText(/8 of 10 flagged pairs/)).toBeVisible();
  expect(within(tile("Duplicate recall")).getByText(/8 of 10 real duplicate pairs/)).toBeVisible();
  const matching = tile("Matching accuracy");
  expect(within(matching).getByText("86%")).toBeVisible();
  expect(within(matching).getByText("Auto-match precision")).toBeVisible();
  expect(within(matching).getByText("96%")).toBeVisible();
  expect(within(matching).getByText("2 of 50 pairs")).toBeVisible();
  const review = tile("Documents needing review");
  expect(within(review).getByText("25.4%")).toBeVisible();
  expect(within(review).getByText(/31 of 122 documents/)).toBeVisible();
});

it('shows "Not measured" and no number for a metric with nothing to count', async () => {
  const run = makeEvalRun({
    metrics: makeMetrics({
      duplicates: {
        value: null,
        numerator: 0,
        denominator: 0,
        precision: null,
        recall: null,
        tp: 0,
        fp: 0,
        fn: 0,
      },
    }),
  });
  open("viewer", [run]);
  await screen.findByRole("heading", { name: "Results of run #3" });
  for (const title of ["Duplicate precision", "Duplicate recall"]) {
    const card = tile(title);
    expect(within(card).getByText("Not measured")).toBeVisible();
    expect(card.textContent).not.toMatch(/\d/);
  }
});

it("compares runs in a chart with a table of the same figures", async () => {
  const { user } = open();
  await screen.findByRole("heading", { name: "Across runs" });
  await user.click(screen.getByText("Show these figures as a table"));
  const table = screen.getByRole("table", { name: "Headline figures of the last finished runs" });
  // It may scroll sideways, so a keyboard can reach it.
  const scroller = screen.getByRole("region", { name: "Headline figures by run" });
  expect(scroller).toHaveAttribute("tabindex", "0");
  expect(scroller).toContainElement(table);
  const rows = within(table).getAllByRole("row");
  // Oldest first.
  expect(within(rows[1]!).getByRole("rowheader")).toHaveTextContent("#2");
  expect(within(rows[1]!).getByText("81%")).toBeVisible();
  expect(within(rows[2]!).getByRole("rowheader")).toHaveTextContent("#3,");
  expect(within(rows[2]!).getByRole("rowheader")).toHaveTextContent("(chosen)");
});

it("lists what the AI got wrong and filters it by metric", async () => {
  const { server, user } = open();
  const table = await screen.findByRole("table", {
    name: "Items the AI got wrong, expected and actual values",
  });
  expect(within(table).getByText("invoices/inv-017.pdf")).toBeVisible();
  // Zero and the letter O look alike: monospace with a slashed zero, and the differing part marked.
  const cells = within(table).getAllByRole("cell");
  const expected = cells.find((cell) => cell.textContent === "NW-2026-0042");
  const actual = cells.find((cell) => cell.textContent === "NW-2026-OO42");
  expect(expected!.querySelector("mark")).toHaveTextContent(/^00$/);
  expect(actual!.querySelector("mark")).toHaveTextContent(/^OO$/);
  expect(expected!.querySelector(".font-mono")).toHaveClass("slashed-zero");
  const first = server.find("GET", "/evaluation/runs/3/items")[0]!.query;
  expect(first.getAll("outcome")).toEqual(["INCORRECT", "FP", "FN"]);
  expect(within(table).getByText("Invoice number")).toBeVisible();
  await user.selectOptions(screen.getByLabelText("Metric"), "TRANSACTION_MATCHING");
  await waitFor(() =>
    expect(server.find("GET", "/evaluation/runs/3/items").at(-1)!.query.get("metric_group")).toBe(
      "TRANSACTION_MATCHING",
    ),
  );
});

it("shows the run's model, prompt, OCR engine, commit, hardware and source", async () => {
  open();
  const details = await screen.findByRole("region", { name: /Run #3/ });
  for (const text of ["qwen2.5:7b", "invoice_v3+receipt_v2", "tesseract", "bae646b", "RTX 3060"]) {
    expect(within(details).getByText(text)).toBeVisible();
  }
  expect(within(details).getByText("Started in the app")).toBeVisible();
  expect(within(details).getByText("after 42 min")).toBeVisible();
});

it("shows the run's environment in words, never as raw keys or JSON", async () => {
  const manifest = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";
  const run = makeEvalRun({
    environment: {
      cpu: "Ryzen 7 5800X",
      cpu_count: 16,
      ram_gb: 32,
      gpu: null,
      os: "Windows-11-10.0.26300",
      python: "3.13.1",
      ollama: "0.5.4",
      source: "APP",
      durations_seconds: { upload: 12.34, processing: 83, matching: 3725 },
      mapping_confirmed_automatically: true,
      mappings_confirmed: 2,
      matching_settings: { auto_match_threshold: 0.9, date_window_days: 7, fee_tolerance: "2.50" },
      dataset_manifest_sha256: manifest,
      ocr_primary: "paddleocr",
      llm_timeout_seconds: 120,
      llm_max_concurrency: 1,
      invoices_without_payment: 20,
      shiny_new_fact: { a: 1 },
    },
  });
  const { user } = open("viewer", [run]);
  const details = await screen.findByRole("region", { name: /Run #3/ });
  const fact = (label: string) => within(details).getByText(label).closest("div")!;
  expect(fact("CPU cores")).toHaveTextContent("16");
  expect(fact("Memory")).toHaveTextContent("32 GB");
  expect(fact("Processor")).toHaveTextContent("Ryzen 7 5800X");
  expect(fact("Ollama")).toHaveTextContent("0.5.4");
  expect(fact("Main OCR engine")).toHaveTextContent("paddleocr");
  expect(fact("AI time limit per request")).toHaveTextContent("2 min 0 s");
  expect(fact("AI requests at a time")).toHaveTextContent("1");
  expect(fact("Invoices with no payment in the dataset")).toHaveTextContent("20");
  expect(fact("Column mappings")).toHaveTextContent("Confirmed automatically: 2");
  expect(fact("Dataset fingerprint")).toHaveTextContent(`${manifest.slice(0, 12)}…`);
  const steps = within(fact("Time per step")).getAllByRole("listitem");
  expect(steps.map((step) => step.textContent)).toEqual([
    "Upload: 12 s",
    "Processing: 1 min 23 s",
    "Matching: 1 h 2 min",
  ]);
  expect(fact("Shiny new fact")).toHaveTextContent("A: 1");
  // Already shown as "Started from", and empty values are left out.
  expect(within(details).queryByText("Source")).not.toBeInTheDocument();
  expect(within(details).queryByText("Graphics card")).not.toBeInTheDocument();
  // Settings are folded away until asked for.
  const summary = within(details).getByText("Matching settings", { selector: "summary" });
  expect(within(details).getByText("Auto match threshold")).not.toBeVisible();
  await user.click(summary);
  expect(within(details).getByText("Auto match threshold")).toBeVisible();
  expect(within(details).getByText("0.9")).toBeVisible();
  for (const raw of ["cpu_count", "ram_gb", "durations_seconds", "mappings_confirmed", "{"]) {
    expect(details).not.toHaveTextContent(raw);
  }
});

it("says that no column mapping was needed", async () => {
  open("viewer", [makeEvalRun({ environment: { mappings_confirmed: 0 } })]);
  const details = await screen.findByRole("region", { name: /Run #3/ });
  expect(within(details).getByText("Column mappings").closest("div")).toHaveTextContent(
    "None needed",
  );
});

it("switches runs with the run selector", async () => {
  const { user, address } = open();
  await screen.findByRole("heading", { name: "Results of run #3" });
  await user.selectOptions(screen.getByLabelText("Run"), "2");
  expect(await screen.findByRole("heading", { name: "Results of run #2" })).toBeVisible();
  expect(address()).toBe("/evaluation?run=2");
  expect(screen.getByText("Command line (run_eval.py)")).toBeVisible();
});

it("shows the progress of a running run and no figures", async () => {
  const running = makeEvalRun({
    status: "RUNNING",
    progress: 0.4,
    finished_at: null,
    metrics: null,
  });
  open("viewer", [running]);
  expect(await screen.findByText(/40% done/)).toBeVisible();
  expect(screen.getByRole("progressbar", { name: "Evaluation progress" })).toBeVisible();
  expect(
    screen.queryByRole("heading", { name: "Invoice number accuracy" }),
  ).not.toBeInTheDocument();
});

it("says that no evaluation has been run yet, without any numbers", async () => {
  open("viewer", []);
  const title = await screen.findByText("No evaluation has been run yet");
  expect(title).toBeVisible();
  expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  expect(
    screen.queryByRole("heading", { name: "Invoice number accuracy" }),
  ).not.toBeInTheDocument();
});

it("shows an error when the runs cannot be loaded", async () => {
  open("viewer", [], {
    "GET /evaluation/runs": failure(500, "INTERNAL_ERROR", "Runs could not be loaded."),
  });
  expect(await screen.findByText("Runs could not be loaded.")).toBeVisible();
});

it("lets only admins start a run", async () => {
  open("reviewer");
  await screen.findByRole("heading", { name: "Results of run #3" });
  expect(screen.queryByRole("button", { name: "Start run" })).not.toBeInTheDocument();
});

it("asks before starting a run and says that it takes a long time", async () => {
  const started = makeEvalRun({ id: 4, status: "RUNNING", progress: 0, metrics: null });
  const { server, user } = open("admin", [makeEvalRun()], {
    "POST /evaluation/runs": { status: 202, body: started },
  });
  await user.click(await screen.findByRole("button", { name: "Start run" }));
  const dialog = screen.getByRole("dialog", { name: "Start an evaluation run?" });
  expect(within(dialog).getByText(/tens of minutes/)).toBeVisible();
  expect(within(dialog).getByText(/slower/)).toBeVisible();
  expect(server.find("POST", "/evaluation/runs")).toHaveLength(0);
  server.on("GET /evaluation/runs", { body: pageOf([started, makeEvalRun()]) });
  server.on("GET /evaluation/runs/4", { body: started });
  await user.click(within(dialog).getByRole("button", { name: "Start run" }));
  await waitFor(() => expect(server.find("POST", "/evaluation/runs")).toHaveLength(1));
  expect(await screen.findByText("Evaluation run started")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(await screen.findByText(/Run #4 is running/)).toBeVisible();
});

it("shows why a run cannot start", async () => {
  const { user } = open("admin", [makeEvalRun()], {
    "POST /evaluation/runs": failure(
      409,
      "JOB_ALREADY_RUNNING",
      "An evaluation run is already going.",
    ),
  });
  await user.click(await screen.findByRole("button", { name: "Start run" }));
  const dialog = screen.getByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Start run" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "An evaluation run is already going.",
  );
});

it("lets an admin start the first run from the empty page", async () => {
  open("admin", []);
  expect(await screen.findByText("No evaluation has been run yet")).toBeVisible();
  expect(screen.getByRole("button", { name: "Start run" })).toBeVisible();
});

it("shows failed items as cards on phones", async () => {
  setViewport(390);
  open();
  const list = await screen.findByRole("list", {
    name: "Items the AI got wrong, expected and actual values",
  });
  const actual = within(list).getByText("AI result").nextElementSibling;
  expect(actual).toHaveTextContent("NW-2026-OO42");
  expect(actual).toBeVisible();
});

it("says how many matching errors come from duplicate copies", async () => {
  open();
  await screen.findByRole("heading", { name: "Results of run #3" });
  const matching = tile("Matching accuracy");
  expect(
    within(matching).getByText("Errors from a duplicate's copy").nextSibling,
  ).toHaveTextContent("3");
});

it.each([
  ["GFM4O215", "GFM40215", [4, 5]],
  ["INV-1", "INV-12", [5, 5]],
  ["INV-12", "INV-1", [5, 6]],
  ["abc", "xyz", null],
])("finds where %s differs from %s", (value, other, part) => {
  expect(differingPart(value, other)).toEqual(part);
});

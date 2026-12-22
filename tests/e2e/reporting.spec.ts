// Phase 4: exports, the audit log and the evaluation dashboard (spec 13.4 scenario 1 ends with an
// Excel export that downloads). Set-up goes through the API; what a person does goes through the page.
import { expect, test, type Page, type TestInfo } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { expectNoHorizontalScroll, logIn, makePdf } from "./helpers";

const HEADERS = { "X-Requested-With": "documatch" };
const READING = new Set(["UPLOADED", "QUEUED", "OCR_RUNNING", "EXTRACTING"]);

/** A batch with one invoice that the fake model reads, and matching run once. */
async function batchWithInvoice(page: Page, name: string): Promise<number> {
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  const created = await page.request.post("/api/v1/batches", { headers: HEADERS, data: { name, currency: "USD" } });
  expect(created.ok()).toBe(true);
  const batchId: number = (await created.json()).id;

  const lines = ["TAX INVOICE", "Supplier: =Formula Ltd", "Invoice number: R-7001", "Invoice date: 2026-01-10",
    "Due date: 2026-02-09", "Subtotal: 250.00", "Tax: 0.00", "Total: 250.00", `Copy ${name}`];
  const form = new FormData();
  form.append("files", new Blob([new Uint8Array(makePdf(lines))], { type: "application/pdf" }), "invoice.pdf");
  const sent = await page.request.post(`/api/v1/batches/${batchId}/documents`, { headers: HEADERS, multipart: form });
  expect(sent.status(), await sent.text()).toBe(202);
  await expect
    .poll(async () => {
      const items = (await (await page.request.get(`/api/v1/batches/${batchId}/documents`)).json()).items;
      return items.length === 1 && !READING.has(items[0].status);
    }, { timeout: 30_000 })
    .toBe(true);
  const run = await page.request.post(`/api/v1/batches/${batchId}/matching-runs`, { headers: HEADERS });
  expect(run.status(), await run.text()).toBe(202);
  await expect
    .poll(async () => {
      const { matching } = await (await page.request.get(`/api/v1/batches/${batchId}/summary`)).json();
      return matching.job === null && matching.last_run?.status === "SUCCEEDED";
    }, { timeout: 30_000 })
    .toBe(true);
  return batchId;
}

/** The main places: in the side bar on a desktop, under "More" on a phone. */
async function openMain(page: Page, label: "Audit" | "Evaluation") {
  const link = page.getByRole("link", { name: label, exact: true }).filter({ visible: true });
  if ((await link.count()) > 0) {
    await link.first().click();
  } else {
    await page.getByRole("button", { name: /^More/ }).click();
    await page.getByRole("list", { name: "More pages" }).getByRole("link", { name: label, exact: true }).click();
  }
  await expect(page.getByRole("heading", { level: 1, name: label === "Audit" ? "Audit log" : "Evaluation" })).toBeVisible();
}

async function check(page: Page, info: TestInfo, name: string) {
  await page.waitForLoadState("networkidle");
  await expectNoHorizontalScroll(page);
  await page.screenshot({ path: info.outputPath(`${name}.png`), fullPage: true });
}

test("a reviewer exports Excel and PDF, and the files download", async ({ page }, info) => {
  const batchId = await batchWithInvoice(page, `Export ${info.project.name}`);
  await page.goto(`/batches/${batchId}`);
  await page.getByRole("link", { name: "Export", exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Exports" })).toBeVisible();

  const downloads = page.getByRole("link", { name: /^Download/ }).filter({ visible: true });
  for (const [count, [button, magic]] of ([["Export Excel", "PK"], ["Export PDF", "%PDF"]] as const).entries()) {
    await page.getByRole("button", { name: button }).click();
    // Newest first: once this export is ready, its link is the first of count + 1.
    await expect(downloads).toHaveCount(count + 1, { timeout: 30_000 });
    const download = downloads.first();
    const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
    const path = await file.path();
    const bytes = await readFile(path);
    expect(bytes.subarray(0, magic.length).toString("latin1")).toBe(magic);
    expect(file.suggestedFilename()).toMatch(new RegExp(`^documatch-${batchId}-\\d+\\.(xlsx|pdf)$`));
  }
  await check(page, info, "1-exports");
});

test("the audit log shows what happened and the chain verifies", async ({ page }, info) => {
  const batchId = await batchWithInvoice(page, `Audit ${info.project.name}`);
  await page.goto("/batches");
  await openMain(page, "Audit");

  await page.getByLabel("Action").selectOption({ value: "BATCH_CREATED" });
  // Wait for the filtered list, so that the click does not land on the list it replaces.
  await expect(page).toHaveURL(/action=BATCH_CREATED/);
  await page.waitForLoadState("networkidle");
  const entry = page.getByRole("listitem").filter({ hasText: `Audit ${info.project.name}` }).first();
  await expect(entry).toBeVisible();
  await entry.getByRole("button", { name: /Show details/ }).click();
  await expect(entry.getByRole("table")).toBeVisible();
  await check(page, info, "1-audit-entry");

  await page.getByRole("button", { name: "Verify chain" }).click();
  await expect(page.getByText(/The chain is intact/)).toBeVisible();

  // Every change to the batch is in its own trail.
  const trail = await (await page.request.get(`/api/v1/audit?batch_id=${batchId}&page_size=200`)).json();
  const actions = new Set(trail.items.map((item: { action: string }) => item.action));
  for (const action of ["BATCH_CREATED", "DOCUMENT_UPLOADED", "EXTRACTION_COMPLETED", "MATCHING_RUN_COMPLETED"]) {
    expect(actions).toContain(action);
  }
  await check(page, info, "2-audit-verified");
});

test("the evaluation page shows no figures before a run, and asks before starting one", async ({ page }, info) => {
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  const runs = await (await page.request.get("/api/v1/evaluation/runs")).json();
  test.skip(runs.total > 0, "a run exists in this database");

  await openMain(page, "Evaluation");
  await expect(page.getByText("No evaluation has been run yet")).toBeVisible();
  await expect(page.getByText(/\d+(\.\d+)?\s?%/)).toHaveCount(0);
  await page.getByRole("button", { name: "Start run" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(/tens of minutes/);
  await check(page, info, "1-evaluation-confirm");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
  expect((await (await page.request.get("/api/v1/evaluation/runs")).json()).total).toBe(0);
});

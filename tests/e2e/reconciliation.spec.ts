// Phase 3: matching invoices with payments, deciding suggestions and exceptions (spec 13.4).
// Every test makes its own batch. Set-up that other tests already cover in the browser (uploads,
// waiting for documents to be read) goes through the API, so the run stays fast.
import { expect, test, type Locator, type Page, type TestInfo } from "@playwright/test";
import { ADMIN, expectNoHorizontalScroll, logIn, makePdf } from "./helpers";

const HEADERS = { "X-Requested-With": "documatch" };
const READING = new Set(["UPLOADED", "QUEUED", "OCR_RUNNING", "EXTRACTING"]);

type Upload = { name: string; mimeType: string; buffer: Buffer };

/** An invoice that the fake model reads line by line. */
function invoice(name: string, lines: Record<string, string>, unique: string): Upload {
  const text = ["TAX INVOICE", ...Object.entries(lines).map(([label, value]) => `${label}: ${value}`)];
  return { name, mimeType: "application/pdf", buffer: makePdf([...text, `Copy ${unique}`]) };
}

function listing(name: string, rows: string[][]): Upload {
  const csv = ["Date,Details,Amount", ...rows.map((row) => row.join(","))].join("\n") + "\n";
  return { name, mimeType: "text/csv", buffer: Buffer.from(csv) };
}

async function newBatch(page: Page, name: string): Promise<number> {
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  const created = await page.request.post("/api/v1/batches", { headers: HEADERS, data: { name, currency: "USD" } });
  expect(created.ok()).toBe(true);
  return (await created.json()).id;
}

async function upload(page: Page, batchId: number, files: Upload[]) {
  const form = new FormData();
  for (const file of files) form.append("files", new Blob([new Uint8Array(file.buffer)], { type: file.mimeType }), file.name);
  const sent = await page.request.post(`/api/v1/batches/${batchId}/documents`, { headers: HEADERS, multipart: form });
  expect(sent.status(), await sent.text()).toBe(202);
}

type DocumentRow = { id: number; filename: string; status: string };

async function documents(page: Page, batchId: number): Promise<DocumentRow[]> {
  const response = await page.request.get(`/api/v1/batches/${batchId}/documents?page_size=100`);
  return (await response.json()).items;
}

/** Waits until every document is read and returns them. */
async function readDocuments(page: Page, batchId: number, count: number): Promise<DocumentRow[]> {
  let rows: DocumentRow[] = [];
  await expect
    .poll(
      async () => {
        rows = await documents(page, batchId);
        return rows.length === count && rows.every((row) => !READING.has(row.status));
      },
      { timeout: 30_000 },
    )
    .toBe(true);
  return rows;
}

async function summary(page: Page, batchId: number) {
  return (await page.request.get(`/api/v1/batches/${batchId}/summary`)).json();
}

async function runMatching(page: Page, batchId: number) {
  const before = (await summary(page, batchId)).matching.last_run?.id ?? 0;
  const started = await page.request.post(`/api/v1/batches/${batchId}/matching-runs`, { headers: HEADERS });
  expect(started.status(), await started.text()).toBe(202);
  await waitForRun(page, batchId, before);
}

async function waitForRun(page: Page, batchId: number, after: number) {
  await expect
    .poll(
      async () => {
        const { matching } = await summary(page, batchId);
        const run = matching.last_run;
        return matching.job === null && run !== null && run.id > after ? run.status : "running";
      },
      { timeout: 30_000 },
    )
    .toBe("SUCCEEDED");
}

/** Goes to a page of the batch the way a person would: the side bar, or the bars of the phone. */
async function open(page: Page, label: "Overview" | "Documents" | "Reconciliation" | "Exceptions") {
  await page.getByRole("link", { name: label, exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

async function tab(page: Page, name: string) {
  await page.getByRole("tab", { name: new RegExp(`^${name}`) }).click();
}

const matchList = (page: Page) => page.getByRole("list", { name: "Matches" });
const matchItem = (page: Page, text: string | RegExp) =>
  matchList(page).locator(":scope > li").filter({ hasText: text });

/** Screenshot for the record, and no page may scroll sideways. */
async function check(page: Page, info: TestInfo, name: string) {
  await page.waitForLoadState("networkidle");
  await expectNoHorizontalScroll(page);
  await page.screenshot({ path: info.outputPath(`${name}.png`), fullPage: true });
}

/** On phones the action bar stays in view above the tab bar without scrolling. */
async function expectSticky(page: Page, info: TestInfo, bar: Locator) {
  await expect(bar).toBeVisible();
  if (info.project.name !== "phone") return;
  await page.evaluate(() => window.scrollTo(0, 0));
  await expect(bar).toBeInViewport();
  const box = await bar.boundingBox();
  const tabBar = await page.getByRole("navigation", { name: "Main" }).boundingBox();
  expect(box && tabBar && box.y + box.height <= tabBar.y + 1).toBe(true);
  // Messages appear above the bar, however tall it is, and never cover its buttons.
  const toastsEnd = await page.evaluate(() => {
    const area = [...document.querySelectorAll("[aria-live=polite]")].find(
      (element) => getComputedStyle(element).position === "fixed",
    );
    return area?.getBoundingClientRect().bottom ?? null;
  });
  expect(toastsEnd).not.toBeNull();
  expect(box && toastsEnd !== null && toastsEnd <= box.y).toBe(true);
}

const summaryTile = (page: Page, label: string) =>
  page.getByRole("list", { name: "Summary" }).getByRole("link").filter({ hasText: label });

test("upload, run matching, approve a suggestion and an exception, see the figures change", async ({ page }, info) => {
  const device = info.project.name;
  const batchId = await newBatch(page, `Reconcile ${device}`);

  // Upload through the file picker, as a person does.
  await page.goto(`/batches/${batchId}/upload`);
  await page.getByLabel("Choose files").setInputFiles([
    invoice("northwind.pdf", {
      Supplier: "Northwind Supplies", "Invoice number": "INV-1001", "Invoice date": "2026-01-08",
      "Due date": "2026-02-07", Subtotal: "1000.00", Tax: "80.00", Total: "1080.00",
    }, device),
    invoice("contoso.pdf", {
      Supplier: "Contoso Ltd", "Invoice number": "C-2002", "Invoice date": "2026-01-10",
      "Due date": "2026-02-09", Subtotal: "500.00", Tax: "0.00", Total: "500.00",
    }, device),
    invoice("fabrikam.pdf", {
      Supplier: "Fabrikam Inc", "Invoice number": "F-3003", "Invoice date": "2026-01-12",
      "Due date": "2026-02-11", Subtotal: "250.00", Tax: "0.00", Total: "250.00",
    }, device),
    listing("bank.csv", [
      ["2026-01-20", "NORTHWIND SUPPLIES INV-1001", "-1080.00"],
      ["2026-01-22", "CONTOSO LTD", "-500.00"],
    ]),
  ]);
  await page.getByRole("button", { name: /^Upload/ }).click();
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(4);
  await readDocuments(page, batchId, 4);

  await open(page, "Overview");
  const run = page.getByRole("button", { name: "Run matching" });
  await expect(run).toBeEnabled({ timeout: 20_000 });
  await expect(summaryTile(page, "Reconciled value")).toContainText("Not matched yet");
  await check(page, info, "1-overview-before");
  await run.click();
  // The results arrive through the live connection.
  await expect(summaryTile(page, "Reconciled value")).toContainText("1 of 3 invoices paid in full", { timeout: 30_000 });
  await expect(summaryTile(page, "Open exceptions")).toContainText("1");
  await check(page, info, "2-overview-after-run");

  // Automatic match.
  await open(page, "Reconciliation");
  await expect(page.getByRole("heading", { level: 1, name: "Reconciliation" })).toBeVisible();
  const auto = matchItem(page, "INV-1001");
  await expect(auto).toContainText("Matched automatically");
  await expect(auto.getByRole("button", { name: "Unmatch" })).toBeVisible();
  await check(page, info, "3-matched");

  // Suggested match: approve.
  await tab(page, "Needs approval");
  const suggestion = matchItem(page, "C-2002");
  await expect(suggestion).toContainText("Suggested");
  await expect(suggestion).toContainText("Needs a person, not met: score high enough");
  await check(page, info, "4-needs-approval");
  await suggestion.getByRole("button", { name: "Approve" }).click();
  const approveDialog = page.getByRole("dialog");
  await expect(approveDialog).toContainText("Approve this match?");
  await approveDialog.getByRole("button", { name: "Approve" }).click();
  await expect(approveDialog).toBeHidden();
  await expect(matchList(page)).toBeHidden();
  await expect(page.getByText("Nothing to approve")).toBeVisible();
  await tab(page, "Matched");
  await expect(matchItem(page, "C-2002")).toContainText("Approved");

  // The invoice without a payment is an exception: approve it with a note.
  await open(page, "Exceptions");
  await expect(page.getByRole("heading", { level: 1, name: "Exceptions" })).toBeVisible();
  const missing = page.getByRole("listitem").filter({ hasText: "F-3003" });
  await expect(missing.getByRole("link", { name: "Invoice without payment" })).toBeVisible();
  await check(page, info, "5-exceptions");
  await missing.getByRole("link", { name: "Invoice without payment" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Invoice without payment" })).toBeVisible();
  const decide = page.getByRole("region", { name: "Decide" });
  await expectSticky(page, info, decide);
  await check(page, info, "6-exception");
  await decide.getByRole("button", { name: "Approve" }).click();
  const noteDialog = page.getByRole("dialog");
  await noteDialog.getByRole("button", { name: "Approve" }).click();
  await expect(noteDialog.getByText(/Write a short note/)).toBeVisible();
  await noteDialog.getByRole("textbox", { name: "Note" }).fill("Due next month, paid by card.");
  await noteDialog.getByRole("button", { name: "Approve" }).click();
  await expect(noteDialog).toBeHidden();
  await expect(page.getByText("“Due next month, paid by card.”")).toBeVisible();
  await expect(page.getByRole("region", { name: "Decide" })).toHaveCount(0);

  // The overview figures follow the decisions.
  await open(page, "Overview");
  await expect(summaryTile(page, "Reconciled value")).toContainText("2 of 3 invoices paid in full");
  await expect(summaryTile(page, "Reconciled value")).toContainText("1,580.00");
  await expect(summaryTile(page, "Open exceptions")).toContainText("Nothing waiting");
  await expect(page.getByRole("link", { name: "1 invoice unmatched or partly paid" })).toBeVisible();
  await check(page, info, "7-overview-after-decisions");
});

test("a wrong total is corrected, the document verified, and matching then reconciles the invoice", async ({ page }, info) => {
  const phone = info.project.name === "phone";
  const batchId = await newBatch(page, `Correct ${info.project.name}`);
  await upload(page, batchId, [
    invoice("typo.pdf", {
      Supplier: "Northwind Supplies", "Invoice number": "INV-2001", "Invoice date": "2026-01-08",
      "Due date": "2026-02-07", Subtotal: "1000.00", Tax: "80.00", Total: "1800.00",
    }, info.project.name),
    listing("bank.csv", [["2026-01-20", "NORTHWIND SUPPLIES INV-2001", "-1080.00"]]),
  ]);
  await readDocuments(page, batchId, 2);
  await runMatching(page, batchId);

  await page.goto(`/batches/${batchId}`);
  await expect(summaryTile(page, "Reconciled value")).toContainText("0 of 1 invoice paid in full");

  await open(page, "Documents");
  await page.getByRole("link", { name: "typo.pdf" }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "typo.pdf" })).toBeVisible();
  if (phone) await page.getByRole("tab", { name: "Fields" }).click();
  const total = page.getByLabel("Total", { exact: true });
  await expect(total).toHaveValue("1800.00");
  await total.fill("1080.00");
  await page.getByRole("button", { name: "Save corrections" }).click();
  await expect(page.getByRole("button", { name: "Mark verified" })).toBeEnabled();
  await page.getByRole("button", { name: "Mark verified" }).click();
  await expect(page.getByText("Verified", { exact: true }).filter({ visible: true }).first()).toBeVisible();
  await check(page, info, "1-corrected");

  await open(page, "Overview");
  await expect(page.getByText(/Documents or settings have changed since the last run/)).toBeVisible();
  await page.getByRole("button", { name: "Run matching" }).click();
  await expect(summaryTile(page, "Reconciled value")).toContainText("1 of 1 invoice paid in full", { timeout: 30_000 });
  await open(page, "Reconciliation");
  await expect(matchItem(page, "INV-2001")).toContainText("Matched automatically");
  await check(page, info, "2-reconciled");
});

test("a match by hand that breaks a rule needs a justification, and is then accepted", async ({ page }, info) => {
  const batchId = await newBatch(page, `By hand ${info.project.name}`);
  await upload(page, batchId, [
    invoice("litware.pdf", {
      Supplier: "Litware Inc", "Invoice number": "L-4004", "Invoice date": "2026-01-05",
      "Due date": "2026-02-04", Subtotal: "300.00", Tax: "0.00", Total: "300.00",
    }, info.project.name),
    // Half a year later, and the description names neither the supplier nor the invoice.
    listing("bank.csv", [["2026-06-30", "CARD 88123", "-300.00"]]),
  ]);
  await readDocuments(page, batchId, 2);
  await runMatching(page, batchId);

  await page.goto(`/batches/${batchId}/reconciliation`);
  await tab(page, "Unmatched invoices");
  await page.getByRole("button", { name: "Find match" }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Match by hand" })).toBeVisible();
  await page.getByRole("checkbox", { name: /^Use payment CARD 88123/ }).check();
  await expect(page.getByText("This match does not pass every rule:")).toBeVisible();
  const bar = page.getByRole("region", { name: "Create the match" });
  await expectSticky(page, info, bar);
  await check(page, info, "1-match-by-hand");

  await bar.getByRole("button", { name: "Create match" }).click();
  await expect(page.getByText("Explain why this match is right although a rule fails.")).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Justification" })).toBeFocused();
  await expect(page).toHaveURL(/\/match\/new/);

  await page.getByRole("textbox", { name: "Justification" }).fill("Paid late by card; confirmed with Litware.");
  await bar.getByRole("button", { name: "Create match" }).click();
  await expect(page).toHaveURL(/tab=matched&match=\d+/);
  const made = matchItem(page, "L-4004");
  await expect(made).toContainText("Approved");
  await expect(made).toContainText("Paid late by card; confirmed with Litware.");
  await check(page, info, "2-created");
});

/** One invoice and two equal payments to its supplier: the rules cannot choose, so the AI explains. */
async function ambiguousBatch(page: Page, name: string, unique: string): Promise<number> {
  const batchId = await newBatch(page, name);
  await upload(page, batchId, [
    invoice("contoso.pdf", {
      Supplier: "Contoso Ltd", "Invoice number": "C-5005", "Invoice date": "2026-01-10",
      "Due date": "2026-02-09", Subtotal: "500.00", Tax: "0.00", Total: "500.00",
    }, unique),
    listing("bank.csv", [
      ["2026-01-15", "CONTOSO LTD", "-500.00"],
      ["2026-01-25", "CONTOSO LTD", "-500.00"],
      ["2026-01-26", "TRF RENT 4471", "-900.00"],
    ]),
  ]);
  await readDocuments(page, batchId, 2);
  await runMatching(page, batchId);
  return batchId;
}

type MatchRow = { id: number; status: string; transactions: { id: number }[] };

async function matches(page: Page, batchId: number, status: string): Promise<MatchRow[]> {
  return (await (await page.request.get(`/api/v1/batches/${batchId}/matches?status=${status}`)).json()).items;
}

test("the AI explains a close call; a rejected suggestion does not come back", async ({ page }, info) => {
  const batchId = await ambiguousBatch(page, `Reject ${info.project.name}`, info.project.name);
  const [suggested] = await matches(page, batchId, "SUGGESTED");
  expect(suggested).toBeDefined();
  const rejectedLine = suggested.transactions[0].id;

  // The model was asked (about "TRF RENT 4471" and for the explanation) and answered.
  expect((await summary(page, batchId)).matching.last_run.stats.ai_available).toBe(true);

  await page.goto(`/batches/${batchId}/reconciliation?tab=approval`);
  const item = matchItem(page, "C-5005");
  await item.getByRole("button", { name: /^Show details/ }).click();
  const ai = item.getByRole("region", { name: "AI explanation, written by AI" });
  await expect(ai).toContainText("Prefers A");
  await expect(ai).toContainText("It can be wrong and decides nothing");
  await check(page, info, "1-ai-explanation");

  await item.getByRole("button", { name: "Reject" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("textbox", { name: "Note" }).fill("Paid twice; this one is the refund case.");
  await dialog.getByRole("button", { name: "Reject" }).click();
  await expect(dialog).toBeHidden();

  const before = (await summary(page, batchId)).matching.last_run.id;
  await open(page, "Overview");
  await page.getByRole("button", { name: "Run matching" }).click();
  await waitForRun(page, batchId, before);
  await open(page, "Reconciliation");

  const again = await matches(page, batchId, "SUGGESTED");
  expect(again.some((match) => match.transactions.some((line) => line.id === rejectedLine))).toBe(false);
  await tab(page, "Rejected");
  await expect(matchItem(page, "C-5005")).toContainText("Rejected");
  await expect(matchItem(page, "C-5005").getByRole("button", { name: "Undo rejection" })).toBeVisible();
  await check(page, info, "2-rejected");
});

test("a viewer sees the results but no decision buttons", async ({ page }, info) => {
  const batchId = await ambiguousBatch(page, `Viewer ${info.project.name}`, `viewer ${info.project.name}`);
  const viewer = { username: `viewer-${info.project.name}`, display_name: "Vera Viewer", password: ADMIN.password };
  const created = await page.request.post("/api/v1/users", { headers: HEADERS, data: { ...viewer, role: "viewer" } });
  expect(created.status(), await created.text()).toBe(201);
  const [exception] = (await (await page.request.get(`/api/v1/batches/${batchId}/exceptions`)).json()).items;
  expect(exception).toBeDefined();

  await page.context().clearCookies();
  await logIn(page, viewer.username, viewer.password);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();

  await page.goto(`/batches/${batchId}`);
  await expect(summaryTile(page, "Reconciled value")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run matching" })).toHaveCount(0);

  await open(page, "Reconciliation");
  await tab(page, "Needs approval");
  const item = matchItem(page, "C-5005");
  await expect(item).toContainText("Suggested");
  for (const name of ["Approve", "Reject", "Unmatch", "Find match", "Match by hand", "Run matching"]) {
    await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
  }
  await check(page, info, "1-viewer-reconciliation");

  await page.goto(`/exceptions/${exception.id}`);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Decide" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);

  await page.goto(`/batches/${batchId}/match/new`);
  await expect(page.getByText("Only reviewers and admins can match by hand.")).toBeVisible();
  await check(page, info, "2-viewer-match-by-hand");
});

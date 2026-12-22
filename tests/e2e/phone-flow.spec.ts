// Phase 5, AC-13: the core flow on the narrowest phone, all through the page as a person would do
// it: upload, review a document, approve a match, decide an exception, export.
import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { expectNoHorizontalScroll, logIn, makePdf, watchForeignRequests } from "./helpers";

function invoice(name: string, lines: Record<string, string>, unique: string) {
  const text = ["TAX INVOICE", ...Object.entries(lines).map(([label, value]) => `${label}: ${value}`), `Copy ${unique}`];
  return { name, mimeType: "application/pdf", buffer: makePdf(text) };
}

async function open(page: Page, label: string) {
  await page.getByRole("link", { name: label, exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

const tile = (page: Page, label: string) =>
  page.getByRole("list", { name: "Summary" }).getByRole("link").filter({ hasText: label });

test("upload, review, approve a match, decide an exception and export on a 360 px phone", async ({ page }, info) => {
  test.setTimeout(180_000);
  const foreign = watchForeignRequests(page, info);
  const device = info.project.name;
  const name = `Phone flow ${device}`;

  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  await page.getByRole("button", { name: "New batch" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Batch name").fill(name);
  await dialog.getByLabel("Currency").fill("USD");
  await expectNoHorizontalScroll(page);
  await dialog.getByRole("button", { name: "Create batch" }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();

  // Upload.
  await page.getByRole("link", { name: "Upload documents" }).filter({ visible: true }).first().click();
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
      Supplier: "illegible", "Invoice number": "F-3003", "Invoice date": "2026-01-12",
      "Due date": "2026-02-11", Subtotal: "250.00", Tax: "0.00", Total: "250.00",
    }, device),
    {
      name: "bank.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("Date,Details,Amount\n2026-01-20,NORTHWIND SUPPLIES INV-1001,-1080.00\n2026-01-22,CONTOSO LTD,-500.00\n"),
    },
  ]);
  await expectNoHorizontalScroll(page);
  await page.getByRole("button", { name: /^Upload/ }).click();
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(4);

  // Review the document whose supplier the model invented.
  await page.getByRole("link", { name: "View documents" }).first().click();
  await expect(page.getByText("Needs review", { exact: true }).filter({ visible: true }).first()).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: "fabrikam.pdf" }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "fabrikam.pdf" })).toBeVisible();
  await page.getByRole("tab", { name: "Fields" }).click();
  await page.getByLabel("Supplier", { exact: true }).fill("Fabrikam Inc");
  await expectNoHorizontalScroll(page);
  await page.getByRole("button", { name: "Save corrections" }).click();
  await expect(page.getByRole("button", { name: "Mark verified" })).toBeEnabled();
  await page.getByRole("button", { name: "Mark verified" }).click();
  await expect(page.getByText("Verified", { exact: true }).filter({ visible: true }).first()).toBeVisible();

  // Run matching from the overview, once every document is read.
  await open(page, "Overview");
  const run = page.getByRole("button", { name: "Run matching" });
  await expect(run).toBeEnabled({ timeout: 30_000 });
  await run.click();
  await expect(tile(page, "Reconciled value")).toContainText("1 of 3 invoices paid in full", { timeout: 30_000 });
  await expectNoHorizontalScroll(page);

  // Approve the suggested match.
  await open(page, "Reconciliation");
  await page.getByRole("tab", { name: /^Needs approval/ }).click();
  const suggestion = page.getByRole("list", { name: "Matches" }).locator(":scope > li").filter({ hasText: "C-2002" });
  await expect(suggestion).toContainText("Suggested");
  await expectNoHorizontalScroll(page);
  await suggestion.getByRole("button", { name: "Approve" }).click();
  const approve = page.getByRole("dialog");
  await approve.getByRole("button", { name: "Approve" }).click();
  await expect(approve).toBeHidden();
  await expect(page.getByText("Nothing to approve")).toBeVisible();

  // Decide the exception: the invoice that nothing paid.
  await open(page, "Exceptions");
  await page.getByRole("listitem").filter({ hasText: "F-3003" }).getByRole("link", { name: "Invoice without payment" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Invoice without payment" })).toBeVisible();
  await expectNoHorizontalScroll(page);
  await page.getByRole("region", { name: "Decide" }).getByRole("button", { name: "Approve" }).click();
  const note = page.getByRole("dialog");
  await note.getByRole("textbox", { name: "Note" }).fill("Paid by card next month.");
  await expectNoHorizontalScroll(page);
  await note.getByRole("button", { name: "Approve" }).click();
  await expect(note).toBeHidden();
  await expect(page.getByText("“Paid by card next month.”")).toBeVisible();

  // Export, and the file downloads.
  await open(page, "Overview");
  await expect(tile(page, "Reconciled value")).toContainText("2 of 3 invoices paid in full");
  await open(page, "Exports");
  await page.getByRole("button", { name: "Export Excel" }).click();
  const download = page.getByRole("link", { name: /^Download/ }).filter({ visible: true });
  await expect(download).toHaveCount(1, { timeout: 30_000 });
  await expectNoHorizontalScroll(page);
  const [file] = await Promise.all([page.waitForEvent("download"), download.first().click()]);
  expect((await readFile(await file.path())).subarray(0, 2).toString("latin1")).toBe("PK");

  expect(foreign, "requests to other hosts").toEqual([]);
});

import { expect, test, type Page } from "@playwright/test";
import { expectNoHorizontalScroll, logIn, makePdf } from "./helpers";

async function openNewBatch(page: Page, name: string): Promise<number> {
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  const created = await page.request.post("/api/v1/batches", {
    headers: { "X-Requested-With": "documatch" },
    data: { name, currency: "USD" },
  });
  return (await created.json()).id;
}

async function uploadAndOpen(page: Page, batchId: number, file: { name: string; mimeType: string; buffer: Buffer }, status: string) {
  await page.goto(`/batches/${batchId}/upload`);
  await page.getByLabel("Choose files").setInputFiles(file);
  await page.getByRole("button", { name: /^Upload/ }).click();
  await page.getByRole("link", { name: "View documents" }).first().click();
  // No reload: the status has to arrive through the live connection.
  await expect(page.getByText(status, { exact: true }).filter({ visible: true }).first()).toBeVisible({ timeout: 20_000 });
  await page.getByRole("link", { name: file.name }).filter({ visible: true }).first().click();
}

test("an invented value is held for review, corrected and verified", async ({ page }, info) => {
  const phone = info.project.name === "phone";
  const number = `INV-${phone ? 77 : 42}`;
  const batchId = await openNewBatch(page, `Review ${info.project.name}`);
  const pdf = makePdf([
    "TAX INVOICE",
    "Supplier: illegible",
    `Invoice number: ${number}`,
    "Invoice date: 2026-01-08",
    "Due date: 2026-02-07",
    "Subtotal: 1000.00",
    "Tax: 80.00",
    "Total: 1080.00",
  ]);
  await uploadAndOpen(page, batchId, { name: "invoice.pdf", mimeType: "application/pdf", buffer: pdf }, "Needs review");

  await expect(page.getByRole("heading", { level: 1, name: "invoice.pdf" })).toBeVisible();
  if (phone) await page.getByRole("tab", { name: "Fields" }).click();
  await expect(page.getByLabel("Invoice number", { exact: true })).toHaveValue(number);
  await expect(page.getByLabel("Total", { exact: true })).toHaveValue("1080.00");
  await expectNoHorizontalScroll(page);
  await page.screenshot({ path: info.outputPath("review.png") });

  await page.getByLabel("Supplier", { exact: true }).fill("Northwind Supplies Ltd.");
  await page.getByRole("button", { name: "Save corrections" }).click();
  await expect(page.getByRole("button", { name: "Mark verified" })).toBeEnabled();
  await page.getByRole("button", { name: "Mark verified" }).click();
  await expect(page.getByText("Verified", { exact: true }).filter({ visible: true }).first()).toBeVisible();

  await page.reload();
  if (phone) await page.getByRole("tab", { name: "Fields" }).click();
  await expect(page.getByLabel("Supplier", { exact: true })).toHaveValue("Northwind Supplies Ltd.");

  await page.goto(`/batches/${batchId}/data`);
  await expect(page.getByRole("heading", { level: 1, name: "Data" })).toBeVisible();
  await expect(page.getByText(number).filter({ visible: true }).first()).toBeVisible();
  await expectNoHorizontalScroll(page);
});

test("unclear dates in a spreadsheet are asked about, not guessed", async ({ page }, info) => {
  const batchId = await openNewBatch(page, `Listing ${info.project.name}`);
  const csv = "Date,Details,Amount\n03/04/2026,Northwind Supplies,-1080.00\n05/04/2026,Customer payment,250.00\n";
  await uploadAndOpen(page, batchId, { name: "listing.csv", mimeType: "text/csv", buffer: Buffer.from(csv) }, "Columns needed");
  if (!page.url().endsWith("/mapping")) await page.locator('a[href$="/mapping"]').filter({ visible: true }).first().click();

  await expect(page.getByRole("heading", { level: 1, name: "Match columns" })).toBeVisible();
  await page.getByLabel(/date format/i).selectOption("%d/%m/%Y");
  await expectNoHorizontalScroll(page);
  await page.screenshot({ path: info.outputPath("mapping.png") });
  await page.getByRole("button", { name: "Import rows" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "listing.csv" })).toBeVisible();

  const rows = await (await page.request.get(`/api/v1/batches/${batchId}/transactions`)).json();
  expect(rows.items.map((row: Record<string, string>) => [row.txn_date, row.direction, row.amount])).toEqual(
    expect.arrayContaining([
      ["2026-04-03", "DEBIT", "1080.00"],
      ["2026-04-05", "CREDIT", "250.00"],
    ]),
  );
});

test("an invoice can be entered by hand when the AI gives no usable answer", async ({ page }, info) => {
  const phone = info.project.name === "phone";
  const batchId = await openNewBatch(page, `By hand ${info.project.name}`);
  const pdf = makePdf(["TAX INVOICE", "BROKEN MODEL", `Invoice number: X-${info.project.name}`, "Total: 5.00"]);
  await uploadAndOpen(page, batchId, { name: "stubborn.pdf", mimeType: "application/pdf", buffer: pdf }, "Failed");

  await page.getByRole("button", { name: "Enter the data by hand" }).click();
  await page.getByLabel("Document type").selectOption("INVOICE");
  await page.getByRole("button", { name: "Start entering" }).click();
  if (phone) await page.getByRole("tab", { name: "Fields" }).click();
  await page.getByLabel("Invoice number", { exact: true }).fill("X-1");
  await page.getByLabel("Supplier", { exact: true }).fill("Acme");
  await page.getByLabel("Invoice date", { exact: true }).fill("2026-01-08");
  await page.getByLabel("Total", { exact: true }).fill("5.00");
  await expectNoHorizontalScroll(page);
  await page.screenshot({ path: info.outputPath("by-hand.png") });
  await page.getByRole("button", { name: "Save corrections" }).click();
  await page.getByRole("button", { name: "Mark verified" }).click();
  await expect(page.getByText("Verified", { exact: true }).filter({ visible: true }).first()).toBeVisible();
});

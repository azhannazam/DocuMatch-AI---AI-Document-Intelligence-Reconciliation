import { expect, test } from "@playwright/test";
import { ADMIN, expectNoHorizontalScroll, logIn, makePdf } from "./helpers";

test("a wrong password is refused", async ({ page }) => {
  await logIn(page, ADMIN.username, "not the password");
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("milestone M1: log in, create a batch, upload files, see them listed", async ({ page }, info) => {
  const device = info.project.name;
  const batchName = `January payments ${device}`;
  const shot = (name: string) =>
    page.screenshot({ path: info.outputPath(`${name}.png`), fullPage: true });

  await page.goto("/login");
  await expectNoHorizontalScroll(page);
  await shot("1-login");
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();

  await page.getByRole("button", { name: "New batch" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Batch name").fill(batchName);
  await dialog.getByLabel("Currency").fill("USD");
  await dialog.getByLabel("Period start").fill("2026-01-01");
  await dialog.getByLabel("Period end").fill("2026-01-31");
  await shot("2-new-batch");
  await dialog.getByRole("button", { name: "Create batch" }).click();
  await expect(page.getByRole("heading", { level: 1, name: batchName })).toBeVisible();

  await page.getByRole("link", { name: "Upload documents" }).first().click();
  const invoice = { name: "invoice-0042.pdf", mimeType: "application/pdf", buffer: makePdf(`Invoice 0042 ${device}`) };
  await page.getByLabel("Choose files").setInputFiles([
    invoice,
    { name: "listing.csv", mimeType: "text/csv", buffer: Buffer.from("Date,Details,Amount\n2026-01-20,Northwind,1080.00\n") },
    // Right extension, wrong content: only the server can catch this.
    { name: "fake.pdf", mimeType: "application/pdf", buffer: Buffer.from("this is not a pdf") },
  ]);
  await expectNoHorizontalScroll(page);
  await page.getByRole("button", { name: /^Upload/ }).click();
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(2);
  await expect(page.getByText("fake.pdf").first()).toBeVisible();
  await expectNoHorizontalScroll(page);
  await shot("3-upload");

  await page.getByRole("link", { name: "View documents" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Documents" })).toBeVisible();
  await expect(page.getByText("invoice-0042.pdf").filter({ visible: true }).first()).toBeVisible();
  await expect(page.getByText("listing.csv").filter({ visible: true }).first()).toBeVisible();
  await expect(page.getByText("fake.pdf")).toHaveCount(0);
  await expectNoHorizontalScroll(page);
  await shot("4-documents");

  // The stored file is byte-for-byte what was uploaded.
  const batchId = Number(/batches\/(\d+)/.exec(page.url())?.[1]);
  const listed = await (await page.request.get(`/api/v1/batches/${batchId}/documents?q=invoice-0042`)).json();
  const file = await page.request.get(`/api/v1/documents/${listed.items[0].id}/file`);
  expect(Buffer.compare(await file.body(), invoice.buffer)).toBe(0);

  for (const path of ["/batches", `/batches/${batchId}`, "/settings"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await expectNoHorizontalScroll(page);
    await shot(`5${path.replaceAll("/", "-")}`);
  }
});

test("a long batch name never makes a page scroll sideways", async ({ page }, info) => {
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  const created = await page.request.post("/api/v1/batches", {
    headers: { "X-Requested-With": "documatch" },
    data: { name: `${info.project.name}${"W".repeat(110)}`, currency: "EUR" },
  });
  const { id } = await created.json();
  for (const path of ["/batches", `/batches/${id}`, `/batches/${id}/upload`, `/batches/${id}/documents`]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expectNoHorizontalScroll(page);
  }
});

test("logging out ends access", async ({ page }) => {
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  await page.getByRole("button", { name: new RegExp(ADMIN.displayName) }).click();
  await page.getByRole("menuitem", { name: "Log out" }).or(page.getByRole("button", { name: "Log out" })).first().click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/batches");
  await expect(page).toHaveURL(/\/login/);
});

// Phase 5: every page at the narrowest and widest phones (spec: usable at 360–430 px). Each page is
// opened with real content, and must not scroll sideways, must show its heading, and must offer its
// main action as a target big enough for a finger. Set-up goes through the API.
import { expect, request, test, type Locator, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { ADMIN, expectNoHorizontalScroll, makePdf, watchForeignRequests } from "./helpers";

const HEADERS = { "X-Requested-With": "documatch" };
const READING = new Set(["UPLOADED", "QUEUED", "OCR_RUNNING", "EXTRACTING"]);
// Smaller than this is hard to hit with a finger (WCAG 2.5.5).
const TARGET = 44;

type Ids = { batch: number; review: number; mapping: number; exception: number };
let ids: Ids;
let statePath: string;

function invoice(name: string, lines: Record<string, string>, unique: string) {
  const text = ["TAX INVOICE", ...Object.entries(lines).map(([label, value]) => `${label}: ${value}`), `Copy ${unique}`];
  return { name, mimeType: "application/pdf", buffer: makePdf(text) };
}

test.beforeAll(async ({}, info) => {
  // An evaluation run over the whole dataset takes a while, even with the fake model.
  test.setTimeout(15 * 60_000);
  const device = info.project.name;
  const api = await request.newContext({ baseURL: String(info.project.use.baseURL), extraHTTPHeaders: HEADERS });
  const login = await api.post("/api/v1/auth/login", { data: { username: ADMIN.username, password: ADMIN.password } });
  expect(login.ok(), await login.text()).toBe(true);
  statePath = info.outputPath("state.json");
  await api.storageState({ path: statePath });

  const created = await api.post("/api/v1/batches", {
    data: { name: `Phone tour ${device}`, currency: "USD", period_start: "2026-01-01", period_end: "2026-01-31" },
  });
  expect(created.ok(), await created.text()).toBe(true);
  const batch: number = (await created.json()).id;

  const files = [
    invoice("northwind-supplies-january.pdf", {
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
    // The fake model invents a supplier here, so the document waits for review.
    invoice("unclear-supplier.pdf", {
      Supplier: "illegible", "Invoice number": "U-4004", "Invoice date": "2026-01-14",
      "Due date": "2026-02-13", Subtotal: "75.00", Tax: "0.00", Total: "75.00",
    }, device),
    {
      name: "bank.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(
        "Date,Details,Amount\n2026-01-20,NORTHWIND SUPPLIES INV-1001,-1080.00\n2026-01-22,CONTOSO LTD,-500.00\n" +
          "2026-01-27,CARD 88123 STATIONERY,-42.50\n",
      ),
    },
    // Dates that could be either day or month first: the columns have to be confirmed by a person.
    {
      name: "card-listing.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(`Date,Details,Amount\n03/04/2026,Card ${device},-12.00\n05/04/2026,Refund,4.00\n`),
    },
  ];
  const form = new FormData();
  for (const file of files) form.append("files", new Blob([new Uint8Array(file.buffer)], { type: file.mimeType }), file.name);
  const sent = await api.post(`/api/v1/batches/${batch}/documents`, { multipart: form });
  expect(sent.status(), await sent.text()).toBe(202);

  let documents: { id: number; original_filename: string; status: string }[] = [];
  await expect
    .poll(async () => {
      documents = (await (await api.get(`/api/v1/batches/${batch}/documents?page_size=100`)).json()).items;
      return documents.length === files.length && documents.every((doc) => !READING.has(doc.status));
    }, { timeout: 60_000 })
    .toBe(true);
  const byName = (name: string) => documents.find((doc) => doc.original_filename === name)!.id;

  const run = await api.post(`/api/v1/batches/${batch}/matching-runs`);
  expect(run.status(), await run.text()).toBe(202);
  await expect
    .poll(async () => {
      const { matching } = await (await api.get(`/api/v1/batches/${batch}/summary`)).json();
      return matching.job === null && matching.last_run?.status === "SUCCEEDED";
    }, { timeout: 60_000 })
    .toBe(true);

  const exported = await api.post(`/api/v1/batches/${batch}/exports`, { data: { format: "XLSX" } });
  expect(exported.status(), await exported.text()).toBe(202);
  const [exception] = (await (await api.get(`/api/v1/batches/${batch}/exceptions`)).json()).items;
  expect(exception).toBeDefined();

  // The evaluation page is visited with a stored run. Started once for the whole suite.
  const runs = await (await api.get("/api/v1/evaluation/runs")).json();
  if (runs.total === 0) {
    const started = await api.post("/api/v1/evaluation/runs", { data: {} });
    expect(started.status(), await started.text()).toBe(202);
  }
  await expect
    .poll(async () => {
      const { items } = await (await api.get("/api/v1/evaluation/runs")).json();
      // Newest first.
      return items[0].status;
    }, { timeout: 14 * 60_000, intervals: [2_000] })
    .not.toBe("RUNNING");
  const [latest] = (await (await api.get("/api/v1/evaluation/runs")).json()).items;
  expect(latest.status, latest.error_message ?? "").toBe("SUCCEEDED");

  ids = { batch, review: byName("unclear-supplier.pdf"), mapping: byName("card-listing.csv"), exception: exception.id };
  await api.dispose();
});

test.use({ storageState: async ({}, use) => use(statePath) });

type Stop = {
  name: string;
  path: () => string;
  heading: string | RegExp;
  /** The page's main action. */
  action: (page: Page) => Locator;
  /** Before the visit, e.g. to sign out. */
  prepare?: (page: Page) => Promise<void>;
};

const signedOut = async (page: Page) => page.context().clearCookies();
const button = (name: string | RegExp) => (page: Page) => page.getByRole("button", { name, exact: typeof name === "string" }).filter({ visible: true }).first();
const link = (name: string) => (page: Page) => page.getByRole("link", { name, exact: true }).filter({ visible: true }).first();

const stops: Stop[] = [
  {
    name: "setup",
    path: () => "/setup",
    heading: /./,
    action: button("Create admin account"),
    // Setup is done, so pretend it is not to see the form itself.
    prepare: async (page) => {
      await signedOut(page);
      await page.route("**/api/v1/setup/status", (route) => route.fulfill({ json: { needs_setup: true } }));
    },
  },
  { name: "login", path: () => "/login", heading: /./, action: button("Log in"), prepare: signedOut },
  { name: "batches", path: () => "/batches", heading: "Batches", action: button("New batch") },
  { name: "batch-overview", path: () => `/batches/${ids.batch}`, heading: /^Phone tour/, action: link("Upload documents") },
  { name: "upload", path: () => `/batches/${ids.batch}/upload`, heading: "Upload", action: (page) => page.locator('label[for="choose-files"]') },
  { name: "documents", path: () => `/batches/${ids.batch}/documents`, heading: "Documents", action: link("Upload documents") },
  { name: "data", path: () => `/batches/${ids.batch}/data`, heading: "Data", action: (page) => page.getByRole("tab", { name: /^Transactions/ }) },
  { name: "reconciliation", path: () => `/batches/${ids.batch}/reconciliation`, heading: "Reconciliation", action: button("Match by hand") },
  { name: "match-by-hand", path: () => `/batches/${ids.batch}/match/new`, heading: "Match by hand", action: button("Create match") },
  { name: "exceptions", path: () => `/batches/${ids.batch}/exceptions`, heading: "Exceptions", action: (page) => page.getByRole("listitem").getByRole("link").filter({ visible: true }).first() },
  { name: "exception", path: () => `/exceptions/${ids.exception}`, heading: /./, action: (page) => page.getByRole("region", { name: "Decide" }).getByRole("button", { name: "Approve" }) },
  { name: "exports", path: () => `/batches/${ids.batch}/exports`, heading: "Exports", action: button("Export Excel") },
  { name: "review", path: () => `/documents/${ids.review}`, heading: "unclear-supplier.pdf", action: button("Mark verified") },
  { name: "mapping", path: () => `/documents/${ids.mapping}/mapping`, heading: "Match columns", action: button("Import rows") },
  { name: "audit", path: () => "/audit", heading: "Audit log", action: button("Verify chain") },
  { name: "evaluation", path: () => "/evaluation", heading: "Evaluation", action: button("Start run") },
  { name: "settings", path: () => "/settings", heading: "Settings", action: button("Add user") },
  { name: "not-found", path: () => "/no-such-page", heading: /./, action: link("Go to batches") },
];

const shots = process.env.PHONE_SHOTS_DIR;

for (const [index, stop] of stops.entries()) {
  test(`${stop.name} fits the phone`, async ({ page }, info) => {
    const foreign = watchForeignRequests(page, info);
    await stop.prepare?.(page);
    await page.goto(stop.path());
    const heading = page.getByRole("heading", { level: 1, name: stop.heading });
    await expect(heading).toBeVisible();
    await page.waitForLoadState("networkidle");
    await expectNoHorizontalScroll(page);

    const action = stop.action(page);
    await action.scrollIntoViewIfNeeded();
    await expect(action).toBeInViewport();
    const box = await action.boundingBox();
    expect(box, `${stop.name}: main action has no box`).not.toBeNull();
    expect(box!.width, `${stop.name}: main action width`).toBeGreaterThanOrEqual(TARGET);
    expect(box!.height, `${stop.name}: main action height`).toBeGreaterThanOrEqual(TARGET);
    // Nothing covers it: a tap on its centre lands on the action itself. (It may be disabled until
    // something is chosen, so this asks the page instead of trying a click.)
    const hit = await action.evaluate((element) => {
      const { x, y, width, height } = element.getBoundingClientRect();
      const top = document.elementFromPoint(x + width / 2, y + height / 2);
      return top !== null && (element.contains(top) || (element as HTMLLabelElement).control === top);
    });
    expect(hit, `${stop.name}: main action is covered`).toBe(true);

    const file = `${info.project.name}-${String(index + 1).padStart(2, "0")}-${stop.name}.png`;
    await page.evaluate(() => window.scrollTo(0, 0));
    if (shots) {
      mkdirSync(shots, { recursive: true });
      await page.screenshot({ path: path.join(shots, file), fullPage: true });
    } else {
      await page.screenshot({ path: info.outputPath(file), fullPage: true });
    }
    expect(foreign, "requests to other hosts").toEqual([]);
  });
}

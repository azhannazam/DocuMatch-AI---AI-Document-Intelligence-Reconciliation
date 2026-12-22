// Spec 15.6: the app works without the internet, so it never asks another host for anything:
// no fonts, scripts, styles or images from elsewhere. The phone tour checks the same on every page.
import { expect, test } from "@playwright/test";
import { logIn, watchForeignRequests } from "./helpers";

test("the app requests nothing from any other host", async ({ page }, info) => {
  const foreign = watchForeignRequests(page, info);
  await logIn(page);
  await expect(page.getByRole("heading", { level: 1, name: "Batches" })).toBeVisible();
  for (const path of ["/batches", "/audit", "/evaluation", "/settings", "/no-such-page"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
  }
  // Fonts load lazily, only once text uses them: by now every page has drawn its text.
  const fonts = await page.evaluate(async () => {
    await document.fonts.ready;
    return [...document.fonts].filter((font) => font.status === "loaded").length;
  });
  expect(fonts).toBeGreaterThan(0);
  expect(foreign).toEqual([]);
});

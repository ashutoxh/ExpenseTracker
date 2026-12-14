import { expect, test } from "./isolated";

test("graphite styling persists with compact desktop text and readable phone inputs", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1512, height: 945 });
  await page.goto("/");
  const root = page.locator("html");
  const body = page.locator("body");
  const favicon = page.locator('link[rel="icon"][type="image/svg+xml"]');
  await expect(root).toHaveAttribute("data-theme", "dark");
  await expect(favicon).toHaveAttribute("href", "/favicon.svg");
  await expect(body).toHaveCSS("background-color", "rgb(16, 16, 16)");
  await expect(page.locator(".group-panel")).toHaveCSS("background-color", "rgb(28, 28, 28)");
  await expect(page.locator(".topbar .btn-primary")).toHaveCSS(
    "background-color",
    "rgb(115, 228, 180)",
  );
  await expect(page.getByRole("link", { name: "Home", exact: true })).toHaveCSS(
    "font-size",
    "13px",
  );
  for (const [element, expected] of [
    [page.locator(".metric-strip strong").first(), 21.17],
    [page.getByTestId("month-picker-trigger"), 25.4],
  ] as const) {
    const pixels = await element.evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
    expect(Math.abs(pixels - expected)).toBeLessThanOrEqual(0.3);
  }

  await page.getByTestId("theme-light-btn").click();
  await expect(root).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.getByTestId("theme-light-btn")).toHaveAttribute("aria-pressed", "true");
  await expect(root).toHaveAttribute("data-theme", "light");
  await expect(favicon).toHaveAttribute("href", "/icon-light.svg");
  await page.getByTestId("theme-dark-btn").click();
  await expect(favicon).toHaveAttribute("href", "/favicon.svg");
  await expect(body).toHaveCSS("background-color", "rgb(16, 16, 16)");

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".group-panel")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await page.getByTestId("topbar-add-txn-btn").click();
  const dialog = page.getByRole("dialog", { name: "Add transaction" });
  await expect(dialog.getByLabel("Description", { exact: true })).toHaveCSS("font-size", "16px");
  await expect(dialog.getByLabel("Date", { exact: true })).toHaveCSS("font-size", "16px");
});

import { expect, test } from "./isolated";

test("starting balances, partial totals and dated assets and debts reconcile across pages", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/accounts");
  await expect(page.getByText("Starting balance needed")).toBeVisible();
  await page.getByRole("link", { name: "Add account" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Account name").fill("Reserve");
  await dialog.getByLabel("Account type").selectOption("savings");
  await dialog.getByLabel("Balance ($)").fill("1,000.01");
  await dialog.getByLabel("End of day").fill("2025-01-01");
  await dialog.getByRole("button", { name: "Save account" }).click();
  await expect(page.getByRole("heading", { name: "Reserve" })).toBeVisible();
  await expect(page.locator(".net-total")).toContainText("$1,000.01");
  for (const [name, kind, value] of [
    ["Car", "vehicle", "3000"],
    ["Car loan", "loan", "550"],
  ] as const) {
    await page.getByRole("button", { name: "Add value" }).click();
    await dialog.getByLabel("Name").fill(name);
    await dialog.getByLabel("Type").selectOption(kind);
    await dialog.getByPlaceholder("0.00").fill(value);
    await dialog.getByLabel("As of").fill("2025-02-02");
    await dialog.getByRole("button", { name: "Save value" }).click();
    await expect(dialog).toBeHidden();
  }
  await expect(page.locator(".net-total")).toContainText("$3,450.01");
  await page.getByRole("button", { name: /Car loan/ }).click();
  await dialog.getByLabel("As of").fill("2025-03-02");
  await dialog.getByPlaceholder("0.00").fill("350");
  await dialog.getByRole("button", { name: "Save value" }).click();
  await expect(page.locator(".net-total")).toContainText("$3,650.01");
  await page.locator(".net-total").click();
  await expect(page.locator(".worth-value")).toHaveText("$3,650.01");
  await expect(page.getByText(/Partial totals/)).toBeVisible();
  await page.getByLabel("As of", { exact: true }).fill("2025-02-28");
  await expect(page.locator(".worth-value")).toHaveText("$3,450.01");
  await page.getByRole("link", { name: "Jan 31, 2025" }).click();
  await expect(page.locator(".worth-value")).toHaveText("$1,000.01");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel("Open navigation").click();
  await page.getByRole("link", { name: "Home", exact: true }).click();
  await expect(page.getByRole("link", { name: /Net worth.*Partial/ })).toContainText("$3,650.01");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  expect(errors).toEqual([]);
});

test("the tab icon loads and a monthly group budget survives reload without rolling over", async ({
  page,
  request,
}) => {
  await page.goto("/?month=2025-03");
  await expect(page.locator('link[rel="icon"][type="image/svg+xml"]')).toHaveAttribute(
    "href",
    "/favicon.svg",
  );
  for (const name of ["favicon.svg", "favicon.ico", "icon-180.png"]) {
    const response = await request.get("/" + name);
    await expect(response).toBeOK();
    expect(response.headers()["content-type"]).toMatch(/^image\//);
  }
  await page.getByRole("button", { name: "Collapse navigation" }).click();
  await page.reload();
  await page.getByRole("button", { name: "Expand navigation" }).click();
  await page.getByRole("button", { name: "View all groups" }).click();
  const limit = page.getByRole("button", { name: "Edit Groceries budget" });
  await limit.click();
  await page.getByLabel("Monthly budget for Groceries").fill("100.25");
  await page.getByRole("button", { name: "Save budget", exact: true }).click();
  await expect(limit).toHaveText("$100.25");
  await page.reload();
  await expect(limit).toHaveText("$100.25");
  await page.getByRole("button", { name: "Next month" }).click();
  await page.getByRole("button", { name: "View all groups" }).click();
  await expect(limit).not.toHaveText("$100.25");
  await page.getByRole("button", { name: "Previous month" }).click();
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await expect(page.getByRole("columnheader", { name: "Goal pace" })).toBeVisible();
  await page.getByRole("link", { name: "Groceries", exact: true }).click();
  await expect(page).toHaveURL(/transactions\?month=2025-03&group_id=\d+&kind=spending/);
});

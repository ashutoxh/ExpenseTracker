import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "./isolated";

const CURRENT_DIR = path.dirname(fileURLToPath(import.meta.url));
const FIXTURE_CSV = path.resolve(
  CURRENT_DIR,
  "../../../backend/tests/fixtures/csv/chase_amazon.csv",
);

test("full workflow: branding, import, inbox note persistence, manual lent+payback, yearly, template edit/delete, split, undo (strictly 127.0.0.1)", async ({
  page,
}) => {
  const disallowedHosts: string[] = [];
  const pageErrors: string[] = [];

  page.on("request", (req) => {
    const url = req.url();
    if (url.startsWith("data:") || url.startsWith("blob:")) return;
    const parsed = new URL(url);
    if (parsed.hostname !== "127.0.0.1") {
      disallowedHosts.push(url);
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });

  // 0. Verify Expense Tracker branding and default dark mode + persistent theme switch
  await page.goto("/");
  await expect(page).toHaveTitle("Expense Tracker");
  await expect(page.locator(".brand-title")).toHaveText("Expense Tracker");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  await page.getByTestId("theme-light-btn").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

  await page.getByTestId("theme-dark-btn").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  // 0b. Verify MonthPicker popover opens and closes on outside click
  await page.getByTestId("month-picker-trigger").click();
  await expect(page.getByRole("dialog", { name: "Choose month" })).toBeVisible();
  await page.getByRole("heading", { name: "Monthly budget" }).click();
  await expect(page.getByRole("dialog", { name: "Choose month" })).toBeHidden();

  // 0c. Verify Add Transaction Modal closes on Escape AND on backdrop click-outside
  await page.getByTestId("topbar-add-txn-btn").click();
  const testAddDialog = page.getByRole("dialog", { name: "Add transaction" });
  await expect(testAddDialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(testAddDialog).toBeHidden();

  await page.getByTestId("topbar-add-txn-btn").click();
  await expect(testAddDialog).toBeVisible();
  await page.locator(".modal-backdrop").click({ position: { x: 8, y: 8 } });
  await expect(testAddDialog).toBeHidden();

  // 1. Navigate to Imports & upload anonymized Chase Amazon CSV
  await page.goto("/imports");
  await page.getByTestId("import-file-input").setInputFiles(FIXTURE_CSV);
  await expect(page.getByTestId("import-preview-card")).toBeVisible();
  await expect(page.getByTestId("commit-import-btn")).toBeEnabled();
  await page.getByTestId("commit-import-btn").click();

  // 2. Auto-navigated to Inbox filtered to the newly committed batch
  await expect(page).toHaveURL(/\/inbox\?batch=\d+/);
  await expect(page.getByTestId("inbox-detail-panel")).toBeVisible();

  const initialCountText = await page.getByTestId("sidebar-inbox-count").textContent();
  const initialCount = Number(initialCountText ?? "0");
  expect(initialCount).toBeGreaterThanOrEqual(4);

  // Select ALASKA AIR row, save a Note ONLY -> verify note persists & item stays in Inbox!
  await page.locator("tr", { hasText: "ALASKA AIR 0000000000001 SEATTLE WA" }).click();
  await page.locator("#inbox-note-textarea").fill("Seattle flight");
  await page.getByTestId("inbox-save-note-btn").click();
  await expect(page.getByText("Saved")).toBeVisible();
  await expect(page.getByTestId("sidebar-inbox-count")).toHaveText(String(initialCount));

  // Select MBTA row (3 MBTA rows in chase_amazon.csv), verify GroupPicker closes on Escape and outside click
  await page.locator("tr", { hasText: "MBTA-550000000001" }).first().click();
  await expect(page.getByText("(2 other lines + future imports)")).toBeVisible();

  await page.getByLabel("Choose group").click();
  await expect(page.getByRole("listbox", { name: "Choose group" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("listbox", { name: "Choose group" })).toBeHidden();

  await page.getByLabel("Choose group").click();
  await expect(page.getByRole("listbox", { name: "Choose group" })).toBeVisible();
  await page.getByRole("heading", { name: /Needs review/ }).click();
  await expect(page.getByRole("listbox", { name: "Choose group" })).toBeHidden();

  // Check "Apply to similar", assign Transit
  await page.getByRole("checkbox", { name: /Apply to similar/ }).check();
  await page.getByLabel("Choose group").click();
  await page.getByRole("button", { name: "Transit", exact: true }).click();

  // Assert all 3 MBTA rows left the inbox
  await expect(page.getByTestId("sidebar-inbox-count")).toHaveText(String(initialCount - 3));

  // 3. Add a manual lent expense via topbar button -> check Home "Owed to you" -> payback on Transactions
  await page.getByTestId("topbar-add-txn-btn").click();
  const addDialog = page.getByRole("dialog", { name: "Add transaction" });
  await expect(addDialog).toBeVisible();
  await addDialog.getByPlaceholder("e.g. Sushi dinner with Alex").fill("Team Lunch");
  await addDialog.getByPlaceholder("0.00").fill("80.00");
  await addDialog.getByLabel(/Lent money \/ expecting it back/).check();
  await addDialog.getByPlaceholder("e.g. Alex").fill("Sam");
  await addDialog.getByPlaceholder("80.00").last().fill("40.00");
  await addDialog.getByRole("button", { name: "Add Transaction" }).click();
  await expect(addDialog).toBeHidden();

  await page.goto("/");
  await expect(page.getByTestId("home-owed-card")).toBeVisible();
  await expect(page.getByTestId("home-owed-card")).toContainText("$40.00");

  // 4. Visit Yearly overview
  await page.goto("/yearly");
  await expect(page.getByRole("heading", { name: /yearly overview/i })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Month-to-month performance" })).toBeVisible();

  // 5. Go to Transactions: verify summary strip, saved Inbox note, record payback on Team Lunch, and split ALASKA AIR
  await page.goto("/transactions");
  await expect(page.getByTestId("transactions-summary-strip")).toBeVisible();
  await expect(page.getByText("Note: Seattle flight")).toBeVisible();
  const lunchRow = page.locator("tr", { hasText: "Team Lunch" });
  await lunchRow.locator('[data-testid^="edit-btn-"]').click();
  const editDialog = page.getByRole("dialog", { name: "Edit transaction" });
  await expect(editDialog).toBeVisible();
  await editDialog.getByRole("button", { name: "Record Payback" }).click();
  await expect(editDialog).toBeHidden();
  await expect(page.getByText("Settled · Sam")).toBeVisible();

  const alaskaRow = page.locator("tr", { hasText: "ALASKA AIR 0000000000001 SEATTLE WA" });
  await alaskaRow.locator('[data-testid^="split-btn-"]').click();
  await expect(page.getByRole("dialog", { name: "Split transaction" })).toBeVisible();
  await expect(page.getByTestId("split-remaining")).toHaveText("$0.00");
  await page.getByRole("button", { name: "Save Split" }).click();
  await expect(page.getByRole("dialog", { name: "Split transaction" })).toBeHidden();

  // 6. On Template & goals: add a bill, edit/rename it, remove it, and verify Ended bills
  await page.goto("/template?tab=bills");
  await page.getByRole("button", { name: "New bill" }).click();
  await page.getByPlaceholder("Bill name (e.g. Rent)").fill("Fiber Internet");
  await page.getByPlaceholder("Expected $").fill("75.00");
  await page.getByRole("button", { name: "Add Bill" }).click();
  await expect(page.locator("td", { hasText: "Fiber Internet" })).toBeVisible();
  await page.getByRole("button", { name: "Edit Fiber Internet" }).click();
  await page.getByLabel("Edit bill name").fill("Sonic Fiber");
  await page.getByRole("button", { name: "Save Bill Changes" }).click();
  await expect(page.locator("td", { hasText: "Sonic Fiber" })).toBeVisible();
  await page.getByRole("button", { name: "Delete Sonic Fiber" }).click();
  await page.getByRole("button", { name: "End bill", exact: true }).click();
  await expect(page.locator("td", { hasText: "Sonic Fiber" })).toHaveCount(0);

  // 7. Clean up manual Team Lunch & payback, and Undo imported batch
  await page.goto("/imports");
  const undoBtn = page.locator('[data-testid^="undo-batch-"]').first();
  await undoBtn.click();
  await page.getByTestId("confirm-undo-btn").click();
  await expect(page.getByText("undone").first()).toBeVisible();

  // Verify Inbox is back to 0 items
  await expect(page.getByTestId("sidebar-inbox-count")).toHaveText("0");

  // Strictly zero external requests & zero uncaught JS errors
  expect(disallowedHosts).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("new frontend cannot write to a server still running the previous version", async ({
  page,
}) => {
  await page.route("**/api/health", (route) => route.fulfill({ json: { status: "ok" } }));
  await page.goto("/");
  await expect(page.getByRole("alert")).toContainText("Restart Expense Tracker");
  await expect(page.getByTestId("topbar-add-txn-btn")).toHaveCount(0);
  await page.unroute("**/api/health");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("heading", { name: "Monthly budget" })).toBeVisible();
});

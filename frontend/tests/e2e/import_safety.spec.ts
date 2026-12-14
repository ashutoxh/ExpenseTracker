import path from "node:path";
import { backend, test, expect } from "./isolated";

const statement = path.join(backend, "tests", "fixtures", "csv", "discover.csv");

test("preview follows the selected account, undo is reversible, and restore reloads the ledger", async ({
  page,
}) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.goto("/imports");
  const file = page.getByTestId("import-file-input");
  const save = page.getByTestId("commit-import-btn");
  const account = page.getByLabel("Account override");
  await file.setInputFiles(statement);
  await expect(save).toBeEnabled();
  await expect(page.getByTestId("import-preview-card")).toContainText("Discover");
  await account.selectOption({ label: "Chase Checking" });
  await expect(page.getByRole("alert")).toContainText("compatible active account");
  await expect(save).toHaveCount(0);
  await account.selectOption({ label: "Discover" });
  await expect(save).toBeEnabled();
  // An invalid replacement file must not leave the previous token usable.
  await file.setInputFiles({
    name: "unsupported.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("Name,Total\nCoffee,5\n"),
  });
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page.getByRole("button", { name: /Save \d+ transactions/ })).toHaveCount(0);
  await file.setInputFiles(statement);
  await expect(save).toBeEnabled();
  await save.click();
  await expect(page).toHaveURL(/\/inbox\?batch=\d+/);
  await page.goto("/imports");
  await file.setInputFiles(statement);
  await expect(page.getByRole("alert")).toContainText("already imported");
  await expect(save).toBeDisabled();
  await page.getByRole("button", { name: "Cancel" }).click();

  await page.goto("/settings");
  await page.getByRole("button", { name: "Create backup" }).click();
  const manual = page.getByRole("row").filter({ hasText: "-manual.db" });
  await expect(manual).toBeVisible();

  await page.goto("/imports");
  const undo = page.getByTestId("undo-batch-1");
  await undo.click();
  await page.keyboard.press("Escape");
  await expect(undo).toBeVisible();
  await undo.click();
  await page.getByTestId("confirm-undo-btn").click();
  await expect(page.getByRole("cell", { name: "undone" })).toBeVisible();
  await page.goto("/settings");
  await manual.getByRole("button", { name: "Restore" }).click();
  await page.getByRole("button", { name: "Confirm restore" }).click();
  await expect(page.getByRole("cell", { name: "Before restore" })).toBeVisible();
  await page.goto("/imports");
  await expect(undo).toBeVisible();
  await expect(page.getByRole("cell", { name: "active" })).toBeVisible();
  expect(pageErrors).toEqual([]);
});

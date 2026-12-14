import path from "node:path";
import { backend, test, expect } from "./isolated";

test("filtering excludes hidden selections and odd-cent splits survive editing", async ({
  page,
  request,
  baseURL,
}) => {
  for (const data of [
    { txn_date: "2026-10-01", amount_cents: 10001, description: "Odd cents" },
    { txn_date: "2026-10-02", amount_cents: 1300, description: "Lunch" },
  ]) {
    const response = await request.post("/api/transactions", {
      headers: { Origin: String(baseURL) },
      data,
    });
    await expect(response).toBeOK();
  }
  await page.goto("/transactions?month=2026-10");
  const lunch = page.getByRole("row").filter({ hasText: "Lunch" });
  const search = page.getByLabel("Search transactions");
  const apply = page.getByRole("button", { name: "Apply to 1" });
  await expect(page.getByTestId("transactions-summary-strip")).toContainText("2 lines");
  await page.getByRole("button", { name: "Amount", exact: true }).click();
  await expect(page.getByRole("columnheader", { name: "Amount" })).toHaveAttribute(
    "aria-sort",
    /ascending|descending/,
  );
  await lunch.getByRole("checkbox").check();
  await expect(apply).toBeVisible();
  await search.fill("Odd cents");
  await expect(lunch).toHaveCount(0);
  await expect(apply).toHaveCount(0);
  await page.reload();
  await expect(search).toHaveValue("Odd cents");
  await page.getByRole("row").filter({ hasText: "Odd cents" }).getByRole("checkbox").check();
  await page.getByLabel("Bulk tags").fill("edited");
  await apply.click();
  await expect(page.getByText("#edited", { exact: true })).toBeVisible();

  const save = page.getByRole("button", { name: "Save Split" });
  const remaining = page.getByTestId("split-remaining");
  await page.getByRole("button", { name: "Split transaction" }).click();
  await expect(page.getByLabel("Split 1 amount")).toHaveValue("50.00");
  await expect(page.getByLabel("Split 2 amount")).toHaveValue("50.01");
  await expect(remaining).toHaveText("$0.00");
  await page.getByLabel("Split 1 note").fill("Bus fare");
  await page.getByLabel("Split 1 tags").fill("outdoors");
  await save.click();
  const parts = page.getByRole("row").filter({ hasText: "Odd cents" });
  await expect(parts).toHaveCount(2);
  // Open from the other part to check that both parts use the original transaction total.
  await parts.filter({ hasText: "$50.01" }).getByRole("button", { name: "Edit split" }).click();
  await expect(remaining).toHaveText("$0.00");
  await expect(page.getByLabel("Split 1 tags")).toHaveValue("outdoors");
  await expect(page.getByLabel("Split 1 note")).toHaveValue("Bus fare");
  await page.getByLabel("Split 1 note").fill("Taxi");
  await save.click();
  await expect(page.getByText("Note: Taxi")).toBeVisible();
  await search.fill("Lunch");
  await expect(lunch).toBeVisible();
  await expect(lunch).not.toContainText("#edited");
});

test("editing a rule invalidates its preview and applying the new preview changes history", async ({
  page,
}) => {
  await page.goto("/imports");
  await page
    .getByTestId("import-file-input")
    .setInputFiles(path.join(backend, "tests", "fixtures", "csv", "chase_amazon.csv"));
  await page.getByTestId("commit-import-btn").click();
  await expect(page).toHaveURL(/\/inbox\?batch=\d+/);
  await page.goto("/rules");
  const contains = page.getByLabel("Description contains");
  const preview = page.getByRole("button", { name: "Dry Run", exact: true });
  const apply = page.getByRole("button", { name: "Save & Apply Rule" });
  await page.getByLabel("Rule name").fill("Flights");
  await contains.fill("MBTA");
  await page.getByLabel("Assign group").selectOption({ label: "Transport › Travel" });
  await preview.click();
  await expect(page.getByText(/3 matching transactions/)).toBeVisible();
  await expect(apply).toBeEnabled();
  await contains.fill("ALASKA AIR");
  await expect(apply).toBeDisabled();
  await expect(page.getByText(/3 matching transactions/)).toHaveCount(0);
  await preview.click();
  await expect(page.getByText(/1 matching transaction · 1 will change/)).toBeVisible();
  await apply.click();
  await expect(page.getByText("Flights", { exact: true })).toBeVisible();
  await page.goto("/transactions?search=ALASKA");
  await expect(page.getByLabel(/Change group for ALASKA AIR/)).toContainText("Travel");
});

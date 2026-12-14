# Expense Tracker

A local, single-user tracker for USD transactions, monthly budgets, bills and net worth. The app serves its fonts, scripts and icons from this computer.

## Run the app

From this project folder, run `./run.sh` and open [Expense Tracker](http://127.0.0.1:8775). The launcher rebuilds changed frontend files before it starts the local server. To update an already running copy, stop it with **Ctrl+C** in its terminal, run `./run.sh` again and refresh the browser.

The first launch with an older ledger creates and checks a recovery copy. The app applies the database changes to a separate copy, checks it and then installs it. Look in **Settings → Database backups** for **Before update**.

## Get started

1. In **Accounts**, select a bank, cash or card account. Choose **Set starting balance** and enter an end-of-day balance or confirm a value from a statement. For a credit card, enter the amount owed as a positive number. Archive any starter accounts you do not use.
2. In **Imports**, check the destination and preview before saving. **Needs review** lets you classify transactions, compare possible duplicates and resolve matches with bills already marked paid.
3. In **Budget & bills**, set a spending goal and group limits. A month can override your defaults. Unused amounts stay in that month. Add recurring bills with the first due date and select the account, payment date and actual amount when marking one paid.
4. On **Home**, click a group budget to change that month’s limit. Click a group name to see the contributing transactions. **Left after bills** subtracts recorded net spending and unpaid scheduled bills from the spending goal.
5. In **Accounts → Add value**, enter dated amounts for investments, property, vehicles and outstanding debt. Select an item to add another value or correct a previous date. A zero value closes out its contribution going forward.

## How totals work

- Spending follows the assigned month. Refunds and reimbursements reduce spending. Transfers affect account balances and stay out of income and spending.
- Account balances use the posting date. Only activity after the end of the starting day changes that balance. An account without a confirmed balance is excluded and totals are marked partial.
- **Reconcile** compares the statement opening balance plus posted activity with the statement closing balance. The app never creates an adjustment to hide a difference. **Review transactions** opens that account and exact posting period.
- **Net worth** uses posted balances and the latest recorded asset and debt values on or before the chosen date. Money owed to you by friends is tracked separately. A loan payment counts toward spending in full. Update the outstanding debt separately when you know its new value.

## Data and recovery

The default folder is `~/Library/Application Support/FinanceDashboard`. It contains `finance.db`, `imports/` and `backups/`. A database backup does not contain the original statement files. Keep the entire folder together when moving the app’s data with the server stopped.

**Settings** can export transactions to CSV, create a database backup or restore a retained copy. The app keeps 20 manual and recovery copies, 30 daily copies and 12 monthly copies. Daily and monthly backups run on launch. A restore verifies the selected copy and creates a **Before restore** copy first.

## Verification

Run `./check.sh` to verify API types, formatting, linting, backend and frontend tests, the production build and browser workflows. Each browser test starts a local server on its own port with disposable data. To run a separate sandbox manually, set both `FINANCE_DATA_DIR` and `FINANCE_PORT` before launching `./run.sh`.

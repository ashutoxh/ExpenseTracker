import { Fragment, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, Check, Copy, Pencil, Plus, RotateCcw, Trash2 } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import {
  api,
  type DashboardSummaryOut,
  type GroupOut,
  type MonthGoalOut,
  type SectionOut,
  type TemplateChecklistRowOut,
} from "../api/client";
import { amount, BillEditor, frequency, moneyInput } from "../components/BillEditor";
import { Modal } from "../components/Modal";
import { useToast } from "../components/ToastProvider";
import { formatCents, formatDateShort, formatMonthLong, shiftMonth } from "../utils/format";

type Bill = TemplateChecklistRowOut;
type Cap = {
  name: string;
  kind: "group" | "section";
  id: number;
  cap: number | null;
  override: boolean;
};
type Category = { kind: "group" | "section"; record?: SectionOut | GroupOut };
const tabs = {
  budget: "Budget",
  bills: "Recurring bills",
  categories: "Categories",
  savings: "Savings",
};
type Tab = keyof typeof tabs;

function useSave<T>(save: (input: T) => Promise<unknown>, message: string, onSuccess?: () => void) {
  const qc = useQueryClient();
  const { showToast } = useToast();
  return useMutation({
    mutationFn: save,
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast(message);
      onSuccess?.();
    },
  });
}

function ErrorMessage({ error }: { error: Error | null }) {
  return error ? (
    <div role="alert" className="status-bad">
      {error.message}
    </div>
  ) : null;
}

function Metric({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="budget-metrics">
      <span>{label}</span>
      <strong className="num">{value === null ? "—" : formatCents(value)}</strong>
    </div>
  );
}

function Confirm({
  title,
  children,
  action,
  onConfirm,
  onClose,
}: {
  title: string;
  children: ReactNode;
  action: string;
  onConfirm: () => Promise<unknown>;
  onClose: () => void;
}) {
  const save = useSave<undefined>(onConfirm, "Changes saved", onClose);
  return (
    <Modal ariaLabel={title} title={title} onClose={onClose}>
      <div>{children}</div>
      <ErrorMessage error={save.error} />
      <div className="row-flex budget-actions">
        <button className="btn" onClick={onClose}>
          Cancel
        </button>
        <button
          className="btn btn-primary"
          disabled={save.isPending}
          onClick={() => save.mutate(undefined)}
        >
          {action}
        </button>
      </div>
    </Modal>
  );
}

function optionalAmount(value: string, label: string, allowZero = false) {
  return value.trim() ? amount(value, label, allowZero) : null;
}

function GoalFields({
  goal,
  month,
  savings,
}: {
  goal: MonthGoalOut;
  month: string;
  savings: boolean;
}) {
  const [spend, setSpend] = useState(moneyInput(goal.spending_goal_cents));
  const [target, setTarget] = useState(moneyInput(goal.savings_target_cents));
  const save = useSave(async (reset: boolean) => {
    if (reset) return api.resetGoal(month);
    return api.putGoal({
      month,
      spending_goal_cents: optionalAmount(spend, "spending goal"),
      savings_target_cents: optionalAmount(target, "savings target", true),
    });
  }, "Goals updated");
  const spending = (
    <label>
      Spending goal ($)
      <input
        type="text"
        inputMode="decimal"
        className="input num"
        placeholder="No goal"
        value={spend}
        onChange={(e) => setSpend(e.target.value)}
      />
    </label>
  );
  const saving = (
    <label>
      Savings target ($)
      <input
        type="text"
        inputMode="decimal"
        className="input num"
        placeholder="No target"
        value={target}
        onChange={(e) => setTarget(e.target.value)}
      />
    </label>
  );
  return (
    <form
      className="stack-md budget-form"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(false);
      }}
    >
      <div className="budget-note">
        {month === "default"
          ? "Applies to every month without custom goals."
          : goal.is_overridden
            ? "Custom goals for this month."
            : "Using your default goals. Saving sets both values for this month."}
      </div>
      {savings ? saving : spending}
      {savings ? spending : saving}
      <ErrorMessage error={save.error} />
      <button className="btn btn-primary" disabled={save.isPending}>
        {month === "default" ? "Save default goals" : "Save monthly goals"}
      </button>
      {goal.is_overridden && (
        <button
          className="btn"
          type="button"
          disabled={save.isPending}
          onClick={() => save.mutate(true)}
        >
          Use default goals
        </button>
      )}
    </form>
  );
}

function Goals({ month, savings = false }: { month: string; savings?: boolean }) {
  const [scope, setScope] = useState(month);
  const query = useQuery({ queryKey: ["goal", scope], queryFn: () => api.getGoal(scope) });
  const goal = query.data;
  return (
    <section className="card stack-md budget-form">
      <h2 className="card-title">{savings ? "Savings target" : "Monthly goals"}</h2>
      <label>
        Edit goals for
        <select className="select" value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value={month}>{formatMonthLong(month)}</option>
          <option value="default">Default for all months</option>
        </select>
      </label>
      {query.error ? (
        <ErrorMessage error={query.error} />
      ) : goal ? (
        <GoalFields
          key={[
            scope,
            goal.is_overridden,
            goal.spending_goal_cents,
            goal.savings_target_cents,
          ].join("-")}
          goal={goal}
          month={scope}
          savings={savings}
        />
      ) : (
        <div role="status">Loading goals…</div>
      )}
    </section>
  );
}

function CapDialog({ month, cap, onClose }: { month: string; cap: Cap; onClose: () => void }) {
  const [cost, setCost] = useState(moneyInput(cap.cap));
  const save = useSave(
    async (reset: boolean) =>
      reset
        ? api.resetBudgetCap(month, cap.kind, cap.id)
        : api.setBudgetCap(month, cap.kind, cap.id, optionalAmount(cost, "budget")),
    "Budget updated",
    onClose,
  );
  return (
    <Modal
      ariaLabel="Edit budget"
      title={cap.name}
      subtitle={formatMonthLong(month)}
      onClose={onClose}
    >
      <form
        className="stack-md budget-form"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(false);
        }}
      >
        <label>
          Monthly {cap.kind} budget ($)
          <input
            className="input num"
            value={cost}
            placeholder="No limit"
            inputMode="decimal"
            onChange={(e) => setCost(e.target.value)}
          />
        </label>
        <div className="muted">
          Leave blank to remove the limit for this month. Edit defaults in Categories.
        </div>
        <ErrorMessage error={save.error} />
        <div className="row-flex budget-actions">
          {cap.override && (
            <button
              type="button"
              className="btn"
              disabled={save.isPending}
              onClick={() => save.mutate(true)}
            >
              Use default
            </button>
          )}
          <button className="btn btn-primary" disabled={save.isPending}>
            Save budget
          </button>
        </div>
      </form>
    </Modal>
  );
}

function Budget({ d }: { d: DashboardSummaryOut }) {
  const { month } = d;
  const [editing, setEditing] = useState<Cap | null>(null);
  const [action, setAction] = useState<"copy-previous" | "reset" | null>(null);
  function row(cap: Cap, spent: number) {
    const limit = cap.cap;
    const pct = limit ? Math.max(0, Math.round((spent / limit) * 100)) : null;
    const over = limit !== null && spent > limit;
    const kind = cap.kind;
    return (
      <tr key={kind + String(cap.id)} className={kind === "section" ? "budget-section" : ""}>
        <td className={kind === "section" ? "" : "budget-indent"}>
          {kind === "group" ? (
            <Link to={"/transactions?month=" + month + "&kind=spending&group_id=" + String(cap.id)}>
              {cap.name}
            </Link>
          ) : (
            cap.name
          )}
        </td>
        <td>
          {pct === null ? (
            "—"
          ) : (
            <div className="budget-used num">
              <span>{pct}%</span>
              <progress
                className={"budget-meter" + (over ? " over" : "")}
                value={Math.min(100, pct)}
                max={100}
                aria-label={cap.name + " budget used"}
              />
            </div>
          )}
        </td>
        <td className="text-right">
          <button
            className="budget-value num"
            aria-label={"Edit " + cap.name + " budget"}
            onClick={() => setEditing(cap)}
          >
            {limit === null ? "Set limit" : formatCents(limit)}
            <Pencil size={12} />
          </button>
          {cap.override && <small className="budget-note">This month</small>}
        </td>
        <td className="text-right num">{formatCents(spent)}</td>
        <td className={"text-right num" + (over ? " status-bad" : "")}>
          {limit === null ? "—" : formatCents(limit - spent)}
        </td>
      </tr>
    );
  }
  const lastMonth = formatMonthLong(shiftMonth(month, -1));
  const sections = d.sections.filter((s) =>
    s.groups.some((g) => !g.is_unsorted || g.spent_cents !== 0),
  );
  return (
    <div className="budget-layout">
      <section className="card stack-md">
        <div>
          <h2 className="card-title">Spending limits</h2>
          <div className="budget-note">
            Section and group limits are independent. Unused amounts stay in their month.
          </div>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Section / Group</th>
                <th>Used</th>
                <th className="text-right">Budget</th>
                <th className="text-right">Spent</th>
                <th className="text-right">Left</th>
              </tr>
            </thead>
            <tbody>
              {sections.map((s) => (
                <Fragment key={s.section_id}>
                  {row(
                    {
                      id: s.section_id,
                      kind: "section",
                      name: s.section_name,
                      cap: s.cap_cents,
                      override: s.is_overridden,
                    },
                    s.spent_cents,
                  )}
                  {s.groups.map((g) =>
                    row(
                      {
                        id: g.group_id,
                        kind: "group",
                        name: g.group_name,
                        cap: g.cap_cents,
                        override: g.is_overridden,
                      },
                      g.spent_cents,
                    ),
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
        {!sections.length && (
          <Link to={"/template?tab=categories&month=" + month}>Add a spending category</Link>
        )}
      </section>
      <aside className="budget-sidebar stack-md">
        <Goals month={month} />
        <section className="card stack-md">
          <h2 className="card-title">Monthly budget</h2>
          <Metric label="Spending goal" value={d.spending_goal_cents} />
          <Metric label="Spent" value={d.spending_cents} />
          <Metric label="Bills still due" value={d.unpaid_template_due_cents} />
          <Metric
            label="Left after bills"
            value={
              d.spending_goal_cents === null
                ? null
                : d.spending_goal_cents - d.spending_cents - d.unpaid_template_due_cents
            }
          />
        </section>
        <section className="card stack-sm">
          <h2 className="card-title">Budget settings</h2>
          <button className="btn" onClick={() => setAction("copy-previous")}>
            <Copy size={15} />
            Copy {lastMonth}
          </button>
          <button className="btn" onClick={() => setAction("reset")}>
            <RotateCcw size={15} />
            Reset to defaults
          </button>
        </section>
      </aside>
      {editing && <CapDialog cap={editing} month={month} onClose={() => setEditing(null)} />}
      {action && (
        <Confirm
          title={action === "reset" ? "Reset to defaults?" : "Copy " + lastMonth + "?"}
          action={action === "reset" ? "Reset budget" : "Copy budget"}
          onClose={() => setAction(null)}
          onConfirm={() => api.changeMonthBudget(month, action)}
        >
          Replace both goals and all section and group limits for {formatMonthLong(month)} with{" "}
          {action === "reset" ? "your defaults" : "the limits from " + lastMonth}. Bills and
          transactions stay unchanged.
        </Confirm>
      )}
    </div>
  );
}

function Savings({ d }: { d: DashboardSummaryOut }) {
  const target = d.savings_target_cents;
  const savings = d.net_savings_cents;
  return (
    <div className="budget-layout">
      <section className="card stack-md">
        <h2 className="card-title">Savings in {formatMonthLong(d.month)}</h2>
        <div className="kpi-val">{formatCents(savings)}</div>
        {target !== null && (
          <>
            {target > 0 && (
              <progress
                max={target}
                value={Math.min(target, Math.max(savings, 0))}
                className="budget-meter"
                aria-label="Savings target progress"
              />
            )}
            <div className={savings >= target ? "status-good" : "muted"}>
              {savings >= target
                ? "Target reached"
                : formatCents(target - savings) + " below target"}
            </div>
          </>
        )}
        <Metric label="Income" value={d.income_cents} />
        <Metric label="Spending after refunds and paybacks" value={d.spending_cents} />
        <Metric label="Net savings" value={savings} />
        {d.days_left > 0 && d.elapsed_days > 0 && (
          <>
            <Metric label="Projected savings" value={d.projected_net_savings_cents} />
            <div className="budget-note">
              Based on income recorded so far, estimated spending and unpaid bills.
            </div>
          </>
        )}
        <Link to={"/yearly?month=" + d.month}>Compare months in Yearly overview</Link>
      </section>
      <Goals month={d.month} savings />
    </div>
  );
}

function PaymentDialog({
  bill,
  month,
  onClose,
}: {
  bill: Bill;
  month: string;
  onClose: () => void;
}) {
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.getAccounts() });
  const choices = accounts.data?.filter((a) => a.is_active) ?? [];
  const [account, setAccount] = useState<number>();
  const [cost, setCost] = useState(moneyInput(bill.expected_amount_cents));
  const [paid, setPaid] = useState(bill.due_date);
  const [note, setNote] = useState("");
  const selected =
    account ?? choices.find((a) => a.account_type === "checking")?.id ?? choices[0]?.id;
  const save = useSave<undefined>(
    async () =>
      api.markTemplatePaid(bill.id, {
        month,
        occurrence_date: bill.due_date,
        actual_amount_cents: amount(cost, "payment"),
        paid_date: paid,
        account_id: selected,
        note: note.trim(),
      }),
    "Payment recorded",
    onClose,
  );
  return (
    <Modal
      ariaLabel="Record bill payment"
      title={bill.name}
      subtitle={"Due " + bill.due_date}
      onClose={onClose}
    >
      <form
        className="stack-md budget-form"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(undefined);
        }}
      >
        <div className="budget-fields">
          <label>
            Actual amount ($)
            <input
              required
              className="input"
              inputMode="decimal"
              value={cost}
              onChange={(e) => setCost(e.target.value)}
            />
          </label>
          <label>
            Paid on
            <input
              type="date"
              required
              className="input"
              value={paid}
              onChange={(e) => setPaid(e.target.value)}
            />
          </label>
        </div>
        <label>
          Payment account
          <select
            required
            className="select"
            value={selected ?? ""}
            onChange={(e) => setAccount(Number(e.target.value))}
          >
            {choices.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </label>
        {!accounts.isLoading && !choices.length && (
          <div role="alert">Choose an active account in Accounts first.</div>
        )}
        <label>
          Note (optional)
          <input className="input" value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="muted">Creates a manual transaction in {formatMonthLong(month)}.</div>
        <ErrorMessage error={save.error ?? accounts.error} />
        <button className="btn btn-primary" disabled={save.isPending || !selected}>
          Record payment
        </button>
      </form>
    </Modal>
  );
}

function Bills({ d }: { d: DashboardSummaryOut }) {
  const month = d.month;
  const ended = useQuery({
    queryKey: ["ended-template", month],
    queryFn: () => api.getEndedTemplateItems(month),
  });
  const [editing, setEditing] = useState<Bill | "new" | null>(null);
  const [pay, setPay] = useState<Bill | null>(null);
  const [ending, setEnding] = useState<Bill | null>(null);
  const skip = useSave(
    (bill: Bill) => api.skipTemplateItem(bill.id, month, bill.status !== "skipped", bill.due_date),
    "Bill updated",
  );
  const resume = useSave((id: number) => api.resumeTemplateItem(id, month), "Schedule resumed");
  const rows = d.template_checklist;
  return (
    <div className="stack-md">
      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Bills in {formatMonthLong(month)}</h2>
            <div className="budget-note">
              {formatCents(d.unpaid_template_due_cents)} still due ·{" "}
              {rows.filter((b) => b.status === "paid").length} paid
            </div>
          </div>
          <div className="row-flex">
            <Link to="/radar">Recurring radar</Link>
            <button className="btn btn-primary" onClick={() => setEditing("new")}>
              <Plus size={16} />
              New bill
            </button>
          </div>
        </div>
        <ErrorMessage error={skip.error ?? resume.error ?? ended.error} />
        {!rows.length ? (
          <div className="budget-note">
            No bills scheduled. Add a bill or check Recurring radar for patterns in your statements.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Bill</th>
                  <th>Due</th>
                  <th>Frequency</th>
                  <th className="text-right">Expected</th>
                  <th className="text-right">Actual</th>
                  <th>Status</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {rows.map((b) => (
                  <tr key={String(b.id) + "-" + b.due_date}>
                    <td>
                      <strong>{b.name}</strong>
                      <span className="budget-note">{b.group_name}</span>
                    </td>
                    <td>{formatDateShort(b.due_date)}</td>
                    <td>{frequency[b.recurrence]}</td>
                    <td className="num text-right">{formatCents(b.expected_amount_cents)}</td>
                    <td className="num text-right">
                      {b.actual_amount_cents === null ? "—" : formatCents(b.actual_amount_cents)}
                    </td>
                    <td
                      className={
                        b.status === "overdue"
                          ? "status-bad"
                          : b.status === "paid"
                            ? "status-good"
                            : "muted"
                      }
                    >
                      {b.status === "paid" && b.matched_txn_date
                        ? "Paid " + formatDateShort(b.matched_txn_date)
                        : b.status.charAt(0).toUpperCase() + b.status.slice(1)}
                    </td>
                    <td>
                      <div className="row-flex budget-actions">
                        {b.status !== "paid" && (
                          <>
                            <button className="btn btn-sm" onClick={() => setPay(b)}>
                              <Check size={14} />
                              Mark paid
                            </button>
                            <button
                              className="btn btn-sm btn-ghost"
                              disabled={skip.isPending}
                              onClick={() => skip.mutate(b)}
                            >
                              {b.status === "skipped" ? "Unskip" : "Skip"}
                            </button>
                          </>
                        )}
                        {(!b.effective_to_month || b.effective_to_month >= month) && (
                          <>
                            <button
                              className="btn btn-sm btn-ghost"
                              aria-label={"Edit " + b.name}
                              onClick={() => setEditing(b)}
                            >
                              <Pencil size={15} />
                            </button>
                            <button
                              className="btn btn-sm btn-ghost"
                              aria-label={"Delete " + b.name}
                              onClick={() => setEnding(b)}
                            >
                              <Trash2 size={15} />
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {Boolean(ended.data?.length) && (
        <details className="card">
          <summary>Ended bills ({ended.data?.length})</summary>
          {ended.data?.map((b) => (
            <div className="budget-metrics" key={b.id}>
              <span>
                {b.name} · {frequency[b.recurrence]} · {formatCents(b.expected_amount_cents)}
              </span>
              <button
                className="btn btn-sm"
                disabled={resume.isPending}
                onClick={() => resume.mutate(b.id)}
              >
                Resume from {formatMonthLong(month)}
              </button>
            </div>
          ))}
        </details>
      )}
      {editing && (
        <BillEditor
          month={month}
          bill={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {pay && <PaymentDialog month={month} bill={pay} onClose={() => setPay(null)} />}
      {ending && (
        <Confirm
          action="End bill"
          title={"End " + ending.name + "?"}
          onClose={() => setEnding(null)}
          onConfirm={() => api.deleteTemplateItem(ending.id, month)}
        >
          Remove this schedule from {formatMonthLong(month)} onward. Recorded payments and earlier
          months will remain.
        </Confirm>
      )}
    </div>
  );
}

function CategoryEditor({
  category,
  sections,
  onClose,
}: {
  category: Category;
  sections: SectionOut[];
  onClose: () => void;
}) {
  const { record, kind } = category;
  const [name, setName] = useState(record?.name ?? "");
  const [cap, setCap] = useState(moneyInput(record?.monthly_cap_cents ?? null));
  const [section, setSection] = useState(
    record && "section_id" in record ? record.section_id : sections[0]?.id,
  );
  const save = useSave<undefined>(
    async () => {
      const data = { name: name.trim(), monthly_cap_cents: optionalAmount(cap, "default limit") };
      if (!data.name) throw new Error("Enter a category name.");
      if (kind === "group") {
        if (!section) throw new Error("Create a section first.");
        if (record)
          await api.updateGroup(record.id, {
            ...data,
            section_id: section,
            clear_cap: !cap.trim(),
          });
        else await api.createGroup({ ...data, section_id: section });
      } else if (record) await api.updateSection(record.id, { ...data, clear_cap: !cap.trim() });
      else await api.createSection(data);
    },
    "Category saved",
    onClose,
  );
  const title = (record ? "Edit " : "New ") + kind;
  return (
    <Modal ariaLabel={title} title={title} onClose={onClose}>
      <form
        className="stack-md budget-form"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(undefined);
        }}
      >
        {kind === "group" && (
          <label>
            Section
            <select
              className="select"
              required
              value={section ?? ""}
              onChange={(e) => setSection(Number(e.target.value))}
            >
              {sections.map((s) => (
                <option value={s.id} key={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Name
          <input
            className="input"
            required
            maxLength={80}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label>
          Default monthly limit ($)
          <input
            className="input num"
            placeholder="No limit"
            inputMode="decimal"
            value={cap}
            onChange={(e) => setCap(e.target.value)}
          />
        </label>
        <p className="muted">
          Names and sections apply to past transactions too. This limit applies to all months
          without a custom budget.
        </p>
        <ErrorMessage error={save.error} />
        <button className="btn btn-primary" disabled={save.isPending}>
          Save {kind}
        </button>
      </form>
    </Modal>
  );
}

function Categories({ month }: { month: string }) {
  const query = useQuery({
    queryKey: ["sections", "with-archived"],
    queryFn: () => api.getSections(true),
  });
  const [editor, setEditor] = useState<Category | null>(null);
  const [archiving, setArchiving] = useState<Category | null>(null);
  const restore = useSave(async (item: SectionOut | GroupOut) => {
    if ("section_id" in item) await api.restoreGroup(item.id);
    else await api.restoreSection(item.id);
  }, "Category restored");
  const all = (query.data ?? []).filter((s) => !s.is_system);
  const sections = all.filter((s) => !s.archived_at);
  const archived = [
    ...all.filter((s) => s.archived_at),
    ...sections.flatMap((s) => s.groups.filter((g) => g.archived_at)),
  ];
  if (query.error) return <ErrorMessage error={query.error} />;
  if (!query.data) return <div role="status">Loading categories…</div>;
  function row(record: SectionOut | GroupOut) {
    const kind = "section_id" in record ? "group" : "section";
    return (
      <tr key={kind + String(record.id)} className={kind === "section" ? "budget-section" : ""}>
        <td className={kind === "group" ? "budget-indent" : ""}>{record.name}</td>
        <td className="text-right num">
          {record.monthly_cap_cents === null ? "—" : formatCents(record.monthly_cap_cents)}
        </td>
        <td>
          <div className="row-flex budget-actions">
            <button
              className="btn btn-sm btn-ghost"
              aria-label={"Edit " + kind + " " + record.name}
              onClick={() => setEditor({ record, kind })}
            >
              <Pencil size={14} />
              Edit
            </button>
            <button
              className="btn btn-sm btn-ghost"
              aria-label={"Archive " + kind + " " + record.name}
              onClick={() => setArchiving({ record, kind })}
            >
              <Archive size={14} />
              Archive
            </button>
          </div>
        </td>
      </tr>
    );
  }
  return (
    <div className="stack-md">
      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Sections and groups</h2>
            <div className="budget-note">
              Set default limits here. To change a single month, use Budget.
            </div>
          </div>
          <div className="row-flex">
            <button className="btn" onClick={() => setEditor({ kind: "section" })}>
              <Plus size={15} />
              New section
            </button>
            <button
              className="btn btn-primary"
              disabled={!sections.length}
              onClick={() => setEditor({ kind: "group" })}
            >
              <Plus size={15} />
              New group
            </button>
          </div>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Category</th>
                <th className="text-right">Default monthly limit</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {sections.map((s) => (
                <Fragment key={s.id}>
                  {row(s)}
                  {s.groups.filter((g) => !g.archived_at).map((g) => row(g))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {archived.length > 0 && (
        <details className="card">
          <summary>Archived categories ({archived.length})</summary>
          <ErrorMessage error={restore.error} />
          {archived.map((r) => (
            <div
              key={("section_id" in r ? "group" : "section") + String(r.id)}
              className="budget-metrics"
            >
              <span>
                {"section_name" in r ? r.section_name + " · " : ""}
                {r.name}
              </span>
              <button
                className="btn"
                disabled={restore.isPending}
                onClick={() => restore.mutate(r)}
              >
                Restore
              </button>
            </div>
          ))}
        </details>
      )}
      {editor && (
        <CategoryEditor sections={sections} category={editor} onClose={() => setEditor(null)} />
      )}
      {archiving?.record && (
        <Confirm
          title={"Archive " + archiving.record.name + "?"}
          action="Archive"
          onClose={() => setArchiving(null)}
          onConfirm={async () => {
            const r = archiving.record;
            if (!r) return;
            if (archiving.kind === "section") await api.archiveSection(r.id, month);
            else await api.archiveGroup(r.id, month);
          }}
        >
          Hide this {archiving.kind}
          {archiving.kind === "section" ? " and its groups" : ""} and end associated recurring bills
          from {formatMonthLong(month)} onward. Existing transactions will remain.
        </Confirm>
      )}
    </div>
  );
}

export function TemplateGoalsPage({ month }: { month: string }) {
  const [params] = useSearchParams();
  const selected = params.get("tab") as Tab | null;
  const tab = selected && Object.hasOwn(tabs, selected) ? selected : "budget";
  const dash = useQuery({
    queryKey: ["dashboard", month],
    queryFn: () => api.getDashboard(month),
    enabled: tab !== "categories",
  });
  return (
    <div className="stack-md budget-page">
      <div className="card-header">
        <h2 className="page-title">Budget &amp; bills</h2>
        <nav className="tab-strip" aria-label="Budget and bills">
          {Object.entries(tabs).map(([key, name]) => (
            <Link
              key={key}
              to={"/template?tab=" + key + "&month=" + month}
              className={"tab-btn" + (key === tab ? " active" : "")}
              aria-current={key === tab ? "page" : undefined}
            >
              {name}
            </Link>
          ))}
        </nav>
      </div>
      <Fragment key={tab + month}>
        {tab === "categories" ? (
          <Categories month={month} />
        ) : dash.error ? (
          <ErrorMessage error={dash.error} />
        ) : !dash.data ? (
          <div role="status">Loading budget…</div>
        ) : tab === "bills" ? (
          <Bills d={dash.data} />
        ) : tab === "savings" ? (
          <Savings d={dash.data} />
        ) : (
          <Budget d={dash.data} />
        )}
      </Fragment>
    </div>
  );
}

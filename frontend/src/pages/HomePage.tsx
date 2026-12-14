import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  ArrowUpRight,
  Car,
  Coffee,
  GraduationCap,
  House,
  Layers,
  Lightbulb,
  Phone,
  Play,
  ShoppingBag,
  ShoppingCart,
  Train,
  TriangleAlert,
  Utensils,
  Wifi,
  Zap,
  Pencil,
  Check,
  X,
  RotateCcw,
} from "lucide-react";
import { Link } from "react-router-dom";
import { api, type DashboardSummaryOut, type Schema } from "../api/client";
import { DailyPaceChart } from "../components/SpendingCharts";
import { useToast } from "../components/ToastProvider";
import {
  dayIso,
  endOfMonth,
  currentMonthIso,
  formatCents,
  formatDateShort,
  formatMomPct,
  formatMonthShort,
  formatWholeDollars,
  shiftMonth,
  parseDollarInputToCents,
} from "../utils/format";
import "../styles/home.css";

type Group = Schema["GroupSummaryRowOut"];
function category(name: string) {
  const choices = [
    [/house|rent|mortgage|home/i, House, "blue"],
    [/grocery|groceries/i, ShoppingCart, "green"],
    [/food|restaurant|dining/i, Utensils, "orange"],
    [/coffee/i, Coffee, "brown"],
    [/travel|transit/i, Train, "sky"],
    [/car|ride|transport/i, Car, "sky"],
    [/electric|gas|power/i, Zap, "gold"],
    [/shopping|luxury/i, ShoppingBag, "violet"],
    [/stream|subscription/i, Play, "pink"],
    [/internet|wifi/i, Wifi, "blue"],
    [/school|student|college/i, GraduationCap, "violet"],
    [/mobile|phone/i, Phone, "sky"],
    [/utilities/i, Lightbulb, "gold"],
  ] as const;
  const [, Icon, tint] = choices.find(([rx]) => rx.test(name)) ?? [null, Layers, "blue"];
  return { Icon, tint };
}

function SpendingTable({ data: d }: { data: DashboardSummaryOut }) {
  const [expanded, setExpanded] = useState(false);
  const [draft, setDraft] = useState<{ id: number; value: string } | null>(null);
  const qc = useQueryClient();
  const { showToast } = useToast();
  const edit = useMutation({
    mutationFn: async ({ group, reset }: { group: Group; reset: boolean }) => {
      if (reset) return api.resetBudgetCap(d.month, "group", group.group_id);
      const raw = draft?.value.trim() ?? "";
      const value = parseDollarInputToCents(raw);
      if (raw && (!value || value < 0))
        throw new Error("Enter a positive limit or clear the field for no limit.");
      return api.setBudgetCap(d.month, "group", group.group_id, value);
    },
    onSuccess: async () => {
      setDraft(null);
      showToast("Monthly budget updated");
      await qc.invalidateQueries();
    },
  });
  const groups = d.sections.flatMap((s) => s.groups);
  const active = groups.filter((g) => g.cap_cents !== null || g.spent_cents !== 0);
  const visible = expanded ? groups : active.slice(0, 7);
  const editUrl = `/template?tab=budget&month=${d.month}`;
  return (
    <section className="card group-panel">
      <div className="panel-head">
        <h2>Spending by group</h2>
        <Link to={editUrl}>
          <Pencil size={16} /> Edit budget
        </Link>
      </div>
      {visible.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon">
            <Layers size={26} />
          </div>
          <h3>No spending or budgets this month</h3>
          <p className="muted">Import a statement or set a limit for a group to get started.</p>
          <div className="row-flex">
            <Link to={editUrl} className="btn">
              Set a budget
            </Link>
            <Link to="/imports" className="btn btn-primary">
              Import statement
            </Link>
          </div>
        </div>
      ) : (
        <div className="table-wrap">
          <table className="budget-table">
            <thead>
              <tr>
                <th>Group</th>
                <th>Used</th>
                <th>Budget</th>
                <th>Spent</th>
                <th>Left</th>
                {expanded && <th>vs {formatMonthShort(shiftMonth(d.month, -1))}</th>}
              </tr>
            </thead>
            <tbody>
              {visible.map((g) => {
                const { Icon, tint } = category(g.group_name);
                const pct = g.cap_cents ? (g.spent_cents * 100) / g.cap_cents : null;
                const over = g.left_cents !== null && g.left_cents < 0;
                const to = `/transactions?month=${d.month}&group_id=${g.group_id}&kind=spending`;
                const editing = draft?.id === g.group_id;
                const diff = formatMomPct(g.spent_cents, g.last_month_spent_cents);
                return (
                  <tr key={g.group_id} className={`tint-${over ? "orange" : tint}`}>
                    <td>
                      <Link to={to} className="group-link" title={g.section_name}>
                        <span className="group-symbol">
                          <Icon size={16} />
                        </span>
                        {g.group_name}
                      </Link>
                    </td>
                    <td>
                      <div className="usage">
                        {pct === null ? (
                          <span className="muted">—</span>
                        ) : (
                          <>
                            <span>{Math.round(pct)}%</span>
                            <span className="meter">
                              <span style={{ width: `${Math.min(100, Math.max(0, pct))}%` }} />
                            </span>
                          </>
                        )}
                      </div>
                    </td>
                    {editing ? (
                      <td colSpan={expanded ? 4 : 3}>
                        <form
                          className="edit-cap"
                          onSubmit={(e) => {
                            e.preventDefault();
                            edit.mutate({ group: g, reset: false });
                          }}
                        >
                          <input
                            className="input"
                            autoFocus
                            aria-label={`Monthly budget for ${g.group_name}`}
                            placeholder="No limit"
                            inputMode="decimal"
                            value={draft.value}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") setDraft(null);
                            }}
                            onChange={(e) => setDraft({ id: g.group_id, value: e.target.value })}
                          />
                          <button
                            className="btn btn-sm btn-primary"
                            disabled={edit.isPending}
                            aria-label="Save budget"
                          >
                            <Check size={16} />
                          </button>
                          {g.is_overridden && (
                            <button
                              className="plain-button"
                              type="button"
                              title="Reset to default"
                              aria-label="Reset to default"
                              disabled={edit.isPending}
                              onClick={() => edit.mutate({ group: g, reset: true })}
                            >
                              <RotateCcw size={16} />
                            </button>
                          )}
                          <button
                            className="plain-button"
                            type="button"
                            disabled={edit.isPending}
                            aria-label="Cancel budget edit"
                            onClick={() => setDraft(null)}
                          >
                            <X size={17} />
                          </button>
                          {edit.isError && (
                            <span role="alert" className="status-bad">
                              {edit.error.message}
                            </span>
                          )}
                        </form>
                      </td>
                    ) : (
                      <>
                        <td>
                          <button
                            className="cap-trigger"
                            aria-label={`Edit ${g.group_name} budget`}
                            title="Edit monthly limit"
                            disabled={edit.isPending}
                            onClick={() => {
                              edit.reset();
                              setDraft({
                                id: g.group_id,
                                value: g.cap_cents === null ? "" : (g.cap_cents / 100).toFixed(2),
                              });
                            }}
                          >
                            {g.cap_cents === null ? "Set limit" : formatCents(g.cap_cents)}
                          </button>
                        </td>
                        <td>
                          <Link to={to}>{formatCents(g.spent_cents)}</Link>
                        </td>
                        <td className={over ? "status-bad" : ""}>
                          {g.left_cents === null ? "—" : formatCents(g.left_cents)}
                        </td>
                        {expanded && <td className={`status-${diff.tone}`}>{diff.label}</td>}
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <div className="group-footer">
        {groups.length > visible.length || expanded ? (
          <button
            className="text-action"
            aria-expanded={expanded}
            onClick={() => {
              setExpanded(!expanded);
              setDraft(null);
            }}
          >
            {expanded ? "Show less" : "View all groups"}
            <ArrowRight size={16} />
          </button>
        ) : (
          <Link to={`/transactions?month=${d.month}`}>
            View transactions <ArrowRight size={16} />
          </Link>
        )}
      </div>
    </section>
  );
}

function BudgetRing({ data: d }: { data: DashboardSummaryOut }) {
  const goal = d.spending_goal_cents;
  const left = goal === null ? null : goal - d.spending_cents - d.unpaid_template_due_cents;
  const spent = goal ? Math.max(0, Math.min(100, (100 * d.spending_cents) / goal)) : 0;
  const bills = goal ? Math.min(100 - spent, (100 * d.unpaid_template_due_cents) / goal) : 0;
  const config = `/template?tab=budget&month=${d.month}`;
  const exceeded = left !== null && left < 0;
  return (
    <section className="card budget-summary">
      <div className="panel-head">
        <h2>Monthly budget</h2>
        <Link to={config} aria-label="Edit spending goal">
          <Pencil size={17} />
        </Link>
      </div>
      {left === null ? (
        <div className="empty-state">
          <h3>Set a monthly spending goal</h3>
          <p className="muted">See what’s available after scheduled bills.</p>
          <Link className="btn" to={config}>
            Set spending goal
          </Link>
        </div>
      ) : (
        <div className="budget-ring">
          <svg viewBox="0 0 120 120" aria-hidden="true">
            <circle cx="60" cy="60" r="55" fill="none" stroke="var(--track)" strokeWidth="9" />
            <circle
              cx="60"
              cy="60"
              r="55"
              fill="none"
              stroke="var(--reserved)"
              strokeWidth="9"
              pathLength="100"
              strokeDasharray={`${bills} 100`}
              strokeDashoffset={-spent}
            />
            <circle
              cx="60"
              cy="60"
              r="55"
              fill="none"
              stroke="var(--chart-1)"
              strokeLinecap={spent ? "round" : "butt"}
              strokeWidth="9"
              pathLength="100"
              strokeDasharray={`${spent} 100`}
            />
          </svg>
          <div className="ring-content">
            <span>{exceeded ? "Over after bills" : "Left after bills"}</span>
            <strong
              className={exceeded ? "status-bad" : ""}
              style={{ fontSize: `min(10.5cqi, ${89.6 / formatCents(Math.abs(left)).length}cqi)` }}
            >
              {formatCents(Math.abs(left))}
            </strong>
            {d.month === currentMonthIso() && d.days_left > 0 && !exceeded && (
              <span>
                {formatWholeDollars(left / d.days_left)} a day for {d.days_left}{" "}
                {d.days_left === 1 ? "day" : "days"}
              </span>
            )}
          </div>
        </div>
      )}
      <div className="budget-lines">
        <Link to={config}>
          <span>Spending goal</span>
          <span>{goal === null ? "Not set" : formatCents(goal)}</span>
        </Link>
        <Link to={`/transactions?month=${d.month}&kind=spending`}>
          <span className="dot-spent">Spent</span>
          <span>{formatCents(d.spending_cents)}</span>
        </Link>
        <Link to={`/template?tab=bills&month=${d.month}`}>
          <span className="dot-reserved">Bills still due</span>
          <span>{formatCents(d.unpaid_template_due_cents)}</span>
        </Link>
      </div>
    </section>
  );
}
function Pace({ data: d }: { data: DashboardSummaryOut }) {
  const [chart, setChart] = useState(true);
  const projected = d.days_left > 0 && d.elapsed_days > 0;
  const hasPace = d.daily_pace.some(
    (p) => p.cumulative_spent_cents || p.projected_spent_cents || p.goal_pace_cents,
  );
  return (
    <section className="card pace-panel">
      <div className="panel-head">
        <h2>Spending pace</h2>
        <div className="tab-strip">
          {["Chart", "Table"].map((label, i) => (
            <button
              key={label}
              className={`tab-btn ${chart === (i === 0) ? "active" : ""}`}
              aria-pressed={chart === (i === 0)}
              onClick={() => setChart(i === 0)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {chart && !hasPace ? (
        <div className="empty-state">
          <h3>No spending to plot yet</h3>
          <p className="muted">Your daily spending will appear here as you add transactions.</p>
          <Link to={`/template?tab=budget&month=${d.month}`}>
            Set a goal to see your daily pace <ArrowRight size={16} />
          </Link>
        </div>
      ) : chart ? (
        <>
          <DailyPaceChart
            data={d.daily_pace}
            spendingGoalCents={d.spending_goal_cents}
            elapsedDays={d.elapsed_days}
            daysLeft={d.days_left}
            monthShort={formatMonthShort(d.month)}
          />
          <div className="legend">
            <span>Actual</span>
            {projected && <span className="projected">Projected</span>}
            {d.spending_goal_cents && <span className="goal-pace">Goal pace</span>}
          </div>
        </>
      ) : (
        <div className="table-wrap pace-plot">
          <table className="data-table">
            <thead>
              <tr>
                <th>Day</th>
                <th>Actual</th>
                <th>Projected</th>
                <th>Goal pace</th>
              </tr>
            </thead>
            <tbody>
              {d.daily_pace.map((p) => (
                <tr key={p.day}>
                  <td>{formatDateShort(p.date)}</td>
                  <td>{p.day <= d.elapsed_days ? formatCents(p.cumulative_spent_cents) : "—"}</td>
                  <td>
                    {p.projected_spent_cents == null ? "—" : formatCents(p.projected_spent_cents)}
                  </td>
                  <td>{p.goal_pace_cents === null ? "—" : formatCents(p.goal_pace_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {projected && d.projected_crossing_date && (
        <div className="status-warn">
          {d.spending_goal_cents !== null && d.spending_cents > d.spending_goal_cents
            ? `Over your goal by ${formatCents(d.spending_cents - d.spending_goal_cents)}.`
            : `Projected to exceed your goal on ${formatDateShort(d.projected_crossing_date)}.`}
        </div>
      )}
    </section>
  );
}
export function HomePage({ month }: { month: string }) {
  const dash = useQuery({ queryKey: ["dashboard", month], queryFn: () => api.getDashboard(month) });
  const cutoff = month < currentMonthIso() ? endOfMonth(month) : dayIso();
  const portfolio = useQuery({
    queryKey: ["portfolio", cutoff],
    queryFn: () => api.portfolio(cutoff),
  });
  if (dash.isError)
    return (
      <div className="banner banner-bad" role="alert">
        {dash.error.message}
        <button className="btn" onClick={() => void dash.refetch()}>
          Retry
        </button>
      </div>
    );
  if (!dash.data)
    return (
      <div className="muted" role="status">
        Loading this month…
      </div>
    );
  const d = dash.data;
  const unsorted = d.sections.flatMap((s) => s.groups).find((g) => g.is_unsorted);
  const worth = portfolio.data?.summary;
  const bills = d.template_checklist.filter((b) => b.status === "overdue" || b.status === "due");
  const billsUrl = `/template?tab=bills&month=${month}`;
  const summary = [
    ["Spent", formatCents(d.spending_cents), `/transactions?month=${month}&kind=spending`],
    ["Income", formatCents(d.income_cents), `/transactions?month=${month}&kind=income`],
    ["Net saved", formatCents(d.net_savings_cents), `/transactions?month=${month}`],
    [
      "Net worth",
      portfolio.isError
        ? "Unavailable"
        : !worth
          ? "…"
          : worth.net_cents == null
            ? "Set balances"
            : formatCents(worth.net_cents),
      worth?.net_cents == null ? "/accounts" : `/net-worth?as_of=${cutoff}`,
    ],
  ] as const;
  return (
    <div className="home stack-md">
      <div className="metric-strip">
        {summary.map(([name, amount, url], i) => (
          <Link to={url} key={name}>
            <span className={i === 0 ? "hero-spend-label" : ""}>
              {name}
              {i === 3 && <ArrowUpRight size={15} />}{" "}
              {i === 3 && worth?.net_cents != null && !!worth.missing_accounts.length && (
                <small title={worth.missing_accounts.join(", ")}>Partial</small>
              )}
            </span>
            <strong className={i === 0 ? "hero-spend-value" : ""}>{amount}</strong>
          </Link>
        ))}
      </div>
      {d.unsorted_warning && (
        <div className="banner banner-warn" data-testid="unsorted-warning">
          <span>
            <TriangleAlert size={15} /> {formatCents(d.unsorted_cents)} ({d.unsorted_pct}%) of your
            spending is unsorted.
          </span>
          <Link
            to={`/transactions?month=${month}&kind=spending&group_id=${unsorted?.group_id ?? ""}`}
          >
            Review this month
          </Link>
        </div>
      )}
      <div className="dashboard-layout">
        <div className="stack-md home-main">
          <SpendingTable key={month} data={d} />
          <Pace data={d} />
        </div>
        <div className="stack-md home-side">
          <BudgetRing data={d} />
          <section className="card upcoming">
            <div className="panel-head">
              <h2>Upcoming bills</h2>
              <Link to={billsUrl}>Manage</Link>
            </div>
            {bills.length === 0 && (
              <p className="muted">
                {d.template_checklist.length
                  ? "No more bills due this month."
                  : "No bills scheduled this month."}
              </p>
            )}
            {bills.slice(0, 3).map((b) => {
              const { Icon } = category(b.name + " " + b.group_name);
              return (
                <Link key={`${b.id}-${b.due_date}`} className="bill-row" to={billsUrl}>
                  <Icon size={16} />
                  <span>{b.name}</span>
                  <span className={b.status === "overdue" ? "status-bad" : "muted"}>
                    {b.status === "overdue" ? "Overdue · " : ""}
                    {formatDateShort(b.due_date)}
                  </span>
                  <span>{formatCents(b.expected_amount_cents)}</span>
                </Link>
              );
            })}
            {bills.length > 3 && (
              <Link className="text-action" to={billsUrl}>
                View all {bills.length} bills <ArrowRight size={16} />
              </Link>
            )}
          </section>
          <section className="card">
            <div className="panel-head">
              <h2>Needs review</h2>
              <Link to="/inbox">
                {d.inbox_count === 0
                  ? "All clear"
                  : `${d.inbox_count} transaction${d.inbox_count === 1 ? "" : "s"}`}{" "}
                <ArrowRight size={16} />
              </Link>
            </div>
            {d.inbox_count > 0 && (
              <details className="detail-disclosure">
                <summary>All months</summary>
                {Object.entries(d.inbox_breakdown ?? {}).map(([k, v]) =>
                  v > 0 ? (
                    <div className="kv-row" key={k}>
                      <span>{k.replaceAll("_", " ")}</span>
                      {v}
                    </div>
                  ) : null,
                )}
              </details>
            )}
          </section>
          {d.open_lent_count > 0 && (
            <section className="card panel-head" data-testid="home-owed-card">
              <h2>Owed to you</h2>
              <Link to="/transactions?lent=open">
                {formatCents(d.owed_to_you_cents)}
                <ArrowRight size={16} />
              </Link>
            </section>
          )}
          <section className="card">
            <div className="panel-head">
              <h2>Savings target</h2>
              <Link to={`/template?month=${month}&tab=savings`}>
                {d.savings_target_cents === null
                  ? "Set target"
                  : formatCents(d.savings_target_cents)}{" "}
                <ArrowRight size={16} />
              </Link>
            </div>
            {d.savings_target_cents !== null && (
              <p className="muted">
                {d.days_left > 0 ? "Projected savings" : "Net saved"}{" "}
                {formatCents(d.projected_net_savings_cents)}
              </p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

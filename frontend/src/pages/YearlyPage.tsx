import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { YearlyComparisonChart } from "../components/SpendingCharts";
import { formatCents, formatMomPct, formatMonthNameOnly, formatMonthShort } from "../utils/format";

export function YearlyPage({
  activeMonth,
  onSelectMonth,
}: {
  activeMonth: string;
  onSelectMonth: (month: string) => void;
}) {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const requested = Number(params.get("year"));
  const year =
    Number.isInteger(requested) && requested >= 1900 && requested <= 2100
      ? requested
      : Number(activeMonth.slice(0, 4));
  const viewMode = params.get("view") === "table" ? "table" : "chart";
  const [showAll, setShowAll] = useState(false);
  function select(nextYear: number, view: string = viewMode) {
    const next = new URLSearchParams(params);
    next.set("year", String(nextYear));
    if (view === "chart") next.delete("view");
    else next.set("view", view);
    setParams(next);
  }
  function openMonth(month: string) {
    onSelectMonth(month);
    navigate("/?month=" + month);
  }

  const yearlyQuery = useQuery({
    queryKey: ["yearly", year],
    queryFn: () => api.getYearlyAnalytics(year),
  });

  if (yearlyQuery.isLoading) {
    return (
      <div role="status" className="muted">
        Loading {year} overview…
      </div>
    );
  }
  if (yearlyQuery.error || !yearlyQuery.data) {
    return (
      <div role="alert" className="banner banner-bad status-bad">
        Failed to load yearly summary:{" "}
        {yearlyQuery.error instanceof Error ? yearlyQuery.error.message : "Unknown error"}
        <button
          className="btn"
          disabled={yearlyQuery.isFetching}
          onClick={() => void yearlyQuery.refetch()}
        >
          Retry
        </button>
      </div>
    );
  }

  const y = yearlyQuery.data;
  const sections = y.sections
    .map((section) => ({
      ...section,
      groups: section.groups.filter(
        (group) => showAll || group.monthly_cents.some((value) => value !== 0),
      ),
    }))
    .filter((section) => section.groups.length);
  const hasEmpty = y.sections.some((section) =>
    section.groups.some((group) => group.monthly_cents.every((value) => value === 0)),
  );
  const hasGoal = y.months.some((m) => m.spending_goal_cents !== null);

  return (
    <div className="stack-md">
      <div className="row-flex">
        <button
          type="button"
          className="icon-nav-btn"
          aria-label="Previous year"
          disabled={year <= 1900}
          onClick={() => select(year - 1)}
        >
          <ChevronLeft size={17} />
        </button>
        <select
          className="select num"
          aria-label="Select year"
          value={year}
          style={{ fontWeight: 650, fontSize: "var(--type-body)" }}
          onChange={(e) => select(Number(e.target.value))}
        >
          {y.available_years
            .filter((yr) => yr >= 1900 && yr <= 2100)
            .map((yr) => (
              <option key={yr} value={yr}>
                {yr}
              </option>
            ))}
        </select>
        <button
          type="button"
          className="icon-nav-btn"
          aria-label="Next year"
          disabled={year >= 2100}
          onClick={() => select(year + 1)}
        >
          <ChevronRight size={17} />
        </button>
        <span className="muted">
          {y.active_months_count
            ? `${y.active_months_count} active month${y.active_months_count === 1 ? "" : "s"}`
            : `No income or spending recorded in ${year}.`}
          {y.highest_spend_month && y.total_spending_cents > 0 && (
            <>
              {" "}
              · Highest spending in{" "}
              <Link
                to={"/?month=" + y.highest_spend_month}
                onClick={() => onSelectMonth(y.highest_spend_month ?? activeMonth)}
              >
                {formatMonthNameOnly(y.highest_spend_month)}
              </Link>
            </>
          )}
        </span>
      </div>

      <div className="kpi-strip-4">
        <div className="kpi-cell">
          <div className="kpi-label">Total spent</div>
          <div className="kpi-val">{formatCents(y.total_spending_cents)}</div>
          <div className="kpi-sub">
            {y.active_months_count > 0
              ? `Avg ${formatCents(y.avg_monthly_spending_cents)}/mo`
              : "No active months"}
          </div>
        </div>

        <div className="kpi-cell">
          <div className="kpi-label">Total income</div>
          <div className="kpi-val">{formatCents(y.total_income_cents)}</div>
          <div className="kpi-sub">
            {y.active_months_count > 0
              ? `Avg ${formatCents(y.avg_monthly_income_cents)}/mo`
              : "Excludes transfers"}
          </div>
        </div>

        <div className="kpi-cell">
          <div className="kpi-label">Net saved</div>
          <div
            className={`kpi-val ${y.total_net_savings_cents >= 0 ? "status-good" : "status-bad"}`}
          >
            {y.total_net_savings_cents >= 0
              ? `+${formatCents(y.total_net_savings_cents)}`
              : formatCents(y.total_net_savings_cents)}
          </div>
          <div className="kpi-sub">
            {y.savings_rate_pct !== null ? `${y.savings_rate_pct}% savings rate` : "No income yet"}
          </div>
        </div>

        <div className="kpi-cell">
          <div className="kpi-label">Spending goals</div>
          <div className="kpi-val">
            {y.months_with_goal > 0
              ? `${y.months_under_goal} / ${y.months_with_goal}`
              : hasGoal
                ? "—"
                : "No goals"}
          </div>
          <div className="kpi-sub">
            {hasGoal ? (
              y.months_with_goal > 0 ? (
                "Active months at or under the limit"
              ) : (
                "No activity in months with goals"
              )
            ) : (
              <Link to={`/template?tab=budget&month=${year}-${activeMonth.slice(5)}`}>
                Set a monthly goal
              </Link>
            )}
          </div>
        </div>
      </div>

      <section className="editorial-section">
        <div className="card-header">
          <div className="row-flex" style={{ gap: 18 }}>
            <h2 className="card-title">Month-to-month performance</h2>
            {viewMode === "chart" && (
              <div className="row-flex muted" style={{ fontSize: 13, gap: 14 }}>
                <span>
                  <span style={{ color: "var(--chart-3)" }}>■</span> Income
                </span>
                <span>
                  <span style={{ color: "var(--chart-1)" }}>■</span> Spending
                </span>
              </div>
            )}
          </div>

          <div className="tab-strip">
            <button
              type="button"
              className={`tab-btn ${viewMode === "chart" ? "active" : ""}`}
              aria-pressed={viewMode === "chart"}
              onClick={() => select(year, "chart")}
            >
              Chart
            </button>
            <button
              type="button"
              className={`tab-btn ${viewMode === "table" ? "active" : ""}`}
              aria-pressed={viewMode === "table"}
              onClick={() => select(year, "table")}
            >
              Scorecard
            </button>
          </div>
        </div>

        {viewMode === "chart" && <YearlyComparisonChart months={y.months} onMonth={openMonth} />}

        <div className="table-wrap" style={{ marginTop: viewMode === "chart" ? 16 : 0 }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>Month</th>
                <th className="text-right">Income</th>
                <th className="text-right">Spending</th>
                <th className="text-right">Goal</th>
                <th className="text-right">Net saved</th>
                <th className="text-right">vs prior month</th>
                <th className="text-right">Status</th>
              </tr>
            </thead>
            <tbody>
              {y.months.map((m) => {
                const delta = m.mom_spending_delta_cents;
                const mom =
                  m.txn_count > 0 && delta !== null
                    ? formatMomPct(m.spending_cents, m.spending_cents - delta)
                    : { label: "—", tone: "muted" as const };
                return (
                  <tr
                    key={m.month}
                    className={`clickable-row ${m.month === activeMonth ? "row-selected" : ""}`}
                    onClick={() => openMonth(m.month)}
                  >
                    <td style={{ fontWeight: 600 }}>
                      <Link
                        to={"/?month=" + m.month}
                        aria-current={m.month === activeMonth ? "date" : undefined}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectMonth(m.month);
                        }}
                      >
                        {formatMonthShort(m.month)} {y.year}
                      </Link>
                    </td>
                    <td className="mono text-right">{formatCents(m.income_cents)}</td>
                    <td className="mono text-right">{formatCents(m.spending_cents)}</td>
                    <td className="mono text-right muted">
                      {m.spending_goal_cents !== null ? formatCents(m.spending_goal_cents) : "—"}
                    </td>
                    <td
                      className={`mono text-right ${
                        m.net_savings_cents > 0
                          ? "status-good"
                          : m.net_savings_cents < 0
                            ? "status-bad"
                            : "muted"
                      }`}
                    >
                      {m.net_savings_cents > 0
                        ? `+${formatCents(m.net_savings_cents)}`
                        : formatCents(m.net_savings_cents)}
                    </td>
                    <td
                      className={`num text-right ${
                        mom.tone === "bad"
                          ? "status-bad"
                          : mom.tone === "good"
                            ? "status-good"
                            : "muted"
                      }`}
                    >
                      {mom.label}
                    </td>
                    <td className="text-right">
                      {m.txn_count === 0 && m.spending_cents === 0 && m.income_cents === 0 ? (
                        <span className="muted" style={{ fontSize: 12 }}>
                          No activity
                        </span>
                      ) : m.spending_goal_cents === null ? (
                        <span className="muted" style={{ fontSize: 12 }}>
                          No goal
                        </span>
                      ) : m.goal_delta_cents === 0 ? (
                        <span>At limit</span>
                      ) : m.spending_status === "bad" ? (
                        <span className="status-bad" style={{ fontSize: 12, fontWeight: 600 }}>
                          Over by{" "}
                          {formatCents(
                            (m.goal_delta_cents ?? 0) > 0 ? (m.goal_delta_cents ?? 0) : 0,
                          )}
                        </span>
                      ) : m.spending_status === "warn" ? (
                        <span className="status-warn" style={{ fontSize: 12, fontWeight: 600 }}>
                          Close ({formatCents(-(m.goal_delta_cents ?? 0))} left)
                        </span>
                      ) : (
                        <span className="status-good" style={{ fontSize: 12, fontWeight: 600 }}>
                          Under goal
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="editorial-section">
        <div className="card-header">
          <div>
            <h2 className="card-title">{y.year} spending by section &amp; group</h2>
            <div className="muted" style={{ fontSize: 12 }}>
              Select a group to see its history and transactions.
            </div>
          </div>
          <div className="row-flex">
            {hasEmpty && (
              <button
                className="btn btn-sm"
                aria-pressed={showAll}
                onClick={() => setShowAll(!showAll)}
              >
                {showAll ? "Hide empty groups" : "Show empty groups"}
              </button>
            )}
            <Link to={`/transactions?date_from=${year}-01-01&date_to=${year}-12-31&kind=spending`}>
              Transactions by date
            </Link>
          </div>
        </div>
        {!sections.length && <div className="muted">No spending recorded in {year}.</div>}

        {sections.map((sec) => (
          <div key={sec.section_id} className="section-block-table">
            <table className="data-table">
              <thead>
                <tr>
                  <th style={{ color: "var(--text)", fontWeight: 600, fontSize: 13 }}>
                    {sec.section_name}
                    {sec.is_archived && (
                      <span className="badge-neutral" style={{ marginLeft: 8 }}>
                        Archived
                      </span>
                    )}
                  </th>
                  <th className="text-right">Year Total</th>
                  <th className="text-right">Monthly Avg</th>
                  <th className="text-right">Share of Year</th>
                </tr>
              </thead>
              <tbody>
                {sec.groups.map((grp) => (
                  <tr key={grp.group_id}>
                    <td>
                      <Link to={`/groups/${grp.group_id}`}>{grp.group_name}</Link>
                      {grp.is_archived && (
                        <span className="badge-neutral" style={{ marginLeft: 8 }}>
                          Archived
                        </span>
                      )}
                    </td>
                    <td className="num text-right">{formatCents(grp.total_spent_cents)}</td>
                    <td className="num text-right muted">{formatCents(grp.monthly_avg_cents)}</td>
                    <td className="num text-right muted">{grp.share_pct}%</td>
                  </tr>
                ))}
                <tr className="section-total-row">
                  <td>Total</td>
                  <td className="num text-right">
                    <span className="double-rule-num">{formatCents(sec.total_spent_cents)}</span>
                  </td>
                  <td className="num text-right muted">{formatCents(sec.monthly_avg_cents)}</td>
                  <td className="num text-right muted">{sec.share_pct}%</td>
                </tr>
              </tbody>
            </table>
          </div>
        ))}
      </section>
    </div>
  );
}

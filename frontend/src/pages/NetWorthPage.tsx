import { Link, useSearchParams } from "react-router-dom";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ArrowRight } from "lucide-react";
import {
  amountLabel,
  dateLabel,
  Incomplete,
  isDebt,
  PortfolioStatus,
  PortfolioSummary,
  usePortfolio,
} from "../components/Portfolio";
import { dayIso, formatCents, formatMonthShort, formatWholeDollars } from "../utils/format";

export default function NetWorthPage() {
  const [params, setParams] = useSearchParams();
  const today = dayIso();
  const asOf = params.get("as_of") || today;
  const query = usePortfolio(asOf);
  const controls = (
    <div className="panel-head">
      <label>
        As of{" "}
        <input
          aria-label="As of"
          className="input"
          type="date"
          value={asOf}
          min="1900-01-01"
          max={today}
          onChange={(e) => {
            if (e.currentTarget.validity.valid && e.target.value)
              setParams({ as_of: e.target.value });
          }}
        />
      </label>
      <div className="row-flex">
        {asOf !== today && (
          <button className="btn" onClick={() => setParams({})}>
            Today
          </button>
        )}
        <Link className="text-action" to="/accounts">
          Manage accounts <ArrowRight size={16} />
        </Link>
      </div>
    </div>
  );
  if (query.isError || !query.data)
    return (
      <div className="stack-md">
        {controls}
        <PortfolioStatus query={query} />
      </div>
    );
  const { history, summary, accounts, holdings } = query.data;
  const previous = history.at(-2)?.net_cents;
  const delta = summary.net_cents != null && previous != null ? summary.net_cents - previous : null;
  return (
    <div className="stack-md">
      {controls}
      <PortfolioSummary point={summary} accounts={accounts} />
      <Incomplete point={summary} />
      <div className="account-layout">
        <section className="card stack-md">
          <div className="panel-head">
            <h2>Net worth over time</h2>
            <span className="muted">12 months</span>
          </div>
          <div>
            <strong className="worth-value">{amountLabel(summary.net_cents)}</strong>
            {delta !== null && (
              <p className={delta < 0 ? "status-bad" : "status-good"}>
                {delta > 0 ? "+" : ""}
                {formatCents(delta)} since last month
              </p>
            )}
          </div>
          {summary.net_cents === null ? (
            <div className="empty-state">
              <h3>No balances for this date</h3>
              <Link to="/accounts">Set starting balances or add a value</Link>
            </div>
          ) : (
            <div className="worth-chart">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={history} margin={{ top: 15, left: 12, right: 16, bottom: 4 }}>
                  <CartesianGrid stroke="var(--border)" vertical={false} />
                  <XAxis
                    dataKey="as_of"
                    tickFormatter={formatMonthShort}
                    tickLine={false}
                    axisLine={false}
                    fontSize={12}
                    stroke="var(--text-muted)"
                  />
                  <YAxis
                    tickFormatter={formatWholeDollars}
                    tickLine={false}
                    axisLine={false}
                    width={76}
                    fontSize={12}
                    stroke="var(--text-muted)"
                    domain={["auto", "auto"]}
                  />
                  <Tooltip
                    contentStyle={{ background: "var(--card)", borderColor: "var(--border)" }}
                    labelFormatter={(d) => dateLabel(String(d))}
                    formatter={(v) => [formatCents(Number(v)), "Net worth"]}
                  />
                  <Area
                    type="linear"
                    dataKey="net_cents"
                    stroke="var(--chart-1)"
                    strokeWidth={2.5}
                    dot={{ r: 3, fill: "var(--chart-1)" }}
                    fill="var(--chart-1)"
                    fillOpacity={0.1}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </section>
        <section className="card stack-md">
          <h2>Balances on {dateLabel(asOf)}</h2>
          {accounts
            .filter(
              (a) =>
                a.balance_cents !== null &&
                (a.is_active || (!!a.archived_on && a.archived_on > asOf)),
            )
            .map((a) => (
              <Link className="account-line" key={a.id} to={`/accounts?account_id=${a.id}`}>
                <span>{a.name}</span>
                <strong>{amountLabel(a.balance_cents)}</strong>
              </Link>
            ))}
          {holdings.map(
            (h) =>
              h.valuations[0] && (
                <div className="account-line" key={h.id}>
                  <span>
                    {h.name}
                    <small>Valued {dateLabel(h.valuations[0].as_of)}</small>
                  </span>
                  <strong>{formatCents((isDebt(h) ? -1 : 1) * h.valuations[0].value_cents)}</strong>
                </div>
              ),
          )}
          <div className="account-line rule">
            Net worth<strong>{amountLabel(summary.net_cents)}</strong>
          </div>
          <p className="muted">
            Posted account balances plus the latest dated values, less debts. Money owed to you is
            tracked separately.
          </p>
        </section>
      </div>
      <section className="card stack-md">
        <h2>Monthly history</h2>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Through</th>
                <th className="text-right">Cash &amp; bank</th>
                <th className="text-right">Cards owed</th>
                <th className="text-right">Manual assets</th>
                <th className="text-right">Other debts</th>
                <th className="text-right">Net worth</th>
              </tr>
            </thead>
            <tbody>
              {history
                .slice()
                .reverse()
                .map((p) => (
                  <tr key={p.as_of}>
                    <td>
                      <Link to={`/net-worth?as_of=${p.as_of}`}>{dateLabel(p.as_of)}</Link>
                    </td>
                    {[p.bank_cents, p.cards_cents, p.assets_cents, p.debts_cents, p.net_cents].map(
                      (v, i) => (
                        <td key={i} className="text-right">
                          {p.net_cents === null ? "—" : amountLabel(v)}
                          {i === 4 && !!p.missing_accounts.length && p.net_cents !== null && (
                            <small title={p.missing_accounts.join(", ")}> · Partial</small>
                          )}
                        </td>
                      ),
                    )}
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import {
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  CreditCard,
  Landmark,
  Pencil,
  Plus,
  TriangleAlert,
  Wallet,
} from "lucide-react";
import { api } from "../api/client";
import {
  AccountForm,
  amountLabel,
  dateLabel,
  HoldingForm,
  HoldingIcon,
  isDebt,
  PortfolioStatus,
  PortfolioSummary,
  usePortfolio,
  type Account,
  type Holding,
  type Statement,
} from "../components/Portfolio";
import { formatCents, formatDateShort } from "../utils/format";

function status(s?: Statement) {
  if (!s) return "Manual";
  if (s.difference_cents === null) return "Incomplete";
  return s.difference_cents !== 0 || !!s.ledger_difference_cents ? "Review" : "Matched";
}
function Activity({ id }: { id: number }) {
  const query = useQuery({
    queryKey: ["transactions", { account_id: id, date_basis: "posted" }],
    queryFn: () => api.getTransactions({ account_id: id, date_basis: "posted" }),
  });
  if (query.isError)
    return (
      <button className="btn" onClick={() => void query.refetch()}>
        Retry activity
      </button>
    );
  if (!query.data) return <p role="status">Loading activity…</p>;
  return (
    <>
      {query.data.length === 0 && <p>No transactions yet.</p>}
      {query.data.slice(0, 8).map((t) => (
        <div className="account-line" key={t.line_id}>
          <span>
            {t.raw_description}
            <small>{formatDateShort(t.post_date)}</small>
          </span>
          <span>{formatCents(t.amount_cents)}</span>
        </div>
      ))}
      <Link className="btn" to={`/transactions?account_id=${id}&date_basis=posted`}>
        View transactions <ArrowRight size={16} />
      </Link>
    </>
  );
}

function Reconcile({ account: a, edit }: { account: Account; edit: () => void }) {
  const [index, setIndex] = useState(0);
  const s = a.statements[index] ?? a.statements[0];
  const [tab, setTab] = useState("Reconcile");
  const review = status(s) === "Review";
  return (
    <section className="card account-detail stack-md" aria-label="Account details">
      <div className="panel-head">
        <h2>{a.name}</h2>
        <button aria-label={`Edit ${a.name}`} className="text-action" onClick={edit}>
          <Pencil size={18} />
        </button>
      </div>
      <div className="tab-strip">
        {["Reconcile", "Activity"].map((label) => (
          <button
            key={label}
            aria-pressed={tab === label}
            className={`tab-btn ${tab === label ? "active" : ""}`}
            onClick={() => setTab(label)}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "Activity" ? (
        <Activity id={a.id} />
      ) : (
        <>
          {a.opening_date === null && (
            <div className="setup-balance">
              <strong>Starting balance needed</strong>
              <p>Include this account in net worth by confirming a balance and date.</p>
              <button onClick={edit} className="btn btn-primary">
                Set starting balance
              </button>
            </div>
          )}
          {s ? (
            <>
              <select
                aria-label="Statement period"
                className="select"
                value={index}
                onChange={(e) => setIndex(Number(e.target.value))}
              >
                {a.statements.map((statement, i) => (
                  <option key={statement.id} value={i}>
                    {dateLabel(statement.period_start)} – {dateLabel(statement.period_end)}
                  </option>
                ))}
              </select>
              <div className="account-line">
                Opening balance<span>{amountLabel(s.opening_cents)}</span>
              </div>
              <div className="account-line">
                Money in<span>+{formatCents(s.inflow_cents)}</span>
              </div>
              <div className="account-line">
                Money out<span>{formatCents(s.outflow_cents)}</span>
              </div>
              <div className="account-line rule">
                Calculated balance<strong>{amountLabel(s.calculated_cents)}</strong>
              </div>
              <div className="account-line">
                Statement balance<strong>{amountLabel(s.closing_cents)}</strong>
              </div>
              <div
                className={`account-line banner ${review ? "banner-warn status-warn" : s.difference_cents === 0 ? "status-good" : ""}`}
              >
                <span>
                  {review ? (
                    <TriangleAlert size={17} />
                  ) : s.difference_cents === 0 ? (
                    <CheckCircle2 size={17} />
                  ) : null}{" "}
                  Difference
                </span>
                <strong>{amountLabel(s.difference_cents)}</strong>
              </div>
              {!!s.ledger_difference_cents && s.ledger_difference_cents !== s.difference_cents && (
                <p className="status-warn">
                  The closing balance is {formatCents(s.ledger_difference_cents)} from your running
                  balance. Check prior statements and the starting balance.
                </p>
              )}
              <p className="muted">
                {s.difference_cents === null
                  ? "Statement totals are incomplete."
                  : review
                    ? "Review posted transactions for this period."
                    : "The statement matches posted activity."}
              </p>
              <Link
                className="btn btn-primary"
                to={`/transactions?account_id=${a.id}&date_from=${s.period_start}&date_to=${s.period_end}&date_basis=posted`}
              >
                Review transactions <ArrowRight size={17} />
              </Link>
            </>
          ) : (
            <>
              {a.opening_date && (
                <>
                  <div className="account-line">
                    <span>
                      Starting balance<small>{dateLabel(a.opening_date)}</small>
                    </span>
                    <strong>{amountLabel(a.opening_cents)}</strong>
                  </div>
                  <div className="account-line">
                    Current balance<strong>{amountLabel(a.balance_cents)}</strong>
                  </div>
                </>
              )}
              <p className="muted">
                {a.institution === "manual"
                  ? "Manual account. Record transactions to update the balance."
                  : "Import a PDF statement to compare opening and closing balances with posted activity."}
              </p>
              {a.institution !== "manual" && a.is_active && (
                <Link className="text-action" to="/imports">
                  Import statement <ArrowRight size={16} />
                </Link>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}

export default function AccountsPage() {
  const [params, setParams] = useSearchParams();
  const [editing, setEditing] = useState(false);
  const [holding, setHolding] = useState<Holding | null | "new">(null);
  const [archived, showArchived] = useState(false);
  const query = usePortfolio();
  const adding = params.get("new") === "account";
  if (query.isError || !query.data) return <PortfolioStatus query={query} />;
  const { accounts, holdings, summary } = query.data;
  const selected =
    accounts.find((a) => a.id === Number(params.get("account_id"))) ??
    accounts.find((a) => a.statements.length && a.is_active) ??
    accounts[0];
  const others = accounts.filter((a) => !a.is_active);
  function select(id: number) {
    setParams({ account_id: String(id) }, { replace: true });
    if (window.innerWidth <= 960)
      requestAnimationFrame(() =>
        document.querySelector(".account-detail")?.scrollIntoView({ block: "start" }),
      );
  }
  function row(a: Account) {
    const Icon =
      a.account_type === "credit_card" ? CreditCard : a.account_type === "cash" ? Wallet : Landmark;
    const text = !a.is_active
      ? "Archived"
      : a.balance_cents === null
        ? "Set balance"
        : a.statements.length
          ? status(a.statements[0])
          : a.institution === "manual"
            ? "Manual"
            : "No statement";
    return (
      <button
        className="account-row"
        key={a.id}
        onClick={() => select(a.id)}
        aria-pressed={a.id === selected?.id}
      >
        <span className="account-name">
          <span className="account-icon">
            <Icon size={21} />
          </span>
          <span>
            {a.name}
            {a.last_four && <small>•• {a.last_four}</small>}
          </span>
        </span>
        <span>
          <span
            className={`account-status ${text === "Review" ? "warn" : text === "Matched" ? "good" : ""}`}
          >
            {text}
          </span>
        </span>
        <span>{amountLabel(a.balance_cents)}</span>
      </button>
    );
  }
  return (
    <div className="stack-md">
      <PortfolioSummary point={summary} accounts={accounts} />
      <div className="account-layout">
        <div className="card account-list">
          <div className="panel-head">
            <h2>Bank, cash &amp; cards</h2>
            <span className="muted">As of {dateLabel(summary.as_of)}</span>
          </div>
          <div className="account-row account-label">
            <span>Account</span>
            <span>Status</span>
            <span>Balance</span>
          </div>
          {accounts.filter((a) => a.is_active).map(row)}
          {others.length > 0 && (
            <>
              <button
                className="text-action archived"
                aria-expanded={archived}
                onClick={() => showArchived(!archived)}
              >
                {archived ? "Hide" : "Show"} archived ({others.length})
              </button>
              {(archived || selected?.is_active === false) && others.map(row)}
            </>
          )}
          <div className="panel-head rule">
            <h2>Manual assets &amp; debts</h2>
            <button className="text-action" onClick={() => setHolding("new")}>
              <Plus size={16} /> Add value
            </button>
          </div>
          {holdings.length ? (
            <>
              <div className="account-row account-label">
                <span>Item</span>
                <span>As of</span>
                <span>Value</span>
              </div>
              {holdings.map((h) => {
                const latest = h.valuations[0];
                if (!latest) return null;
                return (
                  <button className="account-row" key={h.id} onClick={() => setHolding(h)}>
                    <span className="account-name">
                      <HoldingIcon item={h} />
                      {h.name}
                    </span>
                    <span className="muted">{dateLabel(latest.as_of)}</span>
                    <span>{formatCents(isDebt(h) ? -latest.value_cents : latest.value_cents)}</span>
                  </button>
                );
              })}
            </>
          ) : (
            <p className="muted">
              Add an investment, property, vehicle or outstanding loan. Use a dated value to track
              changes.
            </p>
          )}
          <Link className="panel-head rule net-total" to="/net-worth">
            <h2>
              Net worth <ArrowUpRight size={20} />
            </h2>
            <strong>{amountLabel(summary.net_cents)}</strong>
          </Link>
          {!!summary.missing_accounts.length && (
            <p className="muted">Totals exclude accounts without starting balances.</p>
          )}
        </div>
        {selected && (
          <Reconcile key={selected.id} account={selected} edit={() => setEditing(true)} />
        )}
      </div>
      {(adding || editing) && (
        <AccountForm
          account={adding ? undefined : selected}
          onClose={() => {
            setEditing(false);
            if (adding) setParams({}, { replace: true });
          }}
          onSave={(id) => {
            setEditing(false);
            select(id);
          }}
        />
      )}
      {holding && (
        <HoldingForm
          item={holding === "new" ? undefined : holding}
          onClose={() => setHolding(null)}
        />
      )}
    </div>
  );
}

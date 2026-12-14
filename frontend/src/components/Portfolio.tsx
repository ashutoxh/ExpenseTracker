import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { BriefcaseBusiness, Car, House, Layers, Landmark, Receipt } from "lucide-react";
import { api, type Schema } from "../api/client";
import { dayIso, formatCents, parseDollarInputToCents } from "../utils/format";
import { Modal } from "./Modal";
import { useToast } from "./ToastProvider";
import "../styles/portfolio.css";

export type Account = Schema["AccountBalance"];
export type Holding = Schema["HoldingOut"];
export type Statement = Schema["StatementCheck"];
export type Worth = Schema["WorthPoint"];
export function usePortfolio(asOf = dayIso()) {
  return useQuery({ queryKey: ["portfolio", asOf], queryFn: () => api.portfolio(asOf) });
}
export function dateLabel(iso: string) {
  return new Date(iso + "T12:00:00").toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}
export const amountLabel = (n: number | null) => (n == null ? "—" : formatCents(n));
export const isDebt = (h: Holding) => h.kind === "loan" || h.kind === "debt";
export function PortfolioSummary({ point: p, accounts }: { point: Worth; accounts: Account[] }) {
  function total(cards: boolean) {
    const matching = accounts.filter(
      (a) =>
        (!a.archived_on || a.archived_on > p.as_of) && (a.account_type === "credit_card") === cards,
    );
    if (matching.length && matching.every((a) => a.balance_cents === null)) return null;
    return cards ? p.cards_cents : p.bank_cents;
  }
  return (
    <div className="metric-strip">
      {(
        [
          ["Cash & bank", total(false)],
          ["Cards owed", total(true)],
          ["Manual assets", p.assets_cents],
          ["Other debts", p.debts_cents],
        ] as const
      ).map(([name, value]) => (
        <div key={name}>
          <span>{name}</span>
          <strong>{amountLabel(value)}</strong>
        </div>
      ))}
    </div>
  );
}
export function Incomplete({ point: p }: { point: Worth }) {
  if (!p.missing_accounts.length) return null;
  return (
    <div className="banner banner-warn">
      <span>
        {p.net_cents === null ? "Set starting balances" : "Partial totals"} · Missing{" "}
        {p.missing_accounts.join(", ")}
      </span>
      <Link to="/accounts">Manage accounts</Link>
    </div>
  );
}
export function PortfolioStatus({ query }: { query: ReturnType<typeof usePortfolio> }) {
  return query.isError ? (
    <div role="alert" className="banner banner-bad">
      {query.error.message}
      <button className="btn" onClick={() => void query.refetch()}>
        Retry
      </button>
    </div>
  ) : (
    <p role="status">Loading balances…</p>
  );
}

const holdingTypes = {
  investment: ["Investment", BriefcaseBusiness],
  property: ["Property", House],
  vehicle: ["Vehicle", Car],
  asset: ["Other asset", Layers],
  loan: ["Loan", Landmark],
  debt: ["Other debt", Receipt],
} as const;
export function HoldingIcon({ item }: { item: Holding }) {
  const Icon = holdingTypes[item.kind][1];
  return (
    <span className="account-icon">
      <Icon size={20} />
    </span>
  );
}
export function HoldingForm({ item, onClose }: { item?: Holding; onClose: () => void }) {
  const [name, setName] = useState(item?.name ?? "");
  const [kind, setKind] = useState<Holding["kind"]>(item?.kind ?? "investment");
  const [asOf, setAsOf] = useState(dayIso);
  const [value, setValue] = useState("");
  const qc = useQueryClient();
  const { showToast } = useToast();
  const existing = item?.valuations.find((v) => v.as_of === asOf);
  const save = useMutation({
    mutationFn: () => {
      const cents = parseDollarInputToCents(value);
      if (cents === null || cents < 0)
        throw new Error("Enter a non-negative amount with up to two decimal places.");
      const data = { as_of: asOf, value_cents: cents };
      return item ? api.recordValue(item.id, data) : api.createHolding({ ...data, name, kind });
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["portfolio"] });
      showToast("Value saved");
      onClose();
    },
  });
  const title = item ? item.name : "Add an asset or debt";
  const debt = kind === "debt" || kind === "loan";
  return (
    <Modal ariaLabel={title} title={title} onClose={onClose}>
      <form
        className="form-stack"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {!item && (
          <div className="grid-2">
            <label>
              Name
              <input
                className="input"
                required
                maxLength={80}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Brokerage account"
              />
            </label>
            <label>
              Type
              <select
                className="select"
                value={kind}
                onChange={(e) => setKind(e.target.value as Holding["kind"])}
              >
                {Object.entries(holdingTypes).map(([k, [label]]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}
        <div className="grid-2">
          <label>
            {debt ? "Amount owed ($)" : "Value ($)"}
            <input
              className="input"
              required
              inputMode="decimal"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder="0.00"
            />
          </label>
          <label>
            As of
            <input
              type="date"
              min="1900-01-01"
              max={dayIso()}
              className="input"
              required
              value={asOf}
              onChange={(e) => setAsOf(e.target.value)}
            />
          </label>
        </div>
        <small>
          {debt
            ? "Enter the remaining debt as a positive amount. Payments recorded in Spending don’t change this value."
            : "The latest value carries forward until you add another valuation."}{" "}
          Enter zero when closed.
        </small>
        {existing && (
          <div className="banner banner-warn">
            Saving replaces {formatCents(existing.value_cents)} for this date.
          </div>
        )}
        {item && (
          <details>
            <summary>Value history</summary>
            <div className="value-history">
              {item.valuations.map((v) => (
                <button
                  className="plain-button"
                  type="button"
                  key={v.as_of}
                  onClick={() => {
                    setAsOf(v.as_of);
                    setValue((v.value_cents / 100).toFixed(2));
                  }}
                >
                  <span>{dateLabel(v.as_of)}</span>
                  {formatCents(v.value_cents)}
                </button>
              ))}
            </div>
          </details>
        )}
        {save.isError && (
          <p role="alert" className="status-bad">
            {save.error.message}
          </p>
        )}
        <div className="form-actions">
          <button type="button" onClick={onClose} className="btn">
            Cancel
          </button>
          <button className="btn btn-primary" disabled={save.isPending}>
            {existing ? "Replace value" : "Save value"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

type AccountType = Account["account_type"];
type Institution = Account["institution"];
export function AccountForm({
  account: a,
  onClose,
  onSave,
}: {
  account?: Account;
  onClose: () => void;
  onSave: (id: number) => void;
}) {
  const [name, setName] = useState(a?.name ?? "");
  const [type, setType] = useState<AccountType>(a?.account_type ?? "checking");
  const [institution, setInstitution] = useState<Institution>(a?.institution ?? "manual");
  const [lastFour, setLastFour] = useState(a?.last_four ?? "");
  const [active, setActive] = useState(a?.is_active ?? true);
  const multiplier = type === "credit_card" ? -1 : 1;
  const [raw, setRaw] = useState(
    a?.opening_cents != null ? ((multiplier * a.opening_cents) / 100).toFixed(2) : "",
  );
  const [date, setDate] = useState(a?.opening_date ?? dayIso());
  const qc = useQueryClient();
  const { showToast } = useToast();
  const save = useMutation({
    mutationFn: () => {
      const amount = parseDollarInputToCents(raw);
      if (raw.trim() && amount === null) throw new Error("Enter a valid dollar amount.");
      const data = {
        name,
        last_four: lastFour || null,
        opening_date: amount !== null ? date : null,
        opening_cents: amount !== null ? amount * multiplier : null,
      };
      return a
        ? api.editAccount(a.id, { ...data, is_active: active })
        : api.createAccount({ ...data, institution, account_type: type });
    },
    onSuccess: async ({ id }) => {
      await qc.invalidateQueries();
      showToast("Account saved");
      onSave(id);
    },
  });
  const title = a ? "Edit account" : "Add account";
  return (
    <Modal title={title} ariaLabel={title} onClose={onClose}>
      <form
        className="form-stack"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid-2">
          <label>
            Account name
            <input
              className="input"
              required
              value={name}
              maxLength={80}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            Account type
            <select
              className="select"
              disabled={!!a}
              value={type}
              onChange={(e) => {
                setType(e.target.value as AccountType);
                setInstitution("manual");
              }}
            >
              <option value="checking">Checking</option>
              <option value="savings">Savings</option>
              <option value="cash">Cash</option>
              <option value="credit_card">Credit card</option>
            </select>
          </label>
          <label>
            Statement format
            <select
              className="select"
              disabled={!!a}
              value={institution}
              onChange={(e) => setInstitution(e.target.value as Institution)}
            >
              <option value="manual">Manual only</option>
              {type === "checking" && <option value="chase_checking">Chase checking</option>}
              {type === "credit_card" && (
                <>
                  <option value="chase_card">Chase card</option>
                  <option value="discover">Discover</option>
                </>
              )}
            </select>
          </label>
          <label>
            Last four digits (optional)
            <input
              className="input"
              inputMode="numeric"
              pattern="[0-9]{4}"
              maxLength={4}
              value={lastFour}
              onChange={(e) => setLastFour(e.target.value)}
            />
          </label>
        </div>
        <h3>Starting balance</h3>
        {!!a?.statements.length && (
          <label>
            Use a statement balance
            <select
              className="select"
              value=""
              onChange={(e) => {
                const [iso, cents] = e.target.value.split("|");
                if (iso && cents) {
                  setDate(iso);
                  setRaw(((Number(cents) * multiplier) / 100).toFixed(2));
                }
              }}
            >
              <option value="">Choose a statement…</option>
              {a.statements.flatMap((s) => {
                const previous = new Date(s.period_start + "T12:00:00");
                previous.setDate(previous.getDate() - 1);
                return (
                  [
                    [dayIso(previous), s.opening_cents, "Opening"],
                    [s.period_end, s.closing_cents, "Closing"],
                  ] as const
                ).map(([day, amount, label]) =>
                  amount === null ? null : (
                    <option key={`${s.id}-${label}`} value={`${day}|${amount}`}>
                      {label} · {dateLabel(day)} · {formatCents(amount * multiplier)}
                    </option>
                  ),
                );
              })}
            </select>
          </label>
        )}
        <div className="grid-2">
          <label>
            {type === "credit_card" ? "Balance owed ($)" : "Balance ($)"}
            <input
              className="input"
              inputMode="decimal"
              value={raw}
              onChange={(e) => setRaw(e.target.value)}
              placeholder="Unknown"
            />
          </label>
          <label>
            End of day
            <input
              className="input"
              type="date"
              min="1900-01-01"
              max={dayIso()}
              required={!!raw}
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
          </label>
        </div>
        <small>
          {type === "credit_card" ? "Enter debt as a positive amount. " : ""}Only activity posted
          after this date changes the starting balance. Leave the amount blank to exclude this
          account from totals.
        </small>
        {a && (
          <label className="archive-toggle">
            <input
              type="checkbox"
              checked={!active}
              onChange={(e) => setActive(!e.target.checked)}
            />{" "}
            Archive account
          </label>
        )}
        {a && a.is_active && !active && (
          <p className="banner banner-warn">
            This removes the account from current totals and new transactions. Its history stays
            available.
          </p>
        )}
        {save.isError && (
          <p role="alert" className="status-bad">
            {save.error.message}
          </p>
        )}
        <div className="form-actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-primary" disabled={save.isPending}>
            {a && a.is_active && !active ? "Confirm archive" : "Save account"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

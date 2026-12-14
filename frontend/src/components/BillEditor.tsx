import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type RadarCandidateOut, type TemplateChecklistRowOut } from "../api/client";
import { Modal } from "./Modal";
import { useToast } from "./ToastProvider";
import { formatMonthLong, parseDollarInputToCents } from "../utils/format";
import "../styles/budget.css";

type Recurrence = TemplateChecklistRowOut["recurrence"];
export const frequency: Record<Recurrence, string> = {
  monthly: "Monthly",
  weekly: "Weekly",
  yearly: "Yearly",
  one_time: "One-time",
};

export function moneyInput(cents: number | null) {
  return cents === null ? "" : (cents / 100).toFixed(2);
}

export function amount(raw: string, label: string, allowZero = false) {
  const cents = parseDollarInputToCents(raw);
  if (cents === null || !Number.isSafeInteger(cents) || cents < (allowZero ? 0 : 1))
    throw new Error(
      "Enter a valid " +
        label +
        " of at least " +
        (allowZero ? "$0" : "$0.01") +
        " with up to two decimal places.",
    );
  return cents;
}

interface Props {
  month: string;
  bill?: TemplateChecklistRowOut;
  candidate?: RadarCandidateOut;
  onClose: () => void;
}

export function BillEditor({ month, bill, candidate, onClose }: Props) {
  const qc = useQueryClient();
  const { showToast } = useToast();
  const sections = useQuery({ queryKey: ["sections"], queryFn: () => api.getSections() });
  const merchants = useQuery({ queryKey: ["merchants"], queryFn: () => api.getMerchants() });
  const groups = (sections.data ?? []).filter((s) => !s.is_system).flatMap((s) => s.groups);
  const [name, setName] = useState(bill?.name ?? candidate?.merchant_name ?? "");
  const [group, setGroup] = useState(bill?.group_id ?? candidate?.group_id);
  const [cost, setCost] = useState(
    moneyInput(bill?.expected_amount_cents ?? candidate?.last_amount_cents ?? null),
  );
  const [cadence, setCadence] = useState<Recurrence>(
    bill?.recurrence ?? candidate?.cadence ?? "monthly",
  );
  const [due, setDue] = useState(bill?.due_date ?? candidate?.next_expected_date ?? month + "-01");
  const [merchant, setMerchant] = useState(
    String(bill?.match_merchant_id ?? candidate?.merchant_id ?? ""),
  );
  const [contains, setContains] = useState(bill?.match_description_contains ?? "");
  const [scope, setScope] = useState<"from_month" | "all">("from_month");
  const [tolerance, setTolerance] = useState(moneyInput(bill?.amount_tolerance_cents ?? 500));
  const [windowDays, setWindowDays] = useState(String(bill?.date_window_days ?? 5));
  const selectedGroup = group ?? groups[0]?.id;
  const recurring = cadence !== "one_time";
  const canVersion = bill && recurring && bill.effective_from_month < month;
  const mutation = useMutation({
    mutationFn: async () => {
      if (!name.trim() || !selectedGroup || !groups.some((g) => g.id === selectedGroup))
        throw new Error("Enter a name and select a spending group.");
      if (!due || (bill && due.slice(0, 7) !== month))
        throw new Error("Choose a due date in " + formatMonthLong(month) + ".");
      const start = due.slice(0, 7);
      const keepDate = bill && due === bill.due_date;
      const fields = {
        name: name.trim(),
        group_id: selectedGroup,
        expected_amount_cents: amount(cost, "bill amount"),
        recurrence: cadence,
        target_month: recurring ? null : start,
        due_day: keepDate ? bill.due_day : Number(due.slice(8)),
        anchor_date:
          cadence === "weekly" || cadence === "yearly" ? (keepDate ? bill.anchor_date : due) : null,
        match_merchant_id: merchant ? Number(merchant) : null,
        match_description_contains: contains.trim() || null,
        amount_tolerance_cents: amount(tolerance, "tolerance", true),
        date_window_days: Number(windowDays),
      };
      if (bill)
        await api.updateTemplateItem(bill.id, {
          ...fields,
          clear_match_merchant: !merchant,
          clear_match_description: !contains.trim(),
          effective_month: month,
          edit_scope: canVersion ? scope : "all",
        });
      else await api.createTemplateItem({ ...fields, effective_from_month: start });
    },
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast(bill ? "Bill updated" : "Bill added for " + formatMonthLong(due.slice(0, 7)));
      onClose();
    },
  });
  const error = sections.error ?? merchants.error ?? mutation.error;
  return (
    <Modal
      ariaLabel={bill ? "Edit bill" : "Add bill"}
      title={bill ? "Edit bill" : "New bill"}
      onClose={onClose}
    >
      <form
        className="stack-md budget-form"
        onSubmit={(e) => {
          e.preventDefault();
          mutation.mutate();
        }}
      >
        <div className="budget-fields">
          <label>
            Bill name
            <input
              className="input"
              placeholder="Bill name (e.g. Rent)"
              aria-label={bill ? "Edit bill name" : "Bill name"}
              maxLength={120}
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            Expected amount ($)
            <input
              className="input num"
              inputMode="decimal"
              placeholder="Expected $"
              required
              value={cost}
              onChange={(e) => setCost(e.target.value)}
            />
          </label>
          <label>
            Frequency
            <select
              className="select"
              value={cadence}
              disabled={!!bill}
              onChange={(e) => setCadence(e.target.value as Recurrence)}
            >
              {Object.entries(frequency).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            {bill || !recurring ? "Due date" : "First due date"}
            <input
              type="date"
              required
              className="input"
              value={due}
              onChange={(e) => setDue(e.target.value)}
            />
          </label>
        </div>
        <label>
          Spending group
          <select
            className="select"
            value={selectedGroup ?? ""}
            required
            onChange={(e) => setGroup(Number(e.target.value))}
          >
            {!groups.some((g) => g.id === selectedGroup) && (
              <option value={selectedGroup ?? ""}>Choose a group</option>
            )}
            {groups.map((g) => (
              <option key={g.id} value={g.id}>
                {g.section_name} · {g.name}
              </option>
            ))}
          </select>
        </label>
        <details
          open={Boolean(candidate || bill?.match_merchant_id || bill?.match_description_contains)}
        >
          <summary>Match imported payments</summary>
          <div className="budget-fields">
            <label>
              Merchant
              <select
                className="select"
                value={merchant}
                onChange={(e) => setMerchant(e.target.value)}
              >
                <option value="">Any merchant</option>
                {merchants.data?.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.canonical_name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Description contains
              <input
                className="input"
                placeholder="Optional text"
                value={contains}
                onChange={(e) => setContains(e.target.value)}
              />
            </label>
            <label>
              Amount tolerance ($)
              <input
                className="input"
                required
                inputMode="decimal"
                value={tolerance}
                onChange={(e) => setTolerance(e.target.value)}
              />
            </label>
            <label>
              Date window (± days)
              <input
                className="input"
                type="number"
                required
                min={0}
                value={windowDays}
                onChange={(e) => setWindowDays(e.target.value)}
              />
            </label>
          </div>
          <small className="muted">
            Choose a merchant or enter a description for automatic matching. If you enter both, both
            must match.
          </small>
        </details>
        {canVersion && (
          <label>
            Apply changes
            <select
              className="select"
              value={scope}
              onChange={(e) => setScope(e.target.value as typeof scope)}
            >
              <option value="from_month">From {formatMonthLong(month)} onward</option>
              <option value="all">All months in this schedule</option>
            </select>
          </label>
        )}
        {error && (
          <div role="alert" className="status-bad">
            {error.message}
          </div>
        )}
        <div className="row-flex budget-actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-primary"
            disabled={mutation.isPending || !groups.length || merchants.isLoading}
          >
            {bill ? "Save Bill Changes" : "Add Bill"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

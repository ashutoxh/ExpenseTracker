import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { parseDollarInputToCents } from "../utils/format";
import { GroupPicker } from "./GroupPicker";
import { Modal } from "./Modal";
import { useToast } from "./ToastProvider";

interface AddTransactionModalProps {
  defaultMonth: string;
  onClose: () => void;
}

function defaultDateForMonth(month: string): string {
  const today = new Date();
  const todayIso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  if (todayIso.startsWith(month)) return todayIso;
  return `${month}-15`;
}

export function AddTransactionModal({ defaultMonth, onClose }: AddTransactionModalProps) {
  const qc = useQueryClient();
  const { showToast } = useToast();
  const accountsQuery = useQuery({ queryKey: ["accounts"], queryFn: () => api.getAccounts() });
  const sectionsQuery = useQuery({ queryKey: ["sections"], queryFn: () => api.getSections() });

  const accounts = (accountsQuery.data ?? []).filter((a) => a.is_active);
  const sections = sectionsQuery.data ?? [];

  const manualAcct = accounts.find((a) => a.account_type === "cash") ?? accounts[0];
  const defaultGroup =
    sections.flatMap((s) => s.groups).find((g) => g.is_unsorted) ??
    sections.flatMap((s) => s.groups)[0];

  const [kind, setKind] = useState<"expense" | "income" | "refund" | "reimbursement">("expense");
  const [description, setDescription] = useState("");
  const [amountStr, setAmountStr] = useState("");
  const [txnDate, setTxnDate] = useState(() => defaultDateForMonth(defaultMonth));
  const [accountId, setAccountId] = useState<number | "">("");
  const [groupId, setGroupId] = useState<number>(0);
  const [merchantName, setMerchantName] = useState("");
  const [tagsStr, setTagsStr] = useState("");
  const [note, setNote] = useState("");
  const [lentEnabled, setLentEnabled] = useState(false);
  const [lentTo, setLentTo] = useState("");
  const [lentAmountStr, setLentAmountStr] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (accountId === "" && manualAcct) setAccountId(manualAcct.id);
    if (groupId === 0 && defaultGroup) setGroupId(defaultGroup.id);
  }, [accountId, groupId, manualAcct, defaultGroup]);

  const createMut = useMutation({
    mutationFn: async () => {
      if (!txnDate || !accounts.some((a) => a.id === accountId) || !groupId)
        throw new Error("Choose a valid date, account and group.");
      const absCents = parseDollarInputToCents(amountStr);
      if (absCents === null || absCents <= 0) {
        throw new Error("Please enter a positive dollar amount");
      }
      if (!description.trim()) {
        throw new Error("Description is required");
      }
      let lentAmtCents: number | null = null;
      if (lentEnabled && kind === "expense") {
        if (!lentTo.trim()) {
          throw new Error("Enter the person's name who owes you back");
        }
        lentAmtCents = lentAmountStr.trim() ? parseDollarInputToCents(lentAmountStr) : absCents;
        if (lentAmtCents === null || lentAmtCents <= 0 || lentAmtCents > absCents) {
          throw new Error("Lent amount must be positive and cannot exceed the transaction amount");
        }
      }
      const tags = tagsStr
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

      return api.createManualTransaction({
        account_id: accountId === "" ? undefined : accountId,
        txn_date: txnDate,
        effective_month: txnDate.slice(0, 7),
        description: description.trim(),
        amount_cents: absCents,
        kind,
        group_id: groupId || undefined,
        merchant_name: merchantName.trim() || null,
        note: note.trim(),
        tags,
        lent_to: lentEnabled && kind === "expense" ? lentTo.trim() : null,
        lent_amount_cents: lentEnabled && kind === "expense" ? lentAmtCents : null,
      });
    },
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast("Transaction added");
      onClose();
    },
    onError: (err) => {
      setError(err instanceof Error ? err.message : "Failed to save transaction");
    },
  });

  return (
    <Modal ariaLabel="Add transaction" title="Add manual transaction" onClose={onClose}>
      <div className="tab-strip">
        {(["expense", "income", "refund", "reimbursement"] as const).map((k) => (
          <button
            key={k}
            aria-pressed={kind === k}
            type="button"
            className={`tab-btn ${kind === k ? "active" : ""}`}
            onClick={() => {
              setKind(k);
              if (k !== "expense") setLentEnabled(false);
            }}
          >
            {k === "expense"
              ? "Expense"
              : k === "income"
                ? "Income"
                : k === "refund"
                  ? "Refund"
                  : "Reimbursement"}
          </button>
        ))}
      </div>

      <div className="grid-2" style={{ gap: 12 }}>
        <div className="stack-sm">
          <label htmlFor="add-description" className="muted" style={{ fontSize: 12 }}>
            Description
          </label>
          <input
            id="add-description"
            type="text"
            className="input"
            placeholder="e.g. Sushi dinner with Alex"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>

        <div className="stack-sm">
          <label htmlFor="add-amount" className="muted" style={{ fontSize: 12 }}>
            Amount ($)
          </label>
          <input
            id="add-amount"
            type="text"
            className="input mono"
            placeholder="0.00"
            value={amountStr}
            onChange={(e) => setAmountStr(e.target.value)}
          />
        </div>

        <div className="stack-sm">
          <label htmlFor="add-date" className="muted" style={{ fontSize: 12 }}>
            Date
          </label>
          <input
            id="add-date"
            type="date"
            className="input mono"
            value={txnDate}
            onChange={(e) => setTxnDate(e.target.value)}
          />
        </div>

        <div className="stack-sm">
          <label htmlFor="add-account" className="muted" style={{ fontSize: 12 }}>
            Account
          </label>
          <select
            id="add-account"
            className="select"
            value={accountId}
            onChange={(e) => setAccountId(e.target.value ? Number(e.target.value) : "")}
          >
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="grid-2" style={{ gap: 12 }}>
        <div className="stack-sm">
          <label className="muted" style={{ fontSize: 12 }}>
            Section &gt; Group
          </label>
          <GroupPicker
            sections={sections}
            value={groupId}
            onSelect={setGroupId}
            onGroupCreated={() => void qc.invalidateQueries({ queryKey: ["sections"] })}
            ariaLabel="Manual transaction group"
          />
        </div>

        <div className="stack-sm">
          <label htmlFor="add-merchant" className="muted" style={{ fontSize: 12 }}>
            Merchant (optional)
          </label>
          <input
            id="add-merchant"
            type="text"
            className="input"
            placeholder="e.g. Trader Joe's"
            value={merchantName}
            onChange={(e) => setMerchantName(e.target.value)}
          />
        </div>
      </div>

      <div className="stack-sm">
        <label htmlFor="add-tags" className="muted" style={{ fontSize: 12 }}>
          Tags (comma-separated)
        </label>
        <input
          id="add-tags"
          type="text"
          className="input"
          placeholder="e.g. dinner, shared"
          value={tagsStr}
          onChange={(e) => setTagsStr(e.target.value)}
        />
      </div>

      <div className="stack-sm">
        <label htmlFor="add-note" className="muted" style={{ fontSize: 12 }}>
          Note
        </label>
        <textarea
          id="add-note"
          rows={2}
          className="input textarea"
          placeholder="Details for future reference..."
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      </div>

      {kind === "expense" && (
        <div className="inline-edit-box stack-sm">
          <label className="row-flex" style={{ cursor: "pointer", fontWeight: 500 }}>
            <input
              type="checkbox"
              checked={lentEnabled}
              onChange={(e) => {
                setLentEnabled(e.target.checked);
                if (e.target.checked && !lentAmountStr && amountStr) {
                  setLentAmountStr(amountStr);
                }
              }}
            />
            <span>Lent money / expecting it back</span>
          </label>

          {lentEnabled && (
            <div className="grid-2" style={{ gap: 10 }}>
              <div className="stack-sm">
                <label htmlFor="add-who" className="muted" style={{ fontSize: 12 }}>
                  Person who owes you
                </label>
                <input
                  id="add-who"
                  type="text"
                  className="input"
                  placeholder="e.g. Alex"
                  value={lentTo}
                  onChange={(e) => setLentTo(e.target.value)}
                />
              </div>
              <div className="stack-sm">
                <label htmlFor="add-owed" className="muted" style={{ fontSize: 12 }}>
                  Amount expected back ($)
                </label>
                <input
                  id="add-owed"
                  type="text"
                  className="input mono"
                  placeholder={amountStr || "Full amount"}
                  value={lentAmountStr}
                  onChange={(e) => setLentAmountStr(e.target.value)}
                />
              </div>
            </div>
          )}
        </div>
      )}

      {(accountsQuery.isError || sectionsQuery.isError) && (
        <div role="alert" className="banner banner-bad">
          Could not load accounts or groups.
          <button
            className="btn"
            onClick={() => {
              void accountsQuery.refetch();
              void sectionsQuery.refetch();
            }}
          >
            Retry
          </button>
        </div>
      )}
      {error && (
        <div role="alert" className="status-bad">
          {error}
        </div>
      )}

      <div className="row-flex" style={{ justifyContent: "flex-end" }}>
        <button type="button" className="btn btn-ghost" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={
            createMut.isPending ||
            accountsQuery.isPending ||
            sectionsQuery.isPending ||
            !!accountsQuery.error ||
            !!sectionsQuery.error
          }
          onClick={() => createMut.mutate()}
        >
          {createMut.isPending ? "Saving..." : "Add Transaction"}
        </button>
      </div>
    </Modal>
  );
}

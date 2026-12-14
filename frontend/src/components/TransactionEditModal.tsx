import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Trash2 } from "lucide-react";
import { api, type SectionOut, type TransactionLineOut } from "../api/client";
import { formatCents, parseDollarInputToCents } from "../utils/format";
import { GroupPicker } from "./GroupPicker";
import { Modal } from "./Modal";
import { useToast } from "./ToastProvider";

interface TransactionEditModalProps {
  line: TransactionLineOut;
  sections: SectionOut[];
  onClose: () => void;
}

export function TransactionEditModal({ line, sections, onClose }: TransactionEditModalProps) {
  const qc = useQueryClient();
  const { showToast } = useToast();

  const [groupId, setGroupId] = useState(line.group_id);
  const [kind, setKind] = useState<TransactionLineOut["kind"]>(line.kind);
  const [effectiveMonth, setEffectiveMonth] = useState(line.effective_month);
  const [tagsStr, setTagsStr] = useState(line.tags.map((t) => t.name).join(", "));
  const [note, setNote] = useState(line.note);

  const [lentEnabled, setLentEnabled] = useState(Boolean(line.lent_to));
  const [lentTo, setLentTo] = useState(line.lent_to ?? "");
  const [lentAmountStr, setLentAmountStr] = useState(
    line.lent_amount_cents !== null && line.lent_amount_cents !== undefined
      ? (line.lent_amount_cents / 100).toFixed(2)
      : (Math.abs(line.parent_amount_cents) / 100).toFixed(2),
  );

  const [showPayback, setShowPayback] = useState(line.lent_remaining_cents > 0);
  const [paybackMode, setPaybackMode] = useState<"manual" | "link">("manual");
  const [paybackAmtStr, setPaybackAmtStr] = useState((line.lent_remaining_cents / 100).toFixed(2));
  const [paybackDate, setPaybackDate] = useState(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  });
  const [paybackNote, setPaybackNote] = useState("");
  const [existingInflowId, setExistingInflowId] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inflowsQuery = useQuery({
    queryKey: ["inflows-for-payback"],
    queryFn: () => api.getTransactions({}),
    enabled: showPayback && paybackMode === "link",
  });

  const candidateInflows = (inflowsQuery.data ?? []).filter(
    (t) =>
      t.transaction_id !== line.transaction_id &&
      t.split_id === null &&
      t.amount_cents > 0 &&
      t.amount_cents <= line.lent_remaining_cents &&
      ["unclassified", "income", "reimbursement"].includes(t.kind) &&
      !t.links.some(
        (lk) => lk.link_type !== "possible_duplicate" && ["active", "pending"].includes(lk.status),
      ),
  );

  const saveMut = useMutation({
    mutationFn: async () => {
      const tags = tagsStr
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

      let lentAmtCents: number | null = null;
      if (lentEnabled && kind === "expense") {
        if (!lentTo.trim()) {
          throw new Error("Enter the person's name for the lent amount");
        }
        lentAmtCents = parseDollarInputToCents(lentAmountStr);
        if (
          lentAmtCents === null ||
          lentAmtCents <= 0 ||
          lentAmtCents > Math.abs(line.parent_amount_cents)
        ) {
          throw new Error("Lent amount must be positive and cannot exceed transaction amount");
        }
      }

      return api.updateTransaction(line.transaction_id, {
        group_id: line.split_id === null && groupId !== line.group_id ? groupId : undefined,
        kind: line.split_id === null && kind !== line.kind ? kind : undefined,
        effective_month:
          line.split_id === null && effectiveMonth !== line.effective_month
            ? effectiveMonth
            : undefined,
        note: line.split_id === null && note !== line.note ? note : undefined,
        tags:
          line.split_id === null && tagsStr !== line.tags.map((t) => t.name).join(", ")
            ? tags
            : undefined,
        needs_review: line.kind === "unclassified" && kind !== "unclassified" ? false : undefined,
        apply_to_similar: false,
        lent_to: lentEnabled && kind === "expense" ? lentTo.trim() : undefined,
        lent_amount_cents: lentEnabled && kind === "expense" ? lentAmtCents : undefined,
        clear_lent: !lentEnabled && Boolean(line.lent_to),
      });
    },
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast("Transaction updated");
      onClose();
    },
    onError: (err) => {
      setError(err instanceof Error ? err.message : "Failed to save transaction changes");
    },
  });

  const paybackMut = useMutation({
    mutationFn: async () => {
      if (paybackMode === "link") {
        if (!existingInflowId) throw new Error("Choose an inflow transaction to link");
        return api.recordPayback(line.transaction_id, {
          existing_txn_id: Number(existingInflowId),
          note: paybackNote.trim(),
        });
      }
      const amtCents = parseDollarInputToCents(paybackAmtStr);
      if (amtCents === null || amtCents <= 0 || amtCents > line.lent_remaining_cents) {
        throw new Error("Enter a positive payback up to " + formatCents(line.lent_remaining_cents));
      }
      return api.recordPayback(line.transaction_id, {
        amount_cents: amtCents,
        paid_date: paybackDate,
        note: paybackNote.trim(),
      });
    },
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast("Payback recorded");
      onClose();
    },
    onError: (err) => {
      setError(err instanceof Error ? err.message : "Failed to record payback");
    },
  });

  const deleteMut = useMutation({
    mutationFn: () => api.deleteManualTransaction(line.transaction_id),
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast("Manual transaction deleted");
      onClose();
    },
    onError: (err) => {
      setError(err instanceof Error ? err.message : "Failed to delete manual transaction");
    },
  });

  const lentRem = line.lent_remaining_cents;
  const busy = saveMut.isPending || deleteMut.isPending || paybackMut.isPending;

  return (
    <Modal
      ariaLabel="Edit transaction"
      title={line.merchant_name ?? line.raw_description}
      subtitle={
        <>
          {line.account_name} · {line.txn_date} ·{" "}
          <span className="mono">{formatCents(line.parent_amount_cents)}</span>
        </>
      }
      onClose={onClose}
    >
      {line.is_split && (
        <div className="muted">
          This transaction has {line.splits.length} parts. Use the scissors button to edit the
          split. Deleting the transaction removes every part.
        </div>
      )}
      {line.split_id === null && (
        <div className="stack-sm">
          <label className="muted" style={{ fontSize: 12 }}>
            Note
          </label>
          <textarea
            rows={3}
            className="input textarea"
            aria-label="Transaction note"
            placeholder="Add extra context or details..."
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
      )}

      {line.split_id === null && (
        <>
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
                ariaLabel="Edit transaction group"
              />
            </div>

            <div className="stack-sm">
              <label className="muted" style={{ fontSize: 12 }}>
                Kind &amp; Effective Month
              </label>
              <div className="row-flex">
                <select
                  className="select"
                  aria-label="Transaction kind"
                  value={kind}
                  onChange={(e) => {
                    const next = e.target.value as TransactionLineOut["kind"];
                    setKind(next);
                    if (next !== "expense") setLentEnabled(false);
                  }}
                >
                  <option value="unclassified" disabled>
                    Choose kind
                  </option>
                  <option value="expense">Expense</option>
                  <option value="income">Income</option>
                  <option value="transfer">Transfer</option>
                  <option value="refund">Refund</option>
                  <option value="reimbursement">Reimbursement</option>
                </select>
                <input
                  type="month"
                  className="input mono"
                  aria-label="Budget month"
                  value={effectiveMonth}
                  onChange={(e) => {
                    if (e.target.value) setEffectiveMonth(e.target.value);
                  }}
                />
              </div>
            </div>
          </div>

          <div className="stack-sm">
            <label className="muted" style={{ fontSize: 12 }}>
              Tags (comma-separated)
            </label>
            <input
              type="text"
              className="input"
              placeholder="e.g. trip-nyc, shared"
              aria-label="Transaction tags"
              value={tagsStr}
              onChange={(e) => setTagsStr(e.target.value)}
            />
          </div>
        </>
      )}

      {kind === "expense" && line.amount_cents < 0 && (
        <div className="inline-edit-box stack-sm">
          <label className="row-flex" style={{ cursor: "pointer", fontWeight: 500 }}>
            <input
              type="checkbox"
              checked={lentEnabled}
              onChange={(e) => setLentEnabled(e.target.checked)}
            />
            <span>Lent money / expecting it back</span>
          </label>

          {lentEnabled && (
            <div className="grid-2" style={{ gap: 10 }}>
              <div className="stack-sm">
                <label className="muted" style={{ fontSize: 12 }}>
                  Person
                </label>
                <input
                  type="text"
                  className="input"
                  placeholder="e.g. Alex"
                  aria-label="Person"
                  value={lentTo}
                  onChange={(e) => setLentTo(e.target.value)}
                />
              </div>
              <div className="stack-sm">
                <label className="muted" style={{ fontSize: 12 }}>
                  Amount expected back ($)
                </label>
                <input
                  type="text"
                  className="input mono"
                  aria-label="Amount expected back"
                  value={lentAmountStr}
                  onChange={(e) => setLentAmountStr(e.target.value)}
                />
              </div>
            </div>
          )}

          {line.lent_amount_cents !== null && line.lent_amount_cents !== undefined && (
            <div className="muted" style={{ fontSize: 12 }}>
              Paid back {formatCents(line.lent_settled_cents)} of{" "}
              {formatCents(line.lent_amount_cents)} ·{" "}
              <strong>{formatCents(lentRem)} remaining</strong>
            </div>
          )}

          {lentRem > 0 && showPayback && (
            <div className="card stack-sm" style={{ padding: 12 }} data-testid="record-payback-box">
              <div className="card-header" style={{ marginBottom: 0 }}>
                <span style={{ fontWeight: 600 }}>Record payback from {line.lent_to}</span>
                <div className="tab-strip">
                  <button
                    type="button"
                    className={`tab-btn ${paybackMode === "manual" ? "active" : ""}`}
                    onClick={() => setPaybackMode("manual")}
                  >
                    Manual
                  </button>
                  <button
                    type="button"
                    className={`tab-btn ${paybackMode === "link" ? "active" : ""}`}
                    onClick={() => setPaybackMode("link")}
                  >
                    Link inflow
                  </button>
                </div>
              </div>

              {paybackMode === "manual" ? (
                <div className="row-flex">
                  <input
                    type="text"
                    className="input mono"
                    style={{ width: 110 }}
                    aria-label="Payback amount"
                    value={paybackAmtStr}
                    onChange={(e) => setPaybackAmtStr(e.target.value)}
                  />
                  <input
                    type="date"
                    className="input mono"
                    aria-label="Payback date"
                    value={paybackDate}
                    onChange={(e) => setPaybackDate(e.target.value)}
                  />
                  <input
                    type="text"
                    className="input"
                    style={{ flex: 1 }}
                    placeholder="Payback note (e.g. Venmo)"
                    aria-label="Payback note"
                    value={paybackNote}
                    onChange={(e) => setPaybackNote(e.target.value)}
                  />
                </div>
              ) : (
                <div className="stack-sm">
                  {inflowsQuery.isLoading && <span role="status">Loading inflows…</span>}
                  {inflowsQuery.isError ? (
                    <div role="alert">
                      Couldn’t load inflows.{" "}
                      <button className="btn btn-sm" onClick={() => void inflowsQuery.refetch()}>
                        Retry
                      </button>
                    </div>
                  ) : (
                    inflowsQuery.data &&
                    candidateInflows.length === 0 && (
                      <span className="muted">
                        No eligible inflows up to {formatCents(lentRem)}.
                      </span>
                    )
                  )}
                  <select
                    className="select"
                    aria-label="Link inflow"
                    value={existingInflowId}
                    onChange={(e) => setExistingInflowId(e.target.value)}
                  >
                    <option value="">Choose imported/manual positive inflow...</option>
                    {candidateInflows.map((inf) => (
                      <option key={inf.transaction_id} value={inf.transaction_id}>
                        {inf.txn_date} · {formatCents(inf.amount_cents)} · {inf.raw_description}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="row-flex" style={{ justifyContent: "flex-end" }}>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={busy || (paybackMode === "link" && !existingInflowId)}
                  onClick={() => paybackMut.mutate()}
                >
                  <Check size={13} /> {paybackMut.isPending ? "Recording..." : "Record Payback"}
                </button>
              </div>
            </div>
          )}

          {lentRem > 0 && !showPayback && (
            <div>
              <button type="button" className="btn btn-sm" onClick={() => setShowPayback(true)}>
                Record payback
              </button>
            </div>
          )}
        </div>
      )}

      {error && (
        <div role="alert" className="status-bad">
          {error}
        </div>
      )}

      <div className="row-flex" style={{ justifyContent: "space-between" }}>
        <div>
          {line.source === "manual" &&
            (!confirmDelete ? (
              <button
                type="button"
                className="btn btn-sm btn-danger-outline"
                onClick={() => setConfirmDelete(true)}
              >
                <Trash2 size={13} /> Delete manual transaction
              </button>
            ) : (
              <div className="row-flex">
                <button
                  type="button"
                  className="btn btn-sm btn-danger-outline"
                  disabled={busy}
                  onClick={() => deleteMut.mutate()}
                >
                  Confirm Delete
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => setConfirmDelete(false)}
                >
                  Cancel
                </button>
              </div>
            ))}
        </div>

        <div className="row-flex">
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            Cancel
          </button>
          {(!line.is_split || line.lent_to) && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => saveMut.mutate()}
            >
              {saveMut.isPending ? "Saving..." : "Save Changes"}
            </button>
          )}
        </div>
      </div>
    </Modal>
  );
}

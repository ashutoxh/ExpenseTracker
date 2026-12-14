import { useRef, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api, type SectionOut, type TransactionLineOut } from "../api/client";
import { formatCents, parseDollarInputToCents } from "../utils/format";
import { Modal } from "./Modal";
import { useToast } from "./ToastProvider";

interface SplitDraft {
  key: number;
  id?: number;
  amount: string;
  sign: number;
  groupId: number;
  kind: TransactionLineOut["kind"];
  month: string;
  note: string;
  tags: string;
}

interface SplitModalProps {
  line: TransactionLineOut;
  sections: SectionOut[];
  onClose: () => void;
  onSaved: () => void;
}

const dollars = (amount: number) => (Math.abs(amount) / 100).toFixed(2);

export function SplitModal({ line, sections, onClose, onSaved }: SplitModalProps) {
  const { showToast } = useToast();
  const groups = sections.flatMap((s) => s.groups);
  const parent = line.parent_amount_cents;
  const sign = Math.sign(parent);
  const nextKey = useRef(-3);
  function newDraft(key: number, cents: number): SplitDraft {
    return {
      key,
      amount: dollars(cents),
      sign,
      groupId: line.group_id,
      kind: line.kind,
      month: line.effective_month,
      note: "",
      tags: line.is_split ? "" : line.tags.map((t) => t.name).join(", "),
    };
  }
  const [drafts, setDrafts] = useState<SplitDraft[]>(() => {
    if (line.is_split)
      return line.splits.map((s) => ({
        key: s.id,
        id: s.id,
        amount: dollars(s.amount_cents),
        sign: Math.sign(s.amount_cents),
        groupId: s.group_id,
        kind: s.kind,
        month: s.effective_month,
        note: s.note,
        tags: s.tags.map((t) => t.name).join(", "),
      }));
    const first = Math.floor(Math.abs(parent) / 2);
    return [newDraft(-1, first), newDraft(-2, Math.abs(parent) - first)];
  });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  function patch(key: number, change: Partial<SplitDraft>) {
    setError("");
    setDrafts((prev) => prev.map((d) => (d.key === key ? { ...d, ...change } : d)));
  }
  const items = drafts.map((d) => ({
    id: d.id,
    amount_cents: (parseDollarInputToCents(d.amount) ?? 0) * d.sign,
    group_id: d.groupId,
    kind: d.kind,
    effective_month: d.month,
    note: d.note,
    tags: d.tags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean),
  }));
  const remaining = (parent - items.reduce((sum, i) => sum + i.amount_cents, 0)) * sign;
  const invalid = drafts.some(
    (d) => (parseDollarInputToCents(d.amount) ?? 0) <= 0 || !d.month || d.kind === "unclassified",
  );
  async function save() {
    if (saving || invalid || remaining !== 0) return;
    setSaving(true);
    try {
      await api.replaceSplits(line.transaction_id, { splits: items, mark_reviewed: true });
      onSaved();
      showToast("Split saved");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn’t save split");
      setSaving(false);
    }
  }
  return (
    <Modal
      ariaLabel="Split transaction"
      title={line.is_split ? "Edit split" : "Split transaction"}
      onClose={onClose}
    >
      <div className="stack-sm">
        <strong>{line.raw_description}</strong>
        <div className="row-flex">
          Total <strong>{formatCents(Math.abs(parent))}</strong>
          Remaining{" "}
          <strong
            data-testid="split-remaining"
            role="status"
            className={remaining === 0 ? "status-good" : "status-bad"}
          >
            {formatCents(remaining)}
          </strong>
        </div>
      </div>
      {drafts.map((d, idx) => {
        const label = `Split ${idx + 1} `;
        return (
          <fieldset className="split-grid" key={d.key}>
            <legend>Part {idx + 1}</legend>
            <label>
              Amount ({d.sign < 0 ? "out" : "in"})
              <input
                type="text"
                inputMode="decimal"
                className="input"
                aria-label={label + "amount"}
                value={d.amount}
                onChange={(e) => patch(d.key, { amount: e.target.value })}
              />
            </label>
            <label>
              Group
              <select
                className="select"
                aria-label={label + "group"}
                value={d.groupId}
                onChange={(e) => patch(d.key, { groupId: Number(e.target.value) })}
              >
                {!groups.some((g) => g.id === d.groupId) && (
                  <option value={d.groupId}>
                    {line.splits.find((s) => s.id === d.id)?.group_name ?? line.group_name}{" "}
                    (archived)
                  </option>
                )}
                {groups.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.section_name} › {g.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Kind
              <select
                className="select"
                aria-label={label + "kind"}
                value={d.kind}
                onChange={(e) => patch(d.key, { kind: e.target.value as SplitDraft["kind"] })}
              >
                <option value="unclassified" disabled>
                  Choose kind
                </option>
                <option value="expense">Expense</option>
                <option value="income">Income</option>
                <option value="reimbursement">Reimbursement</option>
                <option value="refund">Refund</option>
                <option value="transfer">Transfer</option>
              </select>
            </label>
            <label>
              Budget month
              <input
                className="input"
                type="month"
                aria-label={label + "month"}
                value={d.month}
                onChange={(e) => patch(d.key, { month: e.target.value })}
              />
            </label>
            <label>
              Note
              <input
                className="input"
                aria-label={label + "note"}
                value={d.note}
                onChange={(e) => patch(d.key, { note: e.target.value })}
              />
            </label>
            <label>
              Tags
              <input
                className="input"
                aria-label={label + "tags"}
                placeholder="Comma separated"
                value={d.tags}
                onChange={(e) => patch(d.key, { tags: e.target.value })}
              />
            </label>
            {drafts.length > 2 && (
              <button
                className="btn btn-sm btn-ghost"
                aria-label={`Remove part ${idx + 1}`}
                onClick={() => setDrafts((prev) => prev.filter((item) => item.key !== d.key))}
              >
                <Trash2 size={14} /> Remove part
              </button>
            )}
          </fieldset>
        );
      })}
      {error && (
        <div role="alert" className="status-bad">
          {error}
        </div>
      )}
      {invalid && (
        <div className="status-warn">
          Each part needs a positive amount, a month and a classification.
        </div>
      )}
      <div className="row-flex" style={{ justifyContent: "space-between" }}>
        <button
          className="btn btn-sm"
          disabled={saving}
          onClick={() =>
            setDrafts([...drafts, newDraft(nextKey.current--, Math.max(0, remaining))])
          }
        >
          <Plus size={14} /> Add split line
        </button>
        <button
          className="btn btn-primary"
          onClick={() => void save()}
          disabled={saving || remaining !== 0 || invalid}
        >
          {saving ? "Saving…" : "Save Split"}
        </button>
      </div>
    </Modal>
  );
}

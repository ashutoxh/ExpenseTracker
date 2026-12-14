import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Scissors, Tag, X } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type SectionOut, type TransactionLineOut } from "../api/client";
import { GroupPicker } from "../components/GroupPicker";
import { MonthPicker } from "../components/MonthPicker";
import { SplitModal } from "../components/SplitModal";
import { useToast } from "../components/ToastProvider";
import { formatCents, parseDollarInputToCents } from "../utils/format";
import "../styles/workflows.css";

function pending(row: TransactionLineOut) {
  return row.links.find(
    (l) =>
      l.status === "pending" &&
      (l.link_type === "manual_template_merge" || l.link_type === "possible_duplicate"),
  );
}
function bulkEligible(row: TransactionLineOut) {
  return (
    row.kind !== "unclassified" &&
    !row.is_split &&
    row.resolution_status === "active" &&
    !pending(row)
  );
}

export function InboxPage() {
  const qc = useQueryClient();
  const { showToast } = useToast();
  const [params, setParams] = useSearchParams();
  const batchId = Number(params.get("batch")) || undefined;
  const month = params.get("month") || "";
  const [selected, setSelected] = useState(0);
  const [checked, setChecked] = useState<number[]>([]);
  const [recentGroups, setRecentGroups] = useState<number[]>([]);
  const [bulkGroup, setBulkGroup] = useState("");
  const [split, setSplit] = useState<TransactionLineOut | null>(null);
  const activeRef = useRef<HTMLTableRowElement>(null);
  const inbox = useQuery({
    queryKey: ["inbox", batchId ?? "all", month],
    queryFn: () => api.getInbox({ import_batch_id: batchId, month: month || undefined }),
  });
  const sections = useQuery({ queryKey: ["sections"], queryFn: () => api.getSections() });
  const rows = useMemo(() => inbox.data ?? [], [inbox.data]);
  const idx = Math.min(selected, Math.max(0, rows.length - 1));
  const active = rows[idx];
  const checkedIds = rows
    .filter((row) => checked.includes(row.transaction_id) && bulkEligible(row))
    .map((row) => row.transaction_id);
  function filter(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
    setChecked([]);
    setSelected(0);
  }
  function toggle(id: number) {
    setChecked((ids) => (ids.includes(id) ? ids.filter((i) => i !== id) : [...ids, id]));
  }
  useEffect(() => {
    const keydown = (e: KeyboardEvent) => {
      if (
        !active ||
        e.defaultPrevented ||
        e.ctrlKey ||
        e.metaKey ||
        e.altKey ||
        document.querySelector('[aria-modal="true"],dialog[open],.popover-portal')
      )
        return;
      if (
        e.target instanceof HTMLElement &&
        e.target.closest("input, textarea, select, [contenteditable=true]")
      )
        return;
      if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        setSelected(Math.max(0, Math.min(rows.length - 1, idx + (e.key === "j" ? 1 : -1))));
        requestAnimationFrame(() => activeRef.current?.scrollIntoView({ block: "nearest" }));
      }
      if (e.key === "x" && bulkEligible(active)) toggle(active.transaction_id);
      if (e.key === "s" && !pending(active) && active.resolution_status === "active")
        document.getElementById("review-split")?.click();
    };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [active, idx, rows.length]);
  const bulk = useMutation({
    mutationFn: () =>
      api.bulkUpdateTransactions({
        transaction_ids: checkedIds,
        group_id: Number(bulkGroup) || undefined,
        mark_reviewed: true,
      }),
    onSuccess: async (result) => {
      setChecked([]);
      setBulkGroup("");
      await qc.invalidateQueries();
      showToast(`Reviewed ${result.updated_count} transactions`);
    },
  });
  const error = inbox.error || sections.error;
  return (
    <div className="stack-md ledger-page">
      <div className="card-header">
        <div className="row-flex">
          <MonthPicker month={month} onChangeMonth={(m) => filter("month", m)} />
          {month && (
            <button className="btn btn-sm" onClick={() => filter("month", "")}>
              All time
            </button>
          )}
          {batchId && (
            <button
              className="btn btn-sm"
              aria-label="Clear import filter"
              onClick={() => filter("batch", "")}
            >
              Import #{batchId} <X size={14} />
            </button>
          )}
          {inbox.data && !error && <strong>{rows.length} to review</strong>}
        </div>
        <div className="muted review-shortcuts">
          <kbd>j</kbd> / <kbd>k</kbd> move · <kbd>x</kbd> select · <kbd>s</kbd> split
        </div>
      </div>
      {checkedIds.length > 0 && !error && (
        <div className="card row-flex ledger-filters">
          <strong>{checkedIds.length} selected</strong>
          <select
            className="select"
            aria-label="Bulk group"
            value={bulkGroup}
            onChange={(e) => setBulkGroup(e.target.value)}
          >
            <option value="">Keep groups</option>
            {sections.data
              ?.flatMap((s) => s.groups)
              .map((g) => (
                <option key={g.id} value={g.id}>
                  {g.section_name} › {g.name}
                </option>
              ))}
          </select>
          <button
            className="btn btn-primary btn-sm"
            disabled={bulk.isPending}
            onClick={() => bulk.mutate()}
          >
            Mark {checkedIds.length} reviewed
          </button>
          <button className="btn btn-sm" onClick={() => setChecked([])}>
            Cancel
          </button>
          {bulk.isError && (
            <span role="alert" className="status-bad">
              {bulk.error.message}
            </span>
          )}
        </div>
      )}
      {error ? (
        <div className="banner banner-bad" role="alert">
          {error.message}
          <button
            className="btn btn-sm"
            onClick={() => void (inbox.error ? inbox : sections).refetch()}
          >
            Retry
          </button>
        </div>
      ) : !inbox.data || !sections.data ? (
        <div role="status">Loading review queue…</div>
      ) : !active ? (
        <div className="card stack-sm">
          <strong>
            {batchId
              ? "This import is reviewed."
              : month
                ? "This month is reviewed."
                : "Your inbox is clear."}
          </strong>
          <div className="row-flex">
            {(month || batchId) && (
              <button className="btn btn-sm" onClick={() => setParams({})}>
                Show all inbox items
              </button>
            )}
            {batchId && (
              <Link to={`/transactions?batch=${batchId}`}>View imported transactions</Link>
            )}
            <Link to="/imports">Import another statement</Link>
          </div>
        </div>
      ) : (
        <div className="review-grid">
          <div className="card ledger-table review-list">
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th aria-label="Select" />
                    <th>Transaction</th>
                    <th className="review-reason">Reason</th>
                    <th className="text-right">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr
                      key={r.line_id}
                      ref={i === idx ? activeRef : null}
                      className={i === idx ? "row-selected" : undefined}
                      onClick={() => setSelected(i)}
                    >
                      <td onClick={(e) => e.stopPropagation()}>
                        {bulkEligible(r) && (
                          <input
                            type="checkbox"
                            aria-label={`Select transaction ${r.transaction_id}`}
                            checked={checkedIds.includes(r.transaction_id)}
                            onChange={() => toggle(r.transaction_id)}
                          />
                        )}
                      </td>
                      <td className="ledger-description">
                        <button
                          className="review-row"
                          aria-pressed={i === idx}
                          onClick={() => setSelected(i)}
                        >
                          {r.merchant_name || r.raw_description}
                        </button>
                        {r.merchant_name && r.raw_description !== r.merchant_name && (
                          <div className="muted">{r.raw_description}</div>
                        )}
                        <div className="muted">
                          {r.txn_date} · {r.account_name}
                        </div>
                        {r.note && <div className="note-preview">Note: {r.note}</div>}
                      </td>
                      <td className="review-reason">{r.review_reason ?? "Needs review"}</td>
                      <td className={"text-right " + (r.amount_cents > 0 ? "status-good" : "")}>
                        {formatCents(r.amount_cents)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          <ReviewDetail
            key={active.transaction_id}
            row={active}
            sections={sections.data}
            recentGroups={recentGroups}
            remember={(gid) =>
              setRecentGroups((prev) => [gid, ...prev.filter((id) => id !== gid)].slice(0, 5))
            }
            openSplit={setSplit}
          />
        </div>
      )}
      {split && (
        <SplitModal
          line={split}
          sections={sections.data ?? []}
          onClose={() => setSplit(null)}
          onSaved={() => void qc.invalidateQueries()}
        />
      )}
    </div>
  );
}

function ReviewDetail({
  row,
  sections,
  recentGroups,
  remember,
  openSplit,
}: {
  row: TransactionLineOut;
  sections: SectionOut[];
  recentGroups: number[];
  remember: (id: number) => void;
  openSplit: (row: TransactionLineOut) => void;
}) {
  const { showToast } = useToast();
  const qc = useQueryClient();
  const match = pending(row);
  const duplicate = row.resolution_status === "pending_duplicate";
  const [similar, setSimilar] = useState(false);
  const [note, setNote] = useState(row.note);
  const [tags, setTags] = useState(row.tags.map((t) => t.name).join(", "));
  const [kind, setKind] = useState(row.kind);
  const [lent, setLent] = useState(Boolean(row.lent_to));
  const [person, setPerson] = useState(row.lent_to ?? "");
  const [amount, setAmount] = useState(
    ((row.lent_amount_cents ?? Math.abs(row.amount_cents)) / 100).toFixed(2),
  );
  const [confirm, setConfirm] = useState(false);
  const id = row.transaction_id;
  const classify = kind === "unclassified";
  const preview = useQuery({
    queryKey: ["similar-preview", id],
    queryFn: () => api.getSimilarPreview(id),
    enabled: !match && !duplicate && !row.is_split,
  });
  const refresh = () => qc.invalidateQueries();
  const saveNote = useMutation({
    mutationFn: (value: string) => api.updateTransaction(id, { note: value }),
    onSuccess: refresh,
    onError: (err) => showToast(err.message, "bad"),
  });
  const update = useMutation({
    mutationFn: async ({
      group,
      action,
    }: {
      group?: number;
      action: "finish" | "tag" | "split";
    }) => {
      const parsed = tags
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const lentCents = parseDollarInputToCents(amount);
      if (
        lent &&
        (!person.trim() || !lentCents || lentCents <= 0 || lentCents > Math.abs(row.amount_cents))
      )
        throw new Error(
          "Enter a name and a positive amount up to " + formatCents(Math.abs(row.amount_cents)),
        );
      const done = action === "finish";
      if (action === "split" && row.is_split) return row;
      return api.updateTransaction(id, {
        group_id: group,
        note,
        tags: parsed,
        kind: kind !== row.kind ? kind : undefined,
        needs_review: !done,
        apply_to_similar: done && similar,
        lent_to: lent ? person.trim() : undefined,
        lent_amount_cents: lent ? lentCents : undefined,
        clear_lent: !lent && Boolean(row.lent_to),
      });
    },
    onSuccess: async (result, { action, group }) => {
      if (group) remember(group);
      if (action === "split") openSplit(result);
      else showToast(action === "tag" ? "Tags saved" : "Transaction reviewed");
      await refresh();
    },
  });
  const resolve = useMutation({
    mutationFn: async (combine: boolean) => {
      if (duplicate) return api.resolveDuplicate(id, combine ? "discard_incoming" : "keep_both");
      if (!match) throw new Error("This match no longer exists");
      return api.resolveTemplateMerge(
        match.link_id,
        combine ? "merge_into_import" : "keep_separate",
      );
    },
    onSuccess: async () => {
      setConfirm(false);
      await refresh();
      showToast("Match resolved");
    },
  });
  const busy = saveNote.isPending || update.isPending || resolve.isPending;
  const error = saveNote.error || update.error || resolve.error;
  return (
    <div className="card stack-md review-detail" data-testid="inbox-detail-panel">
      <div className="stack-sm">
        <div className="muted">{row.review_reason ?? "Needs review"}</div>
        <h2 className="card-title">{row.merchant_name || row.raw_description}</h2>
        {row.merchant_name && row.raw_description !== row.merchant_name && (
          <div className="muted">{row.raw_description}</div>
        )}
      </div>
      {error && (
        <div role="alert" className="status-bad">
          {error.message}
        </div>
      )}
      {match || duplicate ? (
        <>
          <div className="comparison">
            <div>
              <strong>Incoming</strong>
              <b>{formatCents(row.amount_cents)}</b>
              <span>{row.txn_date}</span>
              <span>
                {row.account_name} · {row.source_format.toUpperCase()}
              </span>
              <span>{row.raw_description}</span>
            </div>
            <div>
              <strong>{duplicate ? "Existing" : "Marked paid"}</strong>
              <b>
                {match?.target_amount_cents != null
                  ? formatCents(match.target_amount_cents)
                  : "Unavailable"}
              </b>
              <span>{match?.target_date}</span>
              <span>
                {match?.target_account} · {match?.target_format?.toUpperCase()}
              </span>
              <span>{match?.target_description}</span>
            </div>
          </div>
          <div>The incoming transaction is excluded from totals until you decide.</div>
          {confirm ? (
            <div className="stack-sm">
              <strong>
                {duplicate
                  ? "Discard this incoming transaction?"
                  : "Replace the manual payment with this import?"}
              </strong>
              <div className="row-flex">
                <button
                  className="btn btn-sm btn-danger-outline"
                  disabled={busy}
                  onClick={() => resolve.mutate(true)}
                >
                  Confirm {duplicate ? "discard" : "merge"}
                </button>
                <button className="btn btn-sm" disabled={busy} onClick={() => setConfirm(false)}>
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div className="row-flex">
              <button
                className="btn btn-sm btn-primary"
                disabled={busy}
                onClick={() => setConfirm(true)}
              >
                {duplicate ? "Discard duplicate" : "Merge and count once"}
              </button>
              <button className="btn btn-sm" disabled={busy} onClick={() => resolve.mutate(false)}>
                Keep both
              </button>
            </div>
          )}
        </>
      ) : (
        <>
          <div className="row-flex">
            <strong>{formatCents(row.amount_cents)}</strong>
            <span className="muted">
              {row.txn_date} · {row.account_name}
            </span>
          </div>
          {!row.is_split && (
            <>
              <label className="stack-sm">
                Kind
                <select
                  className="select"
                  aria-label="Mark as kind"
                  value={kind}
                  onChange={(e) => {
                    setKind(e.target.value as TransactionLineOut["kind"]);
                    if (e.target.value !== "expense") setLent(false);
                    setSimilar(false);
                  }}
                >
                  <option value="unclassified" disabled>
                    Choose a classification
                  </option>
                  <option value="expense">Expense</option>
                  <option value="income">Income</option>
                  <option value="transfer">Transfer</option>
                  <option value="refund">Refund</option>
                  <option value="reimbursement">Reimbursement</option>
                </select>
              </label>
              {classify ? (
                <div className="status-warn">
                  Classify this deposit to include it in the correct totals.
                </div>
              ) : (
                <>
                  <div className="stack-sm">
                    <span>Assign group and mark reviewed</span>
                    <GroupPicker
                      sections={sections}
                      value={row.suggested_group_id ?? row.group_id}
                      suggestedGroupId={row.suggested_group_id}
                      recentGroupIds={recentGroups}
                      onSelect={(gid) => {
                        if (!busy) update.mutate({ action: "finish", group: gid });
                      }}
                      onGroupCreated={() => void qc.invalidateQueries({ queryKey: ["sections"] })}
                    />
                  </div>
                  {preview.isError ? (
                    <div role="alert">
                      Preview unavailable.{" "}
                      <button className="btn btn-sm" onClick={() => void preview.refetch()}>
                        Retry
                      </button>
                    </div>
                  ) : (
                    <label className="row-flex">
                      <input
                        type="checkbox"
                        disabled={!preview.data || busy}
                        checked={similar}
                        onChange={(e) => setSimilar(e.target.checked)}
                      />
                      <span>
                        Apply to similar{" "}
                        <span className="muted">
                          {preview.data
                            ? `(${preview.data.matching_count} other lines + future imports)`
                            : "(checking…)"}
                        </span>
                      </span>
                    </label>
                  )}
                </>
              )}
              <div className="stack-sm">
                <label htmlFor="review-tags">Tags</label>
                <div className="row-flex">
                  <input
                    id="review-tags"
                    className="input"
                    placeholder="Comma separated"
                    value={tags}
                    onChange={(e) => setTags(e.target.value)}
                  />
                  <button
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => update.mutate({ action: "tag" })}
                  >
                    <Tag size={14} />
                    Save tags
                  </button>
                </div>
              </div>
              <div className="stack-sm">
                <div className="row-flex">
                  <label htmlFor="inbox-note-textarea">Note</label>
                  {saveNote.isSuccess && note === saveNote.variables && (
                    <span role="status" className="status-good">
                      Saved
                    </span>
                  )}
                  <button
                    className="btn btn-sm"
                    disabled={busy}
                    data-testid="inbox-save-note-btn"
                    onClick={() => saveNote.mutate(note)}
                  >
                    {saveNote.isPending ? "Saving…" : "Save note"}
                  </button>
                </div>
                <textarea
                  id="inbox-note-textarea"
                  rows={2}
                  className="input textarea"
                  placeholder="Optional details"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  onBlur={(e) => {
                    if (
                      !busy &&
                      note !== row.note &&
                      !e.currentTarget.closest(".review-detail")?.contains(e.relatedTarget)
                    )
                      saveNote.mutate(note);
                  }}
                />
              </div>
              {row.amount_cents < 0 && kind === "expense" && (
                <div className="stack-sm">
                  <label>
                    <input
                      type="checkbox"
                      checked={lent}
                      onChange={(e) => setLent(e.target.checked)}
                    />{" "}
                    Expecting money back
                  </label>
                  {lent && (
                    <div className="row-flex">
                      <input
                        className="input"
                        aria-label="Person"
                        placeholder="Person"
                        value={person}
                        onChange={(e) => setPerson(e.target.value)}
                      />
                      <input
                        className="input amount-filter"
                        aria-label="Amount owed"
                        inputMode="decimal"
                        value={amount}
                        onChange={(e) => setAmount(e.target.value)}
                      />
                    </div>
                  )}
                </div>
              )}
            </>
          )}
          <div className="row-flex">
            <button
              className="btn btn-sm"
              id="review-split"
              disabled={busy}
              onClick={() => update.mutate({ action: "split" })}
            >
              <Scissors size={14} />
              {row.is_split ? "Edit split" : "Split"}
            </button>
            {!row.is_split && (
              <button
                className="btn btn-sm btn-primary"
                disabled={busy || classify}
                onClick={() =>
                  update.mutate({ action: "finish", group: row.suggested_group_id ?? row.group_id })
                }
              >
                <Check size={14} /> Mark Done
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}

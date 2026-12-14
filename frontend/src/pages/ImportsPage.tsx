import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, FileUp, RotateCcw } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { api, type ImportBatchOut, type ImportPreviewResponse } from "../api/client";
import { Modal } from "../components/Modal";
import { useToast } from "../components/ToastProvider";
import { formatCents } from "../utils/format";
import "./Imports.css";

const statuses = {
  new: "New",
  possible_duplicate: "Review duplicate",
  exact_duplicate: "Skipped duplicate",
};

function StatementPreview({
  preview,
  saving,
  onSave,
  onCancel,
}: {
  preview: ImportPreviewResponse;
  saving: boolean;
  onSave: () => void;
  onCancel: () => void;
}) {
  const [filter, setFilter] = useState("");
  const {
    counts,
    statement_summary: statement,
    rows = [],
    reconciliation_diffs: diffs = [],
    unparsed_lines: unmatched = [],
    skipped_zero_rows: zero = [],
    errors = [],
  } = preview;
  const canSave = preview.can_commit;
  const toSave = (counts.new ?? 0) + (counts.possible_duplicate ?? 0);
  const checked = counts.statements_checked ?? 0;
  const visible = filter ? rows.filter((row) => row.dedup_status === filter) : rows;
  const reconciled = !diffs.length && !errors.length && (statement || checked > 0);

  return (
    <section
      className="card stack-md"
      data-testid="import-preview-card"
      aria-label="Statement preview"
    >
      <div className="card-header">
        <div>
          <h2 className="card-title">{preview.file_name}</h2>
          <div className="file-caption muted">
            {preview.file_format.toUpperCase()} ·{" "}
            <Link to={`/accounts?account_id=${preview.account_id}`}>{preview.account_name}</Link>
            {statement && (
              <>
                {" "}
                · {statement.period_start} to {statement.period_end}
              </>
            )}
          </div>
        </div>
        <div className="row-flex">
          <button type="button" className="btn btn-ghost" disabled={saving} onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!canSave || saving}
            onClick={onSave}
            data-testid="commit-import-btn"
          >
            {saving
              ? "Saving…"
              : !canSave
                ? "Save import"
                : toSave === 0
                  ? "Save statement"
                  : `Save ${toSave} ${toSave === 1 ? "transaction" : "transactions"}`}
          </button>
        </div>
      </div>

      <dl className="file-metrics">
        <div>
          <dt>New</dt>
          <dd>{counts.new ?? 0}</dd>
        </div>
        <div>
          <dt>Possible duplicates</dt>
          <dd>{counts.possible_duplicate ?? 0}</dd>
        </div>
        <div>
          <dt>Exact duplicates</dt>
          <dd>{counts.exact_duplicate ?? 0}</dd>
        </div>
        <div>
          <dt>Zero amounts skipped</dt>
          <dd>{zero.length}</dd>
        </div>
      </dl>
      {canSave && !!counts.possible_duplicate && (
        <div className="muted">
          Possible duplicates go to Needs review and stay out of totals until resolved. Exact
          duplicates are skipped.
        </div>
      )}
      {!canSave && preview.block_reason && (
        <div className="banner banner-bad status-bad" role="alert">
          <div className="row-flex">
            <AlertCircle size={17} />
            {preview.block_reason}
          </div>
        </div>
      )}
      {reconciled && (
        <div className="row-flex status-good">
          <CheckCircle2 size={17} />
          {statement
            ? "Transactions match the statement totals"
            : `Matched ${checked} stored statement${checked === 1 ? "" : "s"}`}
        </div>
      )}
      {statement && (
        <div className="row-flex">
          {statement.beginning_balance_cents != null && (
            <span>
              Opening balance <strong>{formatCents(statement.beginning_balance_cents)}</strong>
            </span>
          )}
          {statement.ending_balance_cents != null && (
            <span>
              Closing balance <strong>{formatCents(statement.ending_balance_cents)}</strong>
            </span>
          )}
        </div>
      )}
      {diffs.length > 0 && (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Field</th>
                <th className="text-right">Statement</th>
                <th className="text-right">Parsed</th>
                <th className="text-right">Difference</th>
              </tr>
            </thead>
            <tbody>
              {diffs.map((df) => (
                <tr key={df.field}>
                  <td>{df.field}</td>
                  <td className="text-right">{formatCents(df.statement_cents)}</td>
                  <td className="text-right">{formatCents(df.parsed_cents)}</td>
                  <td className="text-right status-bad">{formatCents(df.diff_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!preview.fitids_valid && (
        <div className="banner banner-warn status-warn">
          Some bank transaction IDs are missing or repeated. Duplicate checks will use posting
          dates, amounts and descriptions.
        </div>
      )}
      {errors.length > 1 && (
        <details>
          <summary>{errors.length} file errors</summary>
          {errors.map((e, i) => (
            <div key={i}>
              {e.page_number ? "Page" : "Row"} {e.page_number ?? e.row_number} · {e.reason}
            </div>
          ))}
        </details>
      )}
      {unmatched.length > 0 && (
        <details className="status-warn">
          <summary>{unmatched.length} unrecognized statement lines</summary>
          {unmatched.map((s, i) => (
            <div key={i}>{s}</div>
          ))}
        </details>
      )}
      {zero.length > 0 && (
        <details>
          <summary>Skipped zero amounts</summary>
          {zero.map((s) => (
            <div key={s.row_number}>
              Row {s.row_number} · {s.post_date} · {s.description}
            </div>
          ))}
        </details>
      )}
      {!!rows.length && (
        <>
          <div className="card-header">
            <h3 className="card-title">Transactions ({visible.length})</h3>
            <select
              aria-label="Filter preview"
              className="select"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">All rows</option>
              {Object.entries(statuses).map(([key, label]) => (
                <option key={key} value={key}>
                  {label} ({counts[key] ?? 0})
                </option>
              ))}
            </select>
          </div>
          {visible.length > 0 ? (
            <div
              className="table-wrap file-table"
              tabIndex={0}
              role="region"
              aria-label="Preview transactions"
            >
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Row</th>
                    <th>Date</th>
                    <th>Merchant / description</th>
                    <th>Status</th>
                    <th>Predicted group</th>
                    <th className="text-right">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((r) => (
                    <tr key={r.row_number}>
                      <td className="muted">{r.row_number}</td>
                      <td className="file-nowrap">{r.txn_date}</td>
                      <td>
                        <strong>{r.clean_merchant}</strong>
                        {r.clean_merchant !== r.description && (
                          <div className="file-caption muted">{r.description}</div>
                        )}
                      </td>
                      <td>
                        <span
                          className={
                            r.dedup_status === "new"
                              ? "status-good"
                              : r.dedup_status === "possible_duplicate"
                                ? "status-warn"
                                : "muted"
                          }
                        >
                          {statuses[r.dedup_status]}
                        </span>
                        {r.possible_duplicate_reason && (
                          <div className="file-caption muted">{r.possible_duplicate_reason}</div>
                        )}
                      </td>
                      <td>{r.predicted_group_name}</td>
                      <td
                        className={`text-right file-nowrap ${r.amount_cents > 0 ? "status-good" : ""}`}
                      >
                        {formatCents(r.amount_cents)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="muted">No rows match this filter.</div>
          )}
        </>
      )}
    </section>
  );
}

export function ImportsPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const [accountOverride, setAccountOverride] = useState("");
  const [dragging, setDragging] = useState(false);
  const [confirmUndo, setConfirmUndo] = useState<ImportBatchOut | null>(null);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.getAccounts() });
  const history = useQuery({ queryKey: ["imports"], queryFn: () => api.getImports() });

  // Read the observer's latest result only. A slow response for an older file
  // or account must never re-enable saving its stale token.
  const preview = useMutation({
    mutationFn: ({ file, account }: { file: File; account: string }) =>
      api.previewImport(file, account ? Number(account) : undefined),
  });
  const commit = useMutation({
    mutationFn: (token: string) => api.commitImport(token),
    onSuccess: async (res) => {
      preview.reset();
      await qc.invalidateQueries();
      const { batch, new_inbox_count: review } = res;
      showToast(
        `Saved ${batch.imported_count} · Skipped ${batch.duplicate_count + batch.skipped_zero_count} · ${review} to review`,
      );
      if (review > 0) navigate(`/inbox?batch=${batch.id}`);
    },
  });

  const undo = useMutation({
    mutationFn: (id: number) => api.undoImport(id),
    onSuccess: async (batch) => {
      setConfirmUndo(null);
      await qc.invalidateQueries();
      showToast(`Undid import of ${batch.file_name}`);
      if (preview.variables) preview.mutate(preview.variables);
    },
  });
  const busy = commit.isPending || undo.isPending;

  function handleFile(file: File | undefined, account = accountOverride) {
    if (!file || busy) return;
    commit.reset();
    preview.mutate({ file, account });
  }

  return (
    <div className="stack-md file-page">
      <section className="card stack-md" aria-label="Import statement">
        <div className="card-header">
          <h2 className="card-title">Import a statement</h2>
          <label className="row-flex">
            Destination
            <select
              className="select"
              aria-label="Account override"
              value={accountOverride}
              disabled={busy || accounts.isPending || accounts.isError}
              onChange={(e) => {
                setAccountOverride(e.target.value);
                handleFile(preview.variables?.file, e.target.value);
              }}
            >
              <option value="">Auto-detect account</option>
              {(accounts.data ?? [])
                .filter((a) => a.is_active && a.institution !== "manual")
                .map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                    {a.last_four && ` ••${a.last_four}`}
                  </option>
                ))}
            </select>
          </label>
        </div>
        {accounts.isError && (
          <div role="alert">
            Couldn’t load accounts.{" "}
            <button type="button" className="btn btn-sm" onClick={() => void accounts.refetch()}>
              Retry
            </button>
          </div>
        )}
        <label
          className={`dropzone file-picker ${dragging ? "dragging" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            if (!busy) setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            if (busy) return;
            if (e.dataTransfer.files.length > 1) {
              preview.reset();
              commit.reset();
              showToast("Drop one statement at a time so you can review each file.", "info");
              return;
            }
            handleFile(e.dataTransfer.files[0]);
          }}
        >
          <input
            type="file"
            aria-label="Choose a statement"
            accept=".pdf,.csv,.qfx,.ofx"
            disabled={busy}
            data-testid="import-file-input"
            onChange={(e) => {
              handleFile(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          <FileUp size={25} aria-hidden="true" />
          <div>
            <strong>
              Drop a statement or <span>browse files</span>
            </strong>
            <div className="file-caption muted">
              Chase CSV, QFX, OFX or PDF · Discover CSV or PDF
            </div>
          </div>
        </label>
        {preview.isPending && <div role="status">Checking {preview.variables.file.name}…</div>}
        {(preview.isError || commit.isError) && (
          <div className="banner banner-bad" role="alert">
            <span>{preview.error?.message ?? commit.error?.message}</span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => handleFile(preview.variables?.file)}
            >
              Preview again
            </button>
          </div>
        )}
      </section>
      {preview.data && !commit.isError && (
        <StatementPreview
          key={preview.data.preview_token}
          preview={preview.data}
          saving={busy}
          onCancel={() => preview.reset()}
          onSave={() => commit.mutate(preview.data.preview_token)}
        />
      )}
      <section className="card stack-md">
        <div className="card-header">
          <h2 className="card-title">Import history</h2>
          <Link to="/settings">View backups</Link>
        </div>
        {history.isPending ? (
          <div role="status">Loading imports…</div>
        ) : history.isError ? (
          <div role="alert">
            Couldn’t load imports.{" "}
            <button className="btn btn-sm" type="button" onClick={() => void history.refetch()}>
              Retry
            </button>
          </div>
        ) : history.data.length === 0 ? (
          <div className="muted">
            No statements imported yet. You’ll see a preview before anything is saved.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>File</th>
                  <th>Account</th>
                  <th className="text-right">Saved</th>
                  <th className="text-right">Skipped</th>
                  <th>Statement totals</th>
                  <th>Status</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {history.data.map((b) => (
                  <tr key={b.id}>
                    <td>
                      <strong>{b.file_name}</strong>
                      <div className="file-caption muted">
                        #{b.id} · {new Date(b.created_at).toLocaleString()}
                      </div>
                    </td>
                    <td>
                      <Link to={`/accounts?account_id=${b.account_id}`}>{b.account_name}</Link>
                    </td>
                    <td className="text-right">{b.imported_count}</td>
                    <td className="text-right">{b.duplicate_count + b.skipped_zero_count}</td>
                    <td>
                      {b.statement_reconciled_status === "reconciled" ? (
                        <span className="row-flex status-good">
                          <CheckCircle2 size={15} />
                          Matched
                        </span>
                      ) : (
                        <span className="muted">{b.statement_reconciled_status ?? "—"}</span>
                      )}
                    </td>
                    <td>{b.status}</td>
                    <td>
                      {b.status === "active" && (
                        <div className="row-flex file-actions">
                          <Link to={`/inbox?batch=${b.id}`}>Review</Link>
                          <button
                            type="button"
                            className="btn btn-sm btn-danger-outline"
                            disabled={busy}
                            onClick={() => {
                              undo.reset();
                              setConfirmUndo(b);
                            }}
                            data-testid={`undo-batch-${b.id}`}
                          >
                            <RotateCcw size={14} />
                            Undo
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {confirmUndo && (
        <Modal
          ariaLabel="Undo import"
          title="Undo this import?"
          onClose={() => {
            if (!undo.isPending) setConfirmUndo(null);
          }}
        >
          <div>
            This removes <strong>{confirmUndo.file_name}</strong> from the ledger, including{" "}
            {confirmUndo.imported_count} imported{" "}
            {confirmUndo.imported_count === 1 ? "transaction" : "transactions"} and any edits or
            splits. A recovery backup will be saved first.
          </div>
          {undo.isError && (
            <div role="alert" className="status-bad">
              {undo.error.message}
            </div>
          )}
          <div className="row-flex file-actions">
            <button
              type="button"
              className="btn"
              disabled={undo.isPending}
              onClick={() => setConfirmUndo(null)}
            >
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-danger-outline"
              disabled={undo.isPending}
              data-testid="confirm-undo-btn"
              onClick={() => undo.mutate(confirmUndo.id)}
            >
              {undo.isPending ? "Undoing…" : "Confirm undo"}
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}

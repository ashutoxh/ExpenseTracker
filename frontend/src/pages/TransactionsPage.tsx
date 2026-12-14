import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type SortingState,
} from "@tanstack/react-table";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Download,
  Pencil,
  Scissors,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type TransactionLineOut } from "../api/client";
import { GroupPicker } from "../components/GroupPicker";
import { MonthPicker } from "../components/MonthPicker";
import { SplitModal } from "../components/SplitModal";
import { useToast } from "../components/ToastProvider";
import { TransactionEditModal } from "../components/TransactionEditModal";
import { formatCents, parseDollarInputToCents } from "../utils/format";
import "../styles/workflows.css";

const col = createColumnHelper<TransactionLineOut>();

export function TransactionsPage() {
  const qc = useQueryClient();
  const { showToast } = useToast();
  const [params, setParams] = useSearchParams();
  const [more, setMore] = useState(false);
  const [sorting, setSorting] = useState<SortingState>([]);
  const [selection, setSelection] = useState<number[]>([]);
  const [bulkGroup, setBulkGroup] = useState("");
  const [bulkTags, setBulkTags] = useState("");
  const [markReviewed, setMarkReviewed] = useState(false);
  const [split, setSplit] = useState<TransactionLineOut | null>(null);
  const [edit, setEdit] = useState<TransactionLineOut | null>(null);
  const get = (key: string) => params.get(key) || "";
  const month = get("month");
  const posted = get("date_basis") === "posted";
  const dateFrom = get("date_from");
  const dateTo = get("date_to");
  const min = parseDollarInputToCents(get("min"));
  const max = parseDollarInputToCents(get("max"));
  const invalidRange = Boolean(
    (get("min") && (min === null || min < 0)) ||
    (get("max") && (max === null || max < (min ?? 0))) ||
    (dateFrom && dateTo && dateFrom > dateTo),
  );
  function change(key: string, value: string, replace = false) {
    const next = new URLSearchParams(params);
    if (!key) {
      setParams({});
    } else {
      if (value) next.set(key, value);
      else next.delete(key);
      setParams(next, { replace });
    }
    setSelection([]);
    setBulkGroup("");
    setBulkTags("");
    setMarkReviewed(false);
  }
  const filters = {
    month: month || undefined,
    account_id: get("account_id") || undefined,
    section_id: get("section_id") || undefined,
    group_id: get("group_id") || undefined,
    merchant_id: get("merchant_id") || undefined,
    tag_id: get("tag_id") || undefined,
    kind: get("kind") || undefined,
    lent_status: get("lent") || undefined,
    import_batch_id: get("batch") || undefined,
    search: get("search") || undefined,
    min_abs_cents: min ?? undefined,
    max_abs_cents: max ?? undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    date_basis: posted ? "posted" : undefined,
  };
  const exportParams = new URLSearchParams();
  for (const [k, v] of Object.entries(filters)) if (v !== undefined) exportParams.set(k, String(v));
  const transactions = useQuery({
    queryKey: ["transactions", filters],
    queryFn: () => api.getTransactions(filters),
    enabled: !invalidRange,
  });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.getAccounts() });
  const sectionsQuery = useQuery({ queryKey: ["sections"], queryFn: () => api.getSections() });
  const merchants = useQuery({ queryKey: ["merchants"], queryFn: () => api.getMerchants() });
  const tags = useQuery({ queryKey: ["tags"], queryFn: () => api.getTags() });
  const sections = useMemo(() => sectionsQuery.data ?? [], [sectionsQuery.data]);
  const groups = sections.flatMap((s) => s.groups);
  const rows = useMemo(
    () => (invalidRange ? [] : (transactions.data ?? [])),
    [invalidRange, transactions.data],
  );
  const eligible = useMemo(() => rows.filter((row) => !row.is_split), [rows]);
  const selectedIds = useMemo(() => {
    const selected = new Set(selection);
    return eligible
      .filter((row) => selected.has(row.transaction_id))
      .map((row) => row.transaction_id);
  }, [eligible, selection]);
  const selectedSet = new Set(selectedIds);
  const blockedReview = eligible.some(
    (row) => selectedSet.has(row.transaction_id) && row.kind === "unclassified",
  );
  const update = useMutation({
    mutationFn: ({
      id,
      changes,
    }: {
      id: number;
      changes: Parameters<typeof api.updateTransaction>[1];
    }) => api.updateTransaction(id, changes),
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast("Transaction updated");
    },
    onError: (err) => showToast(err.message, "bad"),
  });
  const bulk = useMutation({
    mutationFn: () =>
      api.bulkUpdateTransactions({
        transaction_ids: selectedIds,
        group_id: bulkGroup ? Number(bulkGroup) : undefined,
        add_tags: bulkTags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        mark_reviewed: markReviewed && !blockedReview,
      }),
    onSuccess: async (res) => {
      setSelection([]);
      setBulkGroup("");
      setBulkTags("");
      setMarkReviewed(false);
      await qc.invalidateQueries();
      showToast(`Updated ${res.updated_count} transaction(s)`);
    },
  });
  const summary = useMemo(() => {
    let spending = 0;
    let income = 0;
    for (const r of rows) {
      if (r.kind === "income") income += r.amount_cents;
      else if (["expense", "refund", "reimbursement"].includes(r.kind)) spending -= r.amount_cents;
    }
    return { spending, income, net: income - spending };
  }, [rows]);

  const advanced: [string, string][] = [
    ["section_id", sections.find((s) => s.id === Number(get("section_id")))?.name ?? "Section"],
    [
      "merchant_id",
      merchants.data?.find((m) => m.id === Number(get("merchant_id")))?.canonical_name ??
        "Merchant",
    ],
    ["tag_id", "#" + (tags.data?.find((t) => t.id === Number(get("tag_id")))?.name ?? "Tag")],
    ["min", "Min $" + get("min")],
    ["max", "Max $" + get("max")],
    ["date_from", "From " + dateFrom],
    ["date_to", "To " + dateTo],
    ["date_basis", "Posted date"],
    ["batch", "Import #" + get("batch")],
  ];
  const active = advanced.filter(([key]) => get(key));
  const columns = [
    col.display({
      id: "select",
      header: () => (
        <input
          type="checkbox"
          aria-label="Select all unsplit transactions"
          checked={eligible.length > 0 && selectedIds.length === eligible.length}
          disabled={!eligible.length}
          onChange={(e) =>
            setSelection(e.target.checked ? eligible.map((r) => r.transaction_id) : [])
          }
        />
      ),
      cell: ({ row: { original: r } }) =>
        r.is_split ? null : (
          <input
            type="checkbox"
            aria-label={`Select transaction ${r.transaction_id}`}
            checked={selectedSet.has(r.transaction_id)}
            onChange={(e) =>
              setSelection(
                e.target.checked
                  ? [...selectedIds, r.transaction_id]
                  : selectedIds.filter((id) => id !== r.transaction_id),
              )
            }
          />
        ),
    }),
    col.accessor((r) => (posted ? r.post_date : r.txn_date), {
      id: "date",
      header: posted ? "Posted" : "Date",
      cell: (info) => <span className="ledger-date">{info.getValue()}</span>,
    }),
    col.accessor((r) => r.merchant_name || r.raw_description, {
      id: "merchant",
      header: "Merchant / description",
      cell: ({ row: { original: r } }) => (
        <div className="ledger-description">
          <strong>
            {r.merchant_id && r.merchant_name ? (
              <Link to={`/merchants/${r.merchant_id}`}>{r.merchant_name}</Link>
            ) : (
              r.raw_description
            )}
          </strong>
          <div className="muted">
            {r.account_name}
            {r.merchant_name && r.raw_description !== r.merchant_name && (
              <> · {r.raw_description}</>
            )}
            {r.is_split && " · Split"}
          </div>
          {r.note && <div className="note-preview">Note: {r.note}</div>}
          {r.tags.length > 0 && (
            <div className="row-flex">
              {r.tags.map((t) => (
                <Link key={t.id} to={`/tags/${t.id}`} className="badge-tag">
                  #{t.name}
                </Link>
              ))}
            </div>
          )}
          {r.lent_to &&
            (r.lent_remaining_cents > 0 ? (
              <span className="badge-lent">
                Owed {formatCents(r.lent_remaining_cents)} · {r.lent_to}
              </span>
            ) : (
              <span className="badge-settled">Settled · {r.lent_to}</span>
            ))}
          <div className="ledger-compact muted">
            {posted ? r.post_date : r.txn_date} · {r.group_name} · {r.kind}
          </div>
        </div>
      ),
    }),
    col.accessor("group_name", {
      header: "Group",
      cell: ({ row: { original: r } }) =>
        r.is_split ? (
          <Link to={`/groups/${r.group_id}`}>
            {r.section_name} › {r.group_name}
          </Link>
        ) : (
          <GroupPicker
            sections={sections}
            value={r.group_id}
            ariaLabel={`Change group for ${r.raw_description}`}
            onSelect={(gid) => update.mutate({ id: r.transaction_id, changes: { group_id: gid } })}
            onGroupCreated={() => void qc.invalidateQueries({ queryKey: ["sections"] })}
          />
        ),
    }),
    col.accessor("effective_month", {
      header: "Budget month",
      cell: ({ row: { original: r } }) =>
        r.is_split ? (
          <span>{r.effective_month}</span>
        ) : (
          <input
            type="month"
            className="input ledger-month"
            aria-label={`Effective month for ${r.line_id}`}
            value={r.effective_month}
            onChange={(e) => {
              if (e.target.value)
                update.mutate({
                  id: r.transaction_id,
                  changes: { effective_month: e.target.value },
                });
            }}
          />
        ),
    }),
    col.accessor("kind", {
      header: "Kind",
      cell: ({ row: { original: r } }) => <span className="ledger-kind">{r.kind}</span>,
    }),
    col.accessor("amount_cents", {
      header: "Amount",
      cell: (info) => (
        <strong className={info.getValue() > 0 ? "status-good" : ""}>
          {formatCents(info.getValue())}
        </strong>
      ),
    }),
    col.display({
      id: "actions",
      header: () => null,
      cell: ({ row: { original: r } }) => (
        <div className="ledger-actions">
          {(!r.is_split || r.source === "manual" || r.lent_to) && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              title={r.lent_remaining_cents > 0 ? "Edit or record payback" : "Edit transaction"}
              aria-label={
                r.lent_remaining_cents > 0 ? "Edit or record payback" : "Edit transaction"
              }
              data-testid={`edit-btn-${r.transaction_id}`}
              onClick={() => setEdit(r)}
            >
              <Pencil size={15} />
            </button>
          )}
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            title={r.is_split ? "Edit split" : "Split transaction"}
            aria-label={r.is_split ? "Edit split" : "Split transaction"}
            data-testid={`split-btn-${r.transaction_id}`}
            onClick={() => setSplit(r)}
          >
            <Scissors size={15} />
          </button>
        </div>
      ),
    }),
  ];
  const table = useReactTable({
    data: rows,
    columns,
    getRowId: (r) => r.line_id,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });
  const error = [transactions, accounts, sectionsQuery, merchants, tags].find((q) => q.isError);
  return (
    <div className="stack-md ledger-page">
      <div className="card-header">
        <div className="row-flex">
          <MonthPicker month={month} onChangeMonth={(value) => change("month", value)} />
          {month && (
            <button className="btn btn-sm" onClick={() => change("month", "")}>
              All time
            </button>
          )}
          {!invalidRange && !transactions.isError && (
            <a
              className="btn btn-sm"
              href={`/api/transactions/export.csv?${exportParams.toString()}`}
              download
            >
              <Download size={15} /> Export CSV
            </a>
          )}
        </div>
        {[...params.keys()].some((k) => k !== "month") && rows.length > 0 && (
          <button className="btn btn-sm btn-ghost" onClick={() => change("", "")}>
            <X size={14} /> Clear filters
          </button>
        )}
      </div>
      <div className="card stack-sm">
        <div className="row-flex ledger-filters">
          <label className="ledger-search">
            <Search size={16} />
            <input
              className="input"
              type="search"
              aria-label="Search transactions"
              value={get("search")}
              onChange={(e) => change("search", e.target.value, true)}
              placeholder="Search transactions"
            />
          </label>
          <select
            className="select"
            aria-label="Filter account"
            value={get("account_id")}
            onChange={(e) => change("account_id", e.target.value)}
          >
            <option value="">All accounts</option>
            {accounts.data?.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
          <select
            className="select"
            aria-label="Filter group"
            value={get("group_id")}
            onChange={(e) => change("group_id", e.target.value)}
          >
            <option value="">All groups</option>
            {groups.map((g) => (
              <option key={g.id} value={g.id}>
                {g.section_name} › {g.name}
              </option>
            ))}
          </select>
          <select
            className="select"
            aria-label="Filter kind"
            value={get("kind")}
            onChange={(e) => change("kind", e.target.value)}
          >
            <option value="">All kinds</option>
            <option value="spending">Net spending</option>
            {["expense", "income", "transfer", "refund", "reimbursement", "unclassified"].map(
              (k) => (
                <option key={k} value={k}>
                  {k[0]?.toUpperCase()}
                  {k.slice(1)}
                </option>
              ),
            )}
          </select>
          <select
            className="select"
            aria-label="Filter lent status"
            value={get("lent")}
            onChange={(e) => change("lent", e.target.value)}
          >
            <option value="">All IOUs</option>
            <option value="open">Owed to me</option>
            <option value="settled">Settled</option>
            <option value="any">All lent items</option>
          </select>
          <button className="btn btn-sm" aria-expanded={more} onClick={() => setMore(!more)}>
            <SlidersHorizontal size={15} />
            More filters
          </button>
        </div>
        {more && (
          <div className="row-flex ledger-filters">
            <select
              className="select"
              aria-label="Filter section"
              value={get("section_id")}
              onChange={(e) => change("section_id", e.target.value)}
            >
              <option value="">All sections</option>
              {sections.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
            <select
              className="select"
              aria-label="Filter merchant"
              value={get("merchant_id")}
              onChange={(e) => change("merchant_id", e.target.value)}
            >
              <option value="">All merchants</option>
              {merchants.data?.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.canonical_name}
                </option>
              ))}
            </select>
            <select
              className="select"
              aria-label="Filter tag"
              value={get("tag_id")}
              onChange={(e) => change("tag_id", e.target.value)}
            >
              <option value="">All tags</option>
              {tags.data?.map((t) => (
                <option key={t.id} value={t.id}>
                  #{t.name}
                </option>
              ))}
            </select>
            <input
              type="text"
              inputMode="decimal"
              className="input amount-filter"
              aria-label="Minimum amount"
              placeholder="Min $"
              value={get("min")}
              onChange={(e) => change("min", e.target.value, true)}
            />
            <input
              type="text"
              inputMode="decimal"
              className="input amount-filter"
              aria-label="Maximum amount"
              placeholder="Max $"
              value={get("max")}
              onChange={(e) => change("max", e.target.value, true)}
            />
            <select
              className="select"
              aria-label="Date basis"
              value={posted ? "posted" : ""}
              onChange={(e) => change("date_basis", e.target.value)}
            >
              <option value="">Transaction date</option>
              <option value="posted">Posted date</option>
            </select>
            <label>
              From{" "}
              <input
                type="date"
                className="input"
                aria-label="Date from"
                value={dateFrom}
                onChange={(e) => change("date_from", e.target.value)}
              />
            </label>
            <label>
              To{" "}
              <input
                type="date"
                className="input"
                aria-label="Date to"
                value={dateTo}
                onChange={(e) => change("date_to", e.target.value)}
              />
            </label>
          </div>
        )}
        {active.length > 0 && (
          <div className="row-flex">
            {active.map(([k, v]) => (
              <button
                className="btn btn-sm"
                key={k}
                aria-label={"Remove " + v}
                onClick={() => change(k, "")}
              >
                {v} <X size={13} />
              </button>
            ))}
          </div>
        )}
        {transactions.data && !invalidRange && !error && (
          <div className="summary-strip" data-testid="transactions-summary-strip">
            <span>{rows.length} lines</span>
            <span>
              Spending <strong>{formatCents(summary.spending)}</strong>
            </span>
            <span>
              Income <strong className="status-good">{formatCents(summary.income)}</strong>
            </span>
            <span>
              Net{" "}
              <strong className={summary.net < 0 ? "status-bad" : ""}>
                {formatCents(summary.net)}
              </strong>
            </span>
          </div>
        )}
      </div>
      {error && (
        <div role="alert" className="banner banner-bad">
          Couldn’t load the ledger. {error.error.message}{" "}
          <button className="btn btn-sm" onClick={() => void error.refetch()}>
            Retry
          </button>
        </div>
      )}
      {selectedIds.length > 0 && !error && (
        <div className="card stack-sm">
          <div className="row-flex ledger-filters">
            <strong>{selectedIds.length} selected</strong>
            <select
              className="select"
              aria-label="Bulk group"
              value={bulkGroup}
              onChange={(e) => setBulkGroup(e.target.value)}
            >
              <option value="">Keep group</option>
              {groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.section_name} › {g.name}
                </option>
              ))}
            </select>
            <input
              className="input"
              aria-label="Bulk tags"
              placeholder="Add tags, comma separated"
              value={bulkTags}
              onChange={(e) => setBulkTags(e.target.value)}
            />
            <label>
              <input
                type="checkbox"
                checked={markReviewed && !blockedReview}
                disabled={blockedReview}
                onChange={(e) => setMarkReviewed(e.target.checked)}
              />{" "}
              Mark reviewed
            </label>
            <button
              className="btn btn-sm btn-primary"
              disabled={
                bulk.isPending ||
                (!bulkGroup && !bulkTags.trim() && (!markReviewed || blockedReview))
              }
              onClick={() => bulk.mutate()}
            >
              Apply to {selectedIds.length}
            </button>
            <button
              className="btn btn-sm"
              onClick={() => {
                setSelection([]);
                setMarkReviewed(false);
                setBulkTags("");
                setBulkGroup("");
              }}
            >
              Cancel
            </button>
          </div>
          {blockedReview && (
            <span className="muted">Classify deposits before marking them reviewed.</span>
          )}
          {bulk.isError && (
            <span className="status-bad" role="alert">
              {bulk.error.message}
            </span>
          )}
        </div>
      )}
      {invalidRange ? (
        <div role="alert" className="banner banner-warn">
          Check the date range and enter valid, nonnegative amounts.
        </div>
      ) : transactions.isLoading ? (
        <div role="status">Loading transactions…</div>
      ) : (
        !error &&
        (rows.length === 0 ? (
          <div className="card empty-state">
            {params.size ? (
              <>
                No transactions match these filters.{" "}
                <button className="btn btn-sm" onClick={() => change("", "")}>
                  Clear filters
                </button>
              </>
            ) : (
              <>
                No transactions yet. <Link to="/imports">Import a statement</Link> or add your first
                transaction above.
              </>
            )}
          </div>
        ) : (
          <div className="card ledger-table">
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  {table.getHeaderGroups().map((group) => (
                    <tr key={group.id}>
                      {group.headers.map((h) => {
                        const sorted = h.column.getIsSorted();
                        const Arrow =
                          sorted === "asc" ? ArrowUp : sorted === "desc" ? ArrowDown : ArrowUpDown;
                        return (
                          <th
                            key={h.id}
                            data-col={h.column.id}
                            aria-sort={
                              sorted ? (sorted === "asc" ? "ascending" : "descending") : undefined
                            }
                          >
                            {h.column.getCanSort() ? (
                              <button
                                className="sort-button"
                                onClick={h.column.getToggleSortingHandler()}
                              >
                                {flexRender(h.column.columnDef.header, h.getContext())}{" "}
                                <Arrow aria-hidden="true" size={13} />
                              </button>
                            ) : (
                              flexRender(h.column.columnDef.header, h.getContext())
                            )}
                          </th>
                        );
                      })}
                    </tr>
                  ))}
                </thead>
                <tbody>
                  {table.getRowModel().rows.map((row) => (
                    <tr
                      key={row.id}
                      className={
                        selectedSet.has(row.original.transaction_id) ? "row-selected" : undefined
                      }
                    >
                      {row.getVisibleCells().map((cell) => (
                        <td key={cell.id} data-col={cell.column.id}>
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))
      )}
      {edit && (
        <TransactionEditModal line={edit} sections={sections} onClose={() => setEdit(null)} />
      )}
      {split && (
        <SplitModal
          line={split}
          sections={sections}
          onClose={() => setSplit(null)}
          onSaved={() => void qc.invalidateQueries()}
        />
      )}
    </div>
  );
}

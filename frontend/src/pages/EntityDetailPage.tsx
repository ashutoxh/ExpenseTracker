import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil } from "lucide-react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, type MerchantOut, type TransactionLineOut } from "../api/client";
import { EntityMonthlyBarChart } from "../components/SpendingCharts";
import { Modal } from "../components/Modal";
import { SplitModal } from "../components/SplitModal";
import { useToast } from "../components/ToastProvider";
import { TransactionEditModal } from "../components/TransactionEditModal";
import { formatCents, formatMonthLong } from "../utils/format";

export function EntitiesDirectoryPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const selected = params.get("tab");
  const tab = selected === "groups" || selected === "tags" ? selected : "merchants";
  const { showToast } = useToast();
  const [confirm, setConfirm] = useState(false);
  const [mergeSrc, setMergeSrc] = useState("");
  const [mergeTgt, setMergeTgt] = useState("");
  const [search, setSearch] = useState("");

  const merchantsQuery = useQuery({ queryKey: ["merchants"], queryFn: () => api.getMerchants() });
  const sectionsQuery = useQuery({ queryKey: ["sections"], queryFn: () => api.getSections() });
  const tagsQuery = useQuery({ queryKey: ["tags"], queryFn: () => api.getTags() });

  const mergeMut = useMutation({
    mutationFn: () =>
      api.mergeMerchants({
        source_merchant_id: Number(mergeSrc),
        target_merchant_id: Number(mergeTgt),
      }),
    onSuccess: () => {
      setMergeSrc("");
      setMergeTgt("");
      setConfirm(false);
      showToast("Merchants merged");
      void qc.invalidateQueries();
    },
  });

  const review = useMutation({
    mutationFn: (m: MerchantOut) =>
      api.updateMerchant(m.id, {
        always_review: !m.always_review,
        clear_default_group: false,
      }),
    onSuccess: async () => {
      await qc.invalidateQueries();
      showToast("Review preference updated");
    },
    onError: (error) => showToast(error.message, "bad"),
  });
  const merchants = merchantsQuery.data ?? [];
  const needle = search.trim().toLocaleLowerCase();
  const visibleMerchants = needle
    ? merchants.filter((merchant) =>
        [merchant.canonical_name, ...merchant.aliases].some((name) =>
          name.toLocaleLowerCase().includes(needle),
        ),
      )
    : merchants;
  const groups = (sectionsQuery.data ?? []).flatMap((s) => s.groups);
  const tags = tagsQuery.data ?? [];

  const active =
    tab === "merchants" ? merchantsQuery : tab === "groups" ? sectionsQuery : tagsQuery;
  const source = merchants.find((m) => m.id === Number(mergeSrc));
  const target = merchants.find((m) => m.id === Number(mergeTgt));
  return (
    <div className="stack-md">
      <div className="row-flex" style={{ justifyContent: "space-between" }}>
        <nav className="tab-strip" aria-label="Directory">
          {(["merchants", "groups", "tags"] as const).map((key, i) => {
            const state = [merchantsQuery, sectionsQuery, tagsQuery][i];
            return (
              <button
                key={key}
                type="button"
                className={"tab-btn" + (tab === key ? " active" : "")}
                aria-pressed={tab === key}
                onClick={() => setParams({ tab: key })}
              >
                {key.charAt(0).toUpperCase() + key.slice(1)}
                {state?.isSuccess && <> ({[merchants, groups, tags][i]?.length})</>}
              </button>
            );
          })}
        </nav>
        {tab === "merchants" && merchants.length > 0 && (
          <input
            type="search"
            className="input"
            aria-label="Find a merchant or alias"
            placeholder="Find a merchant or alias"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        )}
        {tab === "groups" && <Link to="/template?tab=categories">Manage categories</Link>}
      </div>
      {active.isLoading ? (
        <div role="status">Loading {tab}…</div>
      ) : active.error ? (
        <div className="banner banner-bad status-bad" role="alert">
          {active.error.message}
          <button
            className="btn"
            disabled={active.isFetching}
            onClick={() => void active.refetch()}
          >
            Retry
          </button>
        </div>
      ) : (
        <>
          {tab === "merchants" && (
            <div className="stack-md">
              {merchants.length > 1 && (
                <details className="card">
                  <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                    Merge duplicate merchants
                  </summary>
                  <div className="row-flex" style={{ marginTop: 12 }}>
                    <select
                      className="select"
                      aria-label="Merchant to merge"
                      value={mergeSrc}
                      onChange={(e) => setMergeSrc(e.target.value)}
                    >
                      <option value="">Merchant to merge…</option>
                      {merchants.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.canonical_name}
                        </option>
                      ))}
                    </select>
                    <span>→</span>
                    <select
                      className="select"
                      aria-label="Merchant to keep"
                      value={mergeTgt}
                      onChange={(e) => setMergeTgt(e.target.value)}
                    >
                      <option value="">Merchant to keep…</option>
                      {merchants.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.canonical_name}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={
                        !mergeSrc || !mergeTgt || mergeSrc === mergeTgt || mergeMut.isPending
                      }
                      onClick={() => {
                        mergeMut.reset();
                        setConfirm(true);
                      }}
                    >
                      Review merge
                    </button>
                  </div>
                </details>
              )}
              {confirm && source && target && (
                <Modal
                  title="Merge merchants?"
                  ariaLabel="Merge merchants"
                  onClose={() => setConfirm(false)}
                >
                  <p>
                    Move {source.txn_count} transaction lines, bill matches and aliases from{" "}
                    <strong>{source.canonical_name}</strong> to{" "}
                    <strong>{target.canonical_name}</strong>.
                  </p>
                  <p className="muted">
                    The original merchant will be removed. You cannot undo a merge from this page.
                  </p>
                  {mergeMut.error && (
                    <div role="alert" className="status-bad">
                      {mergeMut.error.message}
                    </div>
                  )}
                  <div className="row-flex" style={{ justifyContent: "flex-end" }}>
                    <button
                      className="btn"
                      disabled={mergeMut.isPending}
                      onClick={() => setConfirm(false)}
                    >
                      Cancel
                    </button>
                    <button
                      className="btn btn-primary"
                      disabled={mergeMut.isPending}
                      onClick={() => mergeMut.mutate()}
                    >
                      Merge merchants
                    </button>
                  </div>
                </Modal>
              )}

              <div className="card">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Merchant</th>
                      <th>Default group</th>
                      <th>Review mode</th>
                      <th className="text-right">Lines</th>
                      <th className="text-right">All-time spending</th>
                    </tr>
                  </thead>
                  <tbody>
                    {merchants.length === 0 && (
                      <tr>
                        <td colSpan={5} className="muted">
                          No merchants yet. Import a statement or add a transaction with a merchant.
                        </td>
                      </tr>
                    )}
                    {merchants.length > 0 && !visibleMerchants.length && (
                      <tr>
                        <td colSpan={5} className="muted">
                          No merchants match this search.{" "}
                          <button className="btn btn-sm" onClick={() => setSearch("")}>
                            Clear search
                          </button>
                        </td>
                      </tr>
                    )}
                    {visibleMerchants.map((m) => (
                      <tr key={m.id}>
                        <td style={{ fontWeight: 600 }}>
                          <Link to={`/merchants/${m.id}`}>{m.canonical_name}</Link>
                        </td>
                        <td>{m.default_group_name ?? "—"}</td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            aria-pressed={m.always_review}
                            aria-label={"Always review " + m.canonical_name}
                            disabled={review.isPending}
                            onClick={() => review.mutate(m)}
                          >
                            {m.always_review ? "Always review" : "Auto"}
                          </button>
                        </td>
                        <td className="mono text-right">{m.txn_count}</td>
                        <td className="mono text-right">{formatCents(m.all_time_spent_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === "groups" && (
            <div className="card">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Section</th>
                    <th>Group</th>
                    <th className="text-right">Default monthly limit</th>
                  </tr>
                </thead>
                <tbody>
                  {!groups.length && (
                    <tr>
                      <td colSpan={3} className="muted">
                        No categories yet. Add a group in Budget &amp; bills.
                      </td>
                    </tr>
                  )}
                  {groups.map((g) => (
                    <tr key={g.id}>
                      <td className="muted">{g.section_name}</td>
                      <td style={{ fontWeight: 600 }}>
                        <Link to={`/groups/${g.id}`}>{g.name}</Link>
                      </td>
                      <td className="mono text-right">
                        {g.monthly_cap_cents !== null ? formatCents(g.monthly_cap_cents) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === "tags" && (
            <div className="card row-flex">
              {tags.length === 0 ? (
                <span className="muted">
                  No tags yet. Add tags from Needs review or Transactions.
                </span>
              ) : (
                tags.map((t) => (
                  <Link
                    key={t.id}
                    to={`/tags/${t.id}`}
                    className="badge-tag"
                    style={{ fontSize: 13, padding: "6px 12px" }}
                  >
                    #{t.name}
                  </Link>
                ))
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

export function EntityDetailPage({ entityType }: { entityType: "merchant" | "group" | "tag" }) {
  const { id } = useParams();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const entityId = Number(id);
  const [editTarget, setEditTarget] = useState<TransactionLineOut | null>(null);

  const query = useQuery({
    queryKey: ["entity-analytics", entityType, entityId],
    queryFn: () => api.getEntityAnalytics(entityType, entityId),
    enabled: Number.isFinite(entityId),
  });
  const sectionsQuery = useQuery({ queryKey: ["sections"], queryFn: () => api.getSections() });

  if (query.isLoading)
    return (
      <div className="card muted" role="status">
        Loading analytics…
      </div>
    );
  if (query.error || !query.data) {
    return (
      <div className="banner banner-bad status-bad" role="alert">
        Failed to load analytics: {query.error instanceof Error ? query.error.message : "Not found"}
        <button className="btn" disabled={query.isFetching} onClick={() => void query.refetch()}>
          Retry
        </button>
      </div>
    );
  }

  const d = query.data;
  const transactions = "/transactions?" + entityType + "_id=" + String(entityId);
  const openMonth = (month: string) => navigate(transactions + "&month=" + month);
  const count = new Set(d.lines.map((line) => line.transaction_id)).size;
  let spending = 0;
  let income = 0;
  let spendLines = 0;
  for (const line of d.lines) {
    if (line.kind === "income") income += line.amount_cents;
    else if (["expense", "refund", "reimbursement"].includes(line.kind)) {
      spendLines += 1;
      spending -= line.amount_cents;
    }
  }
  return (
    <div className="stack-md">
      <div className="card-header" style={{ marginBottom: 0 }}>
        <div>
          <h2 className="page-title">{d.entity_type === "tag" ? `#${d.name}` : d.name}</h2>
          {d.monthly_cap_cents != null && (
            <Link to="/template?tab=budget">
              Default monthly limit {formatCents(d.monthly_cap_cents)}
            </Link>
          )}
        </div>
        <Link to={"/entities?tab=" + entityType + "s"} className="btn btn-sm">
          Back to {entityType}s
        </Link>
      </div>

      <div className="kpi-strip">
        <div className="kpi-cell">
          <div className="kpi-label">All-time spending</div>
          <div className="kpi-val">{formatCents(spending)}</div>
          {spendLines > 0 && (
            <div className="kpi-sub">
              {formatCents(Math.round(spending / spendLines))} per spending line
            </div>
          )}
        </div>
        <div className="kpi-cell">
          <div className="kpi-label">All-time income</div>
          <div className="kpi-val">{formatCents(income)}</div>
        </div>
        <div className="kpi-cell">
          <div className="kpi-label">Transactions</div>
          <div className="kpi-val">{count}</div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Monthly activity</h2>
          <Link to={transactions}>View in Transactions</Link>
        </div>
        {d.monthly_bars.length ? (
          <>
            <div className="muted">
              Includes spending after refunds and paybacks, plus income. Select a month to view the
              transactions.
            </div>
            <EntityMonthlyBarChart bars={d.monthly_bars} onMonth={openMonth} />
            <details>
              <summary style={{ cursor: "pointer" }}>Monthly totals</summary>
              {[...d.monthly_bars].reverse().map((m) => (
                <div key={m.month} className="kv-row">
                  <Link to={transactions + "&month=" + m.month}>{formatMonthLong(m.month)}</Link>
                  <span className="num">{formatCents(m.amount_cents)}</span>
                </div>
              ))}
            </details>
          </>
        ) : (
          <div className="muted">No income or spending recorded yet.</div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Transaction lines ({d.lines.length})</h2>
          {sectionsQuery.error && (
            <div className="row-flex" role="alert">
              Could not load categories.{" "}
              <button className="btn" onClick={() => void sectionsQuery.refetch()}>
                Retry
              </button>
            </div>
          )}
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Account</th>
                <th>Description / Note</th>
                <th>Group</th>
                <th className="text-right">Amount</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {!d.lines.length && (
                <tr>
                  <td colSpan={6} className="muted">
                    No transactions for this {entityType} yet.
                  </td>
                </tr>
              )}
              {d.lines.map((ln) => (
                <tr key={ln.line_id}>
                  <td className="mono">{ln.txn_date}</td>
                  <td>{ln.account_name}</td>
                  <td>
                    <div>{ln.raw_description}</div>
                    {ln.note && <div className="note-preview">Note: {ln.note}</div>}
                    <div className="row-flex" style={{ gap: 4, marginTop: 2 }}>
                      {ln.tags.map((t) => (
                        <Link key={t.id} to={`/tags/${t.id}`} className="badge-tag">
                          #{t.name}
                        </Link>
                      ))}
                      {ln.lent_remaining_cents > 0 && ln.lent_to && (
                        <span className="badge-lent">
                          Owed {formatCents(ln.lent_remaining_cents)} · {ln.lent_to}
                        </span>
                      )}
                    </div>
                  </td>
                  <td>
                    {ln.section_name} &gt; {ln.group_name}
                  </td>
                  <td className="mono text-right">{formatCents(ln.amount_cents)}</td>
                  <td className="text-right">
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      disabled={!sectionsQuery.data || !!sectionsQuery.error}
                      aria-label={(ln.is_split ? "Edit split for " : "Edit ") + ln.raw_description}
                      onClick={() => setEditTarget(ln)}
                    >
                      <Pencil size={13} /> {ln.is_split ? "Edit split" : "Edit"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {editTarget?.is_split ? (
        <SplitModal
          line={editTarget}
          sections={sectionsQuery.data ?? []}
          onSaved={() => void qc.invalidateQueries()}
          onClose={() => setEditTarget(null)}
        />
      ) : (
        editTarget && (
          <TransactionEditModal
            line={editTarget}
            sections={sectionsQuery.data ?? []}
            onClose={() => setEditTarget(null)}
          />
        )
      )}
    </div>
  );
}

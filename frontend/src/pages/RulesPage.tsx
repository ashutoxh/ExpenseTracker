import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play, Trash2 } from "lucide-react";
import { api, type RuleDryRunOut, type RuleOut, type Schema } from "../api/client";
import { useToast } from "../components/ToastProvider";
import { formatCents, parseDollarInputToCents } from "../utils/format";
import "../styles/workflows.css";

function Preview({ result }: { result: RuleDryRunOut }) {
  return (
    <div className="rule-preview stack-sm">
      <div role="status">
        <strong>{result.total_matches}</strong> matching{" "}
        {result.total_matches === 1 ? "transaction" : "transactions"} ·{" "}
        <strong>{result.would_update_count}</strong> will change
      </div>
      <span className="muted">
        Manually set fields are preserved. Split transactions and pending matches are skipped.
      </span>
      <ul>
        {result.matches.slice(0, 8).map((m) => (
          <li className="row-flex" key={m.transaction_id}>
            <span>
              {m.txn_date} · {m.raw_description}
            </span>
            <span>
              {m.current_group_name} · {formatCents(m.amount_cents)}
            </span>
            <span className={m.would_update ? "status-good" : "muted"}>
              {m.would_update ? "Will change" : "Unchanged"}
              {m.manual_locked ? " · manual choice" : ""}
            </span>
          </li>
        ))}
      </ul>
      {result.total_matches > 8 && (
        <span className="muted">Showing the 8 most recent matches.</span>
      )}
    </div>
  );
}

const empty = {
  name: "",
  priority: "100",
  merchant: "",
  text: "",
  account: "",
  direction: "",
  min: "",
  max: "",
  group: "",
  kind: "",
};
export function RulesPage() {
  const qc = useQueryClient();
  const { showToast } = useToast();
  const rules = useQuery({ queryKey: ["rules"], queryFn: () => api.getRules() });
  const sections = useQuery({ queryKey: ["sections"], queryFn: () => api.getSections() });
  const merchants = useQuery({ queryKey: ["merchants"], queryFn: () => api.getMerchants() });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.getAccounts() });
  const [draft, setDraft] = useState(empty);
  const [confirm, setConfirm] = useState<number | null>(null);
  const groups = sections.data?.flatMap((s) => s.groups) ?? [];
  const min = parseDollarInputToCents(draft.min);
  const max = parseDollarInputToCents(draft.max);
  const invalid =
    (draft.min.trim() && (min === null || min < 0)) ||
    (draft.max.trim() && (max === null || max < (min ?? 0)));
  const conditions: Schema["RuleConditions"] = {
    merchant_id: Number(draft.merchant) || null,
    account_id: Number(draft.account) || null,
    description_contains: draft.text.trim() || null,
    direction: (draft.direction || null) as Schema["RuleConditions"]["direction"],
    amount_min_cents: min,
    amount_max_cents: max,
  };
  const actions: Schema["RuleActions"] = {
    group_id: Number(draft.group) || null,
    kind: (draft.kind || null) as Schema["RuleActions"]["kind"],
    tag_ids: [],
  };
  const preview = useMutation({
    mutationFn: (rule?: RuleOut) =>
      api.dryRunRule(rule?.conditions ?? conditions, rule?.actions ?? actions),
  });
  const refresh = async () => {
    preview.reset();
    setConfirm(null);
    await qc.invalidateQueries();
  };
  const save = useMutation({
    mutationFn: (apply: boolean) =>
      api.createRule({
        name: draft.name.trim(),
        priority: Number(draft.priority),
        is_enabled: true,
        conditions,
        actions,
        apply_now: apply,
      }),
    onSuccess: async () => {
      setDraft(empty);
      await refresh();
      showToast("Rule saved");
    },
  });
  const existing = useMutation({
    mutationFn: async ({
      rule,
      operation,
    }: {
      rule: RuleOut;
      operation: "delete" | "toggle" | "apply";
    }) => {
      if (operation === "delete") {
        await api.deleteRule(rule.id);
        return "Rule deleted";
      }
      if (operation === "toggle") {
        await api.updateRule(rule.id, { is_enabled: !rule.is_enabled });
        return rule.is_enabled ? "Rule paused" : "Rule enabled";
      }
      const outcome = await api.applyRule(rule.id);
      return `Changed ${outcome.updated_count} transactions`;
    },
    onSuccess: async (message) => {
      await refresh();
      showToast(message);
    },
  });
  function field(key: keyof typeof draft) {
    return {
      value: draft[key],
      onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
        setDraft({ ...draft, [key]: e.target.value });
        preview.reset();
        save.reset();
      },
    };
  }
  const ready = preview.data && !preview.variables;
  const busy = preview.isPending || save.isPending || existing.isPending;
  const canSave =
    ready &&
    !busy &&
    draft.name.trim() &&
    draft.priority &&
    Number.isInteger(Number(draft.priority));
  const failed = [rules, sections, accounts, merchants].find((q) => q.error);
  if (failed)
    return (
      <div className="banner banner-bad" role="alert">
        {failed.error?.message}
        <button className="btn btn-sm" onClick={() => void failed.refetch()}>
          Retry
        </button>
      </div>
    );
  if (!rules.data || !sections.data || !accounts.data || !merchants.data)
    return <div role="status">Loading rules…</div>;
  function describe(rule: RuleOut) {
    const c = rule.conditions;
    return (
      [
        c.merchant_id &&
          (merchants.data?.find((m) => m.id === c.merchant_id)?.canonical_name ??
            "Archived merchant"),
        c.account_id &&
          (accounts.data?.find((a) => a.id === c.account_id)?.name ?? "Archived account"),
        c.description_contains && "Contains “" + c.description_contains + "”",
        c.direction === "inflow" ? "Money in" : c.direction === "outflow" ? "Money out" : null,
        c.amount_min_cents != null && "From " + formatCents(c.amount_min_cents),
        c.amount_max_cents != null && "Up to " + formatCents(c.amount_max_cents),
      ]
        .filter(Boolean)
        .join(" · ") || "All transactions"
    );
  }
  function changes(rule: RuleOut) {
    const a = rule.actions;
    return (
      [
        a.group_id && (groups.find((g) => g.id === a.group_id)?.name ?? "Archived group"),
        a.kind,
        a.merchant_id && merchants.data?.find((m) => m.id === a.merchant_id)?.canonical_name,
        a.tag_ids?.length ? `${a.tag_ids.length} tag(s)` : null,
      ]
        .filter(Boolean)
        .join(" · ") || "No changes"
    );
  }
  const error = save.error || existing.error || preview.error;
  return (
    <div className="stack-md ledger-page">
      <div className="card stack-md">
        <h2 className="card-title">Create a rule</h2>
        <fieldset className="rule-grid" disabled={save.isPending}>
          <label>
            Rule name
            <input className="input" placeholder="Rule name" {...field("name")} />
          </label>
          <label>
            Priority · lowest first
            <input type="number" className="input" {...field("priority")} />
          </label>
        </fieldset>
        <fieldset className="rule-grid rule-match" disabled={save.isPending}>
          <legend>Match transactions</legend>
          <label>
            Merchant
            <select className="select" {...field("merchant")}>
              <option value="">Any merchant</option>
              {merchants.data.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.canonical_name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Description contains
            <input className="input" placeholder="Text to match" {...field("text")} />
          </label>
          <label>
            Account
            <select className="select" {...field("account")}>
              <option value="">Any account</option>
              {accounts.data.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Direction
            <select className="select" {...field("direction")}>
              <option value="">In or out</option>
              <option value="outflow">Money out</option>
              <option value="inflow">Money in</option>
            </select>
          </label>
          <label>
            Minimum ($)
            <input className="input" inputMode="decimal" placeholder="Min $" {...field("min")} />
          </label>
          <label>
            Maximum ($)
            <input className="input" inputMode="decimal" placeholder="Max $" {...field("max")} />
          </label>
        </fieldset>
        {invalid && (
          <div className="status-bad" role="alert">
            Enter a valid, nonnegative amount range.
          </div>
        )}
        <fieldset className="rule-grid" disabled={save.isPending}>
          <legend>Apply changes</legend>
          <label>
            Assign group
            <select className="select" {...field("group")}>
              <option value="">Keep group</option>
              {groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.section_name} › {g.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Kind
            <select className="select" {...field("kind")}>
              <option value="">Keep kind</option>
              <option value="expense">Expense</option>
              <option value="income">Income</option>
              <option value="transfer">Transfer</option>
              <option value="refund">Refund</option>
              <option value="reimbursement">Reimbursement</option>
            </select>
          </label>
        </fieldset>
        {ready && <Preview result={preview.data} />}
        {!Object.values(conditions).some((v) => v !== null) && (draft.group || draft.kind) && (
          <div className="status-warn">This rule matches every transaction.</div>
        )}
        <div className="row-flex">
          <button
            className="btn btn-sm"
            disabled={busy || Boolean(invalid) || (!draft.kind && !draft.group)}
            onClick={() => preview.mutate(undefined)}
          >
            <Play size={14} /> Dry Run
          </button>
          <button
            className="btn btn-sm btn-primary"
            disabled={!canSave}
            onClick={() => save.mutate(true)}
          >
            Save &amp; Apply Rule
          </button>
          <button className="btn btn-sm" disabled={!canSave} onClick={() => save.mutate(false)}>
            Save for future imports
          </button>
          {!ready && <span className="muted">Choose a change and preview it before saving.</span>}
        </div>
        {error && (
          <span className="status-bad" role="alert">
            {error.message}
          </span>
        )}
      </div>
      <div className="card stack-md">
        <h2 className="card-title">Configured rules</h2>
        {rules.data.length === 0 ? (
          <span className="muted">
            Create a rule above or apply a group to similar transactions during review.
          </span>
        ) : (
          <div className="ledger-table">
            <div className="table-wrap">
              <table className="data-table rules-table">
                <thead>
                  <tr>
                    <th>Priority</th>
                    <th>Name</th>
                    <th>Match</th>
                    <th>Changes</th>
                    <th>Hits</th>
                    <th>Enabled</th>
                    <th aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {rules.data.map((r) => (
                    <tr key={r.id}>
                      <td data-label="Priority">{r.priority}</td>
                      <td>
                        <strong>{r.name}</strong>
                      </td>
                      <td data-label="Match">{describe(r)}</td>
                      <td data-label="Changes">{changes(r)}</td>
                      <td data-label="Hits">{r.hit_count}</td>
                      <td>
                        <button
                          className="btn btn-sm"
                          disabled={busy}
                          aria-pressed={r.is_enabled}
                          aria-label={"Enable " + r.name}
                          onClick={() => existing.mutate({ rule: r, operation: "toggle" })}
                        >
                          {r.is_enabled ? "On" : "Off"}
                        </button>
                      </td>
                      <td>
                        <div className="row-flex">
                          {confirm === r.id ? (
                            <>
                              <button
                                className="btn btn-sm btn-danger-outline"
                                disabled={busy}
                                onClick={() => existing.mutate({ rule: r, operation: "delete" })}
                              >
                                Confirm delete
                              </button>
                              <button className="btn btn-sm" onClick={() => setConfirm(null)}>
                                Cancel
                              </button>
                            </>
                          ) : (
                            <>
                              <button
                                className="btn btn-sm"
                                disabled={busy}
                                onClick={() => preview.mutate(r)}
                              >
                                Preview
                              </button>
                              <button
                                className="btn btn-sm btn-ghost"
                                disabled={busy}
                                aria-label={"Delete rule " + r.name}
                                onClick={() => setConfirm(r.id)}
                              >
                                <Trash2 size={15} />
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
        {preview.data && preview.variables && (
          <div className="stack-sm">
            <strong>{preview.variables.name}</strong>
            <Preview result={preview.data} />
            <div className="row-flex">
              <button
                className="btn btn-primary btn-sm"
                disabled={busy || !preview.data.would_update_count}
                onClick={() =>
                  preview.variables &&
                  existing.mutate({ rule: preview.variables, operation: "apply" })
                }
              >
                Run now
              </button>
              <button className="btn btn-sm" onClick={() => preview.reset()}>
                Cancel
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

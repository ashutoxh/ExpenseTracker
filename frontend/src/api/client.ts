import type { components } from "./schema";

export type Schema = components["schemas"];
export type AccountOut = Schema["AccountOut"];
export type SectionOut = Schema["SectionOut"];
export type GroupOut = Schema["GroupOut"];
export type MerchantOut = Schema["MerchantOut"];
export type TagOut = Schema["TagOut"];
export type TransactionLineOut = Schema["TransactionLineOut"];
export type ImportPreviewResponse = Schema["ImportPreviewResponse"];
export type ImportCommitResponse = Schema["ImportCommitResponse"];
export type ImportBatchOut = Schema["ImportBatchOut"];
export type DashboardSummaryOut = Schema["DashboardSummaryOut"];
export type TemplateChecklistRowOut = Schema["TemplateChecklistRowOut"];
export type MonthGoalOut = Schema["MonthGoalOut"];
export type RuleOut = Schema["RuleOut"];
export type RuleDryRunOut = Schema["RuleDryRunOut"];
export type EntityAnalyticsOut = Schema["EntityAnalyticsOut"];
export type RadarCandidateOut = Schema["RadarCandidateOut"];
export type BackupOut = Schema["BackupOut"];
export type SimilarPreviewOut = Schema["SimilarPreviewOut"];
export type DailyPacePoint = Schema["DailyPacePoint"];
export type EntityMonthlyBar = Schema["EntityMonthlyBar"];
export type YearlyAnalyticsOut = Schema["YearlyAnalyticsOut"];
export type YearlyMonthRowOut = Schema["YearlyMonthRowOut"];
export type EndedTemplateItemOut = Schema["EndedTemplateItemOut"];
export type PaybackResultOut = Schema["PaybackResultOut"];

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = (await res.json()) as { detail?: string | Array<{ msg: string }> };
      if (typeof body.detail === "string") detail = body.detail;
      else if (Array.isArray(body.detail)) detail = body.detail.map((e) => e.msg).join(". ");
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

function jsonMutate<T>(
  url: string,
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  body?: unknown,
): Promise<T> {
  return requestJson<T>(url, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
}

export const api = {
  health: () => requestJson<{ status: string; version?: string }>("/api/health"),
  portfolio: (asOf: string) => requestJson<Schema["PortfolioOut"]>(`/api/portfolio?as_of=${asOf}`),
  createAccount: (data: Schema["AccountCreate"]) =>
    jsonMutate<{ id: number }>("/api/accounts", "POST", data),
  editAccount: (id: number, data: Schema["AccountEdit"]) =>
    jsonMutate<{ id: number }>(`/api/accounts/${id}`, "PUT", data),
  createHolding: (data: Schema["HoldingCreate"]) =>
    jsonMutate<{ id: number }>("/api/holdings", "POST", data),
  recordValue: (id: number, data: Schema["ValuationIn"]) =>
    jsonMutate<{ id: number }>(`/api/holdings/${id}/values`, "PUT", data),

  getDashboard: (month: string) =>
    requestJson<DashboardSummaryOut>(`/api/dashboard?month=${encodeURIComponent(month)}`),

  getAccounts: () => requestJson<AccountOut[]>("/api/accounts"),
  getSections: (includeArchived = false) =>
    requestJson<SectionOut[]>(`/api/sections${includeArchived ? "?include_archived=true" : ""}`),
  createSection: (payload: Schema["SectionCreate"]) =>
    jsonMutate<SectionOut>("/api/sections", "POST", payload),
  updateSection: (id: number, payload: Schema["SectionUpdate"]) =>
    jsonMutate<SectionOut>(`/api/sections/${id}`, "PATCH", payload),
  archiveSection: (id: number, fromMonth?: string) =>
    jsonMutate<{ status: string }>(
      `/api/sections/${id}${fromMonth ? `?from_month=${encodeURIComponent(fromMonth)}` : ""}`,
      "DELETE",
    ),
  restoreSection: (id: number) => jsonMutate<SectionOut>(`/api/sections/${id}/restore`, "POST"),

  createGroup: (payload: Schema["GroupCreate"]) =>
    jsonMutate<GroupOut>("/api/groups", "POST", payload),
  updateGroup: (id: number, payload: Schema["GroupUpdate"]) =>
    jsonMutate<GroupOut>(`/api/groups/${id}`, "PATCH", payload),
  archiveGroup: (id: number, fromMonth?: string) =>
    jsonMutate<{ status: string }>(
      `/api/groups/${id}${fromMonth ? `?from_month=${encodeURIComponent(fromMonth)}` : ""}`,
      "DELETE",
    ),
  restoreGroup: (id: number) => jsonMutate<GroupOut>(`/api/groups/${id}/restore`, "POST"),

  getMerchants: () => requestJson<MerchantOut[]>("/api/merchants"),
  updateMerchant: (id: number, payload: Schema["MerchantUpdate"]) =>
    jsonMutate<MerchantOut>(`/api/merchants/${id}`, "PATCH", payload),
  mergeMerchants: (payload: Schema["MerchantMergeRequest"]) =>
    jsonMutate<{ status: string }>("/api/merchants/merge", "POST", payload),

  getTags: () => requestJson<TagOut[]>("/api/tags"),

  previewImport: (file: File, accountId?: number) => {
    const form = new FormData();
    form.append("file", file);
    if (accountId !== undefined) form.append("account_id", String(accountId));
    return requestJson<ImportPreviewResponse>("/api/imports/preview", {
      method: "POST",
      body: form,
    });
  },
  commitImport: (previewToken: string) =>
    jsonMutate<ImportCommitResponse>("/api/imports/commit", "POST", {
      preview_token: previewToken,
    }),
  getImports: () => requestJson<ImportBatchOut[]>("/api/imports"),
  undoImport: (batchId: number) =>
    jsonMutate<ImportBatchOut>(`/api/imports/${batchId}/undo`, "POST"),

  getInboxCount: () => requestJson<number>("/api/inbox/count"),
  getInbox: (params?: { import_batch_id?: number; month?: string }) => {
    const sp = new URLSearchParams();
    if (params?.import_batch_id !== undefined)
      sp.set("import_batch_id", String(params.import_batch_id));
    if (params?.month) sp.set("month", params.month);
    const qs = sp.toString();
    return requestJson<TransactionLineOut[]>(`/api/inbox${qs ? `?${qs}` : ""}`);
  },

  getTransactions: (params: Record<string, string | number | undefined>) => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== "") sp.set(k, String(v));
    }
    const qs = sp.toString();
    return requestJson<TransactionLineOut[]>(`/api/transactions${qs ? `?${qs}` : ""}`);
  },
  getSimilarPreview: (txnId: number) =>
    requestJson<SimilarPreviewOut>(`/api/transactions/${txnId}/similar-preview`),
  createManualTransaction: (payload: Schema["ManualTransactionCreateIn"]) =>
    jsonMutate<TransactionLineOut>("/api/transactions", "POST", payload),
  updateTransaction: (txnId: number, payload: Partial<Schema["TransactionUpdateIn"]>) =>
    jsonMutate<TransactionLineOut>(`/api/transactions/${txnId}`, "PATCH", payload),
  deleteManualTransaction: (txnId: number) =>
    jsonMutate<{ status: string }>(`/api/transactions/${txnId}`, "DELETE"),
  recordPayback: (txnId: number, payload: Schema["RecordPaybackIn"]) =>
    jsonMutate<PaybackResultOut>(`/api/transactions/${txnId}/payback`, "POST", payload),
  replaceSplits: (txnId: number, payload: Schema["SplitReplaceIn"]) =>
    jsonMutate<TransactionLineOut[]>(`/api/transactions/${txnId}/splits`, "PUT", payload),
  bulkUpdateTransactions: (payload: Schema["BulkUpdateIn"]) =>
    jsonMutate<{ updated_count: number }>("/api/transactions/bulk", "POST", payload),
  resolveDuplicate: (txnId: number, action: "keep_both" | "discard_incoming") =>
    jsonMutate<{ status: string }>(`/api/transactions/${txnId}/resolve-duplicate`, "POST", {
      action,
    }),
  resolveTemplateMerge: (linkId: number, action: "merge_into_import" | "keep_separate") =>
    jsonMutate<{ status: string }>("/api/transactions/resolve-template-merge", "POST", {
      link_id: linkId,
      action,
    }),

  getTemplateChecklist: (month: string) =>
    requestJson<TemplateChecklistRowOut[]>(
      `/api/template/checklist?month=${encodeURIComponent(month)}`,
    ),
  getEndedTemplateItems: (month: string) =>
    requestJson<EndedTemplateItemOut[]>(
      `/api/template/items/ended?month=${encodeURIComponent(month)}`,
    ),
  createTemplateItem: (payload: Schema["TemplateItemCreateIn"]) =>
    jsonMutate<{ id: number }>("/api/template/items", "POST", payload),
  updateTemplateItem: (itemId: number, payload: Partial<Schema["TemplateItemUpdateIn"]>) =>
    jsonMutate<{ status: string; id: number }>(`/api/template/items/${itemId}`, "PATCH", payload),
  deleteTemplateItem: (itemId: number, fromMonth?: string) =>
    jsonMutate<{ status: string }>(
      `/api/template/items/${itemId}${fromMonth ? `?from_month=${encodeURIComponent(fromMonth)}` : ""}`,
      "DELETE",
    ),
  resumeTemplateItem: (itemId: number, fromMonth: string) =>
    jsonMutate<{ id: number }>(
      `/api/template/items/${itemId}/resume?from_month=${encodeURIComponent(fromMonth)}`,
      "POST",
    ),
  markTemplatePaid: (itemId: number, payload: Schema["MarkTemplatePaidIn"]) =>
    jsonMutate<{ transaction_id: number }>(
      `/api/template/items/${itemId}/mark-paid`,
      "POST",
      payload,
    ),
  skipTemplateItem: (itemId: number, month: string, skip: boolean, occurrence?: string) =>
    jsonMutate<{ status: string }>(
      `/api/template/items/${itemId}/skip?month=${encodeURIComponent(month)}&skip=${String(skip)}${occurrence ? `&occurrence_date=${encodeURIComponent(occurrence)}` : ""}`,
      "POST",
    ),

  setBudgetCap: (month: string, kind: "group" | "section", id: number, cap: number | null) =>
    jsonMutate<{ status: string }>(`/api/budgets/${month}/${kind}/${id}`, "PUT", {
      cap_cents: cap,
    }),
  resetBudgetCap: (month: string, kind: "group" | "section", id: number) =>
    jsonMutate<{ status: string }>(`/api/budgets/${month}/${kind}/${id}`, "DELETE"),
  changeMonthBudget: (month: string, action: "copy-previous" | "reset") =>
    jsonMutate<{ status: string }>(`/api/budgets/${month}/${action}`, "POST"),
  resetGoal: (month: string) => jsonMutate<MonthGoalOut>(`/api/goals/${month}`, "DELETE"),
  getGoal: (month: string) =>
    requestJson<MonthGoalOut>(`/api/goals?month=${encodeURIComponent(month)}`),
  putGoal: (payload: Schema["MonthGoalIn"]) =>
    jsonMutate<MonthGoalOut>("/api/goals", "PUT", payload),

  getRules: () => requestJson<RuleOut[]>("/api/rules"),
  dryRunRule: (conditions: Schema["RuleConditions"], actions: Schema["RuleActions"]) =>
    jsonMutate<RuleDryRunOut>("/api/rules/dry-run", "POST", { ...conditions, actions }),
  createRule: (payload: Schema["RuleCreateIn"]) =>
    jsonMutate<RuleOut>("/api/rules", "POST", payload),
  updateRule: (ruleId: number, payload: Schema["RuleUpdateIn"]) =>
    jsonMutate<RuleOut>(`/api/rules/${ruleId}`, "PATCH", payload),
  applyRule: (ruleId: number) =>
    jsonMutate<{ updated_count: number }>(`/api/rules/${ruleId}/apply`, "POST"),
  deleteRule: (ruleId: number) => jsonMutate<{ status: string }>(`/api/rules/${ruleId}`, "DELETE"),

  getYearlyAnalytics: (year: number) =>
    requestJson<YearlyAnalyticsOut>(`/api/analytics/yearly?year=${year}`),
  getEntityAnalytics: (entityType: "merchant" | "group" | "tag", id: number) =>
    requestJson<EntityAnalyticsOut>(`/api/analytics/${entityType}/${id}`),

  getRadar: () => requestJson<RadarCandidateOut[]>("/api/radar"),
  dismissRadar: (merchantId: number, cadence: "weekly" | "monthly" | "yearly") =>
    jsonMutate<{ status: string }>(
      `/api/radar/dismiss?merchant_id=${merchantId}&cadence=${cadence}`,
      "POST",
    ),

  getBackups: () => requestJson<BackupOut[]>("/api/settings/backups"),
  createBackup: () => jsonMutate<BackupOut>("/api/settings/backups", "POST"),
  restoreBackup: (backupId: string) =>
    jsonMutate<{ status: string }>(
      `/api/settings/backups/restore?backup_id=${encodeURIComponent(backupId)}`,
      "POST",
    ),
};

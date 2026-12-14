import { lazy, Suspense, useState } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes, useSearchParams } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { ToastProvider } from "./components/ToastProvider";
import { HomePage } from "./pages/HomePage";
import { currentMonthIso } from "./utils/format";
import { api } from "./api/client";

const AccountsPage = lazy(() => import("./pages/AccountsPage"));
const NetWorthPage = lazy(() => import("./pages/NetWorthPage"));
const TransactionsPage = lazy(() =>
  import("./pages/TransactionsPage").then((m) => ({ default: m.TransactionsPage })),
);
const InboxPage = lazy(() => import("./pages/InboxPage").then((m) => ({ default: m.InboxPage })));
const ImportsPage = lazy(() =>
  import("./pages/ImportsPage").then((m) => ({ default: m.ImportsPage })),
);
const EntitiesDirectoryPage = lazy(() =>
  import("./pages/EntityDetailPage").then((m) => ({ default: m.EntitiesDirectoryPage })),
);
const EntityDetailPage = lazy(() =>
  import("./pages/EntityDetailPage").then((m) => ({ default: m.EntityDetailPage })),
);
const TemplateGoalsPage = lazy(() =>
  import("./pages/TemplateGoalsPage").then((m) => ({ default: m.TemplateGoalsPage })),
);
const YearlyPage = lazy(() =>
  import("./pages/YearlyPage").then((m) => ({ default: m.YearlyPage })),
);
const RulesPage = lazy(() => import("./pages/RulesPage").then((m) => ({ default: m.RulesPage })));
const RadarPage = lazy(() => import("./pages/RadarPage").then((m) => ({ default: m.RadarPage })));
const SettingsPage = lazy(() =>
  import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })),
);

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 10_000, retry: false } },
});

function Workspace() {
  const [params, setParams] = useSearchParams();
  const [lastMonth, setLastMonth] = useState(currentMonthIso);
  // A running local server can serve a rebuilt UI before its Python code has restarted.
  const server = useQuery({ queryKey: ["health"], queryFn: api.health, staleTime: Infinity });
  if (server.isPending)
    return (
      <p className="empty-state" role="status">
        Opening Expense Tracker…
      </p>
    );
  if (server.isError || !server.data.version)
    return (
      <main className="startup card stack-md" role="alert">
        <img src="/favicon.svg" width="40" height="40" alt="" />
        <h1>
          {server.isError
            ? "Can’t reach Expense Tracker"
            : "Restart Expense Tracker to finish updating"}
        </h1>
        <p>
          {server.isError
            ? "Start the local server with "
            : "Stop the old server with Ctrl+C in its terminal. Then run "}
          <code>./run.sh</code> in the project folder and try again.
        </p>
        <button
          className="btn btn-primary"
          disabled={server.isFetching}
          onClick={() => void server.refetch()}
        >
          Try again
        </button>
      </main>
    );
  const selected = params.get("month") ?? "";
  const month = /^(19\d\d|20\d\d|2100)-(0[1-9]|1[012])$/.test(selected) ? selected : lastMonth;
  function changeMonth(next: string) {
    setLastMonth(next);
    const nextParams = new URLSearchParams(params);
    nextParams.set("month", next);
    setParams(nextParams);
  }
  return (
    <AppShell month={month} onChangeMonth={changeMonth}>
      <Suspense
        fallback={
          <div role="status" className="muted">
            Loading…
          </div>
        }
      >
        <Routes>
          <Route path="/" element={<HomePage month={month} />} />
          <Route
            path="/yearly"
            element={<YearlyPage activeMonth={month} onSelectMonth={setLastMonth} />}
          />
          <Route path="/accounts" element={<AccountsPage />} />
          <Route path="/net-worth" element={<NetWorthPage />} />
          <Route path="/inbox" element={<InboxPage />} />
          <Route path="/transactions" element={<TransactionsPage />} />
          <Route path="/entities" element={<EntitiesDirectoryPage />} />
          <Route path="/merchants/:id" element={<EntityDetailPage entityType="merchant" />} />
          <Route path="/groups/:id" element={<EntityDetailPage entityType="group" />} />
          <Route path="/tags/:id" element={<EntityDetailPage entityType="tag" />} />
          <Route path="/template" element={<TemplateGoalsPage month={month} />} />
          <Route path="/rules" element={<RulesPage />} />
          <Route path="/imports" element={<ImportsPage />} />
          <Route path="/radar" element={<RadarPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </AppShell>
  );
}
export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
          <Workspace />
        </BrowserRouter>
      </ToastProvider>
    </QueryClientProvider>
  );
}

import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  BarChart3,
  CalendarDays,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  House,
  TriangleAlert,
  Layers,
  List,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  Settings,
  SlidersHorizontal,
  Sun,
  Tags,
  TrendingUp,
  Upload,
  X,
  type LucideIcon,
} from "lucide-react";
import { NavLink, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { currentMonthIso, shiftMonth } from "../utils/format";
import { applyTheme, getInitialTheme, themeIcon, type ThemeMode } from "../utils/theme";
import { AddTransactionModal } from "./AddTransactionModal";
import { MonthPicker } from "./MonthPicker";

const links: [string, string, LucideIcon][][] = [
  [
    ["/", "Home", House],
    ["/transactions", "Transactions", List],
    ["/inbox", "Needs review", TriangleAlert],
    ["/imports", "Imports", Upload],
  ],
  [
    ["/template", "Budget & bills", CalendarDays],
    ["/yearly", "Yearly overview", BarChart3],
    ["/accounts", "Accounts", Layers],
    ["/net-worth", "Net worth", TrendingUp],
  ],
  [
    ["/radar", "Recurring radar", RefreshCw],
    ["/entities", "Merchants & groups", Tags],
    ["/rules", "Rules", SlidersHorizontal],
  ],
];

export function AppShell({
  month,
  onChangeMonth,
  children,
}: {
  month: string;
  onChangeMonth: (m: string) => void;
  children: React.ReactNode;
}) {
  const [showAdd, setShowAdd] = useState(false);
  const [theme, setTheme] = useState<ThemeMode>(getInitialTheme);
  const [compact, setCompact] = useState(() => {
    try {
      return localStorage.getItem("expense-sidebar") === "compact";
    } catch {
      return false;
    }
  });
  const { pathname, search } = useLocation();
  const menu = useRef<HTMLDialogElement>(null);
  const hasMonth = pathname === "/" || pathname === "/template";
  const accounts = pathname === "/accounts";
  const [narrow, setNarrow] = useState(() => matchMedia("(max-width: 1150px)").matches);
  useEffect(() => {
    const q = matchMedia("(max-width: 1150px)");
    const change = () => setNarrow(q.matches);
    q.addEventListener("change", change);
    return () => q.removeEventListener("change", change);
  }, []);
  useEffect(() => {
    applyTheme(theme);
  }, [theme]);
  useEffect(() => {
    menu.current?.close();
    window.scrollTo(0, 0);
  }, [pathname]);
  const inbox = useQuery({
    queryKey: ["inbox-count"],
    queryFn: api.getInboxCount,
    refetchInterval: 30000,
  });
  const backup = useQuery({
    queryKey: ["backups"],
    queryFn: () => api.getBackups(),
    staleTime: 60_000,
  });
  const last = backup.data?.[0];
  const hasBackup = !!last && !backup.isError;
  const label = backup.isError
    ? "Check backups"
    : backup.isPending
      ? "Checking backups…"
      : last
        ? "Backed up " +
          new Date(last.created_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })
        : "No backup yet";
  const collapsed = compact || narrow;
  function toggle() {
    if (narrow) {
      menu.current?.showModal();
      return;
    }
    setCompact(!compact);
    try {
      localStorage.setItem("expense-sidebar", compact ? "full" : "compact");
    } catch {
      /* session only */
    }
  }
  function sidebar(drawer: boolean) {
    const icons = collapsed && !drawer;
    const collapseName = drawer
      ? "Close navigation"
      : icons
        ? "Expand navigation"
        : "Collapse navigation";
    const Collapse = drawer ? X : icons ? PanelLeftOpen : PanelLeftClose;
    function nav([path, text, Icon]: [string, string, LucideIcon]) {
      const selected = path === "/entities" && /^\/(groups|tags|merchants)\//.test(pathname);
      const to =
        ["/", "/template", "/yearly"].includes(path) && month !== currentMonthIso()
          ? `${path}?month=${month}`
          : path;
      return (
        <NavLink
          key={path}
          to={to}
          end={path === "/"}
          title={icons ? text : undefined}
          aria-label={text}
          onClick={() => menu.current?.close()}
          className={({ isActive }) => "nav-link" + (isActive || selected ? " active" : "")}
        >
          <Icon size={18} strokeWidth={1.8} />
          <span className="nav-label">{text}</span>
          {path === "/inbox" && (
            <span className="inbox-pill" data-testid={drawer ? undefined : "sidebar-inbox-count"}>
              {inbox.isError ? "!" : (inbox.data ?? "…")}
            </span>
          )}
        </NavLink>
      );
    }
    return (
      <div className={`sidebar-body${icons ? " icons-only" : ""}`}>
        <div className="brand">
          <img src={themeIcon(theme)} alt="" width="29" height="29" />
          <span className={drawer ? "drawer-title" : "brand-title"}>Expense Tracker</span>
          <button
            type="button"
            className="plain-button collapse"
            aria-label={collapseName}
            title={collapseName}
            onClick={drawer ? () => menu.current?.close() : toggle}
          >
            <Collapse size={17} />
          </button>
        </div>
        <nav aria-label="Main navigation">
          {links.map((group, i) => (
            <div key={i} className="nav-group">
              {group.map(nav)}
            </div>
          ))}
        </nav>
        <div className="sidebar-footer">
          {nav(["/settings", "Settings", Settings])}
          <div className="theme-switch" role="group" aria-label="Color theme">
            {(["light", "dark"] as const).map((mode) => {
              const Icon = mode === "light" ? Sun : Moon;
              const name = mode === "light" ? "Light" : "Dark";
              return (
                <button
                  key={mode}
                  type="button"
                  aria-pressed={theme === mode}
                  title={name}
                  aria-label={name}
                  data-testid={drawer ? undefined : `theme-${mode}-btn`}
                  className="theme-switch-btn"
                  onClick={() => setTheme(mode)}
                >
                  <Icon size={17} />
                  <span className="nav-label">{name}</span>
                </button>
              );
            })}
          </div>
          <NavLink
            className="backup-status-row"
            title={label}
            aria-label={label}
            to="/settings"
            onClick={() => menu.current?.close()}
          >
            {hasBackup ? (
              <CheckCircle2 size={17} className="status-good" />
            ) : (
              <CircleAlert size={17} className="muted" />
            )}
            <span className="nav-label">{label}</span>
          </NavLink>
        </div>
      </div>
    );
  }
  const current = currentMonthIso();
  return (
    <div className={`app-shell${collapsed ? " compact" : ""}`}>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <aside className="sidebar">{sidebar(false)}</aside>
      <dialog
        aria-label="Navigation"
        ref={menu}
        className="drawer"
        onClick={(e) => {
          if (e.target === menu.current) menu.current.close();
        }}
      >
        {sidebar(true)}
      </dialog>
      <div className="main-area">
        <header className="topbar">
          <button
            type="button"
            aria-label="Open navigation"
            className="icon-nav-btn mobile-menu"
            onClick={() => menu.current?.showModal()}
          >
            <Menu size={21} />
          </button>
          {hasMonth ? (
            <div className="month-nav">
              <button
                type="button"
                className="icon-nav-btn"
                aria-label="Previous month"
                disabled={month <= "1900-01"}
                onClick={() => onChangeMonth(shiftMonth(month, -1))}
              >
                <ChevronLeft size={19} />
              </button>
              <button
                type="button"
                className="icon-nav-btn"
                aria-label="Next month"
                disabled={month >= "2100-12"}
                onClick={() => onChangeMonth(shiftMonth(month, 1))}
              >
                <ChevronRight size={19} />
              </button>
              <h1>
                <MonthPicker month={month} onChangeMonth={onChangeMonth} />
              </h1>
              {month !== current && (
                <button className="plain-button today" onClick={() => onChangeMonth(current)}>
                  Today
                </button>
              )}
            </div>
          ) : (
            <h1>
              {links.flat().find(([to]) => pathname === to)?.[1] ??
                (pathname === "/settings" ? "Settings" : "Details")}
            </h1>
          )}
          <div className="toolbar-actions">
            {accounts ? (
              <NavLink to="/accounts?new=account" className="btn" aria-label="Add account">
                <Plus size={16} />
                <span>Add account</span>
              </NavLink>
            ) : (
              <button
                className="btn"
                type="button"
                aria-label="Add transaction"
                data-testid="topbar-add-txn-btn"
                onClick={() => setShowAdd(true)}
              >
                <Plus size={16} />
                <span>Add transaction</span>
              </button>
            )}
            {pathname !== "/imports" && (
              <NavLink to="/imports" className="btn btn-primary" aria-label="Import statement">
                <Upload size={16} />
                <span>Import statement</span>
              </NavLink>
            )}
          </div>
        </header>
        <main id="main" className="page-content">
          {children}
        </main>
      </div>
      {showAdd && (
        <AddTransactionModal
          defaultMonth={hasMonth || new URLSearchParams(search).has("month") ? month : current}
          onClose={() => setShowAdd(false)}
        />
      )}
    </div>
  );
}

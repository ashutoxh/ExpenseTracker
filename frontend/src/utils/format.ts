export function formatCents(cents: number): string {
  const neg = cents < 0;
  const abs = Math.abs(cents);
  const dollars = Math.floor(abs / 100);
  const rem = abs % 100;
  const formatted = `${dollars.toLocaleString("en-US")}.${String(rem).padStart(2, "0")}`;
  return neg ? `-$${formatted}` : `$${formatted}`;
}

export function formatWholeDollars(cents: number): string {
  const neg = cents < 0;
  const absDollars = Math.round(Math.abs(cents) / 100);
  return `${neg ? "-" : ""}$${absDollars.toLocaleString("en-US")}`;
}

export function formatSignedDeltaCents(deltaCents: number): string {
  if (deltaCents === 0) return "$0.00";
  const arrow = deltaCents > 0 ? "▲ +" : "▼ -";
  const abs = Math.abs(deltaCents);
  const dollars = Math.floor(abs / 100);
  const rem = abs % 100;
  return `${arrow}$${dollars.toLocaleString("en-US")}.${String(rem).padStart(2, "0")}`;
}

export function formatMomPct(
  curCents: number,
  prevCents: number,
): {
  label: string;
  tone: "bad" | "good" | "muted";
} {
  if (prevCents <= 0) {
    if (curCents <= 0) return { label: "Same", tone: "muted" };
    return { label: "New", tone: "muted" };
  }
  const pct = Math.round(((curCents - prevCents) / prevCents) * 100);
  if (pct === 0) return { label: "Same", tone: "muted" };
  if (pct > 0) return { label: `+${pct}%`, tone: "bad" };
  return { label: `${pct}%`, tone: "good" };
}

export function formatPct(part: number, total: number): string {
  if (total <= 0) return "0%";
  return `${Math.round((part / total) * 100)}%`;
}

export function currentMonthIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function shiftMonth(month: string, delta: number): string {
  const parts = month.split("-");
  const y = Number(parts[0] ?? 2026);
  const m = Number(parts[1] ?? 1);
  const dt = new Date(y, m - 1 + delta, 1);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}`;
}

const LONG_MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

const SHORT_MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

export function formatMonthLong(ym: string): string {
  const parts = ym.split("-");
  const yr = Number(parts[0] ?? 2026);
  const mo = Number(parts[1] ?? 1);
  const name = LONG_MONTHS[mo - 1] ?? ym;
  return `${name} ${yr}`;
}

export function formatMonthNameOnly(ym: string): string {
  const parts = ym.split("-");
  const mo = Number(parts[1] ?? 1);
  return LONG_MONTHS[mo - 1] ?? ym;
}

export function formatMonthShort(ym: string): string {
  const parts = ym.split("-");
  const mo = Number(parts[1] ?? 1);
  return SHORT_MONTHS[mo - 1] ?? ym;
}

export function formatDateShort(iso: string): string {
  const parts = iso.split("-");
  const mo = Number(parts[1] ?? 1);
  const day = Number(parts[2] ?? 1);
  return `${SHORT_MONTHS[mo - 1] ?? ""} ${day}`;
}

export function formatDateLong(iso: string): string {
  const parts = iso.split("-");
  const mo = Number(parts[1] ?? 1);
  const day = Number(parts[2] ?? 1);
  return `${LONG_MONTHS[mo - 1] ?? ""} ${day}`;
}

export function parseDollarInputToCents(raw: string): number | null {
  // Reject misplaced separators instead of silently turning "12,50" into $1,250.
  const text = raw.trim();
  if (!/^(?:-?\$\s*|\$?-?)(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{0,2})?|\.\d{1,2})$/.test(text)) {
    return null;
  }
  const [whole, fraction = ""] = text.replace(/[-$,\s]/g, "").split(".");
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  if (!Number.isSafeInteger(cents)) return null;
  return text.includes("-") && cents !== 0 ? -cents : cents;
}

export function dayIso(day = new Date()) {
  return [
    String(day.getFullYear()),
    String(day.getMonth() + 1).padStart(2, "0"),
    String(day.getDate()).padStart(2, "0"),
  ].join("-");
}
export function endOfMonth(month: string) {
  const next = shiftMonth(month, 1);
  return dayIso(new Date(Number(next.slice(0, 4)), Number(next.slice(5)) - 1, 0));
}

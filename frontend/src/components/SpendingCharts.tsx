import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  Area,
  ComposedChart,
  ReferenceLine,
  ReferenceDot,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { DailyPacePoint, EntityMonthlyBar, YearlyMonthRowOut } from "../api/client";
import { formatCents, formatMonthShort, formatWholeDollars } from "../utils/format";

interface DailyPaceChartProps {
  data: DailyPacePoint[];
  spendingGoalCents: number | null;
  elapsedDays: number;
  daysLeft: number;
  monthShort: string;
}

export function DailyPaceChart({
  data,
  spendingGoalCents,
  elapsedDays,
  daysLeft,
  monthShort,
}: DailyPaceChartProps) {
  const chartData = data.map((d) => ({
    day: d.day,
    date: d.date,
    actual: daysLeft > 0 && d.day > elapsedDays ? null : d.cumulative_spent_cents / 100,
    projected:
      d.projected_spent_cents !== undefined && d.projected_spent_cents !== null
        ? d.projected_spent_cents / 100
        : null,
    goalPace: d.goal_pace_cents !== null ? d.goal_pace_cents / 100 : null,
  }));

  const lastActual = chartData[elapsedDays - 1]?.actual;
  const goalDollars = spendingGoalCents !== null ? spendingGoalCents / 100 : null;

  return (
    <div className="pace-plot">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={chartData} margin={{ top: 14, right: 20, left: 4, bottom: 6 }}>
          <CartesianGrid vertical={false} stroke="var(--border)" />
          <XAxis
            dataKey="day"
            type="number"
            domain={[1, data.length || 31]}
            stroke="var(--border-strong)"
            tick={{ fill: "var(--text-muted)", fontSize: 12 }}
            ticks={[1, 6, 11, 16, 21, 26, data.length]}
            tickFormatter={(day: number) => `${monthShort} ${day}`}
          />
          <YAxis
            domain={[(min: number) => Math.min(0, min), "auto"]}
            axisLine={false}
            tickLine={false}
            tick={{ fill: "var(--text-muted)", fontSize: 12 }}
            tickFormatter={(v: number) => `$${v.toLocaleString("en-US")}`}
          />
          <Tooltip
            contentStyle={{
              backgroundColor: "var(--card)",
              borderColor: "var(--border-strong)",
              color: "var(--text)",
              borderRadius: "var(--radius-sm)",
              fontSize: 12,
            }}
            itemStyle={{ color: "var(--text)" }}
            labelStyle={{ color: "var(--text-muted)" }}
            formatter={(val: number, name: string) => {
              const label =
                name === "actual" ? "Actual" : name === "projected" ? "Projected" : "Goal pace";
              return [formatCents(Math.round(val * 100)), label];
            }}
            labelFormatter={(day) => `${monthShort} ${day}`}
          />
          {goalDollars !== null && (
            <ReferenceLine
              y={goalDollars}
              stroke="var(--text-muted)"
              strokeDasharray="4 4"
              label={{
                value: `Goal ${formatWholeDollars(spendingGoalCents ?? 0)}`,
                position: "insideTopLeft",
                fill: "var(--text-muted)",
                fontSize: 12,
              }}
            />
          )}
          {daysLeft > 0 && elapsedDays > 0 && (
            <ReferenceLine
              x={elapsedDays}
              stroke="var(--border-strong)"
              label={{
                value: "Today",
                position: "top",
                fill: "var(--text-muted)",
                fontSize: 12,
              }}
            />
          )}
          <Line
            type="monotone"
            dataKey="goalPace"
            stroke="var(--chart-other)"
            strokeWidth={1.8}
            dot={false}
            connectNulls
            isAnimationActive={false}
          />
          <Area
            type="stepAfter"
            fill="var(--chart-1)"
            fillOpacity={0.09}
            dataKey="actual"
            stroke="var(--chart-1)"
            strokeWidth={2.2}
            dot={false}
            connectNulls={false}
            isAnimationActive={false}
          />
          <Line
            type="monotone"
            dataKey="projected"
            stroke="var(--chart-1)"
            strokeWidth={2}
            strokeDasharray="6 5"
            dot={false}
            connectNulls
            isAnimationActive={false}
          />
          {lastActual != null && (
            <ReferenceDot
              x={elapsedDays}
              y={lastActual}
              r={5}
              fill="var(--chart-1)"
              stroke="var(--card)"
              isFront
            />
          )}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

export function EntityMonthlyBarChart({
  bars,
  onMonth,
}: {
  bars: EntityMonthlyBar[];
  onMonth?: (month: string) => void;
}) {
  const sorted = [...bars]
    .sort((a, b) => a.month.localeCompare(b.month))
    .map((b) => ({
      month: b.month,
      dollars: b.amount_cents / 100,
      count: b.count,
    }));

  return (
    <div style={{ width: "100%", height: 245 }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart
          data={sorted}
          onClick={(e) => {
            const m = sorted[Number(e.activeTooltipIndex)];
            if (m) onMonth?.(m.month);
          }}
          style={{ cursor: onMonth ? "pointer" : undefined }}
          margin={{ top: 12, right: 16, left: 4, bottom: 4 }}
        >
          <CartesianGrid vertical={false} stroke="var(--border)" />
          <XAxis
            dataKey="month"
            stroke="var(--border-strong)"
            tick={{ fill: "var(--text-muted)", fontSize: 12 }}
          />
          <YAxis
            domain={[(min: number) => Math.min(0, min), "auto"]}
            axisLine={false}
            tickLine={false}
            tick={{ fill: "var(--text-muted)", fontSize: 12 }}
            tickFormatter={(v: number) => `$${v.toLocaleString("en-US")}`}
          />
          <Tooltip
            contentStyle={{
              backgroundColor: "var(--card)",
              borderColor: "var(--border-strong)",
              color: "var(--text)",
              borderRadius: "var(--radius-sm)",
              fontSize: 12,
            }}
            itemStyle={{ color: "var(--text)" }}
            labelStyle={{ color: "var(--text-muted)" }}
            formatter={(val: number) => [formatCents(Math.round(val * 100)), "Total"]}
          />
          <Bar
            dataKey="dollars"
            fill="var(--chart-1)"
            radius={[3, 3, 0, 0]}
            isAnimationActive={false}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function YearlyComparisonChart({
  months,
  onMonth,
}: {
  months: YearlyMonthRowOut[];
  onMonth: (month: string) => void;
}) {
  const data = months.map((m) => ({
    label: formatMonthShort(m.month),
    spending: m.spending_cents / 100,
    income: m.income_cents / 100,
  }));

  return (
    <div style={{ width: "100%", height: 265 }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart
          data={data}
          onClick={(e) => {
            const m = months[Number(e.activeTooltipIndex)];
            if (m) onMonth(m.month);
          }}
          style={{ cursor: "pointer" }}
          margin={{ top: 12, right: 16, left: 4, bottom: 4 }}
        >
          <CartesianGrid vertical={false} stroke="var(--border)" />
          <XAxis
            dataKey="label"
            stroke="var(--border-strong)"
            tick={{ fill: "var(--text-muted)", fontSize: 12 }}
          />
          <YAxis
            domain={[(min: number) => Math.min(0, min), "auto"]}
            axisLine={false}
            tickLine={false}
            tick={{ fill: "var(--text-muted)", fontSize: 12 }}
            tickFormatter={(v: number) => `$${v.toLocaleString("en-US")}`}
          />
          <Tooltip
            contentStyle={{
              backgroundColor: "var(--card)",
              borderColor: "var(--border-strong)",
              color: "var(--text)",
              borderRadius: "var(--radius-sm)",
              fontSize: 12,
            }}
            itemStyle={{ color: "var(--text)" }}
            labelStyle={{ color: "var(--text-muted)" }}
            formatter={(val: number, name: string) => [
              formatCents(Math.round(val * 100)),
              name === "spending" ? "Spending" : "Income",
            ]}
          />
          <Bar
            dataKey="income"
            fill="var(--chart-3)"
            radius={[3, 3, 0, 0]}
            isAnimationActive={false}
          />
          <Bar
            dataKey="spending"
            fill="var(--chart-1)"
            radius={[3, 3, 0, 0]}
            isAnimationActive={false}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

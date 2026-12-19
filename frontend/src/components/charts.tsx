/** Thin Recharts wrappers with consistent styling and interactive tooltips. */

import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { fmtMoney } from "@/lib/format";
import { useIsPhone } from "@/lib/use-media-query";

/**
 * Recharts needs a pixel height, so a 280px chart stays 280px on a 390px phone
 * where it is half the screen. Scale the default down on phones; explicit
 * heights are scaled with the same ratio.
 */
function useChartHeight(desktopHeight: number): number {
  const isPhone = useIsPhone();
  return isPhone ? Math.round(desktopHeight * 0.78) : desktopHeight;
}

const axisProps = {
  tick: { fontSize: 11, fill: "hsl(var(--muted-foreground))" },
  tickLine: false,
  axisLine: false,
} as const;

const tooltipStyle = {
  borderRadius: 8,
  border: "1px solid hsl(var(--border))",
  background: "hsl(var(--popover))",
  color: "hsl(var(--popover-foreground))",
  fontSize: 12,
};

function moneyTick(value: number): string {
  const abs = Math.abs(value);
  if (abs >= 1_000_000) return `$${(value / 1_000_000).toFixed(1)}M`;
  if (abs >= 1_000) return `$${(value / 1_000).toFixed(0)}k`;
  return `$${value}`;
}

export function TimeSeriesArea({
  data,
  xKey = "date",
  series,
  height,
  stacked = false,
  money = true,
}: {
  data: Record<string, unknown>[];
  xKey?: string;
  series: { key: string; label: string; color: string }[];
  height?: number;
  stacked?: boolean;
  money?: boolean;
}) {
  const resolvedHeight = useChartHeight(height ?? 280);
  return (
    <ResponsiveContainer width="100%" height={resolvedHeight}>
      <AreaChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <defs>
          {series.map((s) => (
            <linearGradient key={s.key} id={`grad-${s.key}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor={s.color} stopOpacity={0.35} />
              <stop offset="95%" stopColor={s.color} stopOpacity={0.02} />
            </linearGradient>
          ))}
        </defs>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
        <XAxis dataKey={xKey} {...axisProps} minTickGap={24} />
        <YAxis {...axisProps} tickFormatter={money ? moneyTick : undefined} width={56} />
        <Tooltip
          contentStyle={tooltipStyle}
          formatter={(value: number, name: string) => [
            money ? fmtMoney(value) : value,
            series.find((s) => s.key === name)?.label ?? name,
          ]}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        {series.map((s) => (
          <Area
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.key}
            stackId={stacked ? "stack" : undefined}
            stroke={s.color}
            fill={`url(#grad-${s.key})`}
            strokeWidth={2}
          />
        ))}
      </AreaChart>
    </ResponsiveContainer>
  );
}

export function TimeSeriesBar({
  data,
  xKey = "date",
  series,
  height = 280,
  stacked = true,
}: {
  data: Record<string, unknown>[];
  xKey?: string;
  series: { key: string; label: string; color: string }[];
  height?: number;
  stacked?: boolean;
}) {
  const resolvedHeight = useChartHeight(height ?? 280);
  return (
    <ResponsiveContainer width="100%" height={resolvedHeight}>
      <BarChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
        <XAxis dataKey={xKey} {...axisProps} minTickGap={24} />
        <YAxis {...axisProps} tickFormatter={moneyTick} width={56} />
        <Tooltip
          contentStyle={tooltipStyle}
          cursor={{ fill: "hsl(var(--muted))", opacity: 0.25 }}
          formatter={(value: number, name: string) => [fmtMoney(value), name]}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        {/* `name` drives the legend and tooltip: a raw series key would leak category ids. */}
        {series.map((s) => (
          <Bar key={s.key} dataKey={s.key} name={s.label} stackId={stacked ? "stack" : undefined} fill={s.color} radius={stacked ? [2, 2, 0, 0] : [4, 4, 0, 0]} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

export function SimpleLine({
  data,
  xKey = "date",
  yKey,
  color = "#2563eb",
  height,
}: {
  data: Record<string, unknown>[];
  xKey?: string;
  yKey: string;
  color?: string;
  height?: number;
}) {
  const resolvedHeight = useChartHeight(height ?? 280);
  return (
    <ResponsiveContainer width="100%" height={resolvedHeight}>
      <LineChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
        <XAxis dataKey={xKey} {...axisProps} minTickGap={24} />
        <YAxis {...axisProps} tickFormatter={moneyTick} width={56} />
        <Tooltip contentStyle={tooltipStyle} formatter={(value: number) => [fmtMoney(value), yKey]} />
        <Line type="monotone" dataKey={yKey} stroke={color} strokeWidth={2} dot={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}

export function Donut({
  data,
  height,
}: {
  data: { name: string; value: number; color: string }[];
  height?: number;
}) {
  const resolvedHeight = useChartHeight(height ?? 260);
  return (
    <ResponsiveContainer width="100%" height={resolvedHeight}>
      <PieChart>
        <Pie
          data={data}
          dataKey="value"
          nameKey="name"
          innerRadius="55%"
          outerRadius="85%"
          paddingAngle={2}
          strokeWidth={0}
        >
          {data.map((entry) => (
            <Cell key={entry.name} fill={entry.color} />
          ))}
        </Pie>
        <Tooltip
          contentStyle={tooltipStyle}
          formatter={(value: number, name: string) => [fmtMoney(value), name]}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
      </PieChart>
    </ResponsiveContainer>
  );
}

export const CHART_COLORS = [
  "#2563eb", "#059669", "#d97706", "#7c3aed", "#dc2626", "#0891b2",
  "#f59e0b", "#ec4899", "#8b5cf6", "#10b981", "#64748b", "#0ea5e9",
  "#f97316", "#a855f7", "#84cc16", "#e11d48",
];

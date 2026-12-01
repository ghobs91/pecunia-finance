/**
 * Tiny inline trend line for KPI cards.
 *
 * A hand-rolled SVG rather than a Recharts chart: a 64×24 sparkline should not
 * pull a charting runtime into the first paint or leave a responsive container
 * measuring zero inside a flex row.
 */
export function Sparkline({
  values,
  width = 72,
  height = 24,
  className,
  strokeWidth = 1.5,
  area = true,
}: {
  values: (number | null | undefined)[];
  width?: number;
  height?: number;
  className?: string;
  strokeWidth?: number;
  area?: boolean;
}) {
  const clean = values.filter((v): v is number => v !== null && v !== undefined && Number.isFinite(v));
  if (clean.length < 2) return null;

  const min = Math.min(...clean);
  const max = Math.max(...clean);
  const span = max - min || 1;
  const stepX = width / (clean.length - 1);
  const pad = strokeWidth;

  const points = clean.map((value, index) => {
    const x = index * stepX;
    const y = pad + (1 - (value - min) / span) * (height - pad * 2);
    return [x, y] as const;
  });

  const line = points.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`).join(" ");
  const fill = `${line} L${width},${height} L0,${height} Z`;
  const rising = clean[clean.length - 1] >= clean[0];
  const id = `spark-${rising ? "up" : "down"}-${width}-${height}`;

  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className={className}
      role="img"
      aria-label={`Trend: ${rising ? "up" : "down"} from ${clean[0].toLocaleString("en-US", { maximumFractionDigits: 0 })} to ${clean[clean.length - 1].toLocaleString("en-US", { maximumFractionDigits: 0 })}`}
      preserveAspectRatio="none"
    >
      {area && (
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" className={rising ? "text-positive" : "text-negative"} stopColor="currentColor" stopOpacity="0.22" />
            <stop offset="100%" className={rising ? "text-positive" : "text-negative"} stopColor="currentColor" stopOpacity="0" />
          </linearGradient>
        </defs>
      )}
      {area && <path d={fill} fill={`url(#${id})`} />}
      <path
        d={line}
        fill="none"
        stroke="currentColor"
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
        className={rising ? "text-positive" : "text-negative"}
      />
    </svg>
  );
}

/** Percent change between the first and last observation, or null. */
export function trendPct(values: (number | null | undefined)[]): number | null {
  const clean = values.filter((v): v is number => v !== null && v !== undefined && Number.isFinite(v));
  if (clean.length < 2) return null;
  const first = clean[0];
  const last = clean[clean.length - 1];
  if (first === 0) return null;
  return (last - first) / Math.abs(first);
}

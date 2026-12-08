import {
  Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import type { TooltipProps } from 'recharts';
import { fmt } from '../components/ui';

// Categorical slots in fixed order (validated reference palette; light/dark steps via CSS vars).
export const SERIES = ['var(--s1)', 'var(--s2)', 'var(--s3)', 'var(--s4)', 'var(--s5)', 'var(--s6)'];

export interface SeriesDef {
  key: string;
  label: string;
}

type Datum = Record<string, unknown>;

function ChartTooltip({ active, payload, label, unit, xIsTime }:
  TooltipProps<number, string> & { unit?: string; xIsTime?: boolean }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md border border-line bg-surface px-3 py-2 text-xs shadow-lg">
      <div className="mb-1 text-muted">{xIsTime ? fmt.time(label as string) : `t = ${label}s`}</div>
      {payload.map((p) => (
        <div key={p.dataKey as string} className="flex items-center gap-2">
          <span className="inline-block h-0.5 w-3 rounded" style={{ background: p.color }} aria-hidden />
          <span className="text-muted">{p.name}</span>
          <span className="ml-auto pl-3 font-semibold tabular-nums text-ink">
            {p.value === null || p.value === undefined ? '—' : fmt.num(Number(p.value), 2)} {unit}
          </span>
        </div>
      ))}
    </div>
  );
}

function Legend({ series }: { series: SeriesDef[] }) {
  if (series.length < 2) return null;
  return (
    <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
      {series.map((s, i) => (
        <span key={s.key} className="inline-flex items-center gap-1.5">
          <span className="inline-block h-0.5 w-3.5 rounded" style={{ background: SERIES[i % SERIES.length] }} aria-hidden />
          {s.label}
        </span>
      ))}
    </div>
  );
}

export interface ThresholdLine {
  y: number;
  label: string;
  tone: 'warn' | 'crit';
}

/** Line chart over time (ISO timestamp x) or elapsed seconds (numeric x). One y-axis only. */
export function TimeSeriesChart({ data, xKey = 'ts', series, unit, height = 220, thresholds = [], yDomain, xIsTime = true }:
  { data: Datum[]; xKey?: string; series: SeriesDef[]; unit?: string; height?: number; thresholds?: ThresholdLine[];
    yDomain?: [number | 'auto' | 'dataMin', number | 'auto' | 'dataMax']; xIsTime?: boolean }) {
  // Keep threshold lines inside the plotted range.
  const tMax = thresholds.length ? Math.max(...thresholds.map((t) => t.y)) : 0;
  const domain = yDomain ?? [0, (dataMax: number) => Math.ceil(Math.max(dataMax, tMax * 1.05))];
  if (!data.length) {
    return <div className="flex items-center justify-center text-xs text-muted" style={{ height }}>No data points yet</div>;
  }
  return (
    <div>
      <Legend series={series} />
      <div style={{ height }} role="img" aria-label={`${series.map((s) => s.label).join(', ')} over time`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 6, right: 12, bottom: 0, left: -8 }}>
            <CartesianGrid vertical={false} strokeWidth={1} />
            <XAxis dataKey={xKey} tickLine={false} minTickGap={40}
              tickFormatter={(v) => (xIsTime ? new Date(v).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : `${v}s`)} />
            <YAxis tickLine={false} axisLine={false} width={52} domain={domain as never}
              tickFormatter={(v) => fmt.num(v, 1)} />
            <Tooltip content={<ChartTooltip unit={unit} xIsTime={xIsTime} />} cursor={{ stroke: 'var(--axis)', strokeWidth: 1 }} />
            {thresholds.map((t) => (
              <ReferenceLine key={t.label} y={t.y} stroke={t.tone === 'crit' ? 'var(--crit)' : 'var(--warn)'} strokeDasharray="4 4"
                label={{ value: t.label, position: 'insideTopRight', fill: 'var(--muted)', fontSize: 10 }} />
            ))}
            {series.map((s, i) => (
              <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={SERIES[i % SERIES.length]}
                strokeWidth={2} dot={false} activeDot={{ r: 4, strokeWidth: 2, stroke: 'var(--surface)' }}
                connectNulls isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** Tiny single-series trend for KPI tiles. */
export function Sparkline({ data, color = 'var(--s1)' }: { data: { v: number }[]; color?: string }) {
  if (data.length < 2) return <div className="h-8" />;
  return (
    <div className="h-8" aria-hidden>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 2, right: 0, bottom: 2, left: 0 }}>
          <YAxis hide domain={['dataMin', 'dataMax']} />
          <Line type="monotone" dataKey="v" stroke={color} strokeWidth={1.5} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Grouped horizontal-category bars (e.g., before/after, test comparison). Values labelled in the tooltip. */
export function BarCompare({ data, xKey, series, unit, height = 240 }:
  { data: Datum[]; xKey: string; series: SeriesDef[]; unit?: string; height?: number }) {
  return (
    <div>
      <Legend series={series} />
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 6, right: 12, bottom: 0, left: -8 }} barGap={2} barCategoryGap="28%">
            <CartesianGrid vertical={false} />
            <XAxis dataKey={xKey} tickLine={false} interval={0} />
            <YAxis tickLine={false} axisLine={false} width={56} tickFormatter={(v) => fmt.num(v, 1)} />
            <Tooltip cursor={{ fill: 'var(--raised)' }}
              content={({ active, payload, label }) => active && payload?.length ? (
                <div className="rounded-md border border-line bg-surface px-3 py-2 text-xs shadow-lg">
                  <div className="mb-1 text-muted">{label}</div>
                  {payload.map((p) => (
                    <div key={p.dataKey as string} className="flex gap-3">
                      <span className="text-muted">{p.name}</span>
                      <span className="ml-auto font-semibold tabular-nums">{fmt.num(Number(p.value), 2)} {unit}</span>
                    </div>
                  ))}
                </div>) : null} />
            {series.map((s, i) => (
              <Bar key={s.key} dataKey={s.key} name={s.label} fill={SERIES[i % SERIES.length]} radius={[4, 4, 0, 0]}
                maxBarSize={36} isAnimationActive={false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

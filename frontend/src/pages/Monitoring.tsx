import { useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { TimeSeriesChart } from '../charts/charts';
import { Card, Empty, ErrorBanner, Notice, PageHeader, Skeleton, Stat, StatusBadge, fmt } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import type { HistoryPoint } from '../types';

interface Conn {
  total: number; active: number; idle: number; idle_in_transaction: number; waiting: number; max_connections: number;
  utilization_pct: number; by_application: { application_name: string; connections: number; active: number }[];
  thresholds: { warning_pct: number; critical_pct: number };
}
interface Q {
  pid: number; usename: string; application_name: string; state: string; wait_event_type: string | null; wait_event: string | null;
  query_id: string | null; query: string; duration_s: number | null; blocked_by_count: number;
}
interface Queries {
  thresholds: { warning_s: number; critical_s: number }; running: Q[]; slow: Q[]; states: Record<string, number>;
  pg_stat_statements_available: boolean;
  top_statements: { query_id: string; calls: number; total_ms: number; mean_ms: number; max_ms: number; rows: number; query: string }[];
}
interface Locks {
  lock_waits: number;
  blocked_sessions: { blocked_pid: number; blocked_app: string; wait_event_type: string; wait_event: string; waiting_s: number; blocked_query: string; blocking_pids: number[] }[];
  blocking_sessions: { pid: number; application_name: string; state: string; query: string; xact_duration_s: number }[];
  lock_modes: { mode: string; granted: boolean; locks: number }[];
  wait_events: { wait_event_type: string; wait_event: string; sessions: number }[];
}
interface DbResp {
  info: { database_name: string; version: string; uptime_s: number; size_bytes: number; max_connections: number; statement_timeout: string; started_at: string };
  counters: Record<string, number | string | null>;
  tables: { table_name: string; live_rows: number; seq_scan: number; idx_scan: number | null; total_bytes: number }[];
  pg_stat_statements_available: boolean;
  metric_sources: Record<string, string>;
}
interface Prom {
  url: string; grafana_url: string; reachable: boolean; error?: string;
  targets: { job: string; instance: string; health: string; last_error: string | null; scrape_duration_ms: number }[];
}
interface PromSeries { title: string; query: string; series: { label: string; points: { ts: number; v: number | null }[] }[] }

const TABS = ['Connections', 'Queries', 'Locks', 'Database', 'Prometheus & Grafana'] as const;

function durColor(d: number | null, t: { warning_s: number; critical_s: number }) {
  if (d == null) return undefined;
  return d >= t.critical_s ? 'var(--crit)' : d >= t.warning_s ? 'var(--warn)' : undefined;
}

function ConnectionsTab() {
  const c = usePoll<Conn>('/api/monitoring/connections', 5000);
  const h = usePoll<{ points: HistoryPoint[] }>('/api/dashboard/history?minutes=15', 5000);
  if (c.error && !c.data) return <ErrorBanner message={c.error} onRetry={c.refresh} />;
  if (!c.data) return <Skeleton className="h-64" />;
  const d = c.data;
  const tone = d.utilization_pct >= d.thresholds.critical_pct ? 'CRITICAL' : d.utilization_pct >= d.thresholds.warning_pct ? 'WARNING' : 'HEALTHY';
  return (
    <div className="space-y-4">
      <ErrorBanner message={c.error} />
      <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Total client" value={d.total} /><Stat label="Active" value={d.active} /><Stat label="Idle" value={d.idle} />
        <Stat label="Idle in transaction" value={d.idle_in_transaction} /><Stat label="Waiting on locks" value={d.waiting} />
        <Stat label="Utilization" value={<span className="flex items-center gap-2">{fmt.num(d.utilization_pct, 1)}% <StatusBadge status={tone} /></span>} sub={`of max_connections ${d.max_connections}`} />
      </div>
      <Card title="Connections — last 15 minutes">
        <TimeSeriesChart data={(h.data?.points ?? []) as never} series={[{ key: 'total_connections', label: 'Total' }, { key: 'active_connections', label: 'Active' }, { key: 'idle_connections', label: 'Idle' }, { key: 'idle_in_tx', label: 'Idle in tx' }, { key: 'waiting_sessions', label: 'Waiting' }]}
          thresholds={[{ y: d.max_connections * d.thresholds.warning_pct / 100, label: `warning ${d.thresholds.warning_pct}%`, tone: 'warn' }, { y: d.max_connections * d.thresholds.critical_pct / 100, label: `critical ${d.thresholds.critical_pct}%`, tone: 'crit' }]} />
      </Card>
      <Card title="Connections by application" bodyClass="">
        <table className="tbl"><thead><tr><th>application_name</th><th>Connections</th><th>Active</th><th className="w-1/3">Share</th></tr></thead>
          <tbody>{d.by_application.map((a) => (
            <tr key={a.application_name}><td className="mono">{a.application_name}</td><td>{a.connections}</td><td>{a.active}</td>
              <td><div className="h-2 rounded bg-raised"><div className="h-2 rounded" style={{ width: `${(100 * a.connections) / d.max_connections}%`, background: 'var(--s1)' }} /></div></td></tr>))}
          </tbody></table>
      </Card>
    </div>
  );
}

function QueriesTab() {
  const q = usePoll<Queries>('/api/monitoring/queries', 3000);
  if (q.error && !q.data) return <ErrorBanner message={q.error} onRetry={q.refresh} />;
  if (!q.data) return <Skeleton className="h-64" />;
  const d = q.data;
  return (
    <div className="space-y-4">
      <ErrorBanner message={q.error} />
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="Non-idle sessions" value={d.running.length} />
        <Stat label={`Slow (≥ ${d.thresholds.warning_s}s)`} value={d.slow.length} />
        {Object.entries(d.states).slice(0, 2).map(([s, n]) => <Stat key={s} label={s} value={n} />)}
      </div>
      <Card title="Running queries (live, literals masked)" bodyClass="overflow-x-auto">
        {!d.running.length ? <Empty title="No active queries right now" hint="Start a simulation to generate workload." /> : (
          <table className="tbl"><thead><tr><th>PID</th><th>App</th><th>State</th><th>Duration</th><th>Wait</th><th>Blocked by</th><th>Query</th></tr></thead>
            <tbody>{d.running.slice(0, 60).map((r) => (
              <tr key={r.pid}><td>{r.pid}</td><td className="mono max-w-[160px] truncate">{r.application_name || '—'}</td><td className="text-xs">{r.state}</td>
                <td className="font-semibold" style={{ color: durColor(r.duration_s, d.thresholds) }}>{r.duration_s != null ? `${r.duration_s.toFixed(2)}s` : '—'}</td>
                <td className="text-xs">{r.wait_event_type ? `${r.wait_event_type}/${r.wait_event}` : '—'}</td><td>{r.blocked_by_count || '—'}</td>
                <td className="mono max-w-[420px] truncate" title={r.query}>{r.query}</td></tr>))}
            </tbody></table>)}
      </Card>
      <Card title="Top statements by mean time (pg_stat_statements)" bodyClass="overflow-x-auto">
        {!d.pg_stat_statements_available ? <Notice tone="warn">pg_stat_statements is not installed on this database, so cumulative statement statistics are unavailable.</Notice> :
          !d.top_statements.length ? <Empty title="No statements recorded yet" /> : (
            <table className="tbl"><thead><tr><th>Query ID</th><th>Calls</th><th>Mean</th><th>Max</th><th>Total</th><th>Rows</th><th>Query</th></tr></thead>
              <tbody>{d.top_statements.map((s) => (
                <tr key={s.query_id}><td className="mono">{s.query_id}</td><td>{fmt.num(s.calls)}</td><td>{fmt.ms(s.mean_ms)}</td><td>{fmt.ms(s.max_ms)}</td><td>{fmt.ms(s.total_ms)}</td><td>{fmt.num(s.rows)}</td>
                  <td className="mono max-w-[380px] truncate" title={s.query}>{s.query}</td></tr>))}
              </tbody></table>)}
      </Card>
    </div>
  );
}

function LocksTab() {
  const l = usePoll<Locks>('/api/monitoring/locks', 3000);
  if (l.error && !l.data) return <ErrorBanner message={l.error} onRetry={l.refresh} />;
  if (!l.data) return <Skeleton className="h-64" />;
  const d = l.data;
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="Blocked sessions" value={d.lock_waits} /><Stat label="Blocking sessions" value={d.blocking_sessions.length} />
        <Stat label="Locks held" value={d.lock_modes.filter((m) => m.granted).reduce((a, m) => a + m.locks, 0)} />
        <Stat label="Locks awaited" value={d.lock_modes.filter((m) => !m.granted).reduce((a, m) => a + m.locks, 0)} />
      </div>
      <Card title="Blocked sessions" bodyClass="overflow-x-auto">
        {!d.blocked_sessions.length ? <Empty title="No session is waiting on a lock" hint="Try Scenario C in lock-contention mode." /> : (
          <table className="tbl"><thead><tr><th>Blocked PID</th><th>App</th><th>Waiting</th><th>Wait event</th><th>Blocked by</th><th>Query</th></tr></thead>
            <tbody>{d.blocked_sessions.map((b) => (
              <tr key={b.blocked_pid}><td>{b.blocked_pid}</td><td className="mono">{b.blocked_app}</td><td className="font-semibold">{b.waiting_s.toFixed(1)}s</td>
                <td className="text-xs">{b.wait_event_type}/{b.wait_event}</td><td className="mono">{b.blocking_pids.join(', ')}</td><td className="mono max-w-[360px] truncate">{b.blocked_query}</td></tr>))}
            </tbody></table>)}
      </Card>
      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Blocking sessions" bodyClass="overflow-x-auto">
          {!d.blocking_sessions.length ? <Empty title="None" /> : (
            <table className="tbl"><thead><tr><th>PID</th><th>App</th><th>State</th><th>Tx age</th><th>Query</th></tr></thead>
              <tbody>{d.blocking_sessions.map((b) => (<tr key={b.pid}><td>{b.pid}</td><td className="mono">{b.application_name}</td><td className="text-xs">{b.state}</td><td>{b.xact_duration_s.toFixed(1)}s</td><td className="mono max-w-[240px] truncate">{b.query}</td></tr>))}</tbody></table>)}
        </Card>
        <Card title="Wait events (non-idle sessions)" bodyClass="">
          {!d.wait_events.length ? <Empty title="No sessions are waiting" /> : (
            <table className="tbl"><thead><tr><th>Type</th><th>Event</th><th>Sessions</th></tr></thead>
              <tbody>{d.wait_events.map((w) => (<tr key={`${w.wait_event_type}${w.wait_event}`}><td>{w.wait_event_type}</td><td className="mono">{w.wait_event}</td><td>{w.sessions}</td></tr>))}</tbody></table>)}
        </Card>
      </div>
    </div>
  );
}

function DatabaseTab() {
  const d = usePoll<DbResp>('/api/monitoring/database', 10000);
  if (d.error && !d.data) return <ErrorBanner message={d.error} onRetry={d.refresh} />;
  if (!d.data) return <Skeleton className="h-64" />;
  const { info, counters } = d.data;
  const n = (k: string) => (counters[k] == null ? null : Number(counters[k]));
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Availability" value={<StatusBadge status="HEALTHY" />} sub={info.version} />
        <Stat label="Uptime" value={fmt.duration(info.uptime_s)} sub={`since ${fmt.dateTime(info.started_at)}`} />
        <Stat label="Database size" value={fmt.bytes(info.size_bytes)} />
        <Stat label="Cache hit ratio" value={`${fmt.num(n('cache_hit_ratio'), 2)}%`} sub="since stats reset" />
        <Stat label="Deadlocks" value={fmt.num(n('deadlocks'))} />
        <Stat label="statement_timeout" value={info.statement_timeout} sub="this connection" />
        <Stat label="Committed" value={fmt.num(n('xact_commit'))} /><Stat label="Rolled back" value={fmt.num(n('xact_rollback'))} />
        <Stat label="Blocks hit" value={fmt.num(n('blks_hit'))} /><Stat label="Blocks read" value={fmt.num(n('blks_read'))} />
        <Stat label="Temp files" value={fmt.num(n('temp_files'))} /><Stat label="Temp bytes" value={fmt.bytes(n('temp_bytes'))} />
      </div>
      <Card title="Tables" bodyClass="overflow-x-auto">
        <table className="tbl"><thead><tr><th>Table</th><th>Live rows</th><th>Seq scans</th><th>Index scans</th><th>Size</th></tr></thead>
          <tbody>{d.data.tables.map((t) => (<tr key={t.table_name}><td className="mono">{t.table_name}</td><td>{fmt.num(t.live_rows)}</td><td>{fmt.num(t.seq_scan)}</td><td>{fmt.num(t.idx_scan)}</td><td>{fmt.bytes(t.total_bytes)}</td></tr>))}</tbody></table>
      </Card>
      <Card title="Where every metric comes from" bodyClass="">
        <table className="tbl"><tbody>{Object.entries(d.data.metric_sources).map(([k, v]) => (<tr key={k}><td className="w-1/3">{k}</td><td className="text-xs text-muted">{v}</td></tr>))}</tbody></table>
      </Card>
    </div>
  );
}

function PromChart({ k }: { k: string }) {
  const s = usePoll<PromSeries>(`/api/monitoring/prometheus/series?key=${k}&minutes=15`, 10000);
  if (s.error) return <p className="text-xs" style={{ color: 'var(--crit)' }}>{s.error}</p>;
  if (!s.data) return <Skeleton className="h-48" />;
  // merge series into rows keyed by timestamp
  const rows = new Map<number, Record<string, number | null>>();
  const defs = s.data.series.slice(0, 6).map((x, i) => ({ key: `s${i}`, label: x.label }));
  s.data.series.slice(0, 6).forEach((x, i) => x.points.forEach((p) => {
    const r = rows.get(p.ts) ?? { ts: p.ts * 1000 };
    r[`s${i}`] = p.v; rows.set(p.ts, r);
  }));
  return (
    <div>
      <TimeSeriesChart data={[...rows.values()] as never} series={defs} height={180} />
      <p className="mt-1 truncate font-mono text-[10px] text-muted" title={s.data.query}>{s.data.query}</p>
    </div>
  );
}

function PrometheusTab() {
  const p = usePoll<Prom>('/api/monitoring/prometheus', 10000);
  if (!p.data) return p.error ? <ErrorBanner message={p.error} /> : <Skeleton className="h-40" />;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        <a className="btn-primary" href={p.data.grafana_url} target="_blank" rel="noreferrer">Open Grafana dashboard <ExternalLink size={13} /></a>
        <a className="btn-ghost" href={p.data.url} target="_blank" rel="noreferrer">Open Prometheus <ExternalLink size={13} /></a>
      </div>
      {!p.data.reachable ? <ErrorBanner message={`Prometheus is unreachable: ${p.data.error ?? 'unknown error'}. The SQL-based monitoring on the other tabs keeps working.`} /> : (
        <>
          <Card title="Scrape targets" bodyClass="">
            <table className="tbl"><thead><tr><th>Job</th><th>Instance</th><th>Health</th><th>Scrape time</th><th>Last error</th></tr></thead>
              <tbody>{p.data.targets.map((t) => (<tr key={t.job + t.instance}><td>{t.job}</td><td className="mono">{t.instance}</td>
                <td><StatusBadge status={t.health === 'up' ? 'HEALTHY' : 'CRITICAL'} /></td><td>{t.scrape_duration_ms} ms</td><td className="text-xs">{t.last_error ?? '—'}</td></tr>))}</tbody></table>
          </Card>
          <div className="grid gap-4 xl:grid-cols-2">
            <Card title="Connections by state (postgres_exporter)"><PromChart k="exporter_connections" /></Card>
            <Card title="Transactions/s (postgres_exporter)"><PromChart k="exporter_tps" /></Card>
            <Card title="Simulation ops/s (DBGuard /metrics)"><PromChart k="sim_ops_rate" /></Card>
            <Card title="Simulation p95 latency, ms (histogram)"><PromChart k="sim_latency_p95" /></Card>
          </div>
        </>
      )}
    </div>
  );
}

export default function Monitoring() {
  const [tab, setTab] = useState<(typeof TABS)[number]>('Connections');
  return (
    <div>
      <PageHeader title="Live Monitoring" subtitle="Real PostgreSQL statistics from pg_stat_activity, pg_stat_database, pg_locks and pg_stat_statements, plus the Prometheus / Grafana pipeline." />
      <div className="mb-4 flex flex-wrap gap-1 border-b border-line" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${tab === t ? 'border-accent font-semibold text-ink' : 'border-transparent text-muted hover:text-ink'}`}>{t}</button>
        ))}
      </div>
      {tab === 'Connections' && <ConnectionsTab />}
      {tab === 'Queries' && <QueriesTab />}
      {tab === 'Locks' && <LocksTab />}
      {tab === 'Database' && <DatabaseTab />}
      {tab === 'Prometheus & Grafana' && <PrometheusTab />}
    </div>
  );
}

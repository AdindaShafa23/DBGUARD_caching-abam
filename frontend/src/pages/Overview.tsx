import { useState } from 'react';
import { Link } from 'react-router-dom';
import { FileText, RefreshCw } from 'lucide-react';
import { Sparkline, TimeSeriesChart } from '../charts/charts';
import { Card, Empty, ErrorBanner, PageHeader, Skeleton, StatusBadge, fmt } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import type { HistoryPoint, Kpi, Overview as OverviewT } from '../types';
import type { ReportListItem } from './Reports';

const RANGES = [15, 60, 360, 1440];

function KpiCard({ k }: { k: Kpi }) {
  const value = typeof k.value === 'number' ? fmt.num(k.value, k.unit === '%' ? 1 : k.unit === 'ms' || k.unit === 'tps' ? 1 : 0) : (k.value ?? '—');
  return (
    <div className="card flex flex-col p-4" data-testid="kpi">
      <div className="flex items-start justify-between gap-2">
        <span className="text-xs font-medium text-muted">{k.name}</span>
        <StatusBadge status={k.status} />
      </div>
      <div className="mt-2 flex items-baseline gap-1.5">
        <span className="text-2xl font-semibold tracking-tight">{value}</span>
        {k.unit && k.value !== null && typeof k.value === 'number' && <span className="text-xs text-muted">{k.unit}</span>}
      </div>
      <p className="mt-1 line-clamp-2 min-h-[2rem] text-[11px] leading-4 text-muted" title={k.description}>{k.description}</p>
      <div className="mt-1"><Sparkline data={k.trend} /></div>
    </div>
  );
}

export default function Overview() {
  const [minutes, setMinutes] = useState(15);
  const ov = usePoll<OverviewT>('/api/dashboard/overview', 5000);
  const hist = usePoll<{ points: HistoryPoint[]; bucket_s: number }>(`/api/dashboard/history?minutes=${minutes}`, 10000);
  const reports = usePoll<ReportListItem[]>('/api/reports?limit=10', 10000);
  const latest = reports.data?.find((r) => r.trigger === 'auto');   // agent-detected incidents only
  const pts = hist.data?.points ?? [];
  const maxConn = pts.find((p) => p.max_connections)?.max_connections ?? null;

  return (
    <div>
      <PageHeader title="Overview" subtitle="Live health of the experimental PostgreSQL database, computed from real statistics and the configured thresholds."
        actions={<>
          <span className="text-xs text-muted">Last updated {fmt.time(ov.data?.last_updated ?? null)}</span>
          <button className="btn-ghost" onClick={() => { ov.refresh(); hist.refresh(); }}><RefreshCw size={14} /> Refresh</button>
        </>} />
      <ErrorBanner message={ov.error} onRetry={ov.refresh} />
      {ov.data?.sampler_error && <ErrorBanner message={`Monitoring sampler: ${ov.data.sampler_error}`} />}

      {latest && (latest.status === 'ongoing' || Date.now() - new Date(latest.updated_at).getTime() < 3600_000) && (
        <Link to={`/reports?id=${latest.id}`} className="card mb-4 flex items-center gap-3 p-3 text-sm hover:bg-raised" data-testid="report-banner">
          <span className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-semibold"
            style={{ color: latest.status === 'ongoing' ? 'var(--warn)' : 'var(--accent)', borderColor: 'currentColor' }}>
            <FileText size={12} aria-hidden /> {latest.status === 'ongoing' ? 'Incident ongoing' : 'Incident report'}
          </span>
          <span className="flex-1">{latest.status === 'ongoing'
            ? <>Incident in progress: the agent is following up and writing report #{latest.id}.</>
            : <>Incident report #{latest.id} is ready: {latest.summary.critical_incidents} critical incidents, {latest.summary.slow_queries_detected} slow queries, database {latest.summary.database_status.toLowerCase()}.</>}</span>
          <span className="text-xs text-accent">View report →</span>
        </Link>
      )}
      {!ov.data ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-36" />)}</div>
      ) : (
        <>
          <div className="card mb-4 flex flex-wrap items-center gap-4 p-4" data-testid="health-banner">
            <StatusBadge status={ov.data.health.status} size="lg" />
            <ul className="flex-1 space-y-0.5 text-sm">
              {ov.data.health.reasons.map((r) => <li key={r}>{r}</li>)}
            </ul>
            <div className="text-right text-xs text-muted">
              <div>Database <span className="font-mono text-ink">{ov.data.database}</span></div>
              <div>Probe latency {fmt.ms(ov.data.probe_latency_ms)}</div>
              <div>Agent: {ov.data.agent.process_alive == null ? 'unknown' : ov.data.agent.process_alive ? (ov.data.agent.enabled ? 'running' : 'paused') : 'offline'}</div>
            </div>
          </div>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {ov.data.kpis.map((k) => <KpiCard key={k.name} k={k} />)}
          </div>
        </>
      )}

      <div className="mb-3 mt-6 flex items-center justify-between">
        <h2 className="text-sm font-semibold">History</h2>
        <div className="flex rounded-md border border-line p-0.5" role="group" aria-label="Time range">
          {RANGES.map((m) => (
            <button key={m} onClick={() => setMinutes(m)}
              className={`rounded px-2.5 py-1 text-xs ${minutes === m ? 'bg-raised font-semibold text-ink' : 'text-muted hover:text-ink'}`}>
              {m < 60 ? `${m}m` : `${m / 60}h`}
            </button>
          ))}
        </div>
      </div>
      <ErrorBanner message={hist.error} />
      {hist.loading && !hist.data ? <Skeleton className="h-64" /> : (
        <div className="grid gap-4 xl:grid-cols-2">
          <Card title="Database connections">
            <TimeSeriesChart data={pts as never} unit="sessions"
              series={[{ key: 'total_connections', label: 'Total' }, { key: 'active_connections', label: 'Active' }, { key: 'idle_connections', label: 'Idle' }, { key: 'waiting_sessions', label: 'Waiting on locks' }]}
              thresholds={maxConn ? [{ y: maxConn, label: `max_connections ${maxConn}`, tone: 'crit' }] : []} />
          </Card>
          <Card title="Query performance">
            <TimeSeriesChart data={pts as never} unit="ms" series={[{ key: 'avg_query_ms', label: 'Mean statement time (pg_stat_statements)' }]} />
          </Card>
          <Card title="Transaction throughput">
            <TimeSeriesChart data={pts as never} unit="tx/s" series={[{ key: 'commits_per_sec', label: 'Commits/s' }, { key: 'rollbacks_per_sec', label: 'Rollbacks/s' }]} />
          </Card>
          <Card title="Error rate (rolled-back transactions)">
            <TimeSeriesChart data={pts as never} unit="%" series={[{ key: 'error_rate_pct', label: 'Rollback %' }]} />
          </Card>
          <Card title="Slow query trend" className="xl:col-span-2">
            <TimeSeriesChart data={pts as never} unit="" series={[{ key: 'slow_queries', label: 'Active slow queries' }, { key: 'lock_waits', label: 'Sessions blocked by locks' }]} height={200} />
          </Card>
        </div>
      )}

      <Card title="Recent incidents" className="mt-4" actions={<Link to="/alerts" className="text-xs text-accent hover:underline">All alerts →</Link>} bodyClass="">
        {!ov.data?.recent_alerts.length ? <Empty title="No open incidents" hint="The monitoring agent will list problems here as it detects them." /> : (
          <table className="tbl">
            <tbody>
              {ov.data.recent_alerts.map((a) => (
                <tr key={a.id}>
                  <td className="w-28"><StatusBadge status={a.severity} /></td>
                  <td><Link to={`/alerts?id=${a.id}`} className="hover:underline">{a.title}</Link></td>
                  <td className="w-40 text-right text-xs text-muted">{fmt.dateTime(a.created_at)}{a.acknowledged ? ' · ack' : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

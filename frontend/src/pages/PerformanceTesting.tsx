import { useEffect, useState } from 'react';
import { Play, Square } from 'lucide-react';
import { BarCompare, TimeSeriesChart } from '../charts/charts';
import { Card, Empty, ErrorBanner, Field, Notice, PageHeader, RunStatus, Stat, Toast, fmt } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import { api } from '../services/api';
import type { PerfTest } from '../types';

type Profile = PerfTest['profile'];
const PROFILES: { id: Profile; name: string; vus: number; dur: number }[] = [
  { id: 'baseline', name: 'Baseline', vus: 10, dur: 60 },
  { id: 'load', name: 'Load', vus: 50, dur: 90 },
  { id: 'spike', name: 'Spike', vus: 80, dur: 90 },
];

interface CompareResp {
  baseline_id: number;
  tests: { id: number; profile: string; label: string; metrics: Record<string, number | null>; delta_vs_first_pct: Record<string, number | null> }[];
}

function TestDetail({ id, onStop }: { id: number; onStop: (id: number) => void }) {
  const [poll, setPoll] = useState(2000);
  const t = usePoll<PerfTest>(`/api/performance-tests/${id}`, poll);
  useEffect(() => { if (t.data && t.data.status !== 'running') setPoll(0); }, [t.data]);
  if (!t.data) return <Card title={`Test #${id}`}><ErrorBanner message={t.error} /><div className="skeleton h-40" /></Card>;
  const d = t.data;
  const running = d.status === 'running';
  const tl = (running ? d.live?.timeline : d.timeline) ?? [];
  return (
    <Card title={<span className="flex items-center gap-2">Test #{d.id} · {d.profile} {d.label && <span className="font-normal text-muted">— {d.label}</span>} <RunStatus status={d.status} /></span>}
      actions={running ? <button className="btn-danger" onClick={() => onStop(d.id)}><Square size={13} /> Cancel</button> : null}>
      {running ? (
        <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
          <Stat label="Elapsed" value={fmt.duration(d.live?.elapsed_s)} sub={`planned ${d.config.duration_s}s`} />
          <Stat label="Requests so far" value={fmt.num(d.live?.requests_so_far)} />
          <Stat label="Current VUs" value={tl.at(-1)?.vus ?? '—'} />
          <Stat label="Last-second p95" value={fmt.ms(tl.at(-1)?.p95_ms)} />
        </div>
      ) : (
        <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-8">
          <Stat label="Requests" value={fmt.num(d.total_requests)} sub={`${fmt.num(d.successful_requests)} ok · ${fmt.num(d.failed_requests)} failed`} />
          <Stat label="Req/s" value={fmt.num(d.requests_per_sec, 1)} />
          <Stat label="Error rate" value={d.error_rate != null ? `${d.error_rate.toFixed(2)}%` : '—'} />
          <Stat label="Avg" value={fmt.ms(d.avg_latency_ms)} /><Stat label="Median" value={fmt.ms(d.med_latency_ms)} />
          <Stat label="p90" value={fmt.ms(d.p90_latency_ms)} /><Stat label="p95" value={fmt.ms(d.p95_latency_ms)} /><Stat label="p99" value={fmt.ms(d.p99_latency_ms)} />
        </div>
      )}
      {d.error_message && <ErrorBanner message={d.error_message} />}
      <div className="grid gap-4 xl:grid-cols-3">
        <div><h3 className="mb-1 text-xs font-semibold text-muted">Latency per second</h3>
          <TimeSeriesChart data={tl as never} xKey="t" xIsTime={false} unit="ms" height={200} series={[{ key: 'avg_ms', label: 'Avg' }, { key: 'p95_ms', label: 'p95' }]} /></div>
        <div><h3 className="mb-1 text-xs font-semibold text-muted">Throughput per second</h3>
          <TimeSeriesChart data={tl as never} xKey="t" xIsTime={false} unit="req" height={200} series={[{ key: 'rps', label: 'Requests/s' }, { key: 'errors', label: 'Failed/s' }]} /></div>
        <div><h3 className="mb-1 text-xs font-semibold text-muted">Virtual users</h3>
          <TimeSeriesChart data={tl as never} xKey="t" xIsTime={false} unit="VUs" height={200} series={[{ key: 'vus', label: 'VUs' }]} /></div>
      </div>
      {!running && d.log_tail && <details className="mt-3"><summary className="cursor-pointer text-xs text-muted">k6 output</summary>
        <pre className="mt-1 max-h-40 overflow-auto rounded bg-raised p-2 text-[11px]">{d.log_tail}</pre></details>}
    </Card>
  );
}

function CompareView({ ids }: { ids: number[] }) {
  const c = usePoll<CompareResp>(ids.length >= 2 ? `/api/performance-tests/compare?ids=${ids.join(',')}` : null, 0);
  if (ids.length < 2) return <Empty title="Select 2–6 completed tests to compare" hint="Tick the boxes in the results table, e.g. a baseline, a spike before optimization and a spike after." />;
  if (c.error) return <ErrorBanner message={c.error} />;
  if (!c.data) return <div className="skeleton h-40" />;
  const name = (t: CompareResp['tests'][number]) => `#${t.id} ${t.label || t.profile}`;
  const rows: [string, string, (v: number | null) => string][] = [
    ['requests_per_sec', 'Req/s', (v) => fmt.num(v, 1)], ['avg_latency_ms', 'Avg', fmt.ms], ['med_latency_ms', 'Median', fmt.ms],
    ['p90_latency_ms', 'p90', fmt.ms], ['p95_latency_ms', 'p95', fmt.ms], ['p99_latency_ms', 'p99', fmt.ms],
    ['error_rate', 'Error %', (v) => (v == null ? '—' : `${v.toFixed(2)}%`)], ['total_requests', 'Requests', (v) => fmt.num(v)], ['max_vus', 'Max VUs', (v) => fmt.num(v)],
  ];
  return (
    <div className="space-y-4">
      <BarCompare xKey="name" unit="ms" series={[{ key: 'avg', label: 'Avg' }, { key: 'p95', label: 'p95' }, { key: 'p99', label: 'p99' }]}
        data={c.data.tests.map((t) => ({ name: name(t), avg: t.metrics.avg_latency_ms, p95: t.metrics.p95_latency_ms, p99: t.metrics.p99_latency_ms }))} />
      <div className="overflow-x-auto">
        <table className="tbl"><thead><tr><th>Metric</th>{c.data.tests.map((t) => <th key={t.id}>{name(t)}</th>)}</tr></thead>
          <tbody>{rows.map(([k, label, f]) => (
            <tr key={k}><td className="text-muted">{label}</td>{c.data!.tests.map((t, i) => {
              const dlt = t.delta_vs_first_pct[k];
              return <td key={t.id}>{f(t.metrics[k])}{i > 0 && dlt != null && <span className="ml-1.5 text-[11px] text-muted">({dlt > 0 ? '+' : ''}{dlt.toFixed(1)}%)</span>}</td>;
            })}</tr>))}</tbody></table>
        <p className="mt-1 text-[11px] text-muted">Percentages are relative to the first selected test.</p>
      </div>
    </div>
  );
}

export default function PerformanceTesting() {
  const meta = usePoll<{ profiles: Record<Profile, string>; k6_available: boolean; running: number | null }>('/api/performance-tests/profiles', 5000);
  const list = usePoll<PerfTest[]>('/api/performance-tests?limit=40', 4000);
  const [profile, setProfile] = useState<Profile>('baseline');
  const [cfg, setCfg] = useState({ vus: 10, duration_s: 60, think_ms: 200, label: '' });
  const [selected, setSelected] = useState<number | null>(null);
  const [cmp, setCmp] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<{ m: string; t: 'good' | 'crit' } | null>(null);

  const choose = (p: (typeof PROFILES)[number]) => { setProfile(p.id); setCfg((c) => ({ ...c, vus: p.vus, duration_s: p.dur })); };
  const start = async () => {
    setBusy(true);
    try {
      const r = await api.post<PerfTest>('/api/performance-tests/start', { profile, ...cfg });
      setSelected(r.id); setToast({ m: `k6 ${profile} test #${r.id} started`, t: 'good' }); list.refresh(); meta.refresh();
    } catch (e) { setToast({ m: (e as Error).message, t: 'crit' }); } finally { setBusy(false); }
  };
  const stop = async (id: number) => {
    try { await api.post(`/api/performance-tests/${id}/stop`); setToast({ m: `Cancelling test #${id}; k6 is writing a partial summary`, t: 'good' }); list.refresh(); }
    catch (e) { setToast({ m: (e as Error).message, t: 'crit' }); }
  };
  const runningId = meta.data?.running ?? null;
  const shown = selected ?? runningId ?? list.data?.[0]?.id ?? null;

  return (
    <div>
      <PageHeader title="Performance Testing" subtitle="Reproducible k6 tests against the DBGuard workload API (order history, payment lookup, catalog, checkout). Each completed summary is stored in PostgreSQL." />
      {meta.data && !meta.data.k6_available && <div className="mb-4"><ErrorBanner message="k6 is not installed on the API host, so tests cannot run. Install k6 or set K6_BINARY." /></div>}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Card title="Test profile">
          <div className="mb-3 grid grid-cols-3 gap-2">
            {PROFILES.map((p) => (
              <button key={p.id} onClick={() => choose(p)} className={`rounded-md border p-2.5 text-left ${profile === p.id ? 'border-accent bg-raised' : 'border-line hover:bg-raised'}`}>
                <div className="text-sm font-semibold">{p.name}</div>
                <div className="mt-0.5 text-[11px] leading-4 text-muted">{meta.data?.profiles[p.id]}</div>
              </button>
            ))}
          </div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Field label="Max VUs"><input type="number" className="input" min={1} value={cfg.vus} onChange={(e) => setCfg({ ...cfg, vus: Number(e.target.value) })} /></Field>
            <Field label="Duration (s)"><input type="number" className="input" min={10} value={cfg.duration_s} onChange={(e) => setCfg({ ...cfg, duration_s: Number(e.target.value) })} /></Field>
            <Field label="Think time (ms)"><input type="number" className="input" min={0} value={cfg.think_ms} onChange={(e) => setCfg({ ...cfg, think_ms: Number(e.target.value) })} /></Field>
            <Field label="Label"><input className="input" placeholder="e.g. before index" value={cfg.label} onChange={(e) => setCfg({ ...cfg, label: e.target.value })} /></Field>
          </div>
          <div className="mt-3 flex items-center gap-2">
            <button className="btn-primary" onClick={start} disabled={busy || !!runningId || meta.data?.k6_available === false}><Play size={14} /> Run test</button>
            {runningId && <button className="btn-danger" onClick={() => stop(runningId)}><Square size={13} /> Cancel #{runningId}</button>}
          </div>
          <div className="mt-3"><Notice>Load is capped by server-side limits on VUs and duration, and the target is always the lab API. Label runs "before index" / "after index" to compare post-optimization performance.</Notice></div>
        </Card>
        <Card title="Compare tests"><CompareView ids={cmp} /></Card>
      </div>

      {shown && <div className="mt-4"><TestDetail key={shown} id={shown} onStop={stop} /></div>}

      <Card title="Test history" className="mt-4" bodyClass="overflow-x-auto">
        <ErrorBanner message={list.error} onRetry={list.refresh} />
        {list.data && !list.data.length ? <Empty title="No tests yet" hint="Choose a profile and run it." /> : (
          <table className="tbl">
            <thead><tr><th>Compare</th><th>#</th><th>Profile</th><th>Label</th><th>Status</th><th>Started</th><th>VUs</th><th>Req</th><th>Req/s</th><th>Err %</th><th>Avg</th><th>p95</th><th>p99</th><th></th></tr></thead>
            <tbody>{(list.data ?? []).map((t) => (
              <tr key={t.id} className={shown === t.id ? 'bg-raised' : ''}>
                <td><input type="checkbox" aria-label={`Compare test ${t.id}`} disabled={t.status === 'running' || t.total_requests == null || (!cmp.includes(t.id) && cmp.length >= 6)}
                  checked={cmp.includes(t.id)} onChange={(e) => setCmp((c) => (e.target.checked ? [...c, t.id] : c.filter((x) => x !== t.id)))} /></td>
                <td>{t.id}</td><td>{t.profile}</td><td className="max-w-[160px] truncate">{t.label || '—'}</td><td><RunStatus status={t.status} /></td>
                <td className="text-xs">{fmt.dateTime(t.started_at)}</td><td>{t.max_vus}</td><td>{fmt.num(t.total_requests)}</td><td>{fmt.num(t.requests_per_sec, 1)}</td>
                <td>{t.error_rate != null ? t.error_rate.toFixed(2) : '—'}</td><td>{fmt.ms(t.avg_latency_ms)}</td><td>{fmt.ms(t.p95_latency_ms)}</td><td>{fmt.ms(t.p99_latency_ms)}</td>
                <td><button className="btn-ghost !py-0.5 text-xs" onClick={() => setSelected(t.id)}>View</button></td>
              </tr>))}</tbody>
          </table>
        )}
      </Card>
      <Toast message={toast?.m ?? null} tone={toast?.t ?? 'good'} onClose={() => setToast(null)} />
    </div>
  );
}

import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Database, Play, Square, Users, Zap } from 'lucide-react';
import { TimeSeriesChart } from '../charts/charts';
import { ScenarioShortcuts, type ShortcutPreset } from '../components/ScenarioShortcuts';
import { Card, Empty, ErrorBanner, Field, Notice, PageHeader, RunStatus, Stat, Toast, fmt } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import { api } from '../services/api';
import type { QueryTemplate, SimMetric, SimulationRun } from '../types';

type Scenario = SimulationRun['scenario'];

const SCENARIOS: { id: Scenario; name: string; Icon: typeof Users; blurb: string }[] = [
  { id: 'concurrent_spike', name: 'A · Concurrent user spike', Icon: Users,
    blurb: 'Virtual users issue app-like reads and writes through a bounded pool, like the FRS registration peak.' },
  { id: 'heavy_query', name: 'B · Heavy query', Icon: Database,
    blurb: 'Allow-listed analytical queries (JOIN, GROUP BY, sort, large filters) like the warehouse sync.' },
  { id: 'connection_pressure', name: 'C · Connection pressure', Icon: Zap,
    blurb: 'Opens a bounded number of extra connections and observes utilization, waits and new-connection latency.' },
];

const SCENARIO_LABEL: Record<Scenario, string> = { concurrent_spike: 'Concurrent spike', heavy_query: 'Heavy query', connection_pressure: 'Connection pressure' };

function num(v: string) { return v === '' ? 0 : Number(v); }

interface FormProps {
  onStart: (cfg: object, label: string) => void;
  busy: boolean;
  initial?: object;
  initialLabel?: string;
}

function SpikeForm({ onStart, busy, initial, initialLabel = '' }: FormProps) {
  const [c, setC] = useState({ virtual_users: 25, ramp_up_s: 10, duration_s: 60, requests_per_user: 0, workload_type: 'mixed', think_time_ms: 50, background_sync: false, ...initial });
  const [label, setLabel] = useState(initialLabel);
  return (
    <form onSubmit={(e) => { e.preventDefault(); onStart(c, label); }} className="space-y-3">
      <div>
        <span className="label">Virtual users</span>
        <div className="flex gap-1.5">
          {[10, 25, 50, 100].map((v) => (
            <button type="button" key={v} onClick={() => setC({ ...c, virtual_users: v })}
              className={`rounded-md border px-3 py-1 text-sm ${c.virtual_users === v ? 'border-accent bg-raised font-semibold' : 'border-line text-muted'}`}>{v}</button>
          ))}
          <input aria-label="Virtual users" type="number" className="input !w-24" min={1} value={c.virtual_users} onChange={(e) => setC({ ...c, virtual_users: num(e.target.value) })} />
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <Field label="Ramp-up (s)"><input type="number" className="input" min={0} value={c.ramp_up_s} onChange={(e) => setC({ ...c, ramp_up_s: num(e.target.value) })} /></Field>
        <Field label="Duration (s)"><input type="number" className="input" min={5} value={c.duration_s} onChange={(e) => setC({ ...c, duration_s: num(e.target.value) })} /></Field>
        <Field label="Requests / user" hint="0 = until duration ends"><input type="number" className="input" min={0} value={c.requests_per_user} onChange={(e) => setC({ ...c, requests_per_user: num(e.target.value) })} /></Field>
        <Field label="Workload type">
          <select className="input" value={c.workload_type} onChange={(e) => setC({ ...c, workload_type: e.target.value })}>
            <option value="mixed">Mixed (70% read / 20% insert / 10% update)</option>
            <option value="select">SELECT</option><option value="insert">INSERT</option><option value="update">UPDATE</option>
          </select>
        </Field>
        <Field label="Think time (ms)"><input type="number" className="input" min={0} value={c.think_time_ms} onChange={(e) => setC({ ...c, think_time_ms: num(e.target.value) })} /></Field>
        <Field label="Simulation label"><input className="input" maxLength={128} placeholder="e.g. FRS peak 100 users" value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={c.background_sync} onChange={(e) => setC({ ...c, background_sync: e.target.checked })} />
        Run the warehouse-sync heavy query in parallel (the incident's second cause)
      </label>
      <button className="btn-primary" disabled={busy}><Play size={14} /> Start simulation</button>
    </form>
  );
}

function HeavyForm({ onStart, busy, initial, initialLabel = '' }: FormProps) {
  const cat = usePoll<{ templates: QueryTemplate[] }>('/api/simulations/catalog', 0);
  const [ids, setIds] = useState<string[]>((initial as { template_ids?: string[] } | undefined)?.template_ids ?? ['revenue_by_category_month']);
  const [c, setC] = useState({ concurrency: 2, duration_s: 60, iterations: 0, capture_plans: true, ...initial });
  const [label, setLabel] = useState(initialLabel);
  const listed = cat.data?.templates ?? [];
  // The catalog only lists heavy templates; keep any other preselected one visible.
  const templates = [...listed, ...ids.filter((id) => !listed.some((t) => t.id === id)).map((id) => ({ id, name: id, pattern: 'Selected by scenario shortcut' }))];
  const toggle = (id: string) => setIds((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  return (
    <form onSubmit={(e) => { e.preventDefault(); onStart({ ...c, template_ids: ids }, label); }} className="space-y-3">
      <ErrorBanner message={cat.error} />
      <div>
        <span className="label">Query templates (predefined; arbitrary SQL is not accepted)</span>
        <div className="grid gap-2 md:grid-cols-2">
          {templates.map((t) => (
            <label key={t.id} className={`flex cursor-pointer gap-2 rounded-md border p-2.5 text-sm ${ids.includes(t.id) ? 'border-accent bg-raised' : 'border-line'}`}>
              <input type="checkbox" checked={ids.includes(t.id)} onChange={() => toggle(t.id)} className="mt-0.5" />
              <span><span className="font-medium">{t.name}</span><span className="block text-xs text-muted">{t.pattern}</span></span>
            </label>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Field label="Concurrency (1–20)"><input type="number" className="input" min={1} max={20} value={c.concurrency} onChange={(e) => setC({ ...c, concurrency: num(e.target.value) })} /></Field>
        <Field label="Duration (s)"><input type="number" className="input" min={5} value={c.duration_s} onChange={(e) => setC({ ...c, duration_s: num(e.target.value) })} /></Field>
        <Field label="Max executions" hint="0 = until duration ends"><input type="number" className="input" min={0} value={c.iterations} onChange={(e) => setC({ ...c, iterations: num(e.target.value) })} /></Field>
        <Field label="Simulation label"><input className="input" maxLength={128} value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={c.capture_plans} onChange={(e) => setC({ ...c, capture_plans: e.target.checked })} />
        Capture EXPLAIN ANALYZE once per template (read-only, statement_timeout applied)
      </label>
      <button className="btn-primary" disabled={busy || !ids.length}><Play size={14} /> Start simulation</button>
    </form>
  );
}

function PressureForm({ onStart, busy, initial, initialLabel = '' }: FormProps) {
  const [c, setC] = useState({ connections: 30, mode: 'active', ramp_up_s: 5, duration_s: 60, sleep_s: 3, hold_s: 3, ...initial });
  const [label, setLabel] = useState(initialLabel);
  return (
    <form onSubmit={(e) => { e.preventDefault(); onStart(c, label); }} className="space-y-3">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <Field label="Extra connections"><input type="number" className="input" min={1} value={c.connections} onChange={(e) => setC({ ...c, connections: num(e.target.value) })} /></Field>
        <Field label="Session behavior">
          <select className="input" value={c.mode} onChange={(e) => setC({ ...c, mode: e.target.value })}>
            <option value="active">Active (pg_sleep queries)</option>
            <option value="idle">Idle (hold connection)</option>
            <option value="idle_in_transaction">Idle in transaction</option>
            <option value="lock_contention">Lock contention (hot row)</option>
          </select>
        </Field>
        <Field label="Ramp-up (s)"><input type="number" className="input" min={0} value={c.ramp_up_s} onChange={(e) => setC({ ...c, ramp_up_s: num(e.target.value) })} /></Field>
        <Field label="Duration (s)"><input type="number" className="input" min={5} value={c.duration_s} onChange={(e) => setC({ ...c, duration_s: num(e.target.value) })} /></Field>
        {c.mode === 'active' && <Field label="Query time per call (s)"><input type="number" step="0.5" className="input" min={0.1} value={c.sleep_s} onChange={(e) => setC({ ...c, sleep_s: num(e.target.value) })} /></Field>}
        {c.mode === 'lock_contention' && <Field label="Lock hold time (s)"><input type="number" step="0.5" className="input" min={0.1} value={c.hold_s} onChange={(e) => setC({ ...c, hold_s: num(e.target.value) })} /></Field>}
        <Field label="Simulation label"><input className="input" maxLength={128} value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
      </div>
      <Notice>The engine never takes the last free slots: the target is clamped so that superuser-reserved slots plus a safety margin stay available for monitoring.</Notice>
      <button className="btn-primary" disabled={busy}><Play size={14} /> Start simulation</button>
    </form>
  );
}

function RunDetail({ runId, onStop }: { runId: number; onStop: (id: number) => void }) {
  const [poll, setPoll] = useState(2000);
  const res = usePoll<{ run: SimulationRun; metrics: SimMetric[] }>(`/api/simulations/${runId}/results`, poll);
  const run = res.data?.run;
  useEffect(() => { if (run && run.status !== 'running') setPoll(0); }, [run]);
  if (!run) return <Card title={`Run #${runId}`}><ErrorBanner message={res.error} /><div className="skeleton h-40" /></Card>;
  const live = run.live;
  const running = run.status === 'running';
  const m = res.data?.metrics ?? [];
  const errors = live?.errors ?? run.errors;
  return (
    <Card title={<span className="flex items-center gap-2">Run #{run.id} · {SCENARIO_LABEL[run.scenario]} {run.label && <span className="font-normal text-muted">— {run.label}</span>} <RunStatus status={run.status} /></span>}
      actions={running ? <button className="btn-danger" onClick={() => onStop(run.id)}><Square size={13} /> Stop</button> : null}>
      {running && live && (
        <div className="mb-3">
          <div className="mb-1 flex justify-between text-xs text-muted"><span>Elapsed {fmt.duration(live.elapsed_s)}</span><span>{fmt.duration(live.remaining_s)} remaining</span></div>
          <div className="h-1.5 overflow-hidden rounded bg-raised"><div className="h-full bg-accent transition-all"
            style={{ width: `${Math.min(100, (100 * live.elapsed_s) / (live.elapsed_s + live.remaining_s || 1))}%` }} /></div>
        </div>
      )}
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-7">
        {running && live ? (<>
          <Stat label="Workers" value={live.active_workers} />
          <Stat label="Operations" value={fmt.num(live.ops_total)} sub={`${fmt.num(live.failed)} failed`} />
          <Stat label="Ops/s (5s)" value={fmt.num(live.ops_per_sec, 1)} />
          <Stat label="Avg latency (5s)" value={fmt.ms(live.avg_latency_ms)} />
          <Stat label="p95 latency (5s)" value={fmt.ms(live.p95_latency_ms)} />
          <Stat label="Peak DB conns" value={live.peak_db_connections || '—'} />
          {run.scenario === 'connection_pressure' && <Stat label="New-conn probe" value={fmt.ms(live.probe_latency_ms)} />}
        </>) : (<>
          <Stat label="Operations" value={fmt.num(run.total_ops)} sub={`${fmt.num(run.success_ops)} ok · ${fmt.num(run.failed_ops)} failed`} />
          <Stat label="Throughput" value={`${fmt.num(run.throughput_ops, 1)}/s`} />
          <Stat label="Avg latency" value={fmt.ms(run.avg_latency_ms)} />
          <Stat label="p50" value={fmt.ms(run.p50_latency_ms)} />
          <Stat label="p95" value={fmt.ms(run.p95_latency_ms)} />
          <Stat label="p99" value={fmt.ms(run.p99_latency_ms)} />
          <Stat label="Peak DB conns" value={run.peak_db_connections ?? '—'} />
        </>)}
      </div>
      {run.result?.note && <div className="mt-3"><Notice tone="warn">{String(run.result.note)}</Notice></div>}
      {run.error_message && <div className="mt-3"><ErrorBanner message={run.error_message} /></div>}
      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <div>
          <h3 className="mb-1 text-xs font-semibold text-muted">Latency during the run</h3>
          <TimeSeriesChart data={m as never} xKey="elapsed_s" xIsTime={false} unit="ms" height={190}
            series={[{ key: 'avg_latency_ms', label: 'Avg (5s window)' }, { key: 'p95_latency_ms', label: 'p95 (5s window)' }]} />
        </div>
        <div>
          <h3 className="mb-1 text-xs font-semibold text-muted">Database sessions during the run</h3>
          <TimeSeriesChart data={m as never} xKey="elapsed_s" xIsTime={false} unit="" height={190}
            series={[{ key: 'db_connections', label: 'DB connections' }, { key: 'db_waiting', label: 'Waiting on locks' }, { key: 'active_workers', label: 'Workers' }]} />
        </div>
      </div>
      {Object.keys(errors ?? {}).length > 0 && (
        <div className="mt-4">
          <h3 className="mb-1 text-xs font-semibold text-muted">Errors by class</h3>
          <div className="flex flex-wrap gap-2">
            {Object.entries(errors).map(([k, v]) => <span key={k} className="rounded border border-line px-2 py-0.5 font-mono text-xs">{k}: {v}</span>)}
          </div>
          {(live?.last_errors ?? run.result?.last_errors ?? []).length > 0 && (
            <pre className="mt-2 max-h-32 overflow-auto rounded bg-raised p-2 text-[11px] text-muted">{(live?.last_errors ?? run.result.last_errors).join('\n')}</pre>
          )}
        </div>
      )}
      {run.scenario === 'heavy_query' && run.result?.per_template && (
        <table className="tbl mt-4">
          <thead><tr><th>Template</th><th>Executions</th><th>Avg</th><th>Max</th><th>Rows</th><th>Plan (EXPLAIN ANALYZE)</th></tr></thead>
          <tbody>{Object.entries(run.result.per_template as Record<string, { count: number; avg_ms: number; max_ms: number; rows: number }>).map(([k, v]) => {
            const p = run.result.plans?.[k];
            return (<tr key={k}><td className="mono">{k}</td><td>{v.count}</td><td>{fmt.ms(v.avg_ms)}</td><td>{fmt.ms(v.max_ms)}</td><td>{fmt.num(v.rows)}</td>
              <td className="text-xs">{p?.analysis_id ? <Link className="text-accent hover:underline" to={`/query-analyzer?analysis=${p.analysis_id}`}>#{p.analysis_id} · {fmt.ms(p.execution_ms)} · cost {fmt.num(p.total_cost)}</Link> : p?.error ?? '—'}</td></tr>);
          })}</tbody>
        </table>
      )}
      {run.scenario === 'connection_pressure' && run.result && (
        <p className="mt-3 text-xs text-muted">Opened {String(run.result.opened ?? 0)} of {String(run.result.target ?? '?')} connections ({String(run.result.open_failures ?? 0)} failures) ·
          new-connection probe avg {fmt.ms(run.result.probe_avg_ms as number)} / max {fmt.ms(run.result.probe_max_ms as number)}</p>
      )}
      {run.scenario === 'concurrent_spike' && run.result?.warehouse_sync_runs != null && (
        <p className="mt-3 text-xs text-muted">Warehouse sync executed {String(run.result.warehouse_sync_runs)} time(s), last {fmt.ms(run.result.warehouse_sync_last_ms as number)}.</p>
      )}
    </Card>
  );
}

export default function SimulationLab() {
  const [scenario, setScenario] = useState<Scenario>('concurrent_spike');
  const runs = usePoll<SimulationRun[]>('/api/simulations?limit=30', 3000);
  const [selected, setSelected] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<{ m: string; t: 'good' | 'crit' } | null>(null);

  const [preset, setPreset] = useState<(ShortcutPreset & { nonce: number }) | null>(null);
  const configRef = useRef<HTMLDivElement>(null);

  const applyPreset = (p: ShortcutPreset) => {
    setScenario(p.scenario);
    setPreset((prev) => ({ ...p, nonce: (prev?.nonce ?? 0) + 1 }));
  };

  const start = async (config: object, label: string, target: Scenario = scenario, resetCase?: string) => {
    setBusy(true);
    try {
      if (resetCase) await api.post(`/api/queries/optimizations/${resetCase}/reset`);
      const r = await api.post<SimulationRun>('/api/simulations/start', { scenario: target, label, config });
      setSelected(r.id);
      setToast({ m: `Simulation #${r.id} started`, t: 'good' });
      runs.refresh();
    } catch (e) {
      setToast({ m: (e as Error).message, t: 'crit' });
    } finally { setBusy(false); }
  };
  const stop = async (id: number) => {
    try {
      await api.post(`/api/simulations/${id}/stop`);
      setToast({ m: `Stop requested for #${id}. Workers are shutting down.`, t: 'good' });
      runs.refresh();
    } catch (e) { setToast({ m: (e as Error).message, t: 'crit' }); }
  };

  const running = (runs.data ?? []).filter((r) => r.status === 'running');
  const active = preset?.scenario === scenario ? preset : null;
  const formProps = { onStart: start, busy, initial: active?.config, initialLabel: active?.label };
  const formKey = `${scenario}-${active?.nonce ?? 0}`;
  const shown = selected ?? running[0]?.id ?? runs.data?.[0]?.id ?? null;

  return (
    <div>
      <PageHeader title="Simulation Lab" subtitle="Generate controlled, bounded workloads against the experimental database and watch them degrade performance. Every run is persisted with its measurements." />
      <ScenarioShortcuts running={running} busy={busy} onStop={stop}
        onMessage={(m, t) => setToast({ m, t })}
        onApply={(p) => { applyPreset(p); configRef.current?.scrollIntoView?.({ behavior: 'smooth' }); }}
        onStart={(p) => { applyPreset(p); void start(p.config, p.label, p.scenario, p.resetCase); }} />
      <div ref={configRef} className="mb-4 grid gap-3 md:grid-cols-3">
        {SCENARIOS.map(({ id, name, Icon, blurb }) => {
          const isRunning = running.some((r) => r.scenario === id);
          return (
            <button key={id} onClick={() => setScenario(id)}
              className={`card p-4 text-left transition-colors ${scenario === id ? '!border-accent' : 'hover:bg-raised'}`}>
              <div className="flex items-center gap-2"><Icon size={17} style={{ color: 'var(--accent)' }} /><span className="font-semibold">{name}</span>
                {isRunning && <span className="ml-auto"><RunStatus status="running" /></span>}</div>
              <p className="mt-1.5 text-xs text-muted">{blurb}</p>
            </button>
          );
        })}
      </div>
      <Card title={`Configure: ${SCENARIOS.find((s) => s.id === scenario)!.name}`} className="mb-4">
        {scenario === 'concurrent_spike' && <SpikeForm key={formKey} {...formProps} />}
        {scenario === 'heavy_query' && <HeavyForm key={formKey} {...formProps} />}
        {scenario === 'connection_pressure' && <PressureForm key={formKey} {...formProps} />}
      </Card>

      {shown && <div className="mb-4"><RunDetail key={shown} runId={shown} onStop={stop} /></div>}

      <Card title="Simulation history" bodyClass="overflow-x-auto">
        <ErrorBanner message={runs.error} onRetry={runs.refresh} />
        {runs.data && !runs.data.length ? <Empty title="No simulations yet" hint="Configure a scenario above and start it." /> : (
          <table className="tbl">
            <thead><tr><th>#</th><th>Scenario</th><th>Label</th><th>Status</th><th>Started</th><th>Ops</th><th>Failed</th><th>Avg</th><th>p95</th><th>Thru/s</th><th></th></tr></thead>
            <tbody>
              {(runs.data ?? []).map((r) => (
                <tr key={r.id} className={shown === r.id ? 'bg-raised' : ''}>
                  <td>{r.id}</td><td>{SCENARIO_LABEL[r.scenario]}</td><td className="max-w-[180px] truncate">{r.label || '—'}</td>
                  <td><RunStatus status={r.status} /></td><td className="text-xs">{fmt.dateTime(r.started_at)}</td>
                  <td>{fmt.num(r.live?.ops_total ?? r.total_ops)}</td><td>{fmt.num(r.live?.failed ?? r.failed_ops)}</td>
                  <td>{fmt.ms(r.avg_latency_ms)}</td><td>{fmt.ms(r.p95_latency_ms)}</td><td>{fmt.num(r.throughput_ops, 1)}</td>
                  <td className="whitespace-nowrap text-right">
                    <button className="btn-ghost !py-0.5 text-xs" onClick={() => setSelected(r.id)}>View</button>
                    {r.status === 'running' && <button className="btn-danger ml-1 !py-0.5 text-xs" onClick={() => stop(r.id)}>Stop</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Toast message={toast?.m ?? null} tone={toast?.t ?? 'good'} onClose={() => setToast(null)} />
    </div>
  );
}

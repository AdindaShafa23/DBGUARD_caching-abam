import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { FlaskConical, Play, RotateCcw } from 'lucide-react';
import { BarCompare } from '../charts/charts';
import { Card, Empty, ErrorBanner, Field, Notice, PageHeader, Skeleton, Stat, StatusBadge, Toast, fmt } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import { api } from '../services/api';
import type { Analysis, Comparison, OptimizationCase, PlanNode, QueryTemplate, Recommendation } from '../types';

const REC_TONE: Record<Recommendation['severity'], string> = { high: 'CRITICAL', medium: 'WARNING', low: 'INFO', info: 'HEALTHY' };

function ParamInputs({ tpl, values, onChange }: { tpl: QueryTemplate; values: Record<string, string | number>; onChange: (v: Record<string, string | number>) => void }) {
  if (!tpl.params.length) return null;
  return (
    <div className="grid grid-cols-2 gap-3">
      {tpl.params.map((p) => (
        <Field key={p.name} label={p.label} hint={p.kind === 'int' ? `${p.min}–${p.max}` : undefined}>
          {p.kind === 'choice' ? (
            <select className="input" value={values[p.name] ?? p.default} onChange={(e) => onChange({ ...values, [p.name]: e.target.value })}>
              {p.choices.map((c) => <option key={c}>{c}</option>)}
            </select>
          ) : (
            <input className="input" type={p.kind === 'int' ? 'number' : 'text'} value={values[p.name] ?? p.default}
              onChange={(e) => onChange({ ...values, [p.name]: p.kind === 'int' ? Number(e.target.value) : e.target.value })} />
          )}
        </Field>
      ))}
    </div>
  );
}

export function PlanTree({ nodes, analyzed }: { nodes: PlanNode[]; analyzed: boolean }) {
  const maxT = Math.max(...nodes.map((n) => n.actual_total_time ?? 0), 0.001);
  return (
    <div className="overflow-x-auto">
      <table className="tbl">
        <thead><tr><th>Node</th><th>Cost</th><th>Est. rows</th>{analyzed && <><th>Actual rows</th><th>Loops</th><th className="w-40">Time</th></>}</tr></thead>
        <tbody>
          {nodes.map((n, i) => {
            const isSeq = n.node_type === 'Seq Scan';
            const isIdx = !!n.index_name;
            return (
              <tr key={i}>
                <td>
                  <div style={{ paddingLeft: n.depth * 16 }}>
                    <span className="mr-1 text-muted">{n.depth ? '└' : ''}</span>
                    <span className="font-medium" style={{ color: isSeq && n.relation && ['transactions', 'transaction_items'].includes(n.relation) ? 'var(--warn)' : isIdx ? 'var(--good)' : undefined }}>
                      {n.node_type}</span>
                    {n.join_type && <span className="text-muted"> ({n.join_type})</span>}
                    {n.relation && <span className="text-muted"> on <span className="font-mono">{n.relation}</span></span>}
                    {n.index_name && <span className="text-muted"> using <span className="font-mono">{n.index_name}</span></span>}
                    {n.filter && <div className="mt-0.5 max-w-[260px] truncate font-mono text-[11px] text-muted" title={n.filter}>{n.filter}</div>}
                    {n.rows_removed_by_filter ? <div className="text-[11px] text-muted">rows removed by filter: {fmt.num(n.rows_removed_by_filter)}</div> : null}
                    {n.sort_method && <div className="text-[11px] text-muted">sort: {n.sort_method} ({n.sort_space_type})</div>}
                  </div>
                </td>
                <td>{fmt.num(n.total_cost, 1)}</td><td>{fmt.num(n.plan_rows)}</td>
                {analyzed && <><td>{fmt.num(n.actual_rows)}</td><td>{fmt.num(n.loops)}</td>
                  <td><div className="flex items-center gap-2"><div className="h-2 flex-1 rounded bg-raised"><div className="h-2 rounded" style={{ width: `${(100 * (n.actual_total_time ?? 0)) / maxT}%`, background: 'var(--s1)' }} /></div>
                    <span className="w-16 text-right text-xs">{fmt.ms(n.actual_total_time)}</span></div></td></>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function AnalysisView({ a }: { a: Analysis }) {
  const [raw, setRaw] = useState(false);
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
        <Stat label="Execution" value={a.analyzed ? fmt.ms(a.execution_ms) : 'not executed'} sub={a.analyzed ? 'EXPLAIN ANALYZE' : 'EXPLAIN only (estimate)'} />
        <Stat label="Planning" value={fmt.ms(a.planning_ms)} />
        <Stat label="Estimated cost" value={fmt.num(a.total_cost, 1)} />
        <Stat label="Rows" value={a.analyzed ? fmt.num(a.rows_returned) : '—'} />
        <Stat label="Index used" value={a.summary.uses_index ? 'yes' : 'no'} sub={(a.summary.indexes_used ?? []).join(', ') || undefined} />
      </div>
      <div>
        <h3 className="mb-2 text-sm font-semibold">Recommendations (rule-based)</h3>
        <ul className="space-y-2">
          {a.recommendations.map((r) => (
            <li key={r.title} className="rounded-md border border-line p-3">
              <div className="flex items-center gap-2"><StatusBadge status={REC_TONE[r.severity]} /><span className="font-medium">{r.title}</span></div>
              <p className="mt-1 text-sm text-muted">{r.detail}</p>
            </li>
          ))}
        </ul>
      </div>
      <div>
        <div className="mb-2 flex items-center justify-between"><h3 className="text-sm font-semibold">Execution plan</h3>
          <button className="btn-ghost !py-0.5 text-xs" onClick={() => setRaw((r) => !r)}>{raw ? 'Tree view' : 'Raw JSON'}</button></div>
        {raw ? <pre className="max-h-96 overflow-auto rounded bg-raised p-3 text-[11px]">{JSON.stringify(a.plan, null, 2)}</pre>
          : <PlanTree nodes={a.summary.nodes ?? []} analyzed={a.analyzed} />}
      </div>
    </div>
  );
}

function OptimizationLab({ templates, onToast }: { templates: QueryTemplate[]; onToast: (m: string, t: 'good' | 'crit') => void }) {
  const opt = usePoll<{ cases: OptimizationCase[]; comparisons: Comparison[] }>('/api/queries/optimizations', 0);
  const [caseId, setCaseId] = useState('reference_lookup_index');
  const [params, setParams] = useState<Record<string, string | number>>({});
  const [samples, setSamples] = useState(5);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<Comparison | null>(null);
  const c = opt.data?.cases.find((x) => x.id === caseId);
  const tpl = templates.find((t) => t.id === c?.template_id);

  const run = async () => {
    setRunning(true);
    try {
      const r = await api.post<Comparison>('/api/queries/optimizations/run', { case_id: caseId, params, samples, keep_index: true });
      setResult(r);
      onToast(`Experiment finished: ${fmt.ms(r.before_ms)} → ${fmt.ms(r.after_ms)}`, 'good');
      opt.refresh();
    } catch (e) { onToast((e as Error).message, 'crit'); } finally { setRunning(false); }
  };
  const reset = async () => {
    try { await api.post(`/api/queries/optimizations/${caseId}/reset`); onToast('Demo index dropped; table is back to its unoptimized state', 'good'); opt.refresh(); }
    catch (e) { onToast((e as Error).message, 'crit'); }
  };
  const openDetail = async (id: number) => {
    try { setResult(await api.get<Comparison>(`/api/queries/optimizations/${id}`)); } catch (e) { onToast((e as Error).message, 'crit'); }
  };

  return (
    <Card title={<span className="flex items-center gap-2"><FlaskConical size={15} /> Optimization experiment — before / after index</span>}>
      <ErrorBanner message={opt.error} />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
        <div className="space-y-3">
          <Field label="Case">
            <select className="input" value={caseId} onChange={(e) => { setCaseId(e.target.value); setParams({}); }}>
              {opt.data?.cases.map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}
            </select>
          </Field>
          {c && <>
            <p className="text-sm text-muted">{c.explanation}</p>
            <pre className="whitespace-pre-wrap rounded bg-raised p-2 font-mono text-[11px]">{c.index_ddl}</pre>
            <div className="text-xs">Index currently present: <span className="font-semibold">{c.index_present ? 'yes' : 'no'}</span></div>
          </>}
          {tpl && <ParamInputs tpl={tpl} values={params} onChange={setParams} />}
          <Field label="Measured runs per side (median is reported)"><input type="number" min={1} max={20} className="input" value={samples} onChange={(e) => setSamples(Number(e.target.value))} /></Field>
          <div className="flex gap-2">
            <button className="btn-primary" onClick={run} disabled={running}><Play size={14} /> {running ? 'Measuring…' : 'Run experiment'}</button>
            <button className="btn-ghost" onClick={reset} disabled={running || !c?.index_present}><RotateCcw size={14} /> Drop demo index</button>
          </div>
          <p className="text-[11px] text-muted">Steps: drop the index → ANALYZE → warm-up → N × EXPLAIN ANALYZE → CREATE INDEX → ANALYZE → warm-up → N × EXPLAIN ANALYZE. Same query, same parameters, same data.</p>
        </div>
        <div>
          {!result ? <Empty title="No experiment selected" hint="Run the experiment, or pick a previous comparison below." /> : (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
                <Stat label="Before (median)" value={fmt.ms(result.before_ms)} />
                <Stat label="After (median)" value={fmt.ms(result.after_ms)} />
                <Stat label="Difference" value={result.improvement_pct != null ? `${result.improvement_pct > 0 ? '−' : '+'}${Math.abs(result.improvement_pct).toFixed(1)}%` : '—'}
                  sub={result.speedup ? `${result.speedup}× ${result.speedup >= 1 ? 'faster' : 'slower'}` : undefined} />
                <Stat label="Index used after" value={result.index_used_after ? 'yes' : 'no'} />
              </div>
              {result.notes && <Notice tone="warn">{result.notes}</Notice>}
              <BarCompare xKey="run" unit="ms" height={170} series={[{ key: 'before', label: 'Before (no index)' }, { key: 'after', label: 'After (with index)' }]}
                data={result.before_samples.map((b, i) => ({ run: `run ${i + 1}`, before: b, after: result.after_samples[i] }))} />
              {result.before && result.after && (
                <div className="grid gap-3 md:grid-cols-2">
                  {(['before', 'after'] as const).map((k) => (
                    <div key={k} className="rounded-md border border-line p-2">
                      <div className="mb-1 text-xs font-semibold uppercase text-muted">{k} plan · {fmt.ms(result[k]!.execution_ms)}</div>
                      <PlanTree nodes={result[k]!.summary.nodes ?? []} analyzed />
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
      {!!opt.data?.comparisons.length && (
        <table className="tbl mt-4">
          <thead><tr><th>#</th><th>Case</th><th>When</th><th>Before</th><th>After</th><th>Δ</th><th>Index used</th><th></th></tr></thead>
          <tbody>{opt.data.comparisons.slice(0, 8).map((x) => (
            <tr key={x.id}><td>{x.id}</td><td className="mono">{x.case_id}</td><td className="text-xs">{fmt.dateTime(x.created_at)}</td>
              <td>{fmt.ms(x.before_ms)}</td><td>{fmt.ms(x.after_ms)}</td><td>{x.improvement_pct != null ? `${x.improvement_pct.toFixed(1)}%` : '—'}</td>
              <td>{x.index_used_after ? 'yes' : 'no'}</td><td><button className="btn-ghost !py-0.5 text-xs" onClick={() => openDetail(x.id)}>View</button></td></tr>))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

export default function QueryAnalyzer() {
  const [search] = useSearchParams();
  const tpls = usePoll<QueryTemplate[]>('/api/queries/templates', 0);
  const hist = usePoll<Analysis[]>('/api/queries/history?limit=25', 0);
  const slow = usePoll<{ detected: { id: number; detected_at: string; pid: number; query_text: string; duration_s: number; severity: string; application_name: string }[] }>('/api/queries/slow?limit=15', 10000);
  const idx = usePoll<{ table_name: string; index_name: string; idx_scan: number; size_bytes: number; indexdef: string }[]>('/api/queries/indexes', 0);
  const [tplId, setTplId] = useState('revenue_by_category_month');
  const [params, setParams] = useState<Record<string, string | number>>({});
  const [doAnalyze, setDoAnalyze] = useState(true);
  const [busy, setBusy] = useState(false);
  const [current, setCurrent] = useState<Analysis | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [toast, setToast] = useState<{ m: string; t: 'good' | 'crit' } | null>(null);
  const tpl = useMemo(() => tpls.data?.find((t) => t.id === tplId), [tpls.data, tplId]);

  const load = async (id: number) => {
    try { setCurrent(await api.get<Analysis>(`/api/queries/${id}/plan`)); setErr(null); } catch (e) { setErr((e as Error).message); }
  };
  useEffect(() => { const a = search.get('analysis'); if (a) load(Number(a)); }, [search]);

  const analyze = async () => {
    setBusy(true); setErr(null);
    try {
      setCurrent(await api.post<Analysis>('/api/queries/analyze', { template_id: tplId, params, analyze: doAnalyze }));
      hist.refresh(); idx.refresh();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <div>
      <PageHeader title="Query Analyzer" subtitle="EXPLAIN / EXPLAIN ANALYZE of predefined read-only queries, rule-based recommendations, and a measured index optimization experiment." />
      <div className="grid gap-4 xl:grid-cols-[360px_minmax(0,1fr)]">
        <Card title="Analyze a query">
          {!tpls.data ? (tpls.error ? <ErrorBanner message={tpls.error} /> : <Skeleton className="h-40" />) : (
            <div className="space-y-3">
              <Field label="Query template">
                <select className="input" value={tplId} onChange={(e) => { setTplId(e.target.value); setParams({}); }}>
                  {tpls.data.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                </select>
              </Field>
              {tpl && <>
                <p className="text-xs text-muted"><span className="font-medium text-ink">{tpl.pattern}.</span> {tpl.description}</p>
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-raised p-2 font-mono text-[11px]">{tpl.sql}</pre>
                <ParamInputs tpl={tpl} values={params} onChange={setParams} />
              </>}
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={doAnalyze} onChange={(e) => setDoAnalyze(e.target.checked)} />
                EXPLAIN ANALYZE (executes the query in a READ ONLY transaction)</label>
              <button className="btn-primary w-full" onClick={analyze} disabled={busy}><Play size={14} /> {busy ? 'Analyzing…' : 'Analyze'}</button>
            </div>
          )}
        </Card>
        <Card title={current ? `Analysis #${current.id} · ${current.template_id}` : 'Result'}>
          <ErrorBanner message={err} />
          {busy ? <Skeleton className="h-64" /> : current ? <AnalysisView a={current} /> : <Empty title="No analysis yet" hint="Pick a template and press Analyze." />}
        </Card>
      </div>

      <div className="mt-4"><OptimizationLab templates={tpls.data ?? []} onToast={(m, t) => setToast({ m, t })} /></div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card title="Query analysis history" bodyClass="overflow-x-auto">
          {!hist.data?.length ? <Empty title="No analyses yet" /> : (
            <table className="tbl"><thead><tr><th>#</th><th>Template</th><th>Context</th><th>Time</th><th>Cost</th><th></th></tr></thead>
              <tbody>{hist.data.map((h) => (<tr key={h.id}><td>{h.id}</td><td className="mono">{h.template_id}</td><td className="text-xs">{h.context}{h.analyzed ? '' : ' (plan only)'}</td>
                <td>{h.error_message ? <span style={{ color: 'var(--crit)' }}>error</span> : fmt.ms(h.execution_ms)}</td><td>{fmt.num(h.total_cost)}</td>
                <td><button className="btn-ghost !py-0.5 text-xs" onClick={() => load(h.id)}>Open</button></td></tr>))}</tbody></table>)}
        </Card>
        <Card title="Slow queries detected by the agent" bodyClass="overflow-x-auto">
          {!slow.data?.detected.length ? <Empty title="No slow queries logged" hint="The agent logs every active query above the warning threshold." /> : (
            <table className="tbl"><thead><tr><th>When</th><th>PID</th><th>Duration</th><th>Severity</th><th>Query</th></tr></thead>
              <tbody>{slow.data.detected.map((s) => (<tr key={s.id}><td className="text-xs">{fmt.time(s.detected_at)}</td><td>{s.pid}</td><td>{s.duration_s.toFixed(1)}s</td>
                <td><StatusBadge status={s.severity} /></td><td className="mono max-w-[300px] truncate" title={s.query_text}>{s.query_text}</td></tr>))}</tbody></table>)}
        </Card>
      </div>
      <Card title="Indexes on the experimental tables" className="mt-4" bodyClass="overflow-x-auto">
        <table className="tbl"><thead><tr><th>Table</th><th>Index</th><th>Scans</th><th>Size</th><th>Definition</th></tr></thead>
          <tbody>{(idx.data ?? []).filter((i) => ['users', 'products', 'transactions', 'transaction_items'].includes(i.table_name)).map((i) => (
            <tr key={i.index_name}><td className="mono">{i.table_name}</td><td className="mono">{i.index_name}</td><td>{fmt.num(i.idx_scan)}</td><td>{fmt.bytes(i.size_bytes)}</td>
              <td className="mono max-w-[420px] truncate" title={i.indexdef}>{i.indexdef}</td></tr>))}</tbody></table>
      </Card>
      <Toast message={toast?.m ?? null} tone={toast?.t ?? 'good'} onClose={() => setToast(null)} />
    </div>
  );
}

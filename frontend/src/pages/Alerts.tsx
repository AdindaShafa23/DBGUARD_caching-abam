import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { CheckCheck, Pause, Play, RefreshCw, ShieldX } from 'lucide-react';
import { Card, Empty, ErrorBanner, Field, Notice, PageHeader, Stat, StatusBadge, Toast, fmt } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import { api } from '../services/api';
import type { Alert } from '../types';

interface AgentStatus {
  process_alive: boolean; enabled: boolean | null; state: string; heartbeat_age_s?: number | null; instance?: string;
  last_run_at?: string; last_success_at?: string; last_error?: string | null; last_error_at?: string | null;
  cycles?: number; last_cycle_ms?: number | null; errors: { at: string; error: string }[]; email_configured: boolean; mode?: string;
}
interface InterventionResult { id: number; pid: number; action: string; dry_run: boolean; eligible: boolean; executed: boolean; result: string;
  checks: { check: string; ok: boolean; detail: string }[]; intervention_enabled: boolean }
interface InterventionLogResp { enabled: boolean; items: { id: number; created_at: string; pid: number; action: string; dry_run: boolean; executed: boolean; result: string }[] }

function AgentCard({ onToast }: { onToast: (m: string, t: 'good' | 'crit') => void }) {
  const a = usePoll<AgentStatus>('/api/agent/status', 5000);
  const act = async (path: string, msg: string) => {
    try { await api.post(path); onToast(msg, 'good'); a.refresh(); } catch (e) { onToast((e as Error).message, 'crit'); }
  };
  const d = a.data;
  const state = !d ? 'UNKNOWN' : !d.process_alive ? 'CRITICAL' : d.enabled ? (d.state === 'error' ? 'WARNING' : 'HEALTHY') : 'WARNING';
  const label = !d ? 'unknown' : !d.process_alive ? 'offline' : d.enabled ? d.state : 'paused';
  return (
    <Card title="Monitoring agent" actions={<>
      {d?.enabled ? <button className="btn-ghost" onClick={() => act('/api/agent/stop', 'Agent paused')}><Pause size={14} /> Stop</button>
        : <button className="btn-primary" onClick={() => act('/api/agent/start', 'Agent started')}><Play size={14} /> Start</button>}
      <button className="btn-ghost" title="Run one detection cycle now" onClick={() => act('/api/agent/run-once', 'Detection cycle executed')}><RefreshCw size={14} /> Run cycle now</button>
    </>}>
      <ErrorBanner message={a.error} />
      {d && (
        <>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
            <Stat label="Health" value={<span className="flex items-center gap-2"><StatusBadge status={state} /> <span className="text-sm">{label}</span></span>} sub={d.mode} />
            <Stat label="Last execution" value={fmt.time(d.last_run_at ?? null)} sub={d.last_cycle_ms != null ? `${d.last_cycle_ms} ms cycle` : undefined} />
            <Stat label="Last successful collection" value={fmt.time(d.last_success_at ?? null)} />
            <Stat label="Heartbeat" value={d.heartbeat_age_s != null ? `${d.heartbeat_age_s}s ago` : '—'} sub={d.instance} />
            <Stat label="Cycles" value={fmt.num(d.cycles)} />
            <Stat label="E-mail" value={d.email_configured ? 'configured' : 'off'} sub={d.email_configured ? 'SMTP via env' : 'set SMTP_HOST + ALERT_EMAIL'} />
          </div>
          {!d.process_alive && <div className="mt-3"><Notice tone="warn">No heartbeat from the agent process. Start the <span className="font-mono">monitoring_agent</span> service (or run <span className="font-mono">python -m app.agent.runner</span>).</Notice></div>}
          {d.errors.length > 0 && (
            <details className="mt-3"><summary className="cursor-pointer text-xs text-muted">Error log ({d.errors.length})</summary>
              <ul className="mt-1 space-y-1 text-xs">{d.errors.map((e) => <li key={e.at}><span className="text-muted">{fmt.dateTime(e.at)}</span> {e.error}</li>)}</ul></details>
          )}
        </>
      )}
    </Card>
  );
}

function InterventionPanel({ pid, onToast }: { pid: number; onToast: (m: string, t: 'good' | 'crit') => void }) {
  const [res, setRes] = useState<InterventionResult | null>(null);
  const [action, setAction] = useState<'cancel' | 'terminate'>('cancel');
  const [confirm, setConfirm] = useState('');
  const send = async (dry: boolean) => {
    try {
      const r = await api.post<InterventionResult>('/api/interventions', { pid, action, dry_run: dry, confirm: dry ? null : confirm });
      setRes(r); onToast(r.result, r.executed || (dry && r.eligible) ? 'good' : 'crit');
    } catch (e) { onToast((e as Error).message, 'crit'); }
  };
  return (
    <div className="rounded-md border border-line p-3">
      <h4 className="mb-2 flex items-center gap-2 text-sm font-semibold"><ShieldX size={15} /> Guarded intervention · pid {pid}</h4>
      <p className="mb-2 text-xs text-muted"><b>Cancel</b> (pg_cancel_backend) stops the current query and keeps the session. <b>Terminate</b> (pg_terminate_backend) closes the session and rolls back its transaction. Only DBGuard simulation sessions pass the safety checks.</p>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Action"><select className="input" value={action} onChange={(e) => setAction(e.target.value as 'cancel' | 'terminate')}><option value="cancel">cancel</option><option value="terminate">terminate</option></select></Field>
        <button className="btn-ghost" onClick={() => send(true)}>Dry run</button>
        {res?.eligible && res.intervention_enabled && <>
          <Field label={`Type "${action} ${pid}" to confirm`}><input className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
          <button className="btn-danger" disabled={confirm !== `${action} ${pid}`} onClick={() => send(false)}>Execute</button>
        </>}
      </div>
      {res && (
        <div className="mt-2 text-xs">
          <ul className="space-y-0.5">{res.checks.map((c) => <li key={c.check}><span style={{ color: c.ok ? 'var(--good)' : 'var(--crit)' }}>{c.ok ? '✓' : '✗'}</span> {c.check} <span className="text-muted">({c.detail})</span></li>)}</ul>
          <p className="mt-1 font-medium">{res.result}</p>
          {!res.intervention_enabled && res.eligible && <p className="text-muted">Real execution is disabled (INTERVENTION_ENABLED=false); dry-run only.</p>}
        </div>
      )}
    </div>
  );
}

function AlertDetail({ id, onChanged, onToast }: { id: number; onChanged: () => void; onToast: (m: string, t: 'good' | 'crit') => void }) {
  const a = usePoll<Alert>(`/api/alerts/${id}`, 5000);
  if (a.error) return <ErrorBanner message={a.error} />;
  if (!a.data) return <div className="skeleton h-64" />;
  const d = a.data;
  const ack = async () => {
    try { await api.post(`/api/alerts/${id}/acknowledge`, { acknowledged_by: 'dashboard-user' }); onToast(`Alert #${id} acknowledged`, 'good'); a.refresh(); onChanged(); }
    catch (e) { onToast((e as Error).message, 'crit'); }
  };
  const fields: [string, string][] = [
    ['Alert ID', `#${d.id}`], ['Timestamp', fmt.dateTime(d.created_at)], ['Last seen', fmt.dateTime(d.last_seen_at)],
    ['Database', d.database_name], ['Metric', d.metric_name],
    ['Observed', `${fmt.num(d.observed_value, 2)} ${d.unit}`], ['Threshold', `${fmt.num(d.threshold, 2)} ${d.unit}`],
    ['Query ID', d.query_id ?? '—'], ['Occurrences', String(d.occurrences)],
    ['Status', d.resolved_at ? `resolved ${fmt.dateTime(d.resolved_at)}` : 'open'],
    ['Acknowledged', d.acknowledged ? `yes, by ${d.acknowledged_by} at ${fmt.dateTime(d.acknowledged_at)}` : 'no'], ['E-mail', d.email_status],
  ];
  return (
    <div className="space-y-3">
      <div className="flex items-start gap-2"><StatusBadge status={d.severity} size="lg" /><h3 className="flex-1 text-base font-semibold">{d.title}</h3>
        {!d.acknowledged && <button className="btn-primary" onClick={ack}><CheckCheck size={14} /> Acknowledge</button>}</div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-sm">{fields.map(([k, v]) => (<div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="break-words">{v}</dd></div>))}</dl>
      <div><h4 className="mb-1 text-xs font-semibold uppercase text-muted">Description</h4><p className="break-words text-sm">{d.description}</p></div>
      <div className="rounded-md border border-line bg-raised p-3"><h4 className="mb-1 text-xs font-semibold uppercase text-muted">Recommended action</h4><p className="text-sm">{d.recommended_action}</p></div>
      {d.pid && !d.resolved_at && <InterventionPanel pid={d.pid} onToast={onToast} />}
    </div>
  );
}

export default function Alerts() {
  const [search, setSearch] = useSearchParams();
  const [status, setStatus] = useState<'open' | 'resolved' | 'all'>('all');
  const [severity, setSeverity] = useState('');
  const q = `/api/alerts?status=${status}${severity ? `&severity=${severity}` : ''}&limit=200`;
  const list = usePoll<Alert[]>(q, 5000);
  const log = usePoll<InterventionLogResp>('/api/interventions?limit=10', 10000);
  const [sel, setSel] = useState<number | null>(search.get('id') ? Number(search.get('id')) : null);
  const [toast, setToast] = useState<{ m: string; t: 'good' | 'crit' } | null>(null);
  useEffect(() => { const id = search.get('id'); if (id) setSel(Number(id)); }, [search]);
  const onToast = (m: string, t: 'good' | 'crit') => { setToast({ m, t }); log.refresh(); };
  const items = list.data ?? [];
  const counts = { CRITICAL: 0, WARNING: 0, INFO: 0 } as Record<string, number>;
  items.filter((a) => !a.resolved_at && !a.acknowledged).forEach((a) => { counts[a.severity] += 1; });

  return (
    <div>
      <PageHeader title="Alerts & Incidents" subtitle="Incidents raised by the automated monitoring agent from real PostgreSQL statistics. Alerts are deduplicated by key and auto-resolve when the condition clears." />
      <AgentCard onToast={onToast} />
      <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <Card title={<span>Alerts <span className="ml-2 text-xs font-normal text-muted">open & unacknowledged: {counts.CRITICAL} critical · {counts.WARNING} warning · {counts.INFO} info</span></span>}
          actions={<>
            <select aria-label="Status filter" className="input !w-auto !py-1 text-xs" value={status} onChange={(e) => setStatus(e.target.value as typeof status)}>
              <option value="all">All</option><option value="open">Open</option><option value="resolved">Resolved</option></select>
            <select aria-label="Severity filter" className="input !w-auto !py-1 text-xs" value={severity} onChange={(e) => setSeverity(e.target.value)}>
              <option value="">Any severity</option><option>CRITICAL</option><option>WARNING</option><option>INFO</option></select>
          </>} bodyClass="max-h-[640px] overflow-y-auto">
          <ErrorBanner message={list.error} onRetry={list.refresh} />
          {list.data && !items.length ? <Empty title="No alerts match" hint="Run a simulation; the agent raises alerts when thresholds are crossed." /> : (
            <table className="tbl">
              <thead><tr><th>Severity</th><th>Alert</th><th>Observed</th><th>When</th><th>State</th></tr></thead>
              <tbody>{items.map((a) => (
                <tr key={a.id} onClick={() => { setSel(a.id); setSearch({ id: String(a.id) }); }} className={`cursor-pointer hover:bg-raised ${sel === a.id ? 'bg-raised' : ''}`}>
                  <td><StatusBadge status={a.severity} /></td>
                  <td><div className="font-medium">{a.title}</div><div className="text-[11px] text-muted">{a.metric_name} · #{a.id}{a.occurrences > 1 ? ` · seen ${a.occurrences}×` : ''}</div></td>
                  <td className="whitespace-nowrap">{fmt.num(a.observed_value, 1)} {a.unit}</td>
                  <td className="whitespace-nowrap text-xs">{fmt.dateTime(a.created_at)}</td>
                  <td className="text-xs">{a.resolved_at ? 'resolved' : 'open'}{a.acknowledged ? ' · ack' : ''}</td>
                </tr>))}</tbody>
            </table>
          )}
        </Card>
        <Card title="Incident details">
          {sel ? <AlertDetail key={sel} id={sel} onChanged={list.refresh} onToast={onToast} /> : <Empty title="Select an alert" hint="Details, recommended action and the guarded intervention panel appear here." />}
        </Card>
      </div>
      <Card title="Intervention log" className="mt-4" bodyClass="">
        {!log.data?.items.length ? <Empty title="No intervention requests yet" hint="Dry runs and executions are all recorded here." /> : (
          <table className="tbl"><thead><tr><th>#</th><th>When</th><th>PID</th><th>Action</th><th>Mode</th><th>Result</th></tr></thead>
            <tbody>{log.data.items.map((i) => (<tr key={i.id}><td>{i.id}</td><td className="text-xs">{fmt.dateTime(i.created_at)}</td><td>{i.pid}</td><td>{i.action}</td>
              <td>{i.dry_run ? 'dry-run' : 'execute'}</td><td className="text-xs">{i.result}</td></tr>))}</tbody></table>)}
      </Card>
      <Toast message={toast?.m ?? null} tone={toast?.t ?? 'good'} onClose={() => setToast(null)} />
    </div>
  );
}

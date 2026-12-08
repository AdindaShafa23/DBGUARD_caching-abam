import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Download, FileText, Loader2, Mail, Printer } from 'lucide-react';
import { Card, Empty, ErrorBanner, Field, PageHeader, StatusBadge, Toast, fmt } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import { api } from '../services/api';

export interface ReportSummary {
  critical_incidents: number; warning_incidents: number; info_incidents: number; total_alerts: number;
  peak_connection_utilization_pct: number | null; slow_queries_detected: number; slow_query_patterns: number;
  database_status: 'Recovered' | 'Ongoing' | 'Degraded'; duration_s: number; deadlocks: number | null;
  longest_query_s: number | null;
}
export interface ReportListItem {
  id: number; created_at: string; updated_at: string; status: 'ongoing' | 'recovered' | 'window'; trigger: 'auto' | 'manual';
  started_at: string; ended_at: string | null; title: string; summary: ReportSummary; follow_ups: number;
  healthy_checks: number; recovery_cycles_required: number; email_status: string; email_sent_at: string | null;
}
interface ProblemQuery { query: string; query_id: string | null; sessions: number; max_duration_s: number; applications: string[]; waits: string[]; severity: string }
interface Workload { type: 'simulation' | 'k6'; id: number; scenario: string; label: string; detail: string; status: string }
interface ReportFull extends ReportListItem {
  markdown: string;
  content: {
    root_causes: { title: string; evidence: string }[];
    impact: string[];
    problem_queries: ProblemQuery[];
    problem_connections: { application_name: string; peak_connections: number }[];
    workloads: Workload[];
    automated_response: string[];
    recovery: { state: string; text: string };
    recommendations: string[];
    timeline: { at: string; event: string }[];
    alerts: { id: number; severity: string; title: string; created_at: string; resolved_at: string | null }[];
    note: string;
  };
}

const STATE_TONE: Record<string, string> = { Recovered: 'HEALTHY', Ongoing: 'WARNING', Degraded: 'CRITICAL' };

function Headline({ label, value, tone }: { label: string; value: React.ReactNode; tone?: string }) {
  return (
    <div className="rounded-lg border border-line bg-raised p-4">
      <div className="text-3xl font-semibold tracking-tight" style={tone ? { color: tone } : undefined}>{value}</div>
      <div className="mt-1 text-xs text-muted">{label}</div>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="report-section">
      <h3 className="mb-2 text-sm font-semibold uppercase tracking-wide text-muted">{title}</h3>
      {children}
    </section>
  );
}

function ReportView({ id, onToast }: { id: number; onToast: (m: string, t: 'good' | 'crit') => void }) {
  const [poll, setPoll] = useState(5000);
  const r = usePoll<ReportFull>(`/api/reports/${id}`, poll);
  useEffect(() => { if (r.data && r.data.status !== 'ongoing') setPoll(0); }, [r.data]);
  const [sending, setSending] = useState(false);
  if (r.error && !r.data) return <ErrorBanner message={r.error} onRetry={r.refresh} />;
  if (!r.data) return <div className="skeleton h-96" />;
  const d = r.data;
  const c = d.content;
  const s = d.summary;
  const ongoing = d.status === 'ongoing';

  const download = () => {
    const blob = new Blob([d.markdown], { type: 'text/markdown;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `dbguard-incident-${d.id}.md`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  const email = async () => {
    setSending(true);
    try { await api.post(`/api/reports/${d.id}/email`); onToast('Incident summary e-mailed', 'good'); r.refresh(); }
    catch (e) { onToast((e as Error).message, 'crit'); } finally { setSending(false); }
  };

  return (
    <article className="card p-5 report-print" data-testid="report-view">
      <div className="no-print mb-4 flex flex-wrap items-center justify-end gap-2">
        <button className="btn-ghost" onClick={download}><Download size={14} /> Markdown</button>
        <button className="btn-ghost" onClick={() => window.print()}><Printer size={14} /> Print / PDF</button>
        <button className="btn-ghost" onClick={email} disabled={sending || ongoing} title={ongoing ? 'Sent automatically when the incident recovers' : undefined}>
          <Mail size={14} /> E-mail</button>
      </div>

      <header className="mb-5">
        <div className="text-xs font-semibold uppercase tracking-wider text-accent">DBGuard — Incident Summary</div>
        <h2 className="mt-1 text-xl font-semibold">{d.title}</h2>
        <p className="mt-1 text-sm text-muted">
          {fmt.dateTime(d.started_at)} → {d.ended_at ? fmt.dateTime(d.ended_at) : 'now'} · {fmt.duration(s.duration_s)} ·{' '}
          {d.trigger === 'auto' ? 'generated automatically by the monitoring agent' : 'generated on request'}
        </p>
        {ongoing && (
          <div className="no-print mt-3 flex items-center gap-2 rounded-md border px-3 py-2 text-sm" style={{ borderColor: 'var(--warn)' }}>
            <Loader2 size={14} className="animate-spin" style={{ color: 'var(--warn)' }} />
            Incident in progress. The agent updates this report every cycle (follow-up #{d.follow_ups}); healthy checks {d.healthy_checks}/{d.recovery_cycles_required} before it is closed as recovered.
          </div>
        )}
      </header>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Headline label="Critical incidents" value={s.critical_incidents} tone={s.critical_incidents ? 'var(--crit)' : undefined} />
        <Headline label="Peak connection utilization" value={s.peak_connection_utilization_pct != null ? `${fmt.num(s.peak_connection_utilization_pct, 0)}%` : '—'} />
        <Headline label="Slow queries detected" value={fmt.num(s.slow_queries_detected)} />
        <Headline label="Database status" value={<span className="flex items-center gap-2 text-2xl">{s.database_status}</span>}
          tone={s.database_status === 'Recovered' ? 'var(--good)' : s.database_status === 'Ongoing' ? 'var(--warn)' : 'var(--crit)'} />
      </div>
      <p className="mt-2 text-xs text-muted">
        Alerts by severity: <b>{s.critical_incidents}</b> critical · <b>{s.warning_incidents}</b> warning · <b>{s.info_incidents}</b> info
        {s.deadlocks ? <> · <b>{s.deadlocks}</b> deadlocks</> : null}
        {s.longest_query_s ? <> · longest query <b>{fmt.num(s.longest_query_s, 1)} s</b></> : null}
      </p>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Section title="Root cause">
          <ul className="space-y-2 text-sm">{c.root_causes.map((x) => (
            <li key={x.title}><span className="font-semibold">{x.title}.</span> <span className="text-muted">{x.evidence}</span></li>))}</ul>
        </Section>
        <Section title="Impact">
          <ul className="list-disc space-y-1 pl-5 text-sm">{c.impact.map((x) => <li key={x}>{x}</li>)}</ul>
        </Section>
      </div>

      <div className="mt-6">
        <Section title="Problematic queries">
          {!c.problem_queries.length ? <p className="text-sm text-muted">No query exceeded the slow-query threshold.</p> : (
            <div className="overflow-x-auto"><table className="tbl">
              <thead><tr><th>Query (literals masked)</th><th>Sessions</th><th>Max duration</th><th>Waiting on</th><th>Application</th></tr></thead>
              <tbody>{c.problem_queries.map((q) => (
                <tr key={q.query}><td className="mono max-w-[440px] whitespace-normal break-words">{q.query}</td><td>{q.sessions}</td>
                  <td className="font-semibold">{fmt.num(q.max_duration_s, 1)} s</td><td className="text-xs">{q.waits.join(', ') || 'CPU / I/O'}</td>
                  <td className="mono">{q.applications.join(', ')}</td></tr>))}</tbody>
            </table></div>)}
        </Section>
      </div>

      {(c.problem_connections.length > 0 || c.workloads.length > 0) && (
        <div className="mt-6"><Section title="Problematic connections & workloads">
          <ul className="space-y-1 text-sm">
            {c.problem_connections.map((p) => <li key={p.application_name}><span className="mono">{p.application_name}</span>: up to {p.peak_connections} connections</li>)}
            {c.workloads.map((w) => (
              <li key={`${w.type}${w.id}`}>{w.type === 'simulation' ? 'Simulation' : 'k6 test'} #{w.id} <b>{w.label || w.scenario}</b>: {w.detail} <span className="text-muted">({w.status})</span>
                {' '}<Link className="no-print text-xs text-accent hover:underline" to={w.type === 'simulation' ? '/simulation' : '/performance-testing'}>open</Link></li>))}
          </ul>
        </Section></div>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Section title="Automated response">
          <ul className="list-disc space-y-1 pl-5 text-sm">{c.automated_response.map((x) => <li key={x}>{x}</li>)}</ul>
        </Section>
        <div className="space-y-6">
          <Section title="Recovery status">
            <div className="flex items-start gap-3 text-sm"><StatusBadge status={STATE_TONE[c.recovery.state] ?? 'UNKNOWN'} /><span><b>{c.recovery.state}.</b> {c.recovery.text}</span></div>
          </Section>
          <Section title="Recommendation">
            <ul className="list-disc space-y-1 pl-5 text-sm">{c.recommendations.map((x) => <li key={x}>{x}</li>)}</ul>
          </Section>
        </div>
      </div>

      {c.timeline.length > 0 && (
        <div className="mt-6"><Section title="Timeline">
          <ol className="space-y-1 border-l border-line pl-4 text-sm">{c.timeline.map((e, i) => (
            <li key={i}><span className="mr-2 font-mono text-xs text-muted">{fmt.time(e.at)}</span>{e.event}</li>))}</ol>
        </Section></div>
      )}
      <p className="mt-6 text-[11px] text-muted">{c.note} E-mail: {d.email_status}{d.email_sent_at ? ` (${fmt.dateTime(d.email_sent_at)})` : ''}.</p>
    </article>
  );
}

export default function Reports() {
  const [search, setSearch] = useSearchParams();
  const list = usePoll<ReportListItem[]>('/api/reports?limit=50', 5000);
  const [minutes, setMinutes] = useState(30);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<{ m: string; t: 'good' | 'crit' } | null>(null);
  const selected = search.get('id') ? Number(search.get('id')) : list.data?.[0]?.id ?? null;

  const generate = async () => {
    setBusy(true);
    try {
      const r = await api.post<ReportListItem>('/api/reports/generate', { minutes });
      setSearch({ id: String(r.id) }); list.refresh(); setToast({ m: `Report #${r.id} generated for the last ${minutes} minutes`, t: 'good' });
    } catch (e) { setToast({ m: (e as Error).message, t: 'crit' }); } finally { setBusy(false); }
  };

  return (
    <div>
      <div className="no-print">
        <PageHeader title="Incident Reports"
          subtitle="The monitoring agent opens a report when degradation starts, follows it up on every cycle, and closes it once the database has recovered. The summary is then e-mailed. Every figure comes from data DBGuard recorded." />
      </div>
      <div className="grid gap-4 xl:grid-cols-[300px_minmax(0,1fr)]">
        <div className="no-print space-y-4">
          <Card title="Generate on request">
            <div className="flex items-end gap-2">
              <Field label="Last N minutes"><input type="number" min={1} max={1440} className="input" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} /></Field>
              <button className="btn-primary" onClick={generate} disabled={busy}><FileText size={14} /> Generate</button>
            </div>
          </Card>
          <Card title="Reports" bodyClass="max-h-[640px] overflow-y-auto">
            <ErrorBanner message={list.error} onRetry={list.refresh} />
            {list.data && !list.data.length ? <Empty title="No incidents yet" hint="Run a simulation in the Simulation Lab; the agent will open a report automatically." /> : (
              <ul className="divide-y divide-line">
                {(list.data ?? []).map((r) => (
                  <li key={r.id}>
                    <button onClick={() => setSearch({ id: String(r.id) })}
                      className={`block w-full px-4 py-3 text-left hover:bg-raised ${selected === r.id ? 'bg-raised' : ''}`}>
                      <div className="flex items-center gap-2">
                        <StatusBadge status={r.status === 'ongoing' ? 'WARNING' : r.summary.critical_incidents ? 'CRITICAL' : 'HEALTHY'} />
                        <span className="text-xs text-muted">#{r.id} · {r.status === 'ongoing' ? 'ongoing' : r.status === 'window' ? 'on request' : 'recovered'}</span>
                      </div>
                      <div className="mt-1 text-sm font-medium leading-5">{r.title}</div>
                      <div className="mt-0.5 text-[11px] text-muted">{fmt.dateTime(r.started_at)} · {fmt.duration(r.summary.duration_s)} · {r.summary.critical_incidents} critical · {r.summary.slow_queries_detected} slow queries</div>
                    </button>
                  </li>))}
              </ul>
            )}
          </Card>
        </div>
        <div>{selected ? <ReportView key={selected} id={selected} onToast={(m, t) => setToast({ m, t })} /> :
          <Card><Empty title="Select a report" /></Card>}</div>
      </div>
      <Toast message={toast?.m ?? null} tone={toast?.t ?? 'good'} onClose={() => setToast(null)} />
    </div>
  );
}

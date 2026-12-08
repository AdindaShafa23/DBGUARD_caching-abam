import { useEffect, useState } from 'react';
import { Save } from 'lucide-react';
import { Card, ErrorBanner, PageHeader, Skeleton, StatusBadge, Toast } from '../components/ui';
import { usePoll } from '../hooks/usePoll';
import { api } from '../services/api';

interface SettingsResp {
  thresholds: Record<string, number>;
  bounds: Record<string, { min: number; max: number; description: string }>;
  environment: Record<string, string | number | boolean | null>;
}

const GROUPS: { title: string; keys: string[] }[] = [
  { title: 'Alert thresholds', keys: ['slow_query_warning_s', 'slow_query_critical_s', 'connection_warning_pct', 'connection_critical_pct', 'lock_wait_warning_s', 'cache_hit_warning_pct'] },
  { title: 'Monitoring', keys: ['monitoring_interval_s', 'alert_cooldown_s'] },
  { title: 'Simulation & safety limits', keys: ['max_virtual_users', 'max_simulation_duration_s', 'max_connection_pressure', 'statement_timeout_ms'] },
];

export default function Settings() {
  const s = usePoll<SettingsResp>('/api/settings', 0);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ m: string; t: 'good' | 'crit' } | null>(null);
  useEffect(() => {
    if (s.data) setVals(Object.fromEntries(Object.entries(s.data.thresholds).map(([k, v]) => [k, String(v)])));
  }, [s.data]);

  const dirty = s.data ? Object.entries(vals).filter(([k, v]) => String(s.data!.thresholds[k]) !== v) : [];
  const save = async () => {
    setSaving(true);
    try {
      await api.put('/api/settings/thresholds', { values: Object.fromEntries(dirty.map(([k, v]) => [k, Number(v)])) });
      setToast({ m: 'Settings saved. The agent picks them up on its next cycle.', t: 'good' });
      s.refresh();
    } catch (e) { setToast({ m: (e as Error).message, t: 'crit' }); } finally { setSaving(false); }
  };

  if (!s.data) return <div><PageHeader title="Settings" /><ErrorBanner message={s.error} onRetry={s.refresh} />{!s.error && <Skeleton className="h-96" />}</div>;
  const env = s.data.environment;
  return (
    <div>
      <PageHeader title="Settings" subtitle="Thresholds and limits are stored in PostgreSQL and shared by the API and the monitoring agent. Secrets are configured only through environment variables and are never shown here."
        actions={<button className="btn-primary" disabled={!dirty.length || saving} onClick={save}><Save size={14} /> Save {dirty.length ? `(${dirty.length})` : ''}</button>} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          {GROUPS.map((g) => (
            <Card key={g.title} title={g.title}>
              <div className="grid gap-3 md:grid-cols-2">
                {g.keys.map((k) => {
                  const b = s.data!.bounds[k];
                  return (
                    <label key={k} className="block">
                      <span className="label font-mono">{k}</span>
                      <input className="input" type="number" step="any" min={b.min} max={b.max} value={vals[k] ?? ''} onChange={(e) => setVals({ ...vals, [k]: e.target.value })} />
                      <span className="mt-0.5 block text-[11px] text-muted">{b.description} · range {b.min}–{b.max}</span>
                    </label>
                  );
                })}
              </div>
            </Card>
          ))}
        </div>
        <Card title="Environment & connections">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
            <dt className="text-muted">Environment</dt><dd>{String(env.name)}</dd>
            <dt className="text-muted">Database</dt><dd className="flex items-center gap-2"><span className="font-mono">{String(env.database)}</span>
              <StatusBadge status={env.database_up ? 'HEALTHY' : 'CRITICAL'} />{env.database_latency_ms != null && <span className="text-xs text-muted">{String(env.database_latency_ms)} ms</span>}</dd>
            {env.database_error && <><dt className="text-muted">DB error</dt><dd className="text-xs">{String(env.database_error)}</dd></>}
            <dt className="text-muted">Prometheus</dt><dd><a className="text-accent hover:underline" href={String(env.prometheus_url)} target="_blank" rel="noreferrer">{String(env.prometheus_url)}</a></dd>
            <dt className="text-muted">Grafana</dt><dd><a className="text-accent hover:underline" href={String(env.grafana_url)} target="_blank" rel="noreferrer">{String(env.grafana_url)}</a></dd>
            <dt className="text-muted">Agent mode</dt><dd>{String(env.agent_mode)}</dd>
            <dt className="text-muted">Dashboard sampler</dt><dd>every {String(env.sampler_interval_s)}s</dd>
            <dt className="text-muted">k6</dt><dd>{env.k6_available ? 'available' : 'not installed'}</dd>
            <dt className="text-muted">E-mail alerts</dt><dd>{env.email_configured ? `on → ${env.alert_email} via ${env.smtp_host}` : 'off (set SMTP_HOST and ALERT_EMAIL)'}</dd>
            <dt className="text-muted">Intervention</dt><dd>{env.intervention_enabled ? 'execution enabled (confirmation required)' : 'dry-run only'}</dd>
          </dl>
        </Card>
      </div>
      <Toast message={toast?.m ?? null} tone={toast?.t ?? 'good'} onClose={() => setToast(null)} />
    </div>
  );
}

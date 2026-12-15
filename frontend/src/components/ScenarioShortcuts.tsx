import { useState } from 'react';
import { Play, SlidersHorizontal, Square, Wrench } from 'lucide-react';
import { api } from '../services/api';
import type { Comparison, SimulationRun } from '../types';
import { fmt } from './ui';

type Mode = SimulationRun['scenario'];
type Values = Record<string, number>;

export interface ShortcutPreset {
  scenario: Mode;
  label: string;
  config: object;
  /** Optimization case whose demo index is dropped before the run (reproduces the "before" state). */
  resetCase?: string;
}

interface VarField { key: string; min: number; max?: number; }

interface Shortcut {
  id: string;
  title: string;
  scenario: Mode;
  pemicu: string;
  gejala: string;
  alert: string;
  perbaikan: string;
  target: string;
  fields: VarField[];
  defaults: Values;
  build: (v: Values) => object;
  fixCase?: string;
}

const MODE_NAME: Record<Mode, string> = {
  concurrent_spike: 'A · Concurrent user spike',
  heavy_query: 'B · Heavy query',
  connection_pressure: 'C · Connection pressure',
};

const DURATION: VarField = { key: 'duration_s', min: 5 };

const spikeInsert = (v: Values) => ({
  ...v, requests_per_user: 0, workload_type: 'insert', background_sync: false,
});

const holdConnections = (mode: 'active' | 'idle') => (v: Values) => ({
  sleep_s: 3, hold_s: 3, ...v, mode,
});

const SHORTCUTS: Shortcut[] = [
  {
    id: 'missing_index', title: '1. Missing index (seq scan storm)', scenario: 'heavy_query',
    pemicu: 'Index demo reference_code di-DROP, lalu lookup transaksi dijalankan berulang secara paralel.',
    gejala: 'Sequential Scan pada transactions, CPU & I/O naik, latency membesar.',
    alert: 'Query lambat melewati slow_query_warning_s; cek Seq Scan di Query Analyzer.',
    perbaikan: 'FIX: eksperimen CREATE INDEX (reference_code) dengan perbandingan before/after.',
    target: 'template lookup_by_reference',
    fields: [{ key: 'concurrency', min: 1, max: 20 }, DURATION],
    defaults: { concurrency: 20, duration_s: 60 },
    build: (v) => ({ ...v, iterations: 0, capture_plans: true, template_ids: ['lookup_by_reference'] }),
    fixCase: 'reference_lookup_index',
  },
  {
    id: 'war_krs', title: '2. War KRS (row-level lock)', scenario: 'concurrent_spike',
    pemicu: 'Banyak virtual user INSERT transaksi sambil UPDATE stok pada 20 baris "kuota" favorit.',
    gejala: 'Sesi antre menunggu lock (blocking chain), response time naik.',
    alert: 'Lock wait melewati lock_wait_warning_s.',
    perbaikan: 'Perpendek transaksi dan pakai UPDATE atomik bersyarat.',
    target: 'UPDATE products (20 hot rows)',
    fields: [{ key: 'virtual_users', min: 1 }, { key: 'ramp_up_s', min: 0 }, DURATION, { key: 'think_time_ms', min: 0 }],
    defaults: { virtual_users: 100, ramp_up_s: 5, duration_s: 60, think_time_ms: 0 },
    build: spikeInsert,
  },
  {
    id: 'conn_exhaustion', title: '3. Connection exhaustion', scenario: 'connection_pressure',
    pemicu: 'Membuka puluhan koneksi aktif (pg_sleep) dengan cepat.',
    gejala: 'Utilisasi koneksi mendekati max_connections, latency koneksi baru naik.',
    alert: 'Utilisasi melewati connection_warning_pct / connection_critical_pct.',
    perbaikan: 'Batasi connection pool; putus sesi berlebih lewat intervensi agent.',
    target: 'koneksi ekstra, mode=active',
    fields: [{ key: 'connections', min: 1 }, { key: 'ramp_up_s', min: 0 }, DURATION, { key: 'sleep_s', min: 0.1, max: 60 }],
    defaults: { connections: 70, ramp_up_s: 2, duration_s: 60, sleep_s: 3 },
    build: holdConnections('active'),
  },
  {
    id: 'conn_leak', title: '4. Connection leak (idle)', scenario: 'connection_pressure',
    pemicu: 'Koneksi dibuka bertahap lalu ditahan tanpa menjalankan query.',
    gejala: 'Sesi idle menumpuk dan menghabiskan slot backend PostgreSQL.',
    alert: 'Utilisasi koneksi naik walau beban query rendah.',
    perbaikan: 'Tutup koneksi di aplikasi, pakai pool, set idle_session_timeout.',
    target: 'koneksi ekstra, mode=idle',
    fields: [{ key: 'connections', min: 1 }, { key: 'ramp_up_s', min: 0 }, DURATION],
    defaults: { connections: 60, ramp_up_s: 20, duration_s: 180 },
    build: holdConnections('idle'),
  },
  {
    id: 'deadlock', title: '5. Deadlock (urutan lock acak)', scenario: 'concurrent_spike',
    pemicu: 'Tiap transaksi meng-UPDATE 1-3 baris favorit dalam urutan acak, tanpa jeda.',
    gejala: 'Sebagian transaksi gagal dengan deadlock detected (bersifat peluang).',
    alert: 'Cek Errors by class, log PostgreSQL, dan Incident Report.',
    perbaikan: 'Kunci baris dalam urutan yang konsisten (ORDER BY id) dan retry transaksi.',
    target: 'UPDATE products (20 hot rows)',
    fields: [{ key: 'virtual_users', min: 1 }, { key: 'ramp_up_s', min: 0 }, DURATION, { key: 'think_time_ms', min: 0 }],
    defaults: { virtual_users: 60, ramp_up_s: 0, duration_s: 120, think_time_ms: 0 },
    build: spikeInsert,
  },
  {
    id: 'disk_spill', title: '6. Large sort & disk spill', scenario: 'heavy_query',
    pemicu: 'ORDER BY total_amount (tanpa index) dengan OFFSET besar.',
    gejala: 'Sort Method: external merge, temp file di disk, throughput turun.',
    alert: 'Query lambat; cek sort_method di plan EXPLAIN ANALYZE.',
    perbaikan: 'Index pendukung urutan, keyset pagination, atau naikkan work_mem.',
    target: 'template large_sort_recent',
    fields: [{ key: 'concurrency', min: 1, max: 20 }, DURATION, { key: 'days', min: 1, max: 365 }, { key: 'offset', min: 0, max: 100000 }],
    defaults: { concurrency: 6, duration_s: 90, days: 365, offset: 100000 },
    build: ({ days, offset, ...v }) => ({
      ...v, iterations: 0, capture_plans: true, template_ids: ['large_sort_recent'],
      params: { large_sort_recent: { days, offset } },
    }),
  },
];

interface Props {
  running: SimulationRun[];
  busy: boolean;
  onApply: (preset: ShortcutPreset) => void;
  onStart: (preset: ShortcutPreset) => void;
  onStop: (runId: number) => void;
  onMessage: (message: string, tone: 'good' | 'crit') => void;
}

function ShortcutCard({ s, running, busy, onApply, onStart, onStop, onMessage }: Props & { s: Shortcut }) {
  const [values, setValues] = useState<Values>(s.defaults);
  const [fixing, setFixing] = useState(false);
  const [fixResult, setFixResult] = useState<string | null>(null);

  const mine = running.find((r) => r.label === s.title);
  const modeBusy = running.some((r) => r.scenario === s.scenario);
  const preset = (): ShortcutPreset => ({ scenario: s.scenario, label: s.title, config: s.build(values), resetCase: s.fixCase });

  const fix = async () => {
    setFixing(true);
    try {
      const r = await api.post<Comparison>('/api/queries/optimizations/run', { case_id: s.fixCase, samples: 5, keep_index: true });
      const text = `Before ${fmt.ms(r.before_ms)} → after ${fmt.ms(r.after_ms)}${r.index_used_after ? '' : ' (index tidak dipakai planner)'}`;
      setFixResult(text);
      onMessage(`Index dibuat. ${text}`, 'good');
    } catch (e) {
      onMessage((e as Error).message, 'crit');
    } finally { setFixing(false); }
  };

  return (
    <article aria-label={s.title} className={`card flex flex-col p-4 ${mine ? '!border-accent' : ''}`}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold">{s.title}</h3>
          <p className="text-xs text-muted">{MODE_NAME[s.scenario]}</p>
        </div>
        <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${mine ? 'bg-accent text-white' : 'bg-raised text-muted'}`}>{mine ? 'ON' : 'OFF'}</span>
      </div>
      <dl className="mt-3 grid grid-cols-[72px_1fr] gap-x-2 gap-y-1 text-xs">
        <dt className="text-muted">Pemicu</dt><dd>{s.pemicu}</dd>
        <dt className="text-muted">Gejala</dt><dd>{s.gejala}</dd>
        <dt className="text-muted">Alert</dt><dd>{s.alert}</dd>
        <dt className="text-muted">Perbaikan</dt><dd>{s.perbaikan}</dd>
        <dt className="text-muted">Target</dt><dd className="font-mono">{s.target}</dd>
      </dl>
      <div className="mt-auto grid grid-cols-2 gap-2 pt-3">
        {s.fields.map((f) => (
          <label key={f.key} className="block">
            <span className="label font-mono">{f.key}</span>
            <input type="number" className="input" min={f.min} max={f.max} step={f.key === 'sleep_s' ? 0.5 : 1}
              value={values[f.key]} onChange={(e) => setValues({ ...values, [f.key]: Number(e.target.value) })} />
          </label>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" className="btn-primary" disabled={busy || modeBusy}
          title={modeBusy ? 'Mode ini sedang berjalan' : 'Set value lalu jalankan'} onClick={() => onStart(preset())}>
          <Play size={13} /> ON
        </button>
        <button type="button" className="btn-ghost" disabled={!mine} onClick={() => mine && onStop(mine.id)}>
          <Square size={13} /> OFF
        </button>
        <button type="button" className="btn-ghost" onClick={() => onApply(preset())}>
          <SlidersHorizontal size={13} /> Set value
        </button>
        {s.fixCase && (
          <button type="button" className="btn-ghost" disabled={fixing} onClick={fix}>
            <Wrench size={13} /> {fixing ? 'Memproses…' : 'FIX (after)'}
          </button>
        )}
      </div>
      {fixResult && <p className="mt-2 text-xs text-muted">{fixResult}</p>}
    </article>
  );
}

export function ScenarioShortcuts(props: Props) {
  return (
    <section className="mb-4">
      <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">Skenario</h2>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {SHORTCUTS.map((s) => <ShortcutCard key={s.id} s={s} {...props} />)}
      </div>
    </section>
  );
}

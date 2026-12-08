import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';

// Recharts' ResponsiveContainer needs ResizeObserver in jsdom.
class RO { observe() {} unobserve() {} disconnect() {} }
(globalThis as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO;

type Handler = (url: string, init?: RequestInit) => { status?: number; body: unknown } | undefined | null;

function mockFetch(handler: Handler) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const h = handler(url, init);
    if (h === null) throw new TypeError('Failed to fetch');
    const r = h ?? defaults(url)!;
    return new Response(JSON.stringify(r.body), { status: r.status ?? 200, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}

function defaults(url: string): { status?: number; body: unknown } | null {
  if (url.startsWith('/api/health')) return { body: { status: 'ok', environment: 'test-lab', database: { up: true, latency_ms: 1, error: null, name: 'dbguard_lab' } } };
  if (url.startsWith('/api/alerts/summary')) return { body: { open_unacknowledged: { CRITICAL: 2 }, total: 2 } };
  if (url.startsWith('/api/alerts')) return { body: [] };
  if (url.startsWith('/api/reports/')) return { body: REPORT };
  if (url.startsWith('/api/reports')) return { body: [REPORT] };
  if (url.startsWith('/api/agent/status')) return { body: { process_alive: true, enabled: true, state: 'running', errors: [], email_configured: false } };
  if (url.startsWith('/api/interventions')) return { body: { enabled: false, items: [] } };
  if (url.startsWith('/api/simulations/catalog')) return { body: { templates: [], scenarios: {}, default_levels: [10, 25, 50, 100] } };
  if (url.startsWith('/api/simulations')) return { body: [] };
  return { body: {} };
}

const REPORT = {
  id: 4, created_at: '2026-12-08T04:18:18Z', updated_at: '2026-12-08T04:19:19Z', status: 'recovered', trigger: 'auto',
  started_at: '2026-12-08T04:18:18Z', ended_at: '2026-12-08T04:18:49Z', title: 'Degradasi database – Simulasi periode FRS',
  summary: { critical_incidents: 3, warning_incidents: 1, info_incidents: 0, total_alerts: 4, peak_connection_utilization_pct: 85,
    slow_queries_detected: 12, slow_query_patterns: 2, database_status: 'Recovered', duration_s: 31, deadlocks: 2, longest_query_s: 9.5 },
  follow_ups: 7, healthy_checks: 3, recovery_cycles_required: 3, email_status: 'sent', email_sent_at: '2026-12-08T04:19:19Z',
  markdown: '# DBGuard — Incident Summary',
  content: {
    root_causes: [{ title: 'Lonjakan concurrent user / request', evidence: 'Simulasi #22 (60 virtual users)' }],
    impact: ['Hingga 59 sesi menunggu lock secara bersamaan.'],
    problem_queries: [{ query: 'UPDATE products SET stock = stock - $1 WHERE id = $2', query_id: '1', sessions: 12, max_duration_s: 9.5,
      applications: ['dbguard-sim-concurrent_spike-22'], waits: ['Lock/transactionid'], severity: 'CRITICAL' }],
    problem_connections: [], workloads: [], automated_response: ['Mengirim 3 email alert ke dba@lab.local.'],
    recovery: { state: 'Recovered', text: 'Pulih pukul 11:18:49 setelah 31 detik.' },
    recommendations: ['Jadwalkan sinkronisasi warehouse di luar jam sibuk.'], timeline: [], alerts: [], note: 'n',
  },
};

const renderAt = (path: string) => render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);

beforeEach(() => vi.useRealTimers());
afterEach(() => vi.unstubAllGlobals());

describe('navigation', () => {
  it('renders every sidebar section and navigates between pages', async () => {
    mockFetch(() => undefined);
    renderAt('/simulation');
    for (const label of ['Overview', 'Simulation Lab', 'Live Monitoring', 'Query Analyzer', 'Performance Testing', 'Alerts & Incidents', 'Settings']) {
      expect(screen.getByRole('link', { name: new RegExp(label) })).toBeInTheDocument();
    }
    expect(await screen.findByRole('heading', { name: 'Simulation Lab' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: /Alerts & Incidents/ }));
    expect(await screen.findByRole('heading', { name: 'Alerts & Incidents' })).toBeInTheDocument();
  });

  it('shows the database connection indicator and open alert count', async () => {
    mockFetch(() => undefined);
    renderAt('/simulation');
    await waitFor(() => expect(screen.getByTestId('db-indicator')).toHaveTextContent('connected'));
    expect(await screen.findByLabelText('2 open alerts')).toBeInTheDocument();
  });

  it('marks the database unreachable when /api/health fails', async () => {
    mockFetch((url) => (url.startsWith('/api/health') ? { status: 503, body: { detail: 'down' } } : undefined));
    renderAt('/simulation');
    await waitFor(() => expect(screen.getByTestId('db-indicator')).toHaveTextContent('unreachable'));
  });
});

describe('error and empty states', () => {
  it('shows an error banner (not a healthy state) when the overview API fails', async () => {
    mockFetch((url) => (url.startsWith('/api/dashboard') ? { status: 503, body: { detail: 'Database unavailable: connection refused' } } : undefined));
    renderAt('/dashboard');
    expect(await screen.findAllByText(/Database unavailable: connection refused/)).not.toHaveLength(0);
    expect(screen.queryByText('HEALTHY')).not.toBeInTheDocument();
  });

  it('shows a network error when the API is unreachable', async () => {
    mockFetch((url) => (url.startsWith('/api/dashboard') ? null : undefined));
    renderAt('/dashboard');
    expect(await screen.findAllByText(/Cannot reach the DBGuard API/)).not.toHaveLength(0);
  });

  it('renders empty states on the alerts page', async () => {
    mockFetch(() => undefined);
    renderAt('/alerts');
    expect(await screen.findByText('No alerts match')).toBeInTheDocument();
    expect(await screen.findByText('No intervention requests yet')).toBeInTheDocument();
  });
});

describe('simulation controls', () => {
  it('posts the configured scenario when Start is pressed', async () => {
    const calls = mockFetch((url, init) => {
      if (url === '/api/simulations/start' && init?.method === 'POST')
        return { status: 201, body: { id: 7, scenario: 'concurrent_spike', status: 'running', label: '', live: null } };
      return undefined;
    });
    renderAt('/simulation');
    fireEvent.click(await screen.findByRole('button', { name: '50' }));
    fireEvent.click(screen.getByRole('button', { name: /Start simulation/ }));
    await waitFor(() => expect(calls.some((c) => c.url === '/api/simulations/start')).toBe(true));
    const body = JSON.parse(calls.find((c) => c.url === '/api/simulations/start')!.init!.body as string);
    expect(body.scenario).toBe('concurrent_spike');
    expect(body.config.virtual_users).toBe(50);
    expect(await screen.findByText(/Simulation #7 started/)).toBeInTheDocument();
  });

  it('surfaces validation errors from the API', async () => {
    mockFetch((url) => (url === '/api/simulations/start' ? { status: 422, body: { detail: 'virtual_users exceeds the configured limit (100)' } } : undefined));
    renderAt('/simulation');
    fireEvent.click(await screen.findByRole('button', { name: /Start simulation/ }));
    expect(await screen.findByText(/exceeds the configured limit/)).toBeInTheDocument();
  });
});

describe('resilience', () => {
  it('contains a render failure to the page instead of blanking the app', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    mockFetch((url) => (url.startsWith('/api/dashboard/overview') ? { body: { unexpected: true } } : undefined));
    renderAt('/dashboard');
    expect(await screen.findByText('This page failed to render')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Simulation Lab/ })).toBeInTheDocument();
  });
});

describe('incident reports', () => {
  it('renders the automatic incident summary with all sections', async () => {
    mockFetch(() => undefined);
    renderAt('/reports');
    expect(await screen.findByTestId('report-view')).toBeInTheDocument();
    expect(screen.getByText('DBGuard — Incident Summary')).toBeInTheDocument();
    expect(screen.getByText('85%')).toBeInTheDocument();
    for (const section of ['Root cause', 'Impact', 'Problematic queries', 'Automated response', 'Recovery status', 'Recommendation']) {
      expect(screen.getByRole('heading', { name: section })).toBeInTheDocument();
    }
    expect(screen.getByText(/Jadwalkan sinkronisasi warehouse/)).toBeInTheDocument();
    expect(screen.getByText('Lock/transactionid')).toBeInTheDocument();
  });

  it('requests a report for the last N minutes', async () => {
    const calls = mockFetch((url, init) => (url === '/api/reports/generate' && init?.method === 'POST' ? { status: 201, body: { ...REPORT, id: 9, status: 'window' } } : undefined));
    renderAt('/reports');
    fireEvent.click(await screen.findByRole('button', { name: /Generate/ }));
    await waitFor(() => expect(calls.some((c) => c.url === '/api/reports/generate')).toBe(true));
    expect(JSON.parse(calls.find((c) => c.url === '/api/reports/generate')!.init!.body as string)).toEqual({ minutes: 30 });
  });
});

import { useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import ErrorBoundary from '../components/ErrorBoundary';
import {
  Activity, Bell, ChevronsLeft, ChevronsRight, FileText, FlaskConical, Gauge, LayoutDashboard, Moon, SearchCode, Settings, ShieldAlert, Sun,
} from 'lucide-react';
import { usePoll } from '../hooks/usePoll';

const NAV = [
  { to: '/dashboard', label: 'Overview', Icon: LayoutDashboard },
  { to: '/simulation', label: 'Simulation Lab', Icon: FlaskConical },
  { to: '/monitoring', label: 'Live Monitoring', Icon: Activity },
  { to: '/query-analyzer', label: 'Query Analyzer', Icon: SearchCode },
  { to: '/performance-testing', label: 'Performance Testing', Icon: Gauge },
  { to: '/alerts', label: 'Alerts & Incidents', Icon: ShieldAlert },
  { to: '/reports', label: 'Incident Reports', Icon: FileText },
  { to: '/settings', label: 'Settings', Icon: Settings },
];

interface HealthResp {
  status: string;
  environment: string;
  database: { up: boolean; latency_ms: number | null; error: string | null; name: string };
}
interface AlertSummary { open_unacknowledged: Record<string, number> }

function Logo({ collapsed }: { collapsed: boolean }) {
  return (
    <Link to="/dashboard" className="flex items-center gap-2.5 px-1">
      <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden>
        <rect width="32" height="32" rx="7" fill="var(--raised)" />
        <path d="M16 5l9 3.5v6.5c0 5.6-3.8 10.3-9 12-5.2-1.7-9-6.4-9-12V8.5z" fill="none" stroke="var(--accent)" strokeWidth="2.2" />
        <ellipse cx="16" cy="12.5" rx="4.5" ry="1.8" fill="var(--accent)" />
        <path d="M11.5 12.5v6c0 1 2 1.8 4.5 1.8s4.5-.8 4.5-1.8v-6" fill="none" stroke="var(--accent)" strokeWidth="1.6" />
      </svg>
      {!collapsed && (
        <span className="leading-tight">
          <span className="block text-[15px] font-semibold tracking-tight">DBGuard</span>
          <span className="block text-[10px] uppercase tracking-wider text-muted">PostgreSQL Lab</span>
        </span>
      )}
    </Link>
  );
}

export default function AppLayout() {
  const [collapsed, setCollapsed] = useState(() => localStorageGet('dbguard.sidebar') === '1');
  const [theme, setTheme] = useState(() => localStorageGet('dbguard.theme') || 'dark');
  const location = useLocation();
  const health = usePoll<HealthResp>('/api/health', 10000);
  const alerts = usePoll<AlertSummary>('/api/alerts/summary', 10000);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorageSet('dbguard.theme', theme);
  }, [theme]);
  useEffect(() => localStorageSet('dbguard.sidebar', collapsed ? '1' : '0'), [collapsed]);

  const openCount = Object.values(alerts.data?.open_unacknowledged ?? {}).reduce((a, b) => a + b, 0);
  const critical = alerts.data?.open_unacknowledged?.CRITICAL ?? 0;
  // /api/health returns 503 with a body when the DB is down; usePoll surfaces it as an error.
  const dbUp = health.data?.database.up && !health.error;
  const dbState = health.loading && !health.data ? 'checking' : dbUp ? 'connected' : 'unreachable';

  return (
    <div className="flex h-full">
      <aside className={`no-print flex shrink-0 flex-col border-r border-line bg-surface transition-[width] ${collapsed ? 'w-[64px]' : 'w-[232px]'}`}>
        <div className="flex h-14 items-center border-b border-line px-3"><Logo collapsed={collapsed} /></div>
        <nav className="flex-1 space-y-0.5 p-2" aria-label="Main">
          {NAV.map(({ to, label, Icon }) => (
            <NavLink key={to} to={to} title={collapsed ? label : undefined}
              className={({ isActive }) => `flex items-center gap-3 rounded-md px-2.5 py-2 text-sm transition-colors ${
                isActive ? 'bg-raised font-medium text-ink' : 'text-muted hover:bg-raised hover:text-ink'}`}>
              {({ isActive }) => (
                <>
                  <Icon size={17} style={{ color: isActive ? 'var(--accent)' : undefined }} aria-hidden />
                  {!collapsed && <span className="truncate">{label}</span>}
                  {!collapsed && to === '/alerts' && openCount > 0 && (
                    <span className="ml-auto rounded-full px-1.5 text-[11px] font-semibold text-white"
                      style={{ background: critical ? 'var(--crit)' : 'var(--accent)' }}>{openCount}</span>
                  )}
                </>
              )}
            </NavLink>
          ))}
        </nav>
        <button onClick={() => setCollapsed((c) => !c)} className="m-2 flex items-center gap-2 rounded-md px-2.5 py-2 text-xs text-muted hover:bg-raised hover:text-ink"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>
          {collapsed ? <ChevronsRight size={16} /> : <><ChevronsLeft size={16} /> Collapse</>}
        </button>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="no-print flex h-14 shrink-0 items-center gap-3 border-b border-line bg-surface px-5">
          <span className="rounded border border-line px-2 py-0.5 text-[11px] font-medium uppercase tracking-wider text-muted"
            title="All workloads run against this isolated experimental environment">
            env: {health.data?.environment ?? 'lab'}
          </span>
          <span className="flex items-center gap-2 text-xs text-muted" data-testid="db-indicator">
            <span className="relative inline-flex h-2.5 w-2.5">
              {dbState === 'connected' && <span className="absolute inline-flex h-full w-full animate-ping rounded-full opacity-40" style={{ background: 'var(--good)' }} />}
              <span className="relative inline-flex h-2.5 w-2.5 rounded-full"
                style={{ background: dbState === 'connected' ? 'var(--good)' : dbState === 'checking' ? 'var(--muted)' : 'var(--crit)' }} />
            </span>
            <span>
              <span className="font-mono text-ink">{health.data?.database.name ?? 'dbguard_lab'}</span>{' '}
              {dbState}{dbUp && health.data?.database.latency_ms != null ? ` · ${health.data.database.latency_ms} ms` : ''}
            </span>
          </span>
          <div className="ml-auto flex items-center gap-1">
            <Link to="/alerts" className="relative rounded-md p-2 text-muted hover:bg-raised hover:text-ink" aria-label={`${openCount} open alerts`}>
              <Bell size={17} />
              {openCount > 0 && (
                <span className="absolute -right-0.5 -top-0.5 min-w-[16px] rounded-full px-1 text-center text-[10px] font-bold text-white"
                  style={{ background: critical ? 'var(--crit)' : 'var(--accent)' }}>{openCount > 99 ? '99+' : openCount}</span>
              )}
            </Link>
            <button onClick={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))} className="rounded-md p-2 text-muted hover:bg-raised hover:text-ink"
              aria-label="Toggle theme">{theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}</button>
          </div>
        </header>
        <main className="min-w-0 flex-1 overflow-y-auto p-5 lg:p-6">
          <ErrorBoundary resetKey={location.pathname}><Outlet /></ErrorBoundary>
        </main>
      </div>
    </div>
  );
}

function localStorageGet(k: string): string | null {
  try { return window.localStorage.getItem(k); } catch { return null; }
}
function localStorageSet(k: string, v: string) {
  try { window.localStorage.setItem(k, v); } catch { /* storage unavailable */ }
}

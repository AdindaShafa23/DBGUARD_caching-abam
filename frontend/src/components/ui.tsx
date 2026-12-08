import { useEffect, useRef, type ReactNode } from 'react';
import { AlertOctagon, AlertTriangle, CheckCircle2, CircleHelp, Info, Loader2, XCircle } from 'lucide-react';
import type { Health, Severity } from '../types';

export const fmt = {
  num(v: number | null | undefined, digits = 0): string {
    if (v === null || v === undefined || Number.isNaN(v)) return '—';
    return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: 0 });
  },
  ms(v: number | null | undefined): string {
    if (v === null || v === undefined) return '—';
    if (v >= 1000) return `${(v / 1000).toFixed(2)} s`;
    if (v >= 10) return `${v.toFixed(0)} ms`;
    return `${v.toFixed(v < 1 ? 3 : 1)} ms`;
  },
  bytes(v: number | null | undefined): string {
    if (v === null || v === undefined) return '—';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    let n = v;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(n >= 10 ? 0 : 1)} ${u[i]}`;
  },
  time(v: string | Date | null | undefined): string {
    if (!v) return '—';
    return new Date(v).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  },
  dateTime(v: string | null | undefined): string {
    if (!v) return '—';
    return new Date(v).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });
  },
  duration(s: number | null | undefined): string {
    if (s === null || s === undefined) return '—';
    if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m ${Math.round(s % 60)}s`;
    const h = Math.floor(m / 60);
    return h < 48 ? `${h}h ${m % 60}m` : `${Math.floor(h / 24)}d ${h % 24}h`;
  },
};

const STATUS_STYLE: Record<string, { color: string; Icon: typeof CheckCircle2 }> = {
  HEALTHY: { color: 'var(--good)', Icon: CheckCircle2 },
  WARNING: { color: 'var(--warn)', Icon: AlertTriangle },
  CRITICAL: { color: 'var(--crit)', Icon: AlertOctagon },
  UNKNOWN: { color: 'var(--muted)', Icon: CircleHelp },
  INFO: { color: 'var(--accent)', Icon: Info },
};

/** Status is always icon + label, never color alone. */
export function StatusBadge({ status, size = 'sm' }: { status: Health | Severity | string; size?: 'sm' | 'lg' }) {
  const s = STATUS_STYLE[status] ?? STATUS_STYLE.UNKNOWN;
  const big = size === 'lg';
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border font-semibold ${big ? 'px-3 py-1 text-sm' : 'px-2 py-0.5 text-[11px]'}`}
      style={{ color: s.color, borderColor: s.color, background: `color-mix(in srgb, ${s.color} 12%, transparent)` }}
    >
      <s.Icon size={big ? 16 : 12} aria-hidden />
      {status}
    </span>
  );
}

const RUN_STATUS: Record<string, string> = {
  running: 'var(--accent)', completed: 'var(--good)', stopped: 'var(--warn)', failed: 'var(--crit)',
};

export function RunStatus({ status }: { status: string }) {
  const c = RUN_STATUS[status] ?? 'var(--muted)';
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium" style={{ color: c }}>
      {status === 'running' ? <Loader2 size={12} className="animate-spin" aria-hidden /> :
        status === 'failed' ? <XCircle size={12} aria-hidden /> :
        <span className="inline-block h-2 w-2 rounded-full" style={{ background: c }} aria-hidden />}
      {status}
    </span>
  );
}

export function Card({ title, actions, children, className = '', bodyClass = 'p-4' }:
  { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="card-h">
          <h2 className="card-t">{title}</h2>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={bodyClass}>{children}</div>
    </section>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-sm text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function ErrorBanner({ message, onRetry }: { message: string | null; onRetry?: () => void }) {
  if (!message) return null;
  return (
    <div role="alert" className="mb-4 flex items-start gap-2 rounded-md border px-3 py-2 text-sm"
      style={{ borderColor: 'var(--crit)', background: 'color-mix(in srgb, var(--crit) 10%, transparent)' }}>
      <AlertOctagon size={16} className="mt-0.5 shrink-0" style={{ color: 'var(--crit)' }} aria-hidden />
      <span className="flex-1">{message}</span>
      {onRetry && <button className="btn-ghost !py-0.5 text-xs" onClick={onRetry}>Retry</button>}
    </div>
  );
}

export function Notice({ children, tone = 'info' }: { children: ReactNode; tone?: 'info' | 'warn' | 'good' }) {
  const c = tone === 'warn' ? 'var(--warn)' : tone === 'good' ? 'var(--good)' : 'var(--accent)';
  return (
    <div className="flex items-start gap-2 rounded-md border px-3 py-2 text-sm"
      style={{ borderColor: c, background: `color-mix(in srgb, ${c} 8%, transparent)` }}>
      <Info size={15} className="mt-0.5 shrink-0" style={{ color: c }} aria-hidden />
      <div>{children}</div>
    </div>
  );
}

export function Empty({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="flex flex-col items-center justify-center px-4 py-10 text-center">
      <p className="text-sm font-medium text-ink">{title}</p>
      {hint && <p className="mt-1 max-w-sm text-xs text-muted">{hint}</p>}
    </div>
  );
}

export function Skeleton({ className = 'h-24' }: { className?: string }) {
  return <div className={`skeleton ${className}`} aria-busy="true" aria-label="Loading" />;
}

export function Stat({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="rounded-md border border-line bg-raised px-3 py-2">
      <div className="text-[11px] font-medium uppercase tracking-wide text-muted">{label}</div>
      <div className="mt-0.5 text-lg font-semibold">{value}</div>
      {sub && <div className="text-xs text-muted">{sub}</div>}
    </div>
  );
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block">
      <span className="label">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[11px] text-muted">{hint}</span>}
    </label>
  );
}

export function Toast({ message, tone, onClose }: { message: string | null; tone: 'good' | 'crit'; onClose: () => void }) {
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    if (!message) return undefined;
    const id = window.setTimeout(() => close.current(), tone === 'crit' ? 9000 : 5000);
    return () => window.clearTimeout(id);
  }, [message, tone]);
  if (!message) return null;
  const c = tone === 'good' ? 'var(--good)' : 'var(--crit)';
  return (
    <div role="status" className="fixed bottom-5 right-5 z-50 flex max-w-md items-start gap-2 rounded-md border bg-surface px-4 py-3 text-sm shadow-lg"
      style={{ borderColor: c }}>
      {tone === 'good' ? <CheckCircle2 size={16} style={{ color: c }} aria-hidden /> : <XCircle size={16} style={{ color: c }} aria-hidden />}
      <span className="flex-1">{message}</span>
      <button className="text-muted hover:text-ink" onClick={onClose} aria-label="Dismiss">×</button>
    </div>
  );
}

import type { ReactNode } from 'react';
import { AlertTriangle, Inbox, Star } from 'lucide-react';
import { humanize, statusTone, type Tone } from '../utils';

export function Spinner({ small = false }: { small?: boolean }) {
  return <span className={small ? 'spinner spinner--sm' : 'spinner'} aria-label="Loading" />;
}

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="loading-state">
      <Spinner />
      <p>{label}</p>
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  message,
  action,
}: {
  icon?: ReactNode;
  title: string;
  message?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <div className="state-icon">{icon ?? <Inbox size={22} />}</div>
      <h2>{title}</h2>
      {message ? <p>{message}</p> : null}
      {action ? <div style={{ marginTop: 12 }}>{action}</div> : null}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="error-state">
      <div className="state-icon">
        <AlertTriangle size={22} />
      </div>
      <h2>Something went wrong</h2>
      <p>{message}</p>
      {onRetry ? (
        <button className="btn" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function Badge({
  tone = 'neutral',
  children,
}: {
  tone?: Tone;
  children: ReactNode;
}) {
  return (
    <span className={`badge badge--${tone}`}>
      <span className="dot" />
      {children}
    </span>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const tone = statusTone(status);
  return <Badge tone={tone}>{humanize(status)}</Badge>;
}

export function Rating({
  value,
  label,
}: {
  value: number | null | undefined;
  label?: string;
}) {
  if (value == null) return null;
  return (
    <span className="rating">
      <Star fill="currentColor" />
      {value.toFixed(1)}
      {label ? <span className="src">{label}</span> : null}
    </span>
  );
}

export function Alert({
  kind,
  children,
}: {
  kind: 'error' | 'success' | 'info';
  children: ReactNode;
}) {
  return <div className={`alert alert--${kind}`}>{children}</div>;
}

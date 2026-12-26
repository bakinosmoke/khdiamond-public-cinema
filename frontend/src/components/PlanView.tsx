import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { CheckCircle2, ClipboardList, PackageCheck, Send, XCircle } from 'lucide-react';
import { enqueuePlan } from '../api';
import type { DownloadPlan } from '../types';
import { formatBytes } from '../utils';
import { Alert, StatusBadge } from './ui';

function BreakdownCard({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone: string;
}) {
  return (
    <div className="stat-card" data-tone={tone}>
      <div className="stat-card__value">{value}</div>
      <div className="stat-card__label">{label}</div>
    </div>
  );
}

export function PlanView({
  plan,
  onDone,
}: {
  plan: DownloadPlan;
  onDone?: () => void;
}) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);

  const doEnqueue = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const res = await enqueuePlan(plan);
      setResult(
        `Enqueued ${res.created} job${res.created === 1 ? '' : 's'}` +
          (res.skipped_duplicates
            ? ` · ${res.skipped_duplicates} duplicate${res.skipped_duplicates === 1 ? '' : 's'} skipped`
            : ''),
      );
      onDone?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex" style={{ flexDirection: 'column', gap: 18, alignItems: 'stretch' }}>
      {plan.requires_bulk_confirmation ? (
        <Alert kind="info">
          <ClipboardList size={18} style={{ flexShrink: 0, marginTop: 1 }} />
          <span>
            This plan selects <strong>{plan.ready_count}</strong> ready items and
            requires bulk confirmation before enqueueing.
          </span>
        </Alert>
      ) : null}

      <div className="stat-grid">
        <BreakdownCard label="Selected" value={plan.selected_count} tone="neutral" />
        <BreakdownCard label="Ready" value={plan.ready_count} tone="green" />
        <BreakdownCard label="Already downloaded" value={plan.already_downloaded_count} tone="blue" />
        <BreakdownCard label="Duplicate jobs" value={plan.duplicate_job_count} tone="amber" />
        <BreakdownCard label="Unavailable" value={plan.unavailable_count} tone="gray" />
        <BreakdownCard label="Needs re-auth" value={plan.needs_reauth_count} tone="orange" />
      </div>

      <div className="muted" style={{ fontSize: 13 }}>
        Requested quality: <span className="strong">{plan.requested_quality}</span>
        {plan.estimated_total_bytes != null ? (
          <>
            {' · '}Estimated size:{' '}
            <span className="strong">{formatBytes(plan.estimated_total_bytes)}</span>
          </>
        ) : null}
      </div>

      {error ? (
        <Alert kind="error">
          <XCircle size={18} style={{ flexShrink: 0, marginTop: 1 }} />
          <span>{error}</span>
        </Alert>
      ) : null}

      {result ? (
        <Alert kind="success">
          <CheckCircle2 size={18} style={{ flexShrink: 0, marginTop: 1 }} />
          <span>{result}</span>
        </Alert>
      ) : null}

      {plan.items.length === 0 ? (
        <div className="empty-state">
          <PackageCheck size={22} />
          <h2>Nothing to plan</h2>
          <p>No items matched the current selection.</p>
        </div>
      ) : (
        <div className="card card--padless">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Disposition</th>
                  <th>Account</th>
                  <th>Target</th>
                </tr>
              </thead>
              <tbody>
                {plan.items.map((item, i) => (
                  <tr key={`${item.media_id}-${item.episode_id ?? 'movie'}-${i}`}>
                    <td>
                      <div className="strong">{item.title}</div>
                      <div className="cell-dim mono break-all" style={{ maxWidth: 360 }}>
                        {item.source_url}
                      </div>
                    </td>
                    <td>
                      <StatusBadge status={item.disposition} />
                      {item.reason ? (
                        <div className="cell-dim" style={{ fontSize: 12, marginTop: 3 }}>
                          {item.reason}
                        </div>
                      ) : null}
                    </td>
                    <td className="cell-muted nowrap">
                      {item.assigned_account_masked ?? '—'}
                    </td>
                    <td className="cell-muted mono break-all" style={{ maxWidth: 280 }}>
                      {item.target_path ?? '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="flex" style={{ justifyContent: 'flex-end' }}>
        {result ? (
          <button className="btn" onClick={() => navigate('/queue')}>
            Go to queue
          </button>
        ) : (
          <button
            className="btn btn--primary"
            onClick={doEnqueue}
            disabled={busy || plan.ready_count === 0}
          >
            {busy ? <span className="spinner spinner--sm" /> : <Send size={16} />}
            Enqueue {plan.ready_count > 0 ? `(${plan.ready_count})` : ''}
          </button>
        )}
      </div>
    </div>
  );
}

export default PlanView;

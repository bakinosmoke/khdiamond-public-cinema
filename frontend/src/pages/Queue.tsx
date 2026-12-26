import { useEffect, useState } from 'react';
import { Ban, Pause, Play, RefreshCw } from 'lucide-react';
import {
  cancelJob,
  fetchQueue,
  fetchRunStatus,
  pauseJob,
  resumeJob,
  runWorker,
} from '../api';
import { Alert, EmptyState, Spinner, StatusBadge } from '../components/ui';
import { useApi } from '../hooks/useApi';
import type { Job } from '../types';
import { formatBytes, formatDate } from '../utils';

const FILTERS: Array<{ label: string; value: string | undefined }> = [
  { label: 'All', value: undefined },
  { label: 'Queued', value: 'queued' },
  { label: 'Downloading', value: 'downloading' },
  { label: 'Paused', value: 'paused' },
  { label: 'Completed', value: 'completed' },
  { label: 'Failed', value: 'failed' },
  { label: 'Cancelled', value: 'cancelled' },
];

function isActive(state: string): boolean {
  return ['queued', 'waiting', 'downloading', 'processing', 'verifying', 'retry_wait'].includes(
    state,
  );
}

export function Queue() {
  const [filter, setFilter] = useState<string | undefined>(undefined);
  const { data, error, loading, reload } = useApi(
    () => fetchQueue({ status: filter, limit: 200 }),
    [filter],
  );
  const {
    data: runStatus,
    reload: reloadRunStatus,
  } = useApi(fetchRunStatus, []);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    const id = window.setInterval(() => {
      reload();
      reloadRunStatus();
    }, 5000);
    return () => window.clearInterval(id);
  }, [reload, reloadRunStatus]);

  async function run(tag: string, fn: () => Promise<void>) {
    setBusy(tag);
    setActionError(null);
    setNotice(null);
    try {
      await fn();
      reload();
      reloadRunStatus();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  const jobs: Job[] = data?.jobs ?? [];

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <h1 className="page__title">Queue</h1>
          <p className="page__sub">
            Persistent SQLite download jobs.{' '}
            {runStatus?.running ? 'Worker is currently running.' : 'Worker is idle.'}
          </p>
        </div>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <button
            className="btn btn--primary btn--sm"
            disabled={busy === 'run' || Boolean(runStatus?.running)}
            onClick={() =>
              run('run', async () => {
                const res = await runWorker(false);
                setNotice(res.started ? 'Download worker started.' : 'Worker is already running.');
              })
            }
          >
            {busy === 'run' ? <Spinner small /> : <Play size={14} />}
            {runStatus?.running ? 'Running…' : 'Start worker'}
          </button>
          <button className="btn btn--ghost btn--sm" onClick={reload} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {error ? <Alert kind="error">{error}</Alert> : null}
      {actionError ? <Alert kind="error">{actionError}</Alert> : null}
      {notice ? <Alert kind="success">{notice}</Alert> : null}

      <div className="row" style={{ gap: 8, marginBottom: 16, flexWrap: 'wrap' }}>
        {FILTERS.map((f) => (
          <button
            key={f.label}
            className={`btn btn--sm ${filter === f.value ? 'btn--primary' : 'btn--ghost'}`}
            onClick={() => setFilter(f.value)}
          >
            {f.label}
          </button>
        ))}
      </div>

      <div className="card">
        {loading && jobs.length === 0 ? (
          <div className="loading-center">
            <Spinner />
          </div>
        ) : jobs.length === 0 ? (
          <EmptyState
            icon={<Play size={22} />}
            title="No jobs"
            message={
              filter
                ? `No ${filter} jobs.`
                : 'The queue is empty. Build a plan from a title to enqueue downloads.'
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Attempts</th>
                  <th>Created</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id}>
                    <td>
                      <div className="cell-main">{j.title || j.media_item_id.slice(0, 8)}</div>
                      <div className="cell-sub">
                        {j.id.slice(0, 8)} · {j.requested_quality || 'auto'}
                      </div>
                      {j.last_error ? (
                        <div className="cell-sub" style={{ color: 'var(--red, #e55)' }}>
                          {j.last_error}
                        </div>
                      ) : null}
                    </td>
                    <td>
                      <StatusBadge status={j.status} />
                    </td>
                    <td style={{ minWidth: 160 }}>
                      <div className="progress" style={{ marginBottom: 4 }}>
                        <div
                          className="progress__bar"
                          style={{
                            width: `${Math.max(0, Math.min(100, j.progress_percent ?? 0))}%`,
                          }}
                        />
                      </div>
                      <div className="cell-sub">
                        {(j.progress_percent ?? 0).toFixed(1)}%
                        {j.bytes_downloaded ? <> · {formatBytes(j.bytes_downloaded)}</> : null}
                        {j.segments_total > 0 ? (
                          <>
                            {' '}
                            · {j.segments_done}/{j.segments_total} seg
                          </>
                        ) : null}
                      </div>
                    </td>
                    <td className="muted">
                      {j.attempt_count}/{j.max_attempts}
                    </td>
                    <td className="muted">{formatDate(j.created_at)}</td>
                    <td>
                      <div
                        className="row"
                        style={{ gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}
                      >
                        {isActive(j.status) ? (
                          <button
                            className="btn btn--ghost btn--sm"
                            disabled={busy === `p-${j.id}`}
                            onClick={() =>
                              run(`p-${j.id}`, async () => {
                                await pauseJob(j.id);
                              })
                            }
                          >
                            <Pause size={14} /> Pause
                          </button>
                        ) : null}
                        {j.status === 'paused' ? (
                          <button
                            className="btn btn--ghost btn--sm"
                            disabled={busy === `r-${j.id}`}
                            onClick={() =>
                              run(`r-${j.id}`, async () => {
                                await resumeJob(j.id);
                              })
                            }
                          >
                            <Play size={14} /> Resume
                          </button>
                        ) : null}
                        {isActive(j.status) || j.status === 'paused' ? (
                          <button
                            className="btn btn--ghost btn--sm"
                            disabled={busy === `c-${j.id}`}
                            onClick={() =>
                              run(`c-${j.id}`, async () => {
                                await cancelJob(j.id);
                              })
                            }
                          >
                            <Ban size={14} /> Cancel
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export default Queue;

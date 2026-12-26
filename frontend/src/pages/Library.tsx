import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  CheckCircle2,
  Download,
  FileCheck2,
  HardDrive,
  Lock,
  Play,
  RefreshCw,
  Search,
} from 'lucide-react';
import { fetchLibrary, mediaFileDownloadUrl, reconcileLibrary } from '../api';
import { Alert, Badge, EmptyState, Spinner } from '../components/ui';
import { useAppActions } from '../context';
import { useApi } from '../hooks/useApi';
import type { LibraryFile } from '../types';
import { formatBytes, formatDate, humanize } from '../utils';

function verificationTone(status: string): 'green' | 'red' | 'amber' | 'gray' {
  switch (status) {
    case 'verified':
      return 'green';
    case 'missing':
    case 'corrupt':
      return 'red';
    case 'unverified':
      return 'amber';
    default:
      return 'gray';
  }
}

export function Library() {
  const { isAdmin, requestAdminUnlock } = useAppActions();
  const [q, setQ] = useState('');
  const { data, error, loading, reload } = useApi(() => fetchLibrary({ limit: 200 }), []);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleReconcile(checksums: boolean) {
    if (!isAdmin) {
      requestAdminUnlock(() => {
        void handleReconcile(checksums);
      });
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      const r = await reconcileLibrary(checksums);
      setNotice(
        `Reconcile complete: checked ${r.checked}, verified ${r.verified}, missing ${r.missing}, corrupt ${r.corrupt}.`,
      );
      reload();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const stats = data?.stats;
  const allFiles: LibraryFile[] = data?.files ?? [];
  const items = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return allFiles;
    return allFiles.filter(
      (f) =>
        (f.title ?? '').toLowerCase().includes(needle) ||
        f.file_path.toLowerCase().includes(needle) ||
        f.id.toLowerCase().includes(needle) ||
        (f.quality ?? '').toLowerCase().includes(needle),
    );
  }, [allFiles, q]);

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <h1 className="page__title">Ready Downloads</h1>
          <p className="page__sub">
            Movies cached on server disk for zero-wait streaming and maximum-speed MP4 download.
          </p>
        </div>
        <div className="row" style={{ gap: 8 }}>
          <button className="btn btn--ghost btn--sm" onClick={reload} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
          <button
            className="btn btn--ghost btn--sm"
            onClick={() => handleReconcile(false)}
            disabled={busy}
          >
            {busy ? (
              <Spinner small />
            ) : !isAdmin ? (
              <Lock size={13} />
            ) : (
              <FileCheck2 size={14} />
            )}
            Reconcile Disk
          </button>
        </div>
      </div>

      {error ? <Alert kind="error">{error}</Alert> : null}
      {actionError ? <Alert kind="error">{actionError}</Alert> : null}
      {notice ? <Alert kind="success">{notice}</Alert> : null}

      {stats ? (
        <div className="stats-grid" style={{ marginBottom: 16 }}>
          <div className="stat">
            <div className="stat__label">Cached movies</div>
            <div className="stat__value">{stats.verified}</div>
          </div>
          <div className="stat">
            <div className="stat__label">Total tracked</div>
            <div className="stat__value">{stats.total}</div>
          </div>
          <div className="stat">
            <div className="stat__label">Total size</div>
            <div className="stat__value">{formatBytes(stats.total_bytes)}</div>
          </div>
        </div>
      ) : null}

      <div className="card">
        <div className="row card__body" style={{ gap: 8, paddingBottom: 16 }}>
          <div style={{ position: 'relative', flex: 1 }}>
            <Search
              size={16}
              style={{
                position: 'absolute',
                left: 10,
                top: '50%',
                transform: 'translateY(-50%)',
                opacity: 0.5,
              }}
            />
            <input
              className="input"
              style={{ paddingLeft: 32 }}
              placeholder="Search ready movies by title or quality..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
        </div>

        {loading && items.length === 0 ? (
          <div className="loading-center">
            <Spinner />
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<HardDrive size={22} />}
            title="No cached local files yet"
            message="Browse Movies & Series to watch via live stream or click Fast Download on any movie to cache it here."
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Movie</th>
                  <th>Quality</th>
                  <th>Size</th>
                  <th>Status</th>
                  <th>Added</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const fileName = item.file_path.split('/').pop() || item.file_path;
                  const onDisk = item.exists_on_disk !== false;
                  const effectiveStatus = onDisk ? item.verification_status : 'missing';
                  return (
                    <tr key={item.id}>
                      <td>
                        <div className="cell-main">
                          <Link to={`/media/${item.media_item_id}`}>
                            {item.title || fileName}
                          </Link>
                        </div>
                        <div className="cell-sub">{fileName}</div>
                      </td>
                      <td className="muted">{item.quality ?? '—'}</td>
                      <td className="muted">{formatBytes(item.file_size_bytes)}</td>
                      <td>
                        <Badge tone={verificationTone(effectiveStatus)}>
                          {effectiveStatus === 'verified' ? <CheckCircle2 size={12} /> : null}
                          {humanize(effectiveStatus)}
                        </Badge>
                      </td>
                      <td className="muted">{formatDate(item.verified_at)}</td>
                      <td>
                        {onDisk ? (
                          <div
                            className="row"
                            style={{ gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}
                          >
                            <Link
                              to={
                                item.episode_id
                                  ? `/watch/${item.media_item_id}?episode=${encodeURIComponent(item.episode_id)}`
                                  : `/watch/${item.media_item_id}`
                              }
                              className="btn btn--primary btn--sm"
                            >
                              <Play size={13} /> Watch
                            </Link>
                            <a
                              href={mediaFileDownloadUrl(item.id)}
                              download
                              className="btn btn--ghost btn--sm"
                            >
                              <Download size={13} /> Fast Download
                            </a>
                          </div>
                        ) : (
                          <Link
                            to={`/watch/${item.media_item_id}`}
                            className="btn btn--ghost btn--sm"
                          >
                            <Play size={13} /> Live Stream
                          </Link>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export default Library;

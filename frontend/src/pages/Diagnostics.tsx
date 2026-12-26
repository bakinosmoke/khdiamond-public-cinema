import { useState } from 'react';
import { Database, RefreshCw, ShieldAlert, Stethoscope } from 'lucide-react';
import { createDatabaseBackup, fetchDiagnostics } from '../api';
import { Alert, Badge, EmptyState, Spinner } from '../components/ui';
import { useApi } from '../hooks/useApi';
import { formatBytes, humanize } from '../utils';

function toneForBool(v: unknown): 'green' | 'red' | 'gray' {
  if (v === true) return 'green';
  if (v === false) return 'red';
  return 'gray';
}

function Value({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  if (typeof value === 'boolean') {
    return <Badge tone={toneForBool(value)}>{value ? 'Yes' : 'No'}</Badge>;
  }
  if (typeof value === 'number') return <span>{value}</span>;
  if (typeof value === 'string') return <span style={{ wordBreak: 'break-word' }}>{value}</span>;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="muted">[]</span>;
    return (
      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
        {value.map((v, i) => (
          <Badge key={i} tone="gray">
            {String(v)}
          </Badge>
        ))}
      </div>
    );
  }
  if (typeof value === 'object') {
    return (
      <div className="diag-nested">
        {Object.entries(value as Record<string, unknown>).map(([k, v]) => (
          <div key={k} className="diag-row">
            <span className="diag-key">{humanize(k)}</span>
            <span className="diag-val">
              <Value value={v} />
            </span>
          </div>
        ))}
      </div>
    );
  }
  return <span>{String(value)}</span>;
}

function Section({ title, data }: { title: string; data: unknown }) {
  if (data === null || data === undefined) return null;
  const entries: Array<[string, unknown]> =
    typeof data === 'object' && !Array.isArray(data)
      ? Object.entries(data as Record<string, unknown>)
      : [['value', data]];
  return (
    <div className="card">
      <div className="card__title">
        <Stethoscope size={16} /> {humanize(title)}
      </div>
      <div className="diag-section">
        {entries.map(([k, v]) => (
          <div key={k} className="diag-row">
            <span className="diag-key">{humanize(k)}</span>
            <span className="diag-val">
              <Value value={v} />
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function Diagnostics() {
  const { data, error, loading, reload } = useApi(fetchDiagnostics, []);
  const [backingUp, setBackingUp] = useState(false);
  const [backupNotice, setBackupNotice] = useState<string | null>(null);
  const [backupError, setBackupError] = useState<string | null>(null);

  async function handleBackup() {
    setBackingUp(true);
    setBackupError(null);
    setBackupNotice(null);
    try {
      const res = await createDatabaseBackup();
      setBackupNotice(
        `SQLite backup saved (${formatBytes(res.size_bytes)}): ${res.backup_path}`,
      );
    } catch (err) {
      setBackupError(err instanceof Error ? err.message : String(err));
    } finally {
      setBackingUp(false);
    }
  }

  const sections: Array<[string, unknown]> = data
    ? Object.entries(data as unknown as Record<string, unknown>)
    : [];

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <h1 className="page__title">Diagnostics</h1>
          <p className="page__sub">
            Read-only environment, database, storage, and service health report.
          </p>
        </div>
        <div className="row" style={{ gap: 8 }}>
          <button
            className="btn btn--primary btn--sm"
            onClick={handleBackup}
            disabled={backingUp}
          >
            {backingUp ? <Spinner small /> : <Database size={14} />}
            Backup DB
          </button>
          <button className="btn btn--ghost btn--sm" onClick={reload} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {error ? <Alert kind="error">{error}</Alert> : null}
      {backupError ? <Alert kind="error">{backupError}</Alert> : null}
      {backupNotice ? <Alert kind="success">{backupNotice}</Alert> : null}

      {loading && !data ? (
        <div className="loading-center">
          <Spinner />
        </div>
      ) : !data ? (
        <EmptyState
          icon={<ShieldAlert size={22} />}
          title="No diagnostics"
          message="Unable to load diagnostics report."
        />
      ) : (
        <div className="grid-2">
          {sections.map(([k, v]) => (
            <Section key={k} title={k} data={v} />
          ))}
        </div>
      )}
    </div>
  );
}

export default Diagnostics;

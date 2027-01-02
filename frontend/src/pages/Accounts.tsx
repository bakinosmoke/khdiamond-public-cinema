import { useMemo, useState } from 'react';
import {
  CheckCircle2,
  KeyRound,
  Plus,
  RefreshCw,
  ShieldCheck,
  ShieldOff,
  Trash2,
  Upload,
  UserCheck,
} from 'lucide-react';
import {
  createAccount,
  deleteAccount,
  disableAccount,
  enableAccount,
  fetchAccounts,
  importAccounts,
  removeInvalidAccounts,
  syncAccount,
  syncAllAccounts,
  updateAccountPassword,
  verifyAccount,
  verifyAllAccounts,
} from '../api';
import { Alert, Badge, EmptyState, Spinner, StatusBadge } from '../components/ui';
import { useAppActions } from '../context';
import { useApi } from '../hooks/useApi';
import type { Account } from '../types';
import { formatDate } from '../utils';

type StatusFilter = 'all' | 'valid' | 'needs_reauth' | 'invalid' | 'disabled';

function isNeedsReauthOrInvalid(a: Account): boolean {
  const s = (a.status || '').toLowerCase();
  return s === 'needs_reauth' || s === 'invalid';
}

export function Accounts() {
  const { refreshAdminStatus } = useApiActionsBridge();
  const { data, error, loading, reload } = useApi(fetchAccounts, []);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const [label, setLabel] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [bulkLines, setBulkLines] = useState('');

  const [filter, setFilter] = useState<StatusFilter>('all');
  const [includeDisabledInBulkRemove, setIncludeDisabledInBulkRemove] = useState(false);
  const [editingPwId, setEditingPwId] = useState<string | null>(null);
  const [newAccountPw, setNewAccountPw] = useState('');

  async function run(tag: string, fn: () => Promise<void>) {
    setBusy(tag);
    setActionError(null);
    setNotice(null);
    try {
      await fn();
      reload();
      refreshAdminStatus();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    const nextEmail = email.trim();
    const nextLabel = label.trim() || undefined;
    if (!nextEmail || !password) return;
    await run('add', async () => {
      const created = await createAccount({ email: nextEmail, password, label: nextLabel });
      setLabel('');
      setEmail('');
      setPassword('');
      if (created.sync?.error) {
        setNotice(`Account ${created.label || created.email_masked} saved, but auto-sync reported an issue.`);
        setActionError(created.sync.error);
      } else if (created.sync) {
        setNotice(
          `Account ${created.label || created.email_masked} added & auto-synced: ${created.sync.synced_items} movie/series item(s) added to shared cinema!`,
        );
      } else {
        setNotice(
          `Account ${created.label || created.email_masked} added to default shared pool.`,
        );
      }
    });
  }

  async function handleBulkImport(e: React.FormEvent) {
    e.preventDefault();
    if (!bulkLines.trim()) return;
    await run('bulk', async () => {
      const res = await importAccounts(bulkLines);
      setBulkLines('');
      const errSuffix = res.errors.length > 0 ? ` (${res.errors.length} warning/error)` : '';
      const syncSuffix =
        typeof res.synced_accounts === 'number'
          ? ` — auto-synced ${res.synced_accounts} account(s), ${res.synced_items ?? 0} title(s) ready!`
          : '.';
      setNotice(
        `Imported ${res.imported} account(s) into default shared pool${syncSuffix}${errSuffix}`,
      );
      if (res.errors.length > 0) {
        setActionError(res.errors.slice(0, 5).join(' · '));
      }
    });
  }

  const rows: Account[] = data?.accounts ?? [];

  const counts = useMemo(() => {
    let valid = 0;
    let needs_reauth = 0;
    let invalid = 0;
    let disabled = 0;
    for (const a of rows) {
      const s = (a.status || '').toLowerCase();
      if (!a.enabled || s === 'disabled') disabled += 1;
      if (s === 'valid' && a.enabled) valid += 1;
      if (s === 'needs_reauth') needs_reauth += 1;
      if (s === 'invalid') invalid += 1;
    }
    return {
      all: rows.length,
      valid,
      needs_reauth,
      invalid,
      disabled,
      badTotal: rows.filter(
        (a) =>
          isNeedsReauthOrInvalid(a) ||
          (includeDisabledInBulkRemove && (!a.enabled || a.status.toLowerCase() === 'disabled')),
      ).length,
    };
  }, [rows, includeDisabledInBulkRemove]);

  const filteredRows = useMemo(() => {
    return rows.filter((a) => {
      const s = (a.status || '').toLowerCase();
      if (filter === 'all') return true;
      if (filter === 'valid') return a.enabled && s === 'valid';
      if (filter === 'needs_reauth') return s === 'needs_reauth';
      if (filter === 'invalid') return s === 'invalid';
      if (filter === 'disabled') return !a.enabled || s === 'disabled';
      return true;
    });
  }, [rows, filter]);

  async function handleRemoveAllInvalid() {
    if (counts.badTotal === 0) {
      setNotice('No accounts currently need re-auth or are marked invalid.');
      return;
    }
    const desc = includeDisabledInBulkRemove
      ? 'needs_reauth, invalid, or disabled'
      : 'needs_reauth or invalid';
    if (
      !window.confirm(
        `Remove ${counts.badTotal} account(s) marked ${desc}? Downloaded movies will NOT be deleted.`,
      )
    ) {
      return;
    }
    await run('remove-invalid', async () => {
      const res = await removeInvalidAccounts(includeDisabledInBulkRemove);
      setNotice(
        `Removed ${res.removed} invalid / needs-reauth account(s). ${res.remaining} healthy account(s) remain in the shared pool.`,
      );
    });
  }

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <h1 className="page__title">Accounts (Default Shared Pool)</h1>
          <p className="page__sub">
            All enabled valid accounts below are automatically shared as the default pool so everyone can watch &amp; download movies.
          </p>
        </div>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <button
            className="btn btn--ghost btn--sm"
            disabled={busy !== null || rows.length === 0}
            onClick={() =>
              run('verify-all', async () => {
                const res = await verifyAllAccounts('all');
                setNotice(
                  `Verified ${res.checked} account(s): ${res.valid} valid, ${res.needs_reauth} need re-auth, ${res.disabled} disabled.`,
                );
              })
            }
          >
            {busy === 'verify-all' ? <Spinner small /> : <CheckCircle2 size={14} />}
            Verify all
          </button>

          <button
            className="btn btn--primary btn--sm"
            disabled={busy !== null || rows.length === 0}
            onClick={() =>
              run('sync-all', async () => {
                const res = await syncAllAccounts();
                setNotice(
                  `Synced ${res.synced_accounts} account(s): ${res.total_items} movie/series item(s), ${res.total_mappings} access mapping(s).`,
                );
                if (res.errors.length > 0) {
                  setActionError(res.errors.slice(0, 5).join(' · '));
                }
              })
            }
          >
            {busy === 'sync-all' ? <Spinner small /> : <RefreshCw size={14} />}
            Sync all enabled
          </button>

          <button
            className="btn btn--sm btn--danger"
            style={{
              background: counts.badTotal > 0 ? 'var(--red)' : undefined,
              color: counts.badTotal > 0 ? '#fff' : undefined,
              borderColor: 'var(--red)',
            }}
            disabled={busy !== null || counts.badTotal === 0}
            onClick={handleRemoveAllInvalid}
            title="Remove all accounts that need re-auth or are invalid"
          >
            {busy === 'remove-invalid' ? <Spinner small /> : <Trash2 size={14} />}
            Remove needs re-auth / invalid ({counts.badTotal})
          </button>

          <button className="btn btn--ghost btn--sm" onClick={reload} disabled={loading}>
            <RefreshCw size={14} />
            Refresh
          </button>
        </div>
      </div>

      {error ? <Alert kind="error">{error}</Alert> : null}
      {actionError ? <Alert kind="error">{actionError}</Alert> : null}
      {notice ? <Alert kind="success">{notice}</Alert> : null}

      <div className="grid-2" style={{ marginBottom: 16 }}>
        <div className="card">
          <div className="card__title">
            <Plus size={16} /> Add account to shared pool
          </div>
          <form className="form" onSubmit={handleAdd}>
            <label className="field">
              <span className="field__label">Label (optional)</span>
              <input
                className="input"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="shared-1"
              />
            </label>
            <label className="field">
              <span className="field__label">Email / Username</span>
              <input
                className="input"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="username"
                placeholder="you@example.com"
              />
            </label>
            <label className="field">
              <span className="field__label">Password</span>
              <input
                className="input"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
              />
            </label>
            <div className="form-actions">
              <button
                className="btn btn--primary"
                type="submit"
                disabled={busy === 'add' || !email.trim() || !password}
              >
                {busy === 'add' ? <Spinner small /> : <Plus size={16} />}
                Add account
              </button>
            </div>
          </form>
        </div>

        <div className="card">
          <div className="card__title">
            <Upload size={16} /> Bulk import accounts
          </div>
          <form className="form" onSubmit={handleBulkImport}>
            <label className="field">
              <span className="field__label">One per line (email:password)</span>
              <textarea
                className="input"
                rows={6}
                value={bulkLines}
                onChange={(e) => setBulkLines(e.target.value)}
                placeholder={'account1@example.com:password1\naccount2@example.com:password2'}
                style={{ fontFamily: 'monospace', resize: 'vertical' }}
              />
              <span className="field__hint">
                Encrypted in AES-256-GCM vault and automatically added to the default shared pool.
              </span>
            </label>
            <div className="form-actions">
              <button
                className="btn btn--primary"
                type="submit"
                disabled={busy === 'bulk' || !bulkLines.trim()}
              >
                {busy === 'bulk' ? <Spinner small /> : <Upload size={16} />}
                Import accounts
              </button>
            </div>
          </form>
        </div>
      </div>

      <div className="card">
        <div
          className="card__header"
          style={{ flexWrap: 'wrap', gap: 12, justifyContent: 'space-between' }}
        >
          <div className="card__title" style={{ margin: 0 }}>
            <UserCheck size={16} /> Configured accounts ({rows.length})
          </div>

          <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            {(
              [
                ['all', `All (${counts.all})`],
                ['valid', `Valid (${counts.valid})`],
                ['needs_reauth', `Needs Re-auth (${counts.needs_reauth})`],
                ['invalid', `Invalid (${counts.invalid})`],
                ['disabled', `Disabled (${counts.disabled})`],
              ] as Array<[StatusFilter, string]>
            ).map(([key, text]) => (
              <button
                key={key}
                type="button"
                className={`btn btn--sm ${filter === key ? 'btn--primary' : 'btn--ghost'}`}
                onClick={() => setFilter(key)}
              >
                {text}
              </button>
            ))}

            <label
              className="row muted"
              style={{ gap: 6, fontSize: 12, marginLeft: 6, cursor: 'pointer' }}
            >
              <input
                type="checkbox"
                checked={includeDisabledInBulkRemove}
                onChange={(e) => setIncludeDisabledInBulkRemove(e.target.checked)}
              />
              Include disabled in bulk remove
            </label>
          </div>
        </div>

        {loading && rows.length === 0 ? (
          <div className="loading-center">
            <Spinner />
          </div>
        ) : filteredRows.length === 0 ? (
          <EmptyState
            icon={<UserCheck size={22} />}
            title={rows.length === 0 ? 'No accounts' : `No ${filter.replace('_', ' ')} accounts`}
            message={
              rows.length === 0
                ? 'Add an account above to power public movie watching and downloads.'
                : 'Try switching the status filter above.'
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Account</th>
                  <th>Status</th>
                  <th>Auths / Failures</th>
                  <th>Last login</th>
                  <th>Last sync</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {filteredRows.map((a) => {
                  const bad = isNeedsReauthOrInvalid(a);
                  return (
                    <tr
                      key={a.id}
                      style={
                        bad
                          ? { background: 'rgba(255, 92, 110, 0.06)' }
                          : undefined
                      }
                    >
                      <td>
                        <div className="cell-main">{a.label || a.email_masked}</div>
                        <div className="cell-sub">
                          {a.email_masked} · {a.id.slice(0, 8)}
                        </div>
                        {a.last_error ? (
                          <div className="cell-sub" style={{ color: 'var(--red, #e55)' }}>
                            {a.last_error}
                          </div>
                        ) : null}
                        {editingPwId === a.id ? (
                          <div
                            className="row"
                            style={{ gap: 6, marginTop: 8, flexWrap: 'wrap' }}
                          >
                            <input
                              className="input"
                              type="password"
                              placeholder="New password"
                              value={newAccountPw}
                              onChange={(e) => setNewAccountPw(e.target.value)}
                              style={{ width: 180, height: 32 }}
                            />
                            <button
                              type="button"
                              className="btn btn--primary btn--sm"
                              disabled={!newAccountPw || busy === `pw-${a.id}`}
                              onClick={() =>
                                run(`pw-${a.id}`, async () => {
                                  const upd = await updateAccountPassword(a.id, newAccountPw, true);
                                  setEditingPwId(null);
                                  setNewAccountPw('');
                                  if (upd.sync && !upd.sync.error) {
                                    setNotice(
                                      `Updated & auto-synced ${a.label || a.email_masked}: ${upd.sync.synced_items} title(s) ready!`,
                                    );
                                  } else if (upd.sync?.error) {
                                    setActionError(
                                      `Password saved for ${a.label || a.email_masked}, but login/sync failed: ${upd.sync.error}`,
                                    );
                                  } else {
                                    setNotice(
                                      `Updated password for ${a.label || a.email_masked}.`,
                                    );
                                  }
                                })
                              }
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              className="btn btn--ghost btn--sm"
                              onClick={() => {
                                setEditingPwId(null);
                                setNewAccountPw('');
                              }}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : null}
                      </td>
                      <td>
                        <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                          <Badge tone={a.enabled ? 'green' : 'gray'}>
                            {a.enabled ? 'Shared Pool' : 'Disabled'}
                          </Badge>
                          <StatusBadge status={a.status} />
                        </div>
                      </td>
                      <td className="muted">
                        {a.total_auths} / {a.consecutive_failures}
                      </td>
                      <td className="muted">{formatDate(a.last_login_at)}</td>
                      <td className="muted">{formatDate(a.last_library_sync_at)}</td>
                      <td>
                        <div
                          className="row"
                          style={{ gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}
                        >
                          <button
                            className="btn btn--ghost btn--sm"
                            disabled={busy === `verify-${a.id}`}
                            onClick={() =>
                              run(`verify-${a.id}`, async () => {
                                const r = await verifyAccount(a.id);
                                setNotice(`Verify ${a.label || a.email_masked}: ${r.status}`);
                              })
                            }
                          >
                            {busy === `verify-${a.id}` ? (
                              <Spinner small />
                            ) : (
                              <CheckCircle2 size={14} />
                            )}
                            Verify
                          </button>

                          <button
                            className="btn btn--ghost btn--sm"
                            onClick={() => {
                              setEditingPwId(editingPwId === a.id ? null : a.id);
                              setNewAccountPw('');
                            }}
                            title="Re-auth / update password"
                          >
                            <KeyRound size={14} /> Re-auth
                          </button>

                          <button
                            className="btn btn--ghost btn--sm"
                            disabled={busy === `sync-${a.id}`}
                            onClick={() =>
                              run(`sync-${a.id}`, async () => {
                                const r = await syncAccount(a.id);
                                setNotice(
                                  `Sync ${a.label || a.email_masked}: synced ${r.synced_items} item(s), ${r.access_mappings} access mapping(s).`,
                                );
                              })
                            }
                          >
                            {busy === `sync-${a.id}` ? (
                              <Spinner small />
                            ) : (
                              <RefreshCw size={14} />
                            )}
                            Sync
                          </button>

                          {a.enabled ? (
                            <button
                              className="btn btn--ghost btn--sm"
                              disabled={busy === `dis-${a.id}`}
                              onClick={() =>
                                run(`dis-${a.id}`, async () => {
                                  await disableAccount(a.id);
                                })
                              }
                            >
                              <ShieldOff size={14} /> Disable
                            </button>
                          ) : (
                            <button
                              className="btn btn--ghost btn--sm"
                              disabled={busy === `en-${a.id}`}
                              onClick={() =>
                                run(`en-${a.id}`, async () => {
                                  await enableAccount(a.id);
                                })
                              }
                            >
                              <ShieldCheck size={14} /> Enable
                            </button>
                          )}

                          <button
                            className={`btn btn--sm btn--danger ${bad ? '' : 'btn--ghost'}`}
                            style={
                              bad
                                ? {
                                    background: 'var(--red)',
                                    color: '#fff',
                                    borderColor: 'var(--red)',
                                  }
                                : undefined
                            }
                            disabled={busy === `rm-${a.id}`}
                            onClick={() => {
                              if (
                                window.confirm(
                                  `Remove account ${a.label || a.email_masked}? Downloaded files will be kept.`,
                                )
                              ) {
                                void run(`rm-${a.id}`, async () => {
                                  await deleteAccount(a.id);
                                });
                              }
                            }}
                          >
                            <Trash2 size={14} /> Remove
                          </button>
                        </div>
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

function useApiActionsBridge() {
  return useAppActions();
}

export default Accounts;

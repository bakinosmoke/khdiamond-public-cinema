import { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Gem,
  Lock,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Upload,
  Users,
} from 'lucide-react';
import {
  createAccount,
  deleteAccount,
  disableAccount,
  enableAccount,
  fetchAccounts,
  fetchAdminStatus,
  fetchPublicSummary,
  importAccounts,
  removeInvalidAccounts,
  syncAccount,
  syncAllAccounts,
  unlockAdmin,
  verifyAllAccounts,
} from '../api';
import { SabayFlixLogoMark } from '../components/SabayFlixBadge';
import { Alert, Spinner } from '../components/ui';
import { clearAdminSession, hasToken, saveAdminSession } from '../settings';
import type { Account, PublicSummaryResponse } from '../types';

type ProviderTab = 'khdiamond' | 'sabayflix';

export default function AdminPortal() {
  const [unlocked, setUnlocked] = useState<boolean>(hasToken());
  const [password, setPassword] = useState('');
  const [unlockErr, setUnlockErr] = useState<string | null>(null);
  const [unlocking, setUnlocking] = useState(false);

  const [activeTab, setActiveTab] = useState<ProviderTab>('khdiamond');
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [summary, setSummary] = useState<PublicSummaryResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Add Single Account form
  const [email, setEmail] = useState('');
  const [accPassword, setAccPassword] = useState('');
  const [label, setLabel] = useState('');
  const [adding, setAdding] = useState(false);

  // Bulk Paste Import
  const [bulkLines, setBulkLines] = useState('');
  const [importing, setImporting] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [acctsRes, sumRes] = await Promise.all([
        fetchAccounts(),
        fetchPublicSummary(),
      ]);
      setAccounts(acctsRes.accounts ?? []);
      setSummary(sumRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load accounts.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAdminStatus()
      .then((st) => {
        const isOk = Boolean(st.unlocked);
        setUnlocked(isOk);
        if (isOk) void loadAll();
      })
      .catch(() => setUnlocked(false));
  }, [loadAll]);

  async function handleUnlock(e: React.FormEvent) {
    e.preventDefault();
    if (!password.trim()) return;
    setUnlocking(true);
    setUnlockErr(null);
    try {
      const res = await unlockAdmin(password.trim());
      saveAdminSession(res.token, res.expires_at);
      setPassword('');
      setUnlocked(true);
      await loadAll();
    } catch (err) {
      setUnlockErr(err instanceof Error ? err.message : 'Incorrect admin password.');
    } finally {
      setUnlocking(false);
    }
  }

  function handleLock() {
    clearAdminSession();
    setUnlocked(false);
    setAccounts([]);
  }

  async function handleAddSingle(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim() || !accPassword) return;
    setAdding(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createAccount({
        email: email.trim(),
        password: accPassword,
        provider: activeTab,
        label: label.trim() || undefined,
        auto_sync: true,
      });
      setEmail('');
      setAccPassword('');
      setLabel('');
      const syncMsg = created.sync?.synced
        ? ` Synced ${created.sync.synced_items} title(s).`
        : created.sync?.error
          ? ` Sync note: ${created.sync.error}`
          : '';
      setNotice(`Added ${activeTab === 'sabayflix' ? 'SabayFlix' : 'KhDiamond'} account.${syncMsg}`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to add account.');
    } finally {
      setAdding(false);
    }
  }

  async function handleBulkImport(e: React.FormEvent) {
    e.preventDefault();
    if (!bulkLines.trim()) return;
    setImporting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await importAccounts(bulkLines, activeTab);
      setBulkLines('');
      setNotice(
        `Imported ${res.imported} ${activeTab === 'sabayflix' ? 'SabayFlix' : 'KhDiamond'} account(s)` +
          (res.synced_items ? ` · Synced ${res.synced_items} titles` : '') +
          (res.errors.length ? ` · ${res.errors.length} warning(s)` : ''),
      );
      if (res.errors.length) setError(res.errors.slice(0, 3).join(' | '));
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Bulk import failed.');
    } finally {
      setImporting(false);
    }
  }

  async function handleSyncOne(id: string) {
    setBusyId(id);
    setError(null);
    setNotice(null);
    try {
      const res = await syncAccount(id);
      setNotice(`Synced ${res.synced_items} title(s) (${res.access_mappings} mapped).`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sync failed.');
    } finally {
      setBusyId(null);
    }
  }

  async function handleToggleEnabled(acct: Account) {
    setBusyId(acct.id);
    try {
      if (acct.enabled) {
        await disableAccount(acct.id);
      } else {
        await enableAccount(acct.id);
      }
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Update failed.');
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(id: string) {
    setBusyId(id);
    try {
      await deleteAccount(id);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed.');
    } finally {
      setBusyId(null);
    }
  }

  async function handleVerifyAll() {
    setBusyId('verify-all');
    setNotice(null);
    setError(null);
    try {
      const res = await verifyAllAccounts('all');
      setNotice(
        `Verified ${res.checked} account(s): ${res.valid} valid, ${res.needs_reauth} needs re-auth.`,
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Verification failed.');
    } finally {
      setBusyId(null);
    }
  }

  async function handleSyncAll() {
    setBusyId('sync-all');
    setNotice(null);
    setError(null);
    try {
      const res = await syncAllAccounts();
      setNotice(`Synced ${res.synced_accounts} account(s) · ${res.total_items} titles updated.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sync all failed.');
    } finally {
      setBusyId(null);
    }
  }

  async function handleRemoveInvalid() {
    setBusyId('rm-invalid');
    try {
      const res = await removeInvalidAccounts(false);
      setNotice(`Removed ${res.removed} invalid account(s).`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cleanup failed.');
    } finally {
      setBusyId(null);
    }
  }

  if (!unlocked) {
    return (
      <div className="admin-lock-wrap">
        <form onSubmit={handleUnlock} className="admin-lock-card glass-panel">
          <div className="admin-lock-icon">
            <Lock size={22} />
          </div>
          <h1>Admin Account Manager</h1>
          <p className="muted">
            Enter your admin password to manage KhDiamond &amp; SabayFlix accounts.
          </p>
          {unlockErr ? <Alert kind="error">{unlockErr}</Alert> : null}
          <input
            type="password"
            className="input"
            placeholder="Admin password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoFocus
          />
          <button
            type="submit"
            className="btn btn--primary"
            disabled={unlocking || !password.trim()}
          >
            {unlocking ? <Spinner small /> : <ShieldCheck size={16} />}
            <span>Unlock Manager</span>
          </button>
        </form>
      </div>
    );
  }

  const khAccounts = accounts.filter((a) => (a.provider ?? 'khdiamond') !== 'sabayflix');
  const sfAccounts = accounts.filter((a) => a.provider === 'sabayflix');
  const shownAccounts = activeTab === 'sabayflix' ? sfAccounts : khAccounts;

  return (
    <div className="page admin-portal">
      <div className="page-header">
        <div>
          <h1 className="page-title">Multi-Platform Accounts</h1>
          <p className="page-sub">
            Manage KhDiamond ({summary?.by_provider?.khdiamond ?? 0} titles) &amp; SabayFlix (
            {summary?.by_provider?.sabayflix ?? 0} titles) privately.
          </p>
        </div>
        <div className="row gap-sm">
          <button
            type="button"
            className="btn btn--glass btn--sm"
            onClick={handleVerifyAll}
            disabled={busyId !== null}
          >
            <CheckCircle2 size={14} /> Verify All
          </button>
          <button
            type="button"
            className="btn btn--glass btn--sm"
            onClick={handleSyncAll}
            disabled={busyId !== null}
          >
            <RefreshCw size={14} /> Sync All
          </button>
          <button
            type="button"
            className="btn btn--glass btn--sm"
            onClick={handleRemoveInvalid}
            disabled={busyId !== null}
          >
            <Trash2 size={14} /> Remove Invalid
          </button>
          <button type="button" className="btn btn--glass btn--sm" onClick={handleLock}>
            <Lock size={14} /> Lock
          </button>
        </div>
      </div>

      {notice ? <Alert kind="success">{notice}</Alert> : null}
      {error ? <Alert kind="error">{error}</Alert> : null}

      {/* Platform Tabs: KhDiamond vs SabayFlix */}
      <div className="glass-seg" role="tablist" aria-label="Account platform">
        <button
          type="button"
          className={`glass-seg__btn${activeTab === 'khdiamond' ? ' is-active' : ''}`}
          onClick={() => setActiveTab('khdiamond')}
        >
          <Gem size={14} /> KhDiamond ({khAccounts.length})
        </button>
        <button
          type="button"
          className={`glass-seg__btn${activeTab === 'sabayflix' ? ' is-active' : ''}`}
          onClick={() => setActiveTab('sabayflix')}
        >
          <SabayFlixLogoMark size={14} /> SabayFlix ({sfAccounts.length})
        </button>
      </div>

      {/* Add Account + Bulk Import Grid */}
      <div className="admin-forms-grid">
        <form onSubmit={handleAddSingle} className="glass-panel admin-card">
          <h2 className="admin-card__title">
            <Plus size={16} /> Add {activeTab === 'sabayflix' ? 'SabayFlix' : 'KhDiamond'} Account
          </h2>
          <input
            className="input"
            placeholder={
              activeTab === 'sabayflix'
                ? 'SabayFlix email, phone, or username'
                : 'KhDiamond email address'
            }
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <input
            type="password"
            className="input"
            placeholder="Password"
            value={accPassword}
            onChange={(e) => setAccPassword(e.target.value)}
            required
          />
          <input
            className="input"
            placeholder="Optional label (e.g. Main VIP)"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
          />
          <button
            type="submit"
            className="btn btn--primary"
            disabled={adding || !email.trim() || !accPassword}
          >
            {adding ? <Spinner small /> : <Plus size={15} />}
            <span>
              Add &amp; Sync {activeTab === 'sabayflix' ? 'SabayFlix' : 'KhDiamond'}
            </span>
          </button>
        </form>

        <form onSubmit={handleBulkImport} className="glass-panel admin-card">
          <h2 className="admin-card__title">
            <Upload size={16} /> Bulk Paste ({activeTab === 'sabayflix' ? 'SabayFlix' : 'KhDiamond'})
          </h2>
          <textarea
            className="admin-textarea"
            rows={4}
            placeholder={
              activeTab === 'sabayflix'
                ? 'Paste one per line:\nusername1:password1\nemail2@example.com:password2'
                : 'Paste one per line:\nuser1@example.com:password1\nuser2@example.com:password2'
            }
            value={bulkLines}
            onChange={(e) => setBulkLines(e.target.value)}
          />
          <button
            type="submit"
            className="btn btn--glass"
            disabled={importing || !bulkLines.trim()}
          >
            {importing ? <Spinner small /> : <Upload size={15} />}
            <span>Import &amp; Sync Batch</span>
          </button>
        </form>
      </div>

      {/* Accounts List */}
      <section className="glass-panel admin-card">
        <div className="admin-card__head">
          <h2 className="admin-card__title">
            <Users size={16} /> {activeTab === 'sabayflix' ? 'SabayFlix' : 'KhDiamond'} Accounts (
            {shownAccounts.length})
          </h2>
          <button
            type="button"
            className="btn btn--glass btn--sm"
            onClick={() => void loadAll()}
            disabled={loading}
          >
            <RefreshCw size={13} /> Refresh
          </button>
        </div>

        {loading && shownAccounts.length === 0 ? (
          <div className="loading-center">
            <Spinner />
          </div>
        ) : shownAccounts.length === 0 ? (
          <p className="muted">
            No {activeTab === 'sabayflix' ? 'SabayFlix' : 'KhDiamond'} accounts added yet. Use the
            form above to enroll one.
          </p>
        ) : (
          <div className="admin-acct-list">
            {shownAccounts.map((acct) => (
              <div key={acct.id} className="admin-acct-row">
                <div className="admin-acct-info">
                  <div className="admin-acct-email">
                    {acct.provider === 'sabayflix' ? (
                      <SabayFlixLogoMark size={14} />
                    ) : (
                      <Gem size={14} className="accent-icon" />
                    )}
                    <strong>{acct.email_masked}</strong>
                    {acct.label ? <span className="glass-badge glass-badge--sm">{acct.label}</span> : null}
                    <span
                      className={`glass-badge glass-badge--sm ${
                        acct.status === 'valid' ? 'glass-badge--accent' : ''
                      }`}
                    >
                      {acct.status}
                    </span>
                  </div>
                  {acct.last_error ? (
                    <div className="admin-acct-err">{acct.last_error}</div>
                  ) : null}
                </div>

                <div className="row gap-sm">
                  <button
                    type="button"
                    className="btn btn--glass btn--sm"
                    onClick={() => void handleSyncOne(acct.id)}
                    disabled={busyId === acct.id}
                  >
                    {busyId === acct.id ? <Spinner small /> : <RefreshCw size={13} />} Sync
                  </button>
                  <button
                    type="button"
                    className="btn btn--glass btn--sm"
                    onClick={() => void handleToggleEnabled(acct)}
                    disabled={busyId === acct.id}
                  >
                    {acct.enabled ? 'Disable' : 'Enable'}
                  </button>
                  <button
                    type="button"
                    className="btn btn--glass btn--sm"
                    onClick={() => void handleDelete(acct.id)}
                    disabled={busyId === acct.id}
                    aria-label="Delete account"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

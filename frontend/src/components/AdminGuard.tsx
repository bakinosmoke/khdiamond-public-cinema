import { useState } from 'react';
import { KeyRound, Lock, ShieldCheck, Unlock, X } from 'lucide-react';
import { unlockAdmin } from '../api';
import { useAppActions } from '../context';
import { saveAdminSession } from '../settings';
import { Alert, Spinner } from './ui';

export function AdminUnlockModal({
  open,
  onClose,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!password.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await unlockAdmin(password.trim());
      saveAdminSession(res.token, res.expires_at);
      setPassword('');
      onSuccess();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Incorrect admin password.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="modal-backdrop"
      onClick={onClose}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(6, 8, 14, 0.76)',
        backdropFilter: 'blur(6px)',
        display: 'grid',
        placeItems: 'center',
        padding: 16,
        zIndex: 100,
      }}
    >
      <div
        className="card"
        onClick={(e) => e.stopPropagation()}
        style={{ width: '100%', maxWidth: 420, padding: 24 }}
      >
        <div
          className="row"
          style={{ justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}
        >
          <div className="row" style={{ gap: 10, alignItems: 'center' }}>
            <div className="brand-mark" style={{ width: 34, height: 34 }}>
              <KeyRound size={17} />
            </div>
            <div>
              <div style={{ fontWeight: 700, fontSize: 16 }}>Admin Unlock</div>
              <div className="muted" style={{ fontSize: 12 }}>
                Required to add/edit accounts or change settings
              </div>
            </div>
          </div>
          <button className="btn btn--icon btn--ghost" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>

        {error ? <Alert kind="error">{error}</Alert> : null}

        <form className="form" onSubmit={handleSubmit} style={{ marginTop: 12 }}>
          <label className="field">
            <span className="field__label">Admin Password</span>
            <input
              className="input"
              type="password"
              inputMode="numeric"
              autoFocus
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                setError(null);
              }}
              placeholder="Enter admin password"
            />
            <span className="field__hint">
              Watching and downloading movies is free &amp; public for everyone. Only account/server edits require the admin password.
            </span>
          </label>
          <div className="row" style={{ gap: 8, justifyContent: 'flex-end', marginTop: 6 }}>
            <button type="button" className="btn btn--ghost" onClick={onClose} disabled={busy}>
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn--primary"
              disabled={busy || !password.trim()}
            >
              {busy ? <Spinner small /> : <Unlock size={15} />}
              Unlock Admin
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function AdminGate({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  const { isAdmin, refreshAdminStatus } = useAppActions();
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (isAdmin) {
    return <>{children}</>;
  }

  async function handleInlineUnlock(e: React.FormEvent) {
    e.preventDefault();
    if (!password.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await unlockAdmin(password.trim());
      saveAdminSession(res.token, res.expires_at);
      setPassword('');
      refreshAdminStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Incorrect admin password.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page">
      <div className="card" style={{ maxWidth: 480, margin: '36px auto', padding: 28 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 14 }}>
          <div className="brand-mark" style={{ width: 42, height: 42 }}>
            <Lock size={20} />
          </div>
          <div>
            <h2 style={{ margin: 0, fontSize: 19 }}>{title} — Admin Locked</h2>
            <p className="muted" style={{ margin: '2px 0 0', fontSize: 13 }}>
              Public users can watch &amp; download movies freely. Enter admin password to edit.
            </p>
          </div>
        </div>

        {error ? <Alert kind="error">{error}</Alert> : null}

        <form className="form" onSubmit={handleInlineUnlock} style={{ marginTop: 12 }}>
          <label className="field">
            <span className="field__label">Admin Password</span>
            <input
              className="input"
              type="password"
              inputMode="numeric"
              autoFocus
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                setError(null);
              }}
              placeholder="Enter password to access"
            />
          </label>
          <button
            className="btn btn--primary"
            type="submit"
            disabled={busy || !password.trim()}
            style={{ width: '100%', justifyContent: 'center' }}
          >
            {busy ? <Spinner small /> : <ShieldCheck size={16} />}
            Unlock {title}
          </button>
        </form>
      </div>
    </div>
  );
}

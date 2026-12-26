import { useState } from 'react';
import { Link2, Lock, Save, Server, Shield, Trash2 } from 'lucide-react';
import { checkConnection } from '../api';
import { Alert } from '../components/ui';
import { useAppActions } from '../context';
import {
  DEFAULT_BASE_URL,
  clearToken,
  getBaseUrl,
  getToken,
  normalizeToken,
  saveBaseUrl,
  saveToken,
} from '../settings';

export function Settings() {
  const { lockAdmin, onDisconnect, refreshAdminStatus } = useAppActions();
  const [baseUrl, setBaseUrl] = useState(getBaseUrl());
  const [token, setToken] = useState(getToken());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const nextBase = baseUrl.trim().replace(/\/+$/, '') || DEFAULT_BASE_URL;
      const nextToken = normalizeToken(token);
      const { health, stats } = await checkConnection(nextBase, nextToken || undefined);
      saveBaseUrl(nextBase);
      if (nextToken) {
        saveToken(nextToken);
      }
      setBaseUrl(nextBase);
      setToken(nextToken);
      refreshAdminStatus();
      const total =
        (stats.MOVIE ?? 0) +
        (stats.TV_SERIES ?? 0) +
        (stats.SPECIAL ?? 0) +
        (stats.OVA ?? 0);
      setNotice(
        `Connected — ${health.service} v${health.version} (${health.status}), ${total} catalog item(s) accessible.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <h1 className="page__title">Admin Settings</h1>
          <p className="page__sub">
            Server connection settings and admin session controls.
          </p>
        </div>
      </div>

      {error ? <Alert kind="error">{error}</Alert> : null}
      {notice ? <Alert kind="success">{notice}</Alert> : null}

      <div className="card" style={{ maxWidth: 720 }}>
        <div className="card__title">
          <Server size={16} /> Connection
        </div>
        <form className="form" onSubmit={handleSave}>
          <label className="field">
            <span className="field__label">
              <Link2 size={14} /> API base URL
            </span>
            <input
              className="input"
              value={baseUrl}
              onChange={(e) => {
                setBaseUrl(e.target.value);
                setError(null);
              }}
              placeholder={DEFAULT_BASE_URL}
            />
            <span className="field__hint">
              Automatically detected as <code>{DEFAULT_BASE_URL}</code>. Leave default when running single-port on Termux.
            </span>
          </label>
          <label className="field">
            <span className="field__label">
              <Shield size={14} /> Optional Permanent API Bearer Token
            </span>
            <input
              className="input"
              type="password"
              value={token}
              onChange={(e) => {
                setToken(e.target.value);
                setError(null);
              }}
              placeholder="Optional (leave blank when using admin password)"
              autoComplete="off"
            />
            <span className="field__hint">
              Not required for public viewers or password-unlocked admin sessions.
            </span>
          </label>
          <div className="form-actions">
            <button className="btn btn--primary" type="submit" disabled={busy}>
              {busy ? <span className="spinner spinner--sm" /> : <Save size={16} />}
              Save &amp; test
            </button>
            <button
              className="btn btn--ghost"
              type="button"
              disabled={busy}
              onClick={lockAdmin}
            >
              <Lock size={16} /> Lock Admin Session
            </button>
            {token ? (
              <button
                className="btn btn--ghost"
                type="button"
                disabled={busy}
                onClick={() => {
                  clearToken();
                  setToken('');
                  onDisconnect();
                }}
              >
                <Trash2 size={16} /> Clear Saved Token
              </button>
            ) : null}
          </div>
        </form>
      </div>
    </div>
  );
}

export default Settings;

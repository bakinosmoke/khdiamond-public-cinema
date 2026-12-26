import { useEffect, useState } from 'react';
import { Gem, PlugZap, Save, Server } from 'lucide-react';
import { ApiError, checkConnection } from '../api';
import {
  DEFAULT_BASE_URL,
  getBaseUrl,
  getToken,
  normalizeToken,
  saveSettings,
} from '../settings';
import { Alert } from '../components/ui';

interface SetupProps {
  onConfigured: () => void;
  initialError?: string | null;
}

function describeConnectionError(err: unknown): string {
  const message = err instanceof Error ? err.message : String(err);
  if (err instanceof ApiError && err.status === 401) {
    return `${message} Check the API token in ~/.config/khdiamond/api.token and try again.`;
  }
  return message;
}

export default function Setup({ onConfigured, initialError = null }: SetupProps) {
  const [baseUrl, setBaseUrl] = useState(getBaseUrl() === DEFAULT_BASE_URL ? '' : getBaseUrl());
  const [token, setToken] = useState(getToken());
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testResult, setTestResult] = useState<string | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(initialError);

  useEffect(() => {
    if (initialError) setError(initialError);
  }, [initialError]);

  const effectiveBase = baseUrl.trim() || DEFAULT_BASE_URL;

  async function verify(): Promise<
    | { ok: true; version: string; service: string; status: string; mediaTotal: number }
    | { ok: false; error: string }
  > {
    const cleanToken = normalizeToken(token);
    if (!cleanToken) {
      return { ok: false, error: 'Please enter your API token to continue.' };
    }
    try {
      const { health, stats } = await checkConnection(effectiveBase, cleanToken);
      const mediaTotal =
        (stats.MOVIE ?? 0) +
        (stats.TV_SERIES ?? 0) +
        (stats.SPECIAL ?? 0) +
        (stats.OVA ?? 0);
      return {
        ok: true,
        version: health.version ?? '',
        service: health.service ?? 'service',
        status: health.status ?? 'ok',
        mediaTotal,
      };
    } catch (err) {
      return { ok: false, error: describeConnectionError(err) };
    }
  }

  const testConnection = async () => {
    setTesting(true);
    setTestResult(null);
    setTestError(null);
    setError(null);
    try {
      const result = await verify();
      if (result.ok) {
        setTestResult(
          `Connected and authenticated — ${result.service} ${result.version} (${result.status}), ${result.mediaTotal} catalog item(s) accessible.`,
        );
      } else {
        setTestError(result.error);
      }
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setTestResult(null);
    setTestError(null);
    setError(null);
    try {
      const result = await verify();
      if (!result.ok) {
        setError(result.error);
        return;
      }
      saveSettings(effectiveBase, normalizeToken(token));
      setToken(normalizeToken(token));
      onConfigured();
    } finally {
      setSaving(false);
    }
  };

  const busy = testing || saving;

  return (
    <div className="setup">
      <div className="setup__panel">
        <div className="setup__brand">
          <div className="brand-mark">
            <Gem size={26} />
          </div>
          <h1>KhDiamond Premium</h1>
          <p className="muted">
            Connect to your local backend to manage movies, series, and downloads.
          </p>
        </div>

        <form
          className="form"
          onSubmit={(e) => {
            e.preventDefault();
            void handleSave();
          }}
        >
          <div className="field">
            <label className="label" htmlFor="baseUrl">
              API base URL
            </label>
            <input
              id="baseUrl"
              className="input"
              value={baseUrl}
              onChange={(e) => {
                setBaseUrl(e.target.value);
                setError(null);
              }}
              placeholder={DEFAULT_BASE_URL}
              spellCheck={false}
            />
            <span className="hint">
              Leave blank for <span className="mono">{DEFAULT_BASE_URL}</span>
            </span>
          </div>

          <div className="field">
            <label className="label" htmlFor="token">
              API token
            </label>
            <input
              id="token"
              className="input"
              type="password"
              value={token}
              onChange={(e) => {
                setToken(e.target.value);
                setError(null);
              }}
              placeholder="Paste your bearer token"
              autoComplete="off"
              spellCheck={false}
            />
            <span className="hint">
              Sent as <span className="mono">Authorization: Bearer &lt;token&gt;</span> on every
              request. Local token file:{' '}
              <span className="mono">~/.config/khdiamond/api.token</span>
            </span>
          </div>

          {error ? (
            <Alert kind="error">
              <span>{error}</span>
            </Alert>
          ) : null}
          {testResult ? (
            <Alert kind="success">
              <Server size={18} style={{ flexShrink: 0, marginTop: 1 }} />
              <span>{testResult}</span>
            </Alert>
          ) : null}
          {testError ? (
            <Alert kind="error">
              <PlugZap size={18} style={{ flexShrink: 0, marginTop: 1 }} />
              <span>{testError}</span>
            </Alert>
          ) : null}

          <div className="flex">
            <button
              type="button"
              className="btn"
              onClick={() => void testConnection()}
              disabled={busy}
            >
              {testing ? <span className="spinner spinner--sm" /> : <PlugZap size={16} />}
              Test connection
            </button>
            <button
              type="submit"
              className="btn btn--primary"
              disabled={busy || !normalizeToken(token)}
            >
              {saving ? <span className="spinner spinner--sm" /> : <Save size={16} />}
              Save &amp; continue
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

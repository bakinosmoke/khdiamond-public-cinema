// Local persistence of connection settings, admin unlock session, and watch resume timestamps.

const BASE_URL_KEY = 'khdiamond.baseUrl';
const TOKEN_KEY = 'khdiamond.token';
const ADMIN_TOKEN_KEY = 'khdiamond.adminToken';
const ADMIN_EXP_KEY = 'khdiamond.adminExpiresAt';
const WATCH_PROGRESS_PREFIX = 'khdiamond.watch.';

function computeDefaultBaseUrl(): string {
  if (typeof window !== 'undefined' && window.location) {
    const { protocol, hostname, port, origin } = window.location;
    // Vite dev (5173) or Vite preview (4173) talks to standalone API on 8791/8790
    if (port === '5173' || port === '4173') {
      return `${protocol}//${hostname}:8791`;
    }
    // Single-port Termux / --serve-frontend mode talks to same origin (local or LAN IP!)
    if (origin && origin.startsWith('http')) {
      return origin;
    }
  }
  return 'http://127.0.0.1:8790';
}

export const DEFAULT_BASE_URL = computeDefaultBaseUrl();

let memoryBaseUrl = '';
let memoryToken = '';
let memoryAdminToken = '';
let memoryAdminExpiresAt = 0;

function readStorage(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Ignore storage failures in restricted private windows.
  }
}

function removeStorage(key: string): void {
  try {
    localStorage.removeItem(key);
  } catch {
    // Nothing else to clean up.
  }
}

export function normalizeToken(raw: string | null | undefined): string {
  let value = (raw ?? '').replace(/[\uFEFF\u200B-\u200D\u2060]/g, '').trim();

  for (let i = 0; i < 3; i += 1) {
    const before = value;
    value = value
      .replace(/^authorization\s*:\s*/i, '')
      .replace(/^bearer(?:\s+|$)/i, '')
      .trim();
    if (
      value.length >= 2 &&
      ((value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'")))
    ) {
      value = value.slice(1, -1).trim();
    }
    if (value === before) break;
  }

  return value.replace(/\s+/g, '');
}

export function getBaseUrl(): string {
  const value = readStorage(BASE_URL_KEY) ?? memoryBaseUrl;
  return (value ?? '').trim().replace(/\/+$/, '') || computeDefaultBaseUrl();
}

export function getToken(): string {
  const value = normalizeToken(readStorage(TOKEN_KEY) ?? memoryToken);
  if (value === 'khdiamond-dev-token') {
    removeStorage(TOKEN_KEY);
    memoryToken = '';
    return '';
  }
  return value;
}

export function getAdminToken(): string {
  const token = normalizeToken(readStorage(ADMIN_TOKEN_KEY) ?? memoryAdminToken);
  if (!token) return '';
  const rawExp = readStorage(ADMIN_EXP_KEY);
  const exp = rawExp ? Number(rawExp) : memoryAdminExpiresAt;
  if (exp && Number.isFinite(exp) && Date.now() / 1000 >= exp) {
    clearAdminSession();
    return '';
  }
  return token;
}

/**
 * Returns whichever valid authorization token is currently active:
 * admin unlock session token (from password 1122) OR manual API bearer token.
 */
export function getActiveAuthToken(): string {
  return getAdminToken() || getToken();
}

export function hasToken(): boolean {
  return getActiveAuthToken().length > 0;
}

export function saveAdminSession(token: string, expiresAt: number): void {
  const clean = normalizeToken(token);
  memoryAdminToken = clean;
  memoryAdminExpiresAt = expiresAt;
  writeStorage(ADMIN_TOKEN_KEY, clean);
  writeStorage(ADMIN_EXP_KEY, String(expiresAt));
}

export function clearAdminSession(): void {
  memoryAdminToken = '';
  memoryAdminExpiresAt = 0;
  removeStorage(ADMIN_TOKEN_KEY);
  removeStorage(ADMIN_EXP_KEY);
}

export function saveSettings(baseUrl: string, token: string): void {
  saveBaseUrl(baseUrl);
  saveToken(token);
}

export function saveBaseUrl(baseUrl: string): void {
  const value = baseUrl.trim().replace(/\/+$/, '');
  memoryBaseUrl = value;
  if (value) {
    writeStorage(BASE_URL_KEY, value);
  } else {
    removeStorage(BASE_URL_KEY);
  }
}

export function saveToken(token: string): void {
  const value = normalizeToken(token);
  memoryToken = value;
  if (value) {
    writeStorage(TOKEN_KEY, value);
  } else {
    removeStorage(TOKEN_KEY);
  }
}

export function clearToken(): void {
  memoryToken = '';
  removeStorage(TOKEN_KEY);
  clearAdminSession();
}

// ---- Watch Resume Progress (localStorage) -----------------------------------

export interface WatchProgressEntry {
  position: number;
  duration: number;
  updatedAt: number;
}

export function getWatchProgress(key: string): WatchProgressEntry | null {
  const raw = readStorage(`${WATCH_PROGRESS_PREFIX}${key}`);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as WatchProgressEntry;
    if (typeof parsed.position === 'number' && parsed.position > 5) {
      return parsed;
    }
  } catch {
    // Ignore malformed entries
  }
  return null;
}

export function saveWatchProgress(key: string, position: number, duration: number): void {
  if (!Number.isFinite(position) || position < 3) return;
  if (Number.isFinite(duration) && duration > 30 && position >= duration - 15) {
    // Finished watching — clear resume prompt
    removeStorage(`${WATCH_PROGRESS_PREFIX}${key}`);
    return;
  }
  writeStorage(
    `${WATCH_PROGRESS_PREFIX}${key}`,
    JSON.stringify({
      position: Math.floor(position),
      duration: Number.isFinite(duration) ? Math.floor(duration) : 0,
      updatedAt: Date.now(),
    }),
  );
}

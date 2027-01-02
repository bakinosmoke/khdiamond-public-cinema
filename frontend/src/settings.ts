// Local persistence of connection base URL, watch history, personal watchlist, and UI theme/language.

const BASE_URL_KEY = 'khdiamond.baseUrl';
const TOKEN_KEY = 'khdiamond.token';
const ADMIN_TOKEN_KEY = 'khdiamond.adminToken';
const ADMIN_EXP_KEY = 'khdiamond.adminExpiresAt';
const WATCH_PROGRESS_PREFIX = 'khdiamond.watch.';
const WATCHLIST_KEY = 'khdiamond.watchlist.v1';
const LANG_KEY = 'khdiamond.lang';
const THEME_KEY = 'khdiamond.theme';

export type CinemaLang = 'en' | 'km';
export type CinemaTheme = 'gold' | 'crimson' | 'sapphire';

function computeDefaultBaseUrl(): string {
  if (typeof window !== 'undefined' && window.location) {
    const { protocol, hostname, port, origin } = window.location;
    if (port === '5173' || port === '4173') {
      return `${protocol}//${hostname}:8791`;
    }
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
    // Ignore storage failures in private windows.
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

// ---- Language & Liquid Glass Accent Theme -----------------------------------

export function getSavedLang(): CinemaLang {
  const v = readStorage(LANG_KEY);
  return v === 'km' ? 'km' : 'en';
}

export function saveLang(lang: CinemaLang): void {
  writeStorage(LANG_KEY, lang);
}

export function getSavedTheme(): CinemaTheme {
  const v = readStorage(THEME_KEY);
  if (v === 'crimson' || v === 'sapphire') return v;
  return 'gold';
}

export function saveTheme(theme: CinemaTheme): void {
  writeStorage(THEME_KEY, theme);
}

// ---- Personal Watchlist (localStorage) --------------------------------------

export const WATCHLIST_CHANGE_EVENT = 'khdiamond:watchlist-change';

export function getWatchlistIds(): string[] {
  const raw = readStorage(WATCHLIST_KEY);
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return parsed.filter((x): x is string => typeof x === 'string' && x.length > 0);
    }
  } catch {
    // Ignore malformed data
  }
  return [];
}

export function toggleWatchlistId(mediaId: string): string[] {
  const current = getWatchlistIds();
  const next = current.includes(mediaId)
    ? current.filter((id) => id !== mediaId)
    : [mediaId, ...current];
  writeStorage(WATCHLIST_KEY, JSON.stringify(next.slice(0, 200)));
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(WATCHLIST_CHANGE_EVENT));
  }
  return next;
}

// ---- Watch Resume Progress & Continue Watching History ----------------------

export interface WatchProgressEntry {
  position: number;
  duration: number;
  updatedAt: number;
  title?: string;
  posterUrl?: string | null;
  episodeLabel?: string | null;
}

export interface WatchHistoryItem extends WatchProgressEntry {
  key: string;
  mediaId: string;
  episodeId: string | null;
}

export const WATCH_HISTORY_EVENT = 'khdiamond:watch-history';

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

export function saveWatchProgress(
  key: string,
  position: number,
  duration: number,
  meta?: { title?: string; posterUrl?: string | null; episodeLabel?: string | null },
): void {
  if (!Number.isFinite(position) || position < 3) return;
  if (Number.isFinite(duration) && duration > 30 && position >= duration - 15) {
    removeStorage(`${WATCH_PROGRESS_PREFIX}${key}`);
    return;
  }
  const existing = getWatchProgress(key);
  writeStorage(
    `${WATCH_PROGRESS_PREFIX}${key}`,
    JSON.stringify({
      position: Math.floor(position),
      duration: Number.isFinite(duration) ? Math.floor(duration) : existing?.duration ?? 0,
      updatedAt: Date.now(),
      title: meta?.title ?? existing?.title,
      posterUrl: meta?.posterUrl ?? existing?.posterUrl ?? null,
      episodeLabel: meta?.episodeLabel ?? existing?.episodeLabel ?? null,
    }),
  );
}

export function removeWatchProgress(key: string): void {
  removeStorage(`${WATCH_PROGRESS_PREFIX}${key}`);
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(WATCH_HISTORY_EVENT));
  }
}

export function listWatchHistory(limit = 16): WatchHistoryItem[] {
  const out: WatchHistoryItem[] = [];
  try {
    for (let i = 0; i < localStorage.length; i += 1) {
      const storageKey = localStorage.key(i);
      if (!storageKey || !storageKey.startsWith(WATCH_PROGRESS_PREFIX)) continue;
      const key = storageKey.slice(WATCH_PROGRESS_PREFIX.length);
      if (!key) continue;
      const entry = getWatchProgress(key);
      if (!entry) continue;
      const colonIdx = key.indexOf(':');
      const mediaId = colonIdx === -1 ? key : key.slice(0, colonIdx);
      const episodeId = colonIdx === -1 ? null : key.slice(colonIdx + 1);
      out.push({
        ...entry,
        key,
        mediaId,
        episodeId,
      });
    }
  } catch {
    return [];
  }
  out.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
  return out.slice(0, limit);
}

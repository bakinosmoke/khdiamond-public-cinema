import {
  DEFAULT_BASE_URL,
  getActiveAuthToken,
  getBaseUrl,
  normalizeToken,
} from './settings';
import type {
  Account,
  AdminStatusResponse,
  CatalogResponse,
  CatalogScan,
  CatalogStats,
  DiagnosticsReport,
  DownloadPlan,
  EnqueueResult,
  Genre,
  HealthResponse,
  Job,
  JobDetail,
  LibraryResponse,
  MediaDetail,
  PlaybackInfoResponse,
  PlanRequest,
  PrepareDownloadResponse,
  PublicJobProgress,
  PublicSummaryResponse,
  QueueResponse,
  RunStatus,
} from './types';

export const AUTH_ERROR_EVENT = 'khdiamond:auth-error';

export interface AuthErrorDetail {
  status: number;
  message: string;
  path: string;
}

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

interface RequestConfig {
  baseUrl?: string;
  token?: string | null;
  notifyAuthError?: boolean;
}

function authFailureMessage(status: number, detail: string): string {
  if (detail) return detail;
  if (status === 401) return 'Admin password required (enter password to edit or manage accounts).';
  if (status === 403) return 'Access denied (403 Forbidden).';
  return `Request failed with status ${status}`;
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  config: RequestConfig = {},
): Promise<T> {
  const baseUrl = (config.baseUrl ?? getBaseUrl()).trim().replace(/\/+$/, '') || DEFAULT_BASE_URL;
  const url = `${baseUrl}${path}`;

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((options.headers as Record<string, string> | undefined) ?? {}),
  };

  const token = 'token' in config ? normalizeToken(config.token) : getActiveAuthToken();
  if (token && !path.startsWith('/health')) {
    headers.Authorization = `Bearer ${token}`;
  }

  let res: Response;
  try {
    res = await fetch(url, { ...options, headers });
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new ApiError(`Cannot reach backend at ${baseUrl} (${detail})`, 0);
  }

  if (!res.ok) {
    let detail = '';
    const rawBody = await res.text().catch(() => '');
    if (rawBody) {
      try {
        const body = JSON.parse(rawBody) as { detail?: unknown; message?: unknown };
        detail =
          typeof body.detail === 'string'
            ? body.detail
            : typeof body.message === 'string'
              ? body.message
              : body.detail !== undefined
                ? JSON.stringify(body.detail)
                : '';
      } catch {
        detail = rawBody.trim().slice(0, 300);
      }
    }
    const message = authFailureMessage(res.status, detail);
    if (
      res.status === 401 &&
      config.notifyAuthError !== false &&
      !path.startsWith('/health') &&
      !path.startsWith('/api/v1/auth/admin/unlock') &&
      typeof window !== 'undefined'
    ) {
      const eventDetail: AuthErrorDetail = { status: 401, message, path };
      window.dispatchEvent(new CustomEvent<AuthErrorDetail>(AUTH_ERROR_EVENT, { detail: eventDetail }));
    }
    throw new ApiError(message, res.status);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

function queryString(params: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  }
  return parts.length ? `?${parts.join('&')}` : '';
}

export function resolveApiUrl(path: string): string {
  if (!path) return '';
  if (path.startsWith('http://') || path.startsWith('https://')) return path;
  const baseUrl = getBaseUrl().trim().replace(/\/+$/, '') || DEFAULT_BASE_URL;
  return `${baseUrl}${path.startsWith('/') ? path : `/${path}`}`;
}

export function isProxyableArtworkHost(remoteUrl: string): boolean {
  try {
    const parsed = new URL(remoteUrl);
    if (parsed.protocol !== 'https:') return false;
    const host = parsed.hostname.toLowerCase();
    return (
      host === 'khdiamond.net' ||
      host === 'www.khdiamond.net' ||
      host === 'cdn-sg.sf-api.net' ||
      host === 'cdn.sf-api.net' ||
      host === 'cdn.sabayflix.net' ||
      host === 'www.sabayflix.net' ||
      host === 'image.tmdb.org'
    );
  } catch {
    return false;
  }
}

export function artworkProxyUrl(remoteUrl: string, width = 0): string {
  const cleaned = remoteUrl.trim();
  if (!cleaned) return '';
  if (cleaned.includes('/api/v1/artwork/')) return cleaned;
  const wParam = width > 0 ? `&w=${Math.round(width)}` : '';
  return resolveApiUrl(`/api/v1/artwork/proxy?url=${encodeURIComponent(cleaned)}${wParam}`);
}

export function mediaArtworkUrl(
  mediaId: string | null | undefined,
  kind: 'poster' | 'backdrop' = 'poster',
  width = 480,
): string {
  const cleanId = (mediaId ?? '').trim();
  if (!cleanId) return '';
  const wParam = width > 0 ? `?w=${Math.round(width)}` : '';
  return resolveApiUrl(
    `/api/v1/artwork/media/${encodeURIComponent(cleanId)}/${kind}${wParam}`,
  );
}

export function cssBgUrl(
  remoteUrl: string | null | undefined,
  width = 1280,
  mediaId?: string | null,
  kind: 'poster' | 'backdrop' = 'backdrop',
): string | undefined {
  const cleanId = (mediaId ?? '').trim();
  if (cleanId) {
    const safe = mediaArtworkUrl(cleanId, kind, width).replace(/"/g, '%22');
    return `url("${safe}")`;
  }
  const cleaned = (remoteUrl ?? '').trim();
  if (!cleaned) return undefined;
  const target = isProxyableArtworkHost(cleaned) ? artworkProxyUrl(cleaned, width) : cleaned;
  const safe = target.replace(/"/g, '%22');
  return `url("${safe}")`;
}

// ---- Health & Public / Admin Auth -------------------------------------------

export function fetchHealth(): Promise<HealthResponse> {
  return request<HealthResponse>('/health');
}

export function fetchAdminStatus(): Promise<AdminStatusResponse> {
  return request<AdminStatusResponse>('/api/v1/auth/admin/status', {}, { notifyAuthError: false });
}

export function unlockAdmin(password: string): Promise<{
  unlocked: boolean;
  token: string;
  expires_at: number;
}> {
  return request<{
    unlocked: boolean;
    token: string;
    expires_at: number;
  }>(
    '/api/v1/auth/admin/unlock',
    {
      method: 'POST',
      body: JSON.stringify({ password }),
    },
    { notifyAuthError: false },
  );
}

export function fetchPublicSummary(): Promise<PublicSummaryResponse> {
  return request<PublicSummaryResponse>('/api/v1/public/summary', {}, { notifyAuthError: false });
}

export async function checkConnection(
  baseUrl: string,
  token?: string,
): Promise<{ health: HealthResponse; stats: CatalogStats }> {
  const cleanBase = (baseUrl.trim() || DEFAULT_BASE_URL).replace(/\/+$/, '');
  const cleanToken = normalizeToken(token);
  const health = await request<HealthResponse>(
    '/health',
    {},
    { baseUrl: cleanBase, token: null, notifyAuthError: false },
  );
  if (cleanToken) {
    // Verify admin/bearer token against a protected endpoint
    await request<DiagnosticsReport>(
      '/api/v1/diagnostics',
      {},
      { baseUrl: cleanBase, token: cleanToken, notifyAuthError: false },
    );
  }
  const stats = await request<CatalogStats>(
    '/api/v1/catalog/stats',
    {},
    { baseUrl: cleanBase, token: cleanToken || null, notifyAuthError: false },
  );
  return { health, stats };
}

// ---- Streaming & Fast Public Downloads --------------------------------------

export function fetchPlaybackInfo(
  mediaId: string,
  episodeId?: string | null,
): Promise<PlaybackInfoResponse> {
  const qs = queryString({ episode_id: episodeId ?? undefined });
  return request<PlaybackInfoResponse>(
    `/api/v1/stream/media/${encodeURIComponent(mediaId)}/info${qs}`,
    {},
    { notifyAuthError: false },
  );
}

export function preparePublicDownload(body: {
  media_id: string;
  episode_id?: string | null;
  quality?: string;
}): Promise<PrepareDownloadResponse> {
  return request<PrepareDownloadResponse>(
    '/api/v1/public/prepare-download',
    {
      method: 'POST',
      body: JSON.stringify(body),
    },
    { notifyAuthError: false },
  );
}

export function fetchPublicJobProgress(jobId: string): Promise<PublicJobProgress> {
  return request<PublicJobProgress>(
    `/api/v1/public/jobs/${encodeURIComponent(jobId)}`,
    {},
    { notifyAuthError: false },
  );
}

export function mediaFileStreamUrl(fileId: string): string {
  return resolveApiUrl(`/api/v1/media-files/${encodeURIComponent(fileId)}/stream`);
}

export function mediaFileDownloadUrl(fileId: string): string {
  return resolveApiUrl(`/api/v1/media-files/${encodeURIComponent(fileId)}/download`);
}

export function liveHlsPlaylistUrl(
  mediaId: string,
  episodeId?: string | null,
  quality = 'auto',
): string {
  const qs = queryString({ episode_id: episodeId ?? undefined, quality });
  return resolveApiUrl(`/api/v1/stream/media/${encodeURIComponent(mediaId)}/playlist.m3u8${qs}`);
}

// ---- Diagnostics (Admin) ----------------------------------------------------

export function fetchDiagnostics(): Promise<DiagnosticsReport> {
  return request<DiagnosticsReport>('/api/v1/diagnostics');
}

export function createDatabaseBackup(): Promise<{
  backup_path: string;
  size_bytes: number;
  created_at: string;
}> {
  return request<{
    backup_path: string;
    size_bytes: number;
    created_at: string;
  }>('/api/v1/diagnostics/backup', { method: 'POST' });
}

// ---- Catalog (Public reads, Admin scans/fetch) ------------------------------

export interface CatalogParams {
  type?: string;
  query?: string;
  year?: string | number;
  genre?: string;
  provider?: string;
  min_rating?: string | number;
  sort?: string;
  local_only?: boolean;
  shared_only?: boolean;
  limit?: number;
  offset?: number;
}

export function fetchCatalog(params: CatalogParams = {}): Promise<CatalogResponse> {
  return request<CatalogResponse>(
    `/api/v1/catalog${queryString(params as Record<string, unknown>)}`,
    {},
    { notifyAuthError: false },
  );
}

export function fetchCatalogStats(): Promise<CatalogStats> {
  return request<CatalogStats>('/api/v1/catalog/stats', {}, { notifyAuthError: false });
}

export function fetchCatalogScans(): Promise<{ scans: CatalogScan[] }> {
  return request<{ scans: CatalogScan[] }>('/api/v1/catalog/scans', {}, { notifyAuthError: false });
}

export interface GenresParams {
  type?: string;
  provider?: string;
  local_only?: boolean;
  active_only?: boolean;
}

export function fetchGenres(params: GenresParams = {}): Promise<{ genres: Genre[] }> {
  return request<{ genres: Genre[] }>(
    `/api/v1/genres${queryString(params as Record<string, unknown>)}`,
    {},
    { notifyAuthError: false },
  );
}

export function fetchMediaDetail(id: string): Promise<MediaDetail> {
  return request<MediaDetail>(
    `/api/v1/media/${encodeURIComponent(id)}`,
    {},
    { notifyAuthError: false },
  );
}

export function fetchMetadata(url: string): Promise<MediaDetail> {
  return request<MediaDetail>('/api/v1/metadata/fetch', {
    method: 'POST',
    body: JSON.stringify({ url }),
  });
}

export function startScan(
  scope: 'movies' | 'tvshows',
  maxPages: number,
): Promise<CatalogScan> {
  return request<CatalogScan>('/api/v1/scan', {
    method: 'POST',
    body: JSON.stringify({ scope, max_pages: maxPages }),
  });
}

// ---- Accounts (Admin) -------------------------------------------------------

export function fetchAccounts(provider?: string): Promise<{ accounts: Account[] }> {
  const qs = provider ? queryString({ provider }) : '';
  return request<{ accounts: Account[] }>(`/api/v1/accounts${qs}`);
}

export function createAccount(body: {
  email: string;
  password: string;
  provider?: 'khdiamond' | 'sabayflix';
  label?: string;
  auto_sync?: boolean;
}): Promise<Account> {
  return request<Account>('/api/v1/accounts', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function importAccounts(
  lines: string,
  provider: 'khdiamond' | 'sabayflix' = 'khdiamond',
): Promise<{
  imported: number;
  synced_accounts?: number;
  synced_items?: number;
  errors: string[];
  accounts: Account[];
}> {
  return request<{
    imported: number;
    synced_accounts?: number;
    synced_items?: number;
    errors: string[];
    accounts: Account[];
  }>('/api/v1/accounts/import', {
    method: 'POST',
    body: JSON.stringify({ lines, provider }),
  });
}

export function syncAllAccounts(): Promise<{
  synced_accounts: number;
  total_items: number;
  total_mappings: number;
  errors: string[];
}> {
  return request<{
    synced_accounts: number;
    total_items: number;
    total_mappings: number;
    errors: string[];
  }>('/api/v1/accounts/sync-all', { method: 'POST' });
}

export function verifyAllAccounts(
  scope: 'enabled' | 'unknown' | 'needs_reauth' | 'all' = 'all',
): Promise<{
  scope: string;
  checked: number;
  valid: number;
  needs_reauth: number;
  disabled: number;
}> {
  return request<{
    scope: string;
    checked: number;
    valid: number;
    needs_reauth: number;
    disabled: number;
  }>('/api/v1/accounts/verify-all', {
    method: 'POST',
    body: JSON.stringify({ scope }),
  });
}

export function removeInvalidAccounts(includeDisabled = false): Promise<{
  removed: number;
  removed_ids: string[];
  removed_accounts: string[];
  remaining: number;
}> {
  return request<{
    removed: number;
    removed_ids: string[];
    removed_accounts: string[];
    remaining: number;
  }>('/api/v1/accounts/remove-invalid', {
    method: 'POST',
    body: JSON.stringify({ include_disabled: includeDisabled }),
  });
}

export function syncAccount(
  id: string,
): Promise<{ synced_items: number; access_mappings: number }> {
  return request<{ synced_items: number; access_mappings: number }>(
    `/api/v1/accounts/${encodeURIComponent(id)}/sync`,
    { method: 'POST' },
  );
}

export function verifyAccount(id: string): Promise<{ status: string }> {
  return request<{ status: string }>(
    `/api/v1/accounts/${encodeURIComponent(id)}/verify`,
    { method: 'POST' },
  );
}

export function enableAccount(id: string): Promise<Account> {
  return request<Account>(`/api/v1/accounts/${encodeURIComponent(id)}/enable`, {
    method: 'POST',
  });
}

export function disableAccount(id: string): Promise<Account> {
  return request<Account>(`/api/v1/accounts/${encodeURIComponent(id)}/disable`, {
    method: 'POST',
  });
}

export function deleteAccount(id: string): Promise<void> {
  return request<void>(`/api/v1/accounts/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export function updateAccountPassword(
  id: string,
  password: string,
  autoSync = true,
): Promise<{
  id: string;
  updated: boolean;
  status?: string;
  sync?: { synced: boolean; synced_items: number; access_mappings: number; error: string | null };
}> {
  return request<{
    id: string;
    updated: boolean;
    status?: string;
    sync?: { synced: boolean; synced_items: number; access_mappings: number; error: string | null };
  }>(
    `/api/v1/accounts/${encodeURIComponent(id)}/credentials`,
    {
      method: 'POST',
      body: JSON.stringify({ password, auto_sync: autoSync }),
    },
  );
}

// ---- Planner (Admin) --------------------------------------------------------

export function buildPlan(body: PlanRequest): Promise<DownloadPlan> {
  return request<DownloadPlan>('/api/v1/plan', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function enqueuePlan(plan: DownloadPlan): Promise<EnqueueResult> {
  return request<EnqueueResult>('/api/v1/plan/enqueue', {
    method: 'POST',
    body: JSON.stringify({ plan, confirm_bulk: true }),
  });
}

// ---- Queue (Admin) ----------------------------------------------------------

export function fetchQueue(params: {
  status?: string;
  limit?: number;
  offset?: number;
} = {}): Promise<QueueResponse> {
  return request<QueueResponse>(
    `/api/v1/queue${queryString(params as Record<string, unknown>)}`,
  );
}

export function fetchJob(id: string): Promise<JobDetail> {
  return request<JobDetail>(`/api/v1/queue/${encodeURIComponent(id)}`);
}

export function pauseJob(id: string): Promise<Job> {
  return request<Job>(`/api/v1/queue/${encodeURIComponent(id)}/pause`, {
    method: 'POST',
  });
}

export function resumeJob(id: string): Promise<Job> {
  return request<Job>(`/api/v1/queue/${encodeURIComponent(id)}/resume`, {
    method: 'POST',
  });
}

export function cancelJob(id: string): Promise<Job> {
  return request<Job>(`/api/v1/queue/${encodeURIComponent(id)}/cancel`, {
    method: 'POST',
  });
}

export function runWorker(once = false): Promise<{ started: boolean; active_job_id?: string | null }> {
  return request<{ started: boolean; active_job_id?: string | null }>(
    '/api/v1/queue/run',
    { method: 'POST', body: JSON.stringify({ once }) },
  );
}

export function fetchRunStatus(): Promise<RunStatus> {
  return request<RunStatus>('/api/v1/queue/run/status');
}

// ---- Library (Public list, Admin reconcile) ---------------------------------

export function fetchLibrary(params: {
  limit?: number;
  offset?: number;
  on_disk_only?: boolean;
} = {}): Promise<LibraryResponse> {
  return request<LibraryResponse>(
    `/api/v1/library${queryString(params as Record<string, unknown>)}`,
    {},
    { notifyAuthError: false },
  );
}

export function reconcileLibrary(checksums: boolean): Promise<{
  checked: number;
  verified: number;
  missing: number;
  corrupt: number;
}> {
  return request<{
    checked: number;
    verified: number;
    missing: number;
    corrupt: number;
  }>('/api/v1/library/reconcile', {
    method: 'POST',
    body: JSON.stringify({ checksums }),
  });
}

// Shared TypeScript interfaces mirroring the FastAPI JSON contract.

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
}

export interface AdminStatusResponse {
  unlocked: boolean;
  public_mode: boolean;
  shared_accounts_enabled: number;
  shared_accounts_valid: number;
}

export interface PublicSummaryResponse {
  movies: number;
  series: number;
  episodes: number;
  playable_files: number;
  total_library_bytes: number;
  by_provider?: {
    khdiamond: number;
    sabayflix: number;
  };
  shared_accounts_enabled: number;
  shared_accounts_valid: number;
}

export interface MediaItem {
  id: string;
  content_type: string;
  source_site?: string;
  source_id: string;
  canonical_url: string;
  title_khmer: string | null;
  title_english: string | null;
  title_original: string | null;
  year: number | null;
  age_rating: string | null;
  khdiamond_rating: number | null;
  imdb_rating: number | null;
  tmdb_rating: number | null;
  availability_state: string | null;
  metadata_synced_at: string | null;
  poster_url: string | null;
  has_local_file?: boolean;
  local_file_id?: string | null;
  can_stream?: boolean;
  synopsis_khmer?: string | null;
  synopsis_english?: string | null;
  countries?: string[];
  release_date?: string | null;
  backdrop_url?: string | null;
}

export interface CatalogResponse {
  items: MediaItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface CatalogStats {
  MOVIE: number;
  TV_SERIES: number;
  SPECIAL: number;
  OVA: number;
  SEASONS: number;
  EPISODES: number;
}

export interface CatalogScan {
  id: string;
  provider: string;
  scan_scope: string;
  account_id: string | null;
  status: string;
  started_at: string;
  finished_at: string | null;
  current_page: number;
  total_pages: number | null;
  next_cursor_url: string | null;
  items_discovered: number;
  items_new: number;
  items_updated: number;
  error_summary: string | null;
}

export interface Genre {
  id: string;
  slug: string;
  name: string;
  count?: number;
}

export interface MovieInfo {
  runtime_minutes: number | null;
  tagline: string | null;
}

export interface SeriesInfo {
  first_air_date: string | null;
  series_status: string | null;
  season_count: number;
  episode_count: number;
}

export interface Season {
  id: string;
  series_id: string;
  grouping: string;
  season_number: number;
  title: string | null;
  episode_count: number;
}

export interface Episode {
  id: string;
  series_id: string;
  season_id: string | null;
  grouping: string;
  season_number: number;
  episode_number: number;
  episode_label: string;
  variant: string;
  identity_code: string;
  title: string | null;
  synopsis: string | null;
  runtime_minutes: number | null;
  release_date: string | null;
  thumbnail_url: string | null;
  canonical_url: string | null;
}

export interface Person {
  name: string;
  role: string;
  character_name: string | null;
  profile_url: string | null;
}

export interface Artwork {
  id: string;
  kind: string;
  remote_url: string;
  local_path: string | null;
  alt_text: string | null;
  width: number | null;
  height: number | null;
}

export interface MediaDetailFile {
  id: string;
  file_path: string;
  file_size_bytes: number;
  quality: string | null;
  verification_status: string;
  sha256: string | null;
  duration_seconds: number | null;
  episode_id?: string | null;
  media_item_id?: string | null;
  exists_on_disk?: boolean;
  stream_url?: string;
  download_url?: string;
}

export interface MediaDetail {
  media: MediaItem;
  movie: MovieInfo | null;
  series: SeriesInfo | null;
  seasons: Season[];
  episodes: Episode[];
  directors: Person[];
  cast: Person[];
  genres: Genre[];
  artwork: Artwork[];
  files: MediaDetailFile[];
}

export interface PlaybackLocalSource {
  file_id: string;
  quality: string | null;
  file_size_bytes: number;
  duration_seconds: number | null;
  mime_type: string;
  is_mpegts_in_mp4: boolean;
  stream_url: string;
  local_hls_url?: string | null;
  download_url: string;
}

export interface PlaybackActiveJob {
  job_id: string;
  status: string;
  progress_percent: number;
  segments_done: number;
  segments_total: number;
  bytes_downloaded: number;
}

export interface PlaybackInfoResponse {
  media_id: string;
  episode_id: string | null;
  title: string;
  poster_url: string | null;
  local_files: PlaybackLocalSource[];
  can_live_stream: boolean;
  live_hls_url: string | null;
  available_qualities?: string[];
  resolved_quality?: string | null;
  active_job: PlaybackActiveJob | null;
}

export interface PrepareDownloadResponse {
  status: 'ready' | 'downloading';
  file_id?: string;
  download_url?: string;
  stream_url?: string;
  file_size_bytes?: number;
  job_id?: string;
  job_status?: string;
  progress_percent?: number;
  segments_done?: number;
  segments_total?: number;
}

export interface PublicJobProgress {
  job_id: string;
  media_id: string;
  episode_id: string | null;
  title: string;
  status: string;
  progress_percent: number;
  segments_done: number;
  segments_total: number;
  bytes_downloaded: number;
  ready_file_id: string | null;
  download_url: string | null;
  stream_url: string | null;
  error: string | null;
}

export interface AccountSyncSummary {
  synced: boolean;
  synced_items: number;
  access_mappings: number;
  error: string | null;
}

export interface Account {
  id: string;
  provider?: string;
  label: string | null;
  email_masked: string;
  enabled: boolean;
  authorized: boolean;
  status: string;
  max_concurrency: number;
  consecutive_failures: number;
  total_auths: number;
  last_login_at: string | null;
  last_library_sync_at: string | null;
  last_error: string | null;
  sync?: AccountSyncSummary;
}

export interface LibraryStats {
  total: number;
  verified: number;
  missing: number;
  corrupt: number;
  total_bytes: number;
}

export interface LibraryFile {
  id: string;
  media_item_id: string;
  episode_id: string | null;
  title?: string | null;
  poster_url?: string | null;
  file_path: string;
  file_size_bytes: number;
  quality: string | null;
  container: string | null;
  width: number | null;
  height: number | null;
  duration_seconds: number | null;
  sha256: string | null;
  verification_status: string;
  verified_at: string | null;
  exists_on_disk?: boolean;
  stream_url?: string;
  download_url?: string;
}

export interface LibraryResponse {
  files: LibraryFile[];
  stats: LibraryStats;
}

export interface DownloadPlanItem {
  media_id: string;
  episode_id: string | null;
  title: string;
  source_url: string;
  disposition: string;
  assigned_account_id: string | null;
  assigned_account_masked: string | null;
  reason: string | null;
  target_path: string | null;
}

export interface DownloadPlan {
  requested_quality: string;
  requires_bulk_confirmation: boolean;
  selected_count: number;
  ready_count: number;
  already_downloaded_count: number;
  duplicate_job_count: number;
  unavailable_count: number;
  needs_reauth_count: number;
  estimated_total_bytes: number | null;
  items: DownloadPlanItem[];
}

export interface PlanRequest {
  mode: 'movies' | 'series';
  media_id?: string;
  series_id?: string;
  season?: number | string;
  range?: string;
  grouping?: string;
  episode_ids?: string[];
  missing_only?: boolean;
  quality?: string;
  confirmed_only?: boolean;
}

export interface EnqueueResult {
  created: number;
  skipped_duplicates: number;
}

export interface Job {
  id: string;
  media_item_id: string;
  episode_id: string | null;
  content_type: string;
  title: string;
  source_url: string;
  requested_quality: string;
  resolved_quality: string | null;
  assigned_account_id: string | null;
  status: string;
  priority: number;
  attempt_count: number;
  max_attempts: number;
  next_retry_at: string | null;
  progress_percent: number;
  segments_done: number;
  segments_total: number;
  bytes_downloaded: number;
  target_path: string | null;
  error_class: string | null;
  last_error: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface QueueResponse {
  jobs: Job[];
  counts: Record<string, number>;
}

export interface DownloadAttempt {
  id: string;
  job_id: string;
  attempt_number: number;
  account_id: string | null;
  started_at: string;
  finished_at: string | null;
  outcome: string;
  error_class: string | null;
  error_message: string | null;
  bytes_transferred: number;
}

export interface DownloadEvent {
  id: string;
  job_id: string;
  event_type: string;
  account_id: string | null;
  from_status: string | null;
  to_status: string | null;
  message: string | null;
  created_at: string;
}

export interface JobDetail {
  job: Job;
  attempts: DownloadAttempt[];
  events: DownloadEvent[];
}

export interface RunStatus {
  running: boolean;
  active_job_id: string | null;
}

export interface DiagnosticsReport {
  package_version: string;
  python_version: string;
  platform_name: string;
  db_integrity_ok: boolean;
  applied_migration_versions: string[];
  pending_migration_versions: string[];
  secret_column_violations: string[];
  ffmpeg_available: boolean;
  ffprobe_available: boolean;
  curl_cffi_version: string | null;
  cryptography_version: string | null;
  bs4_version: string | null;
  library_root_writable: boolean;
  library_free_mb: number | null;
  media_counts: Record<string, number>;
  account_total: number;
  account_enabled: number;
  queue_counts: Record<string, number>;
  verified_files_count: number;
}

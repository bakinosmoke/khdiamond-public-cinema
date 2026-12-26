import type { MediaItem } from './types';

export type Tone =
  | 'green'
  | 'red'
  | 'blue'
  | 'amber'
  | 'orange'
  | 'gray'
  | 'neutral';

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || Number.isNaN(bytes)) return '—';
  if (bytes < 0) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  const digits = i === 0 ? 0 : value >= 100 ? 0 : value >= 10 ? 1 : 2;
  return `${value.toFixed(digits)} ${units[i]}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds) || seconds <= 0) return '—';
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

export function formatRuntime(minutes: number | null | undefined): string {
  if (minutes == null || minutes <= 0) return '—';
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h > 0 && m > 0) return `${h}h ${m}m`;
  if (h > 0) return `${h}h`;
  return `${m}m`;
}

export function displayTitle(item: MediaItem): string {
  return (
    item.title_khmer ||
    item.title_english ||
    item.title_original ||
    item.source_id ||
    item.id ||
    'Untitled'
  );
}

export function humanize(value: string | null | undefined): string {
  if (!value) return '';
  return value
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

// Map a job / file / account status string to a color tone used by StatusBadge.
export function statusTone(status: string): Tone {
  const s = (status || '').toLowerCase();
  switch (s) {
    // Download job statuses
    case 'completed':
      return 'green';
    case 'failed':
    case 'cancelled':
      return 'red';
    case 'downloading':
    case 'processing':
    case 'verifying':
      return 'blue';
    case 'paused':
    case 'queued':
    case 'waiting':
    case 'retry_wait':
    case 'planned':
      return 'amber';
    case 'needs_reauth':
    case 'unavailable':
      return 'orange';
    case 'discovered':
      return 'neutral';
    // File verification statuses
    case 'verified':
      return 'green';
    case 'missing':
      return 'amber';
    case 'corrupt':
      return 'red';
    case 'unverified':
      return 'gray';
    // Account statuses
    case 'valid':
      return 'green';
    case 'invalid':
      return 'red';
    case 'disabled':
      return 'gray';
    case 'unknown':
      return 'neutral';
    // Plan disposition
    case 'ready':
      return 'green';
    case 'already_downloaded':
      return 'blue';
    case 'duplicate_job':
      return 'amber';
    default:
      return 'neutral';
  }
}

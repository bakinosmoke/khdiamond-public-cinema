import { useEffect, useState } from 'react';
import { CheckCircle2, Download, AlertCircle } from 'lucide-react';
import {
  fetchPublicJobProgress,
  mediaFileDownloadUrl,
  preparePublicDownload,
  resolveApiUrl,
} from '../api';
import { formatBytes } from '../utils';
import { Spinner } from './ui';

interface FastDownloadButtonProps {
  mediaId: string;
  episodeId?: string | null;
  readyFileId?: string | null;
  quality?: string;
  label?: string;
  size?: 'sm' | 'md';
  variant?: 'primary' | 'ghost';
  onFileReady?: (fileId: string) => void;
}

function triggerBrowserDownload(url: string): void {
  const a = document.createElement('a');
  a.href = url;
  a.rel = 'noopener';
  a.setAttribute('download', '');
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

export default function FastDownloadButton({
  mediaId,
  episodeId = null,
  readyFileId = null,
  quality = '720',
  label = 'Fast Download',
  size = 'md',
  variant = 'ghost',
  onFileReady,
}: FastDownloadButtonProps) {
  const [fileId, setFileId] = useState<string | null>(readyFileId);
  const [jobId, setJobId] = useState<string | null>(null);
  const [progress, setProgress] = useState<number>(0);
  const [segInfo, setSegInfo] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (readyFileId) {
      setFileId(readyFileId);
    }
  }, [readyFileId]);

  useEffect(() => {
    if (!jobId) return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const st = await fetchPublicJobProgress(jobId);
        if (!active) return;
        setProgress(st.progress_percent ?? 0);
        if (st.segments_total > 0) {
          const sizePart = st.bytes_downloaded > 0 ? ` · ${formatBytes(st.bytes_downloaded)}` : '';
          setSegInfo(`${st.segments_done}/${st.segments_total} seg${sizePart}`);
        }
        if (st.status === 'completed' && st.download_url) {
          setJobId(null);
          setBusy(false);
          if (st.ready_file_id) {
            setFileId(st.ready_file_id);
            onFileReady?.(st.ready_file_id);
          }
          triggerBrowserDownload(resolveApiUrl(st.download_url));
        } else if (st.status === 'failed' || st.status === 'cancelled') {
          setJobId(null);
          setBusy(false);
          setError(st.error || `Download ${st.status}`);
        }
      } catch {
        // Transient network hiccup on mobile; keep polling
      }
    }, 1500);

    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [jobId, onFileReady]);

  async function handleClick(e: React.MouseEvent) {
    e.stopPropagation();
    setError(null);

    if (fileId) {
      triggerBrowserDownload(mediaFileDownloadUrl(fileId));
      return;
    }

    setBusy(true);
    try {
      const res = await preparePublicDownload({
        media_id: mediaId,
        episode_id: episodeId,
        quality,
      });
      if (res.status === 'ready' && res.download_url) {
        setBusy(false);
        if (res.file_id) {
          setFileId(res.file_id);
          onFileReady?.(res.file_id);
        }
        triggerBrowserDownload(resolveApiUrl(res.download_url));
      } else if (res.job_id) {
        setJobId(res.job_id);
        setProgress(res.progress_percent ?? 0);
      } else {
        setBusy(false);
      }
    } catch (err) {
      setBusy(false);
      setError(err instanceof Error ? err.message : 'Download unavailable');
    }
  }

  const btnClass = `btn ${variant === 'primary' ? 'btn--primary' : 'btn--ghost'} ${
    size === 'sm' ? 'btn--sm' : ''
  }`;

  return (
    <div style={{ display: 'inline-flex', flexDirection: 'column', gap: 4 }}>
      {fileId ? (
        <a
          className={btnClass}
          href={mediaFileDownloadUrl(fileId)}
          download
          onClick={(e) => e.stopPropagation()}
        >
          <CheckCircle2 size={size === 'sm' ? 14 : 16} />
          {label} (Instant)
        </a>
      ) : (
        <button
          type="button"
          className={btnClass}
          onClick={handleClick}
          disabled={busy || Boolean(jobId)}
        >
          {busy || jobId ? <Spinner small /> : <Download size={size === 'sm' ? 14 : 16} />}
          {jobId
            ? `Fetching ${progress.toFixed(0)}%${segInfo ? ` (${segInfo})` : ''}`
            : label}
        </button>
      )}

      {jobId ? (
        <div className="progress" style={{ height: 5, minWidth: 140 }}>
          <div
            className="progress__bar"
            style={{ width: `${Math.max(4, Math.min(100, progress))}%` }}
          />
        </div>
      ) : null}

      {error ? (
        <span
          style={{
            fontSize: 12,
            color: 'var(--red)',
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
          }}
        >
          <AlertCircle size={12} /> {error}
        </span>
      ) : null}
    </div>
  );
}

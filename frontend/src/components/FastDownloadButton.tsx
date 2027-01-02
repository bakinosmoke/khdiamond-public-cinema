import { useEffect, useState } from 'react';
import { AlertCircle, Check, Download } from 'lucide-react';
import {
  fetchPublicJobProgress,
  mediaFileDownloadUrl,
  preparePublicDownload,
  resolveApiUrl,
} from '../api';
import { Spinner } from './ui';

interface FastDownloadButtonProps {
  mediaId: string;
  episodeId?: string | null;
  readyFileId?: string | null;
  quality?: string;
  label?: string;
  size?: 'sm' | 'md';
  variant?: 'primary' | 'ghost' | 'glass';
  iconOnly?: boolean;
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
  quality = 'best',
  label = 'Download',
  size = 'md',
  variant = 'glass',
  iconOnly = false,
  onFileReady,
}: FastDownloadButtonProps) {
  const [fileId, setFileId] = useState<string | null>(readyFileId);
  const [jobId, setJobId] = useState<string | null>(null);
  const [progress, setProgress] = useState<number>(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setFileId(readyFileId ?? null);
  }, [readyFileId]);

  useEffect(() => {
    if (!jobId) return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const st = await fetchPublicJobProgress(jobId);
        if (!active) return;
        setProgress(st.progress_percent ?? 0);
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
          setError('Download interrupted. Tap to retry.');
        }
      } catch {
        // Transient mobile network hiccup; keep polling
      }
    }, 1400);

    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [jobId, onFileReady]);

  async function handleClick(e: React.MouseEvent) {
    e.stopPropagation();
    e.preventDefault();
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
    } catch {
      setBusy(false);
      setError('Unavailable');
    }
  }

  const variantClass =
    variant === 'primary'
      ? 'btn--primary'
      : variant === 'ghost'
        ? 'btn--ghost'
        : 'btn--glass';
  const sizeClass = size === 'sm' ? 'btn--sm' : '';
  const iconClass = iconOnly ? 'btn--icon-pill' : '';
  const btnClass = `btn ${variantClass} ${sizeClass} ${iconClass}`.trim();
  const iconSize = size === 'sm' ? 14 : 16;

  if (iconOnly) {
    return (
      <button
        type="button"
        className={btnClass}
        onClick={handleClick}
        disabled={busy || Boolean(jobId)}
        title={
          jobId
            ? `Preparing MP4 ${progress.toFixed(0)}%`
            : fileId
              ? `${label} (Instant MP4)`
              : `${label} MP4`
        }
        aria-label={label}
      >
        {busy || jobId ? (
          <span className="dl-mini-pct">{jobId ? `${Math.round(progress)}%` : '…'}</span>
        ) : fileId ? (
          <Check size={iconSize} />
        ) : (
          <Download size={iconSize} />
        )}
      </button>
    );
  }

  return (
    <div className="dl-btn-wrap" onClick={(e) => e.stopPropagation()}>
      {fileId ? (
        <a
          className={btnClass}
          href={mediaFileDownloadUrl(fileId)}
          download
          onClick={(e) => e.stopPropagation()}
        >
          <Download size={iconSize} />
          <span>{label}</span>
        </a>
      ) : (
        <button
          type="button"
          className={btnClass}
          onClick={handleClick}
          disabled={busy || Boolean(jobId)}
        >
          {busy || jobId ? <Spinner small /> : <Download size={iconSize} />}
          <span>{jobId ? `Preparing ${progress.toFixed(0)}%` : label}</span>
        </button>
      )}

      {jobId ? (
        <div className="progress progress--thin">
          <div
            className="progress__bar"
            style={{ width: `${Math.max(5, Math.min(100, progress))}%` }}
          />
        </div>
      ) : null}

      {error ? (
        <span className="dl-btn-err">
          <AlertCircle size={12} /> {error}
        </span>
      ) : null}
    </div>
  );
}

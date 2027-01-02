import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Compass, Download, Play, RefreshCw, Search, Zap } from 'lucide-react';
import { fetchLibrary, mediaFileDownloadUrl } from '../api';
import PosterImage from '../components/PosterImage';
import { Alert, EmptyState, Spinner } from '../components/ui';
import { useApi } from '../hooks/useApi';
import { useCinemaPrefs } from '../i18n';
import type { LibraryFile } from '../types';
import { formatBytes } from '../utils';

export function Library() {
  const { t } = useCinemaPrefs();
  const [q, setQ] = useState('');
  const { data, error, loading, reload } = useApi(
    () => fetchLibrary({ limit: 200, on_disk_only: true }),
    [],
  );

  const readyFiles: LibraryFile[] = useMemo(
    () => (data?.files ?? []).filter((f) => f.exists_on_disk !== false),
    [data],
  );

  const items = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return readyFiles;
    return readyFiles.filter(
      (f) =>
        (f.title ?? '').toLowerCase().includes(needle) ||
        (f.quality ?? '').toLowerCase().includes(needle),
    );
  }, [readyFiles, q]);

  const totalBytes = useMemo(
    () => readyFiles.reduce((acc, f) => acc + (f.file_size_bytes || 0), 0),
    [readyFiles],
  );

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t('downloads')}</h1>
          <p className="page-sub">
            Full MP4 movies ready for zero-wait playback and maximum-speed offline download.
          </p>
        </div>
        <div className="row gap-sm">
          <button
            type="button"
            className="btn btn--glass btn--sm"
            onClick={reload}
            disabled={loading}
          >
            <RefreshCw size={14} /> Refresh
          </button>
          <Link to="/catalog" className="btn btn--primary btn--sm">
            <Compass size={14} /> {t('explore')}
          </Link>
        </div>
      </div>

      {error ? <Alert kind="error">Unable to load ready downloads.</Alert> : null}

      <div className="dl-hero-bar glass-panel">
        <div className="dl-hero-bar__stats">
          <div className="dl-stat">
            <span className="dl-stat__icon">
              <Zap size={16} />
            </span>
            <div>
              <div className="dl-stat__val">{readyFiles.length}</div>
              <div className="dl-stat__lbl">Instant MP4 Movies</div>
            </div>
          </div>
          <div className="dl-stat">
            <span className="dl-stat__icon">
              <Download size={16} />
            </span>
            <div>
              <div className="dl-stat__val">{formatBytes(totalBytes)}</div>
              <div className="dl-stat__lbl">Available Offline Media</div>
            </div>
          </div>
        </div>

        <div className="dl-hero-bar__search">
          <Search size={15} className="dl-hero-bar__search-icon" />
          <input
            type="search"
            className="input input--glass"
            placeholder="Filter ready MP4 movies…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
      </div>

      {loading && items.length === 0 ? (
        <div className="loading-center">
          <Spinner />
        </div>
      ) : items.length === 0 ? (
        <div className="glass-panel">
          <EmptyState
            icon={<Download size={22} />}
            title={t('emptyDownloads')}
            message={t('emptyDownloadsSub')}
          />
        </div>
      ) : (
        <div className="instant-grid instant-grid--large">
          {items.map((item) => {
            const watchUrl = item.episode_id
              ? `/watch/${item.media_item_id}?episode=${encodeURIComponent(item.episode_id)}`
              : `/watch/${item.media_item_id}`;
            return (
              <div key={item.id} className="instant-card glass-panel">
                <Link to={watchUrl} className="instant-card__thumb">
                  <PosterImage
                    src={item.poster_url}
                    mediaId={item.media_item_id}
                    alt={item.title || 'Movie'}
                    seed={item.media_item_id}
                    title={item.title}
                    width={240}
                    compact
                    eager
                  />
                </Link>
                <div className="instant-card__body">
                  <Link
                    to={`/media/${item.media_item_id}`}
                    className="instant-card__title"
                  >
                    {item.title || 'HD Movie'}
                  </Link>
                  <div className="instant-card__meta">
                    <span className="glass-badge glass-badge--sm">
                      {item.quality || 'HD'}
                    </span>
                    <span>MP4 · {formatBytes(item.file_size_bytes)}</span>
                  </div>
                  <div className="instant-card__actions">
                    <Link to={watchUrl} className="btn btn--primary btn--sm">
                      <Play size={13} /> {t('watch')}
                    </Link>
                    <a
                      href={mediaFileDownloadUrl(item.id)}
                      download
                      className="btn btn--glass btn--sm"
                    >
                      <Download size={13} /> {t('download')} MP4
                    </a>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export default Library;

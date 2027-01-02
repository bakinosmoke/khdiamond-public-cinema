import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Bookmark, Compass, Play, X } from 'lucide-react';
import { fetchMediaDetail } from '../api';
import MediaCard from '../components/MediaCard';
import PosterImage from '../components/PosterImage';
import { EmptyState, LoadingState } from '../components/ui';
import { useCinemaPrefs } from '../i18n';
import {
  WATCH_HISTORY_EVENT,
  type WatchHistoryItem,
  listWatchHistory,
  removeWatchProgress,
  saveWatchProgress,
} from '../settings';
import type { MediaItem } from '../types';
import { displayTitle } from '../utils';

export default function Watchlist() {
  const { watchlistIds, t } = useCinemaPrefs();
  const [items, setItems] = useState<MediaItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState<WatchHistoryItem[]>(() => listWatchHistory(20));

  useEffect(() => {
    const sync = () => setHistory(listWatchHistory(20));
    window.addEventListener(WATCH_HISTORY_EVENT, sync);
    return () => window.removeEventListener(WATCH_HISTORY_EVENT, sync);
  }, []);

  useEffect(() => {
    const missing = history.filter((h) => !h.title || !h.posterUrl);
    if (missing.length === 0) return;
    let cancelled = false;
    Promise.all(
      missing.slice(0, 8).map(async (h) => {
        try {
          const det = await fetchMediaDetail(h.mediaId);
          if (cancelled) return;
          saveWatchProgress(h.key, h.position, h.duration, {
            title: displayTitle(det.media),
            posterUrl: det.media.backdrop_url || det.media.poster_url,
            episodeLabel: h.episodeLabel,
          });
        } catch {
          if (!cancelled) removeWatchProgress(h.key);
        }
      }),
    ).catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [history]);

  useEffect(() => {
    if (watchlistIds.length === 0) {
      setItems([]);
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    Promise.all(
      watchlistIds.slice(0, 48).map((id) =>
        fetchMediaDetail(id)
          .then((det) => {
            const hasLocal = det.files.some((f) => !f.episode_id && f.exists_on_disk !== false);
            const localFile = det.files.find((f) => !f.episode_id && f.exists_on_disk !== false);
            return {
              ...det.media,
              has_local_file: hasLocal,
              local_file_id: localFile?.id ?? null,
            } as MediaItem;
          })
          .catch(() => null),
      ),
    )
      .then((loaded) => {
        if (!active) return;
        setItems(loaded.filter((x): x is MediaItem => x !== null));
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [watchlistIds]);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t('myList')}</h1>
          <p className="page-sub">
            Saved privately on your device — no account or login needed.
          </p>
        </div>
        <Link to="/catalog" className="btn btn--glass btn--sm">
          <Compass size={14} /> {t('explore')}
        </Link>
      </div>

      {history.length > 0 ? (
        <section className="cinema-row">
          <div className="cinema-row__head">
            <h2 className="cinema-row__title">{t('continueWatching')}</h2>
          </div>
          <div className="h-carousel">
            {history.map((h) => {
              const pct =
                h.duration > 0 ? Math.min(98, Math.round((h.position / h.duration) * 100)) : 20;
              const target = h.episodeId
                ? `/watch/${h.mediaId}?episode=${encodeURIComponent(h.episodeId)}`
                : `/watch/${h.mediaId}`;
              return (
                <div key={h.key} className="cw-card glass-panel">
                  <Link to={target} className="cw-card__media">
                    <PosterImage
                      src={h.posterUrl}
                      mediaId={h.mediaId}
                      artworkKind="backdrop"
                      alt={h.title || 'Movie'}
                      seed={h.mediaId}
                      title={h.title}
                      aspect="landscape"
                      width={640}
                      compact
                      hideFallbackIcon
                      eager
                    />
                    <span className="cw-card__play">
                      <Play size={16} />
                    </span>
                    <div className="cw-card__bar">
                      <div className="cw-card__bar-fill" style={{ width: `${pct}%` }} />
                    </div>
                  </Link>
                  <div className="cw-card__info">
                    <Link to={target} className="cw-card__title">
                      {h.title || 'Resume Movie'}
                    </Link>
                    <div className="cw-card__sub">
                      <span>{pct}% watched</span>
                      <button
                        type="button"
                        className="cw-card__remove"
                        onClick={() => removeWatchProgress(h.key)}
                        aria-label="Remove"
                      >
                        <X size={13} />
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      ) : null}

      {loading ? (
        <LoadingState label="Loading saved titles…" />
      ) : items.length === 0 ? (
        <div className="glass-panel">
          <EmptyState
            icon={<Bookmark size={22} />}
            title={t('emptyWatchlist')}
            message={t('emptyWatchlistSub')}
          />
        </div>
      ) : (
        <section className="cinema-row">
          <div className="cinema-row__head">
            <h2 className="cinema-row__title">
              <span>Saved Titles</span>
              <span className="cinema-row__count">{items.length}</span>
            </h2>
          </div>
          <div className="media-grid">
            {items.map((item) => (
              <MediaCard key={item.id} item={item} eager />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

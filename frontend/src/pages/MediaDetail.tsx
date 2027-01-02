import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Bookmark,
  Calendar,
  Check,
  Clock,
  Play,
  Share2,
  Star,
  Tv,
  Users,
} from 'lucide-react';
import { cssBgUrl, fetchCatalog, fetchMediaDetail } from '../api';
import FastDownloadButton from '../components/FastDownloadButton';
import MediaCard from '../components/MediaCard';
import PosterImage from '../components/PosterImage';
import { SabayFlixBadge } from '../components/SabayFlixBadge';
import { ErrorState, LoadingState } from '../components/ui';
import { useApi } from '../hooks/useApi';
import { useCinemaPrefs } from '../i18n';
import type { MediaItem } from '../types';
import { displayTitle, formatBytes, formatRuntime } from '../utils';

export function MediaDetail() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { isSaved, toggleSaved, t } = useCinemaPrefs();

  const { data, error, loading, reload } = useApi(
    () => (id ? fetchMediaDetail(id) : Promise.reject(new Error('Missing media ID'))),
    [id],
  );

  const [dlQuality, setDlQuality] = useState('best');
  const [activeSeason, setActiveSeason] = useState<number | 'ALL'>('ALL');
  const [copied, setCopied] = useState(false);
  const [related, setRelated] = useState<MediaItem[]>([]);

  useEffect(() => {
    if (!data) return;
    let active = true;
    const firstGenre = data.genres[0]?.slug;
    const srcSite = (data.media.source_site ?? '').toLowerCase().includes('sabayflix')
      ? 'sabayflix'
      : 'khdiamond';
    fetchCatalog({
      type: data.media.content_type,
      genre: firstGenre || undefined,
      provider: firstGenre ? undefined : srcSite,
      limit: 12,
    })
      .then((res) => {
        if (!active) return;
        const filtered = (res.items ?? []).filter((m) => m.id !== data.media.id);
        if (filtered.length >= 4 || !firstGenre) {
          setRelated(filtered.slice(0, 10));
        } else {
          fetchCatalog({
            type: data.media.content_type,
            provider: srcSite,
            limit: 12,
          })
            .then((fallback) => {
              if (active) {
                setRelated(
                  (fallback.items ?? []).filter((m) => m.id !== data.media.id).slice(0, 10),
                );
              }
            })
            .catch(() => {});
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [data]);

  const subtitle = useMemo(() => {
    if (!data) return '';
    const main = displayTitle(data.media).trim();
    const seen = new Set<string>([main.toLowerCase()]);
    const unique: string[] = [];
    for (const candidate of [data.media.title_english, data.media.title_original]) {
      const cleaned = candidate?.trim();
      if (cleaned && !seen.has(cleaned.toLowerCase())) {
        seen.add(cleaned.toLowerCase());
        unique.push(cleaned);
      }
    }
    return unique.join(' · ');
  }, [data]);

  if (loading && !data) {
    return (
      <div className="page">
        <LoadingState label="Loading title…" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="page">
        <ErrorState message="Movie could not be loaded." onRetry={reload} />
      </div>
    );
  }

  const { media, movie, seasons, episodes, directors, cast, genres, files } = data;
  const isSeries = media.content_type.toUpperCase() === 'TV_SERIES';
  const readyMovieFile =
    files.find((f) => !f.episode_id && f.exists_on_disk !== false) ?? null;
  const backdropArt = media.backdrop_url || media.poster_url || null;
  const saved = isSaved(media.id);
  const synopsisText = media.synopsis_khmer || media.synopsis_english;

  const filteredEpisodes =
    activeSeason === 'ALL'
      ? episodes
      : episodes.filter((ep) => ep.season_number === activeSeason);

  async function handleShare() {
    const shareUrl = window.location.href;
    try {
      if (navigator.share) {
        await navigator.share({ title: displayTitle(media), url: shareUrl });
        return;
      }
      await navigator.clipboard?.writeText(shareUrl);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore user cancel
    }
  }

  return (
    <div className="page">
      {/* Full-Bleed Liquid Glass Cinema Detail Hero */}
      <section className="mdetail-hero glass-panel">
        {backdropArt ? (
          <div
            className={`mdetail-hero__bg${
              media.backdrop_url ? '' : ' mdetail-hero__bg--portrait'
            }`}
            style={{ backgroundImage: cssBgUrl(backdropArt, 1280, media.id, 'backdrop') }}
            aria-hidden="true"
          />
        ) : null}
        <div className="mdetail-hero__scrim" aria-hidden="true" />

        <div className="mdetail-hero__top">
          <button
            type="button"
            className="btn btn--glass btn--sm"
            onClick={() => navigate(-1)}
          >
            <ArrowLeft size={14} /> Back
          </button>

          <button
            type="button"
            className="btn btn--glass btn--sm"
            onClick={() => void handleShare()}
          >
            <Share2 size={14} /> {copied ? 'Link Copied' : 'Share'}
          </button>
        </div>

        <div className="mdetail-hero__body">
          <div className="mdetail-poster">
            <PosterImage
              src={media.poster_url}
              mediaId={media.id}
              alt={displayTitle(media)}
              seed={media.id}
              title={displayTitle(media)}
              year={media.year}
              isSeries={isSeries}
              width={640}
              eager
            />
          </div>

          <div className="mdetail-info">
            <div className="mdetail-badges">
              <span className="glass-badge glass-badge--accent">
                {isSeries ? t('series') : t('movies')}
              </span>
              {(media.source_site ?? '').toLowerCase().includes('sabayflix') ? (
                <SabayFlixBadge />
              ) : null}
              <span className="glass-badge">
                {readyMovieFile
                  ? `Instant MP4 · ${formatBytes(readyMovieFile.file_size_bytes)}`
                  : '4K / Full HD'}
              </span>
              {media.age_rating ? (
                <span className="glass-badge">{media.age_rating}</span>
              ) : null}
              {media.year ? (
                <span className="glass-badge">
                  <Calendar size={12} /> {media.year}
                </span>
              ) : null}
              {movie?.runtime_minutes ? (
                <span className="glass-badge">
                  <Clock size={12} /> {formatRuntime(movie.runtime_minutes)}
                </span>
              ) : null}
            </div>

            <h1 className="mdetail-title">{displayTitle(media)}</h1>
            {subtitle ? <p className="mdetail-sub">{subtitle}</p> : null}

            {/* Ratings Row */}
            {media.imdb_rating || media.khdiamond_rating || media.tmdb_rating ? (
              <div className="mdetail-ratings">
                {media.imdb_rating != null ? (
                  <span className="rating-chip">
                    <Star size={13} fill="currentColor" />
                    <strong>{media.imdb_rating.toFixed(1)}</strong>
                    <small>IMDb</small>
                  </span>
                ) : null}
                {media.tmdb_rating != null ? (
                  <span className="rating-chip">
                    <Star size={13} fill="currentColor" />
                    <strong>{media.tmdb_rating.toFixed(1)}</strong>
                    <small>TMDb</small>
                  </span>
                ) : null}
                {media.khdiamond_rating != null ? (
                  <span className="rating-chip">
                    <Star size={13} fill="currentColor" />
                    <strong>{media.khdiamond_rating.toFixed(1)}</strong>
                    <small>Score</small>
                  </span>
                ) : null}
              </div>
            ) : null}

            {/* Primary Actions */}
            <div className="mdetail-cta">
              {!isSeries ? (
                <>
                  <Link to={`/watch/${media.id}`} className="btn btn--primary btn--lg">
                    <Play size={18} />
                    <span>{t('watchNow')}</span>
                  </Link>

                  <div className="mdetail-dl-group">
                    <FastDownloadButton
                      mediaId={media.id}
                      readyFileId={readyMovieFile?.id ?? null}
                      quality={dlQuality}
                      variant="glass"
                      label={`${t('download')} MP4`}
                      onFileReady={() => reload()}
                    />
                    {!readyMovieFile ? (
                      <select
                        className="select select--glass select--compact"
                        value={dlQuality}
                        onChange={(e) => setDlQuality(e.target.value)}
                        aria-label="Download quality"
                      >
                        <option value="best">Best (Up to 4K)</option>
                        <option value="1080">1080p FHD</option>
                        <option value="720">720p HD</option>
                        <option value="480">480p SD</option>
                      </select>
                    ) : null}
                  </div>
                </>
              ) : episodes.length > 0 ? (
                <Link
                  to={`/watch/${media.id}?episode=${encodeURIComponent(episodes[0].id)}`}
                  className="btn btn--primary btn--lg"
                >
                  <Play size={18} />
                  <span>
                    {t('watch')} {episodes[0].identity_code}
                  </span>
                </Link>
              ) : (
                <Link to={`/watch/${media.id}`} className="btn btn--primary btn--lg">
                  <Play size={18} />
                  <span>{t('watchNow')}</span>
                </Link>
              )}

              <button
                type="button"
                className={`btn btn--glass${saved ? ' is-saved' : ''}`}
                onClick={() => toggleSaved(media.id)}
              >
                {saved ? <Check size={16} /> : <Bookmark size={16} />}
                <span>{saved ? t('inMyList') : t('addToList')}</span>
              </button>
            </div>

            {/* Clickable Genre Chips */}
            {genres.length > 0 ? (
              <div className="mdetail-genres">
                {genres.map((g) => (
                  <Link
                    key={g.id}
                    to={`/catalog?type=${encodeURIComponent(media.content_type)}&genre=${encodeURIComponent(g.slug)}`}
                    className="genre-pill"
                  >
                    {g.name}
                  </Link>
                ))}
              </div>
            ) : null}

            {movie?.tagline ? <p className="mdetail-tagline">“{movie.tagline}”</p> : null}

            {synopsisText ? (
              <p className="mdetail-synopsis">{synopsisText}</p>
            ) : (
              <p className="mdetail-synopsis muted">
                Stream instantly in HD up to 4K or download the complete MP4 movie free for offline viewing.
              </p>
            )}
          </div>
        </div>
      </section>

      {/* Cast & Director */}
      {directors.length > 0 || cast.length > 0 ? (
        <section className="glass-panel mdetail-section">
          <h2 className="mdetail-section__title">
            <Users size={17} /> {t('credits')}
          </h2>
          <div className="credits-grid">
            {directors.map((d, idx) => (
              <div key={`dir-${idx}`} className="credit-pill">
                <span className="credit-pill__avatar">
                  {d.name.slice(0, 1).toUpperCase()}
                </span>
                <div>
                  <div className="credit-pill__name">{d.name}</div>
                  <div className="credit-pill__role">{t('director')}</div>
                </div>
              </div>
            ))}
            {cast.map((c, idx) => (
              <div key={`cast-${idx}`} className="credit-pill">
                <span className="credit-pill__avatar">
                  {c.name.slice(0, 1).toUpperCase()}
                </span>
                <div>
                  <div className="credit-pill__name">{c.name}</div>
                  <div className="credit-pill__role">
                    {c.character_name || t('cast')}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {/* Series Seasons & Episodes */}
      {isSeries ? (
        <section className="glass-panel mdetail-section">
          <div className="mdetail-section__head">
            <h2 className="mdetail-section__title">
              <Tv size={17} /> {t('episodes')} ({episodes.length})
            </h2>
            {seasons.length > 1 ? (
              <div className="glass-seg">
                <button
                  type="button"
                  className={`glass-seg__btn${activeSeason === 'ALL' ? ' is-active' : ''}`}
                  onClick={() => setActiveSeason('ALL')}
                >
                  All
                </button>
                {seasons.map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    className={`glass-seg__btn${
                      activeSeason === s.season_number ? ' is-active' : ''
                    }`}
                    onClick={() => setActiveSeason(s.season_number)}
                  >
                    S{s.season_number}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          {filteredEpisodes.length === 0 ? (
            <p className="muted">Episodes for this series will appear here soon.</p>
          ) : (
            <div className="ep-grid">
              {filteredEpisodes.map((ep) => {
                const epFile =
                  files.find(
                    (f) => f.episode_id === ep.id && f.exists_on_disk !== false,
                  ) ?? null;
                return (
                  <div key={ep.id} className="ep-card">
                    <Link
                      to={`/watch/${media.id}?episode=${encodeURIComponent(ep.id)}`}
                      className="ep-card__thumb"
                    >
                      <PosterImage
                        src={ep.thumbnail_url || backdropArt}
                        alt={ep.identity_code}
                        seed={ep.id}
                        title={ep.title || ep.identity_code}
                        isSeries
                        aspect="landscape"
                        width={480}
                      />
                      <span className="ep-card__code">{ep.identity_code}</span>
                    </Link>
                    <div className="ep-card__body">
                      <div className="ep-card__title">
                        {ep.title || ep.episode_label || ep.identity_code}
                      </div>
                      <div className="ep-card__meta">
                        {ep.runtime_minutes ? formatRuntime(ep.runtime_minutes) : 'HD'}
                      </div>
                      <div className="ep-card__actions">
                        <Link
                          to={`/watch/${media.id}?episode=${encodeURIComponent(ep.id)}`}
                          className="btn btn--primary btn--sm"
                        >
                          <Play size={13} /> {t('watch')}
                        </Link>
                        <FastDownloadButton
                          mediaId={media.id}
                          episodeId={ep.id}
                          readyFileId={epFile?.id ?? null}
                          size="sm"
                          variant="glass"
                          iconOnly
                          label={t('download')}
                          onFileReady={() => reload()}
                        />
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      ) : null}

      {/* More Like This Carousel */}
      {related.length > 0 ? (
        <section className="cinema-row">
          <div className="cinema-row__head">
            <h2 className="cinema-row__title">{t('relatedTitles')}</h2>
          </div>
          <div className="h-carousel">
            {related.map((item) => (
              <div key={item.id} className="h-carousel__item">
                <MediaCard item={item} eager />
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}

export default MediaDetail;

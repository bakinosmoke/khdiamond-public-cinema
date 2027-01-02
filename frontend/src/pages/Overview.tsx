import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Bookmark,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Flame,
  Globe,
  Info,
  Play,
  Sparkles,
  Star,
  Tv,
  X,
  Zap,
} from 'lucide-react';
import {
  cssBgUrl,
  fetchCatalog,
  fetchGenres,
  fetchLibrary,
  fetchMediaDetail,
  fetchPublicSummary,
  mediaArtworkUrl,
  mediaFileDownloadUrl,
} from '../api';
import FastDownloadButton from '../components/FastDownloadButton';
import MediaCard from '../components/MediaCard';
import PosterImage from '../components/PosterImage';
import { SabayFlixBadge, SabayFlixLogoMark } from '../components/SabayFlixBadge';
import { ErrorState, LoadingState } from '../components/ui';
import { useCinemaPrefs } from '../i18n';
import {
  WATCH_HISTORY_EVENT,
  type WatchHistoryItem,
  listWatchHistory,
  removeWatchProgress,
  saveWatchProgress,
} from '../settings';
import type { Genre, LibraryFile, MediaItem, PublicSummaryResponse } from '../types';
import { displayTitle, formatBytes } from '../utils';

interface HomeData {
  summary: PublicSummaryResponse;
  readyFiles: LibraryFile[];
  featured: MediaItem[];
  topRated: MediaItem[];
  latestMovies: MediaItem[];
  series: MediaItem[];
  genres: Genre[];
}

const UNIVERSE_HUBS = [
  { id: 'all', labelEn: 'All Cinema', labelKm: 'ទាំងអស់', query: '/catalog', icon: Sparkles },
  { id: 'instant', labelEn: 'Instant MP4', labelKm: 'មើលភ្លាម HD', query: '/catalog?local=1', icon: Zap },
  { id: 'top', labelEn: 'Top Rated ★', labelKm: 'ពិន្ទុខ្ពស់ ★', query: '/catalog?sort=rating', icon: Star },
  { id: 'khmer', labelEn: 'Khmer Dubbed', labelKm: 'និយាយខ្មែរ', query: '/catalog?type=MOVIE', icon: Globe },
  { id: 'series', labelEn: 'TV & K-Drama', labelKm: 'រឿងភាគ', query: '/catalog?type=TV_SERIES', icon: Tv },
  { id: 'latest', labelEn: '2026 Releases', labelKm: 'ចេញថ្មី 2026', query: '/catalog?year=2026', icon: Flame },
];

export default function Overview() {
  const navigate = useNavigate();
  const { lang, t, isSaved, toggleSaved } = useCinemaPrefs();

  const [data, setData] = useState<HomeData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [heroIdx, setHeroIdx] = useState(0);
  const [history, setHistory] = useState<WatchHistoryItem[]>(() => listWatchHistory(10));

  useEffect(() => {
    const syncHistory = () => setHistory(listWatchHistory(10));
    window.addEventListener(WATCH_HISTORY_EVENT, syncHistory);
    window.addEventListener('focus', syncHistory);
    return () => {
      window.removeEventListener(WATCH_HISTORY_EVENT, syncHistory);
      window.removeEventListener('focus', syncHistory);
    };
  }, []);

  // Hydrate any legacy Continue Watching entries missing title or poster artwork
  useEffect(() => {
    const missing = history.filter((h) => !h.title || !h.posterUrl);
    if (missing.length === 0) return;
    let cancelled = false;
    Promise.all(
      missing.slice(0, 6).map(async (h) => {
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
    let active = true;
    setLoading(true);
    setError(null);

    Promise.all([
      fetchPublicSummary(),
      fetchLibrary({ limit: 12, on_disk_only: true }),
      fetchCatalog({ type: 'MOVIE', sort: 'rating', limit: 12 }),
      fetchCatalog({ type: 'MOVIE', sort: 'latest', limit: 18 }),
      fetchCatalog({ type: 'TV_SERIES', sort: 'latest', limit: 10 }),
      fetchGenres({ active_only: true }).catch(() => ({ genres: [] as Genre[] })),
    ])
      .then(([summary, lib, topRes, latestRes, seriesRes, genresRes]) => {
        if (!active) return;
        const latestItems = latestRes.items ?? [];
        const topItems = topRes.items ?? [];
        // Prefer widescreen backdrop titles first so the hero billboard never stretches portrait posters
        const deduped = [...latestItems, ...topItems].filter(
          (item, idx, arr) =>
            Boolean(item.poster_url || item.backdrop_url) &&
            arr.findIndex((x) => x.id === item.id) === idx,
        );
        const withBackdrop = deduped.filter((item) => Boolean(item.backdrop_url));
        const withoutBackdrop = deduped.filter((item) => !item.backdrop_url);
        const featuredList = [...withBackdrop, ...withoutBackdrop].slice(0, 6);

        setData({
          summary,
          readyFiles: (lib.files ?? []).filter((f) => f.exists_on_disk !== false),
          featured: featuredList,
          topRated: (topItems.length > 0 ? topItems : latestItems).slice(0, 10),
          latestMovies: latestItems,
          series: seriesRes.items ?? [],
          genres: (genresRes.genres ?? []).slice(0, 14),
        });
      })
      .catch(() => {
        if (active) {
          setError('Unable to load cinema catalog right now. Please try again.');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [reloadKey]);

  const heroCount = data?.featured.length ?? 0;

  // Preload all hero slide backdrops + posters via opaque anonymous URLs
  useEffect(() => {
    const slides = data?.featured ?? [];
    if (slides.length <= 1) return;
    const imgs: HTMLImageElement[] = [];
    for (const s of slides) {
      if (s.backdrop_url || s.poster_url) {
        const i1 = new Image();
        i1.src = mediaArtworkUrl(s.id, 'backdrop', 1280);
        imgs.push(i1);
      }
      if (s.poster_url) {
        const i2 = new Image();
        i2.src = mediaArtworkUrl(s.id, 'poster', 480);
        imgs.push(i2);
      }
    }
    return () => {
      imgs.length = 0;
    };
  }, [data?.featured]);

  // Auto-advance hero spotlight every 7 seconds
  useEffect(() => {
    if (heroCount <= 1) return;
    const timer = window.setInterval(() => {
      setHeroIdx((i) => (i + 1) % heroCount);
    }, 7000);
    return () => window.clearInterval(timer);
  }, [heroCount]);

  const heroItem = useMemo(() => {
    if (!data || data.featured.length === 0) return null;
    return data.featured[heroIdx % data.featured.length] ?? data.featured[0];
  }, [data, heroIdx]);

  if (loading) return <LoadingState label="Loading cinema…" />;
  if (error || !data) {
    return (
      <ErrorState
        message={error ?? 'Unable to load cinema'}
        onRetry={() => setReloadKey((k) => k + 1)}
      />
    );
  }

  const { summary, readyFiles, featured, topRated, latestMovies, series, genres } = data;
  const heroArt = heroItem?.backdrop_url || heroItem?.poster_url || null;
  const heroRating =
    heroItem?.imdb_rating ?? heroItem?.khdiamond_rating ?? heroItem?.tmdb_rating ?? null;
  const heroSynopsis =
    heroItem?.synopsis_khmer ||
    heroItem?.synopsis_english ||
    'Stream instantly in crisp HD up to 4K or save the full MP4 movie directly to your device for offline watching — completely free, zero ads.';

  return (
    <div className="cinema-home">
      {/* Rotating iOS 27 Liquid Glass Hero Billboard */}
      {heroItem ? (
        <section className="hero-stage" aria-label="Featured spotlight">
          {heroArt ? (
            <>
              <div
                key={`amb-${heroItem.id}`}
                className="hero-stage__ambient"
                style={{ backgroundImage: cssBgUrl(heroArt, 960, heroItem.id, 'backdrop') }}
                aria-hidden="true"
              />
              <div
                key={`bd-${heroItem.id}`}
                className={`hero-stage__backdrop${
                  heroItem.backdrop_url ? '' : ' hero-stage__backdrop--portrait'
                }`}
                style={{ backgroundImage: cssBgUrl(heroArt, 1280, heroItem.id, 'backdrop') }}
                aria-hidden="true"
              />
            </>
          ) : null}
          <div className="hero-stage__scrim" aria-hidden="true" />

          <div className="hero-stage__content">
            <div className="hero-stage__copy">
              <div className="hero-stage__pills">
                <span className="glass-badge glass-badge--accent">
                  <Sparkles size={12} /> {t('freeCinema')}
                </span>
                {(heroItem.source_site ?? '').toLowerCase().includes('sabayflix') ? (
                  <SabayFlixBadge />
                ) : null}
                <span className="glass-badge">
                  {heroItem.has_local_file ? t('instantHd') : '4K · FHD'}
                </span>
                {heroItem.year ? <span className="glass-badge">{heroItem.year}</span> : null}
                {heroRating != null && heroRating > 0 ? (
                  <span className="glass-badge glass-badge--gold">
                    <Star size={11} fill="currentColor" /> {heroRating.toFixed(1)}
                  </span>
                ) : null}
              </div>

              <h1 className="hero-stage__title">{displayTitle(heroItem)}</h1>
              {heroItem.title_english &&
              heroItem.title_english !== displayTitle(heroItem) ? (
                <p className="hero-stage__alt">{heroItem.title_english}</p>
              ) : null}

              <p className="hero-stage__desc">{heroSynopsis}</p>

              <div className="hero-stage__cta">
                <Link
                  to={`/watch/${heroItem.id}`}
                  className="btn btn--primary btn--lg hero-stage__play"
                >
                  <Play size={18} />
                  <span>{t('watchNow')}</span>
                </Link>

                <FastDownloadButton
                  mediaId={heroItem.id}
                  readyFileId={heroItem.local_file_id ?? null}
                  quality="best"
                  variant="glass"
                  label={t('download')}
                />

                <button
                  type="button"
                  className={`btn btn--glass${isSaved(heroItem.id) ? ' is-saved' : ''}`}
                  onClick={() => toggleSaved(heroItem.id)}
                >
                  {isSaved(heroItem.id) ? <Check size={16} /> : <Bookmark size={16} />}
                  <span>{isSaved(heroItem.id) ? t('inMyList') : t('addToList')}</span>
                </button>

                <Link
                  to={`/media/${heroItem.id}`}
                  className="btn btn--glass btn--icon-pill"
                  title={t('details')}
                  aria-label={t('details')}
                >
                  <Info size={17} />
                </Link>
              </div>
            </div>

            <Link
              to={`/media/${heroItem.id}`}
              className="hero-stage__poster-card"
              aria-label={displayTitle(heroItem)}
            >
              <PosterImage
                key={heroItem.id}
                src={heroItem.poster_url}
                mediaId={heroItem.id}
                alt={displayTitle(heroItem)}
                seed={heroItem.id}
                title={displayTitle(heroItem)}
                year={heroItem.year}
                width={480}
                eager
              />
            </Link>
          </div>

          {/* Spotlight Carousel Dots & Arrows */}
          {featured.length > 1 ? (
            <div className="hero-stage__nav">
              <div className="hero-stage__dots" role="tablist" aria-label="Featured slides">
                {featured.map((f, idx) => (
                  <button
                    key={f.id}
                    type="button"
                    className={`hero-dot${idx === heroIdx ? ' is-active' : ''}`}
                    onClick={() => setHeroIdx(idx)}
                    aria-label={`Slide ${idx + 1}: ${displayTitle(f)}`}
                  />
                ))}
              </div>
              <div className="hero-stage__arrows">
                <button
                  type="button"
                  className="glass-circle-btn"
                  onClick={() =>
                    setHeroIdx((i) => (i - 1 + featured.length) % featured.length)
                  }
                  aria-label="Previous spotlight"
                >
                  <ChevronLeft size={16} />
                </button>
                <button
                  type="button"
                  className="glass-circle-btn"
                  onClick={() => setHeroIdx((i) => (i + 1) % featured.length)}
                  aria-label="Next spotlight"
                >
                  <ChevronRight size={16} />
                </button>
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* Multi-Platform / Collection Universe Hub Bar + Genre Quick Strip */}
      <section className="hub-strip-wrap" aria-label="Collections and genres">
        <div className="hub-strip">
          <button
            type="button"
            className="hub-pill hub-pill--sabayflix"
            onClick={() => navigate('/catalog?provider=sabayflix')}
          >
            <SabayFlixLogoMark size={15} />
            <span>SabayFlix</span>
            {summary.by_provider?.sabayflix ? (
              <span className="hub-pill__cnt">{summary.by_provider.sabayflix}</span>
            ) : null}
          </button>

          {UNIVERSE_HUBS.map((hub) => {
            const Icon = hub.icon;
            return (
              <button
                key={hub.id}
                type="button"
                className="hub-pill"
                onClick={() => navigate(hub.query)}
              >
                <span className="hub-pill__icon">
                  <Icon size={15} />
                </span>
                <span>{lang === 'km' ? hub.labelKm : hub.labelEn}</span>
              </button>
            );
          })}

          {genres.map((g) => (
            <button
              key={g.id}
              type="button"
              className="hub-pill hub-pill--genre"
              onClick={() => navigate(`/catalog?genre=${encodeURIComponent(g.slug)}`)}
            >
              <span>{g.name}</span>
            </button>
          ))}
        </div>
      </section>

      {/* Continue Watching Row (from device localStorage) */}
      {history.length > 0 ? (
        <section className="cinema-row">
          <div className="cinema-row__head">
            <h2 className="cinema-row__title">{t('continueWatching')}</h2>
          </div>
          <div className="h-carousel">
            {history.map((h) => {
              const pct =
                h.duration > 0 ? Math.min(98, Math.round((h.position / h.duration) * 100)) : 20;
              const minsLeft =
                h.duration > h.position
                  ? `${Math.max(1, Math.round((h.duration - h.position) / 60))}m left`
                  : 'Resume';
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
                      alt={h.title || 'Continue watching'}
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
                      <span>{h.episodeLabel ? `${h.episodeLabel} · ` : ''}{minsLeft}</span>
                      <button
                        type="button"
                        className="cw-card__remove"
                        onClick={() => removeWatchProgress(h.key)}
                        title="Remove from Continue Watching"
                        aria-label="Remove from Continue Watching"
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

      {/* Instant Zero-Wait Ready Downloads Row */}
      {readyFiles.length > 0 ? (
        <section className="cinema-row">
          <div className="cinema-row__head">
            <h2 className="cinema-row__title">
              <Zap size={18} className="accent-icon" />
              <span>{t('instantDownloads')}</span>
            </h2>
            <Link to="/library" className="glass-link-pill">
              <span>{t('seeAll')}</span>
              <ArrowRight size={14} />
            </Link>
          </div>

          <div className="instant-grid">
            {readyFiles.map((f) => {
              const watchHref = f.episode_id
                ? `/watch/${f.media_item_id}?episode=${encodeURIComponent(f.episode_id)}`
                : `/watch/${f.media_item_id}`;
              return (
                <div key={f.id} className="instant-card glass-panel">
                  <Link to={watchHref} className="instant-card__thumb">
                    <PosterImage
                      src={f.poster_url}
                      mediaId={f.media_item_id}
                      alt={f.title || 'Movie'}
                      seed={f.media_item_id}
                      title={f.title}
                      width={240}
                      compact
                      eager
                    />
                  </Link>
                  <div className="instant-card__body">
                    <Link to={`/media/${f.media_item_id}`} className="instant-card__title">
                      {f.title || 'HD Movie'}
                    </Link>
                    <div className="instant-card__meta">
                      <span className="glass-badge glass-badge--sm">
                        {f.quality ? `${f.quality}` : 'HD'}
                      </span>
                      <span>{formatBytes(f.file_size_bytes)}</span>
                    </div>
                    <div className="instant-card__actions">
                      <Link to={watchHref} className="btn btn--primary btn--sm">
                        <Play size={13} /> {t('watch')}
                      </Link>
                      <a
                        href={mediaFileDownloadUrl(f.id)}
                        download
                        className="btn btn--glass btn--sm"
                      >
                        <Download size={13} /> MP4
                      </a>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* Top 10 Trending Row (Sculpted Rank Numbers like Veloflix / Apple TV+) */}
      {topRated.length > 0 ? (
        <section className="cinema-row">
          <div className="cinema-row__head">
            <h2 className="cinema-row__title">
              <Flame size={18} className="accent-icon" />
              <span>{t('topTrending')}</span>
            </h2>
            <Link to="/catalog?sort=rating" className="glass-link-pill">
              <span>{t('seeAll')}</span>
              <ArrowRight size={14} />
            </Link>
          </div>
          <div className="h-carousel h-carousel--ranked">
            {topRated.map((item, index) => (
              <div key={item.id} className="h-carousel__item h-carousel__item--ranked">
                <MediaCard item={item} rank={index + 1} eager />
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {/* Featured Movies Grid */}
      <section className="cinema-row">
        <div className="cinema-row__head">
          <h2 className="cinema-row__title">
            <span>{t('latestMovies')}</span>
            <span className="cinema-row__count">{summary.movies}</span>
          </h2>
          <Link to="/catalog?type=MOVIE" className="glass-link-pill">
            <span>{t('seeAll')}</span>
            <ArrowRight size={14} />
          </Link>
        </div>

        <div className="media-grid">
          {latestMovies.slice(0, 14).map((item) => (
            <MediaCard key={item.id} item={item} eager />
          ))}
        </div>
      </section>

      {/* TV Series Section */}
      {series.length > 0 ? (
        <section className="cinema-row">
          <div className="cinema-row__head">
            <h2 className="cinema-row__title">
              <span>{t('popularSeries')}</span>
              <span className="cinema-row__count">{summary.series}</span>
            </h2>
            <Link to="/catalog?type=TV_SERIES" className="glass-link-pill">
              <span>{t('seeAll')}</span>
              <ArrowRight size={14} />
            </Link>
          </div>
          <div className="h-carousel">
            {series.map((item) => (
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

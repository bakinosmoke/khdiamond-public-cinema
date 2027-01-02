import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import {
  Bookmark,
  Check,
  Film,
  Info,
  Play,
  Share2,
  Star,
  Tv,
} from 'lucide-react';
import {
  fetchCatalog,
  fetchMediaDetail,
  fetchPlaybackInfo,
} from '../api';
import CinemaPlayer from '../components/CinemaPlayer';
import FastDownloadButton from '../components/FastDownloadButton';
import MediaCard from '../components/MediaCard';
import { ErrorState, LoadingState } from '../components/ui';
import { useCinemaPrefs } from '../i18n';
import { getWatchProgress, saveWatchProgress } from '../settings';
import type { MediaDetail, MediaItem, PlaybackInfoResponse } from '../types';
import { displayTitle } from '../utils';

function formatClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }
  return `${m}:${String(rem).padStart(2, '0')}`;
}

export default function Watch() {
  const { id } = useParams<{ id: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const { isSaved, toggleSaved, t } = useCinemaPrefs();
  const episodeId = searchParams.get('episode');

  const [detail, setDetail] = useState<MediaDetail | null>(null);
  const [playback, setPlayback] = useState<PlaybackInfoResponse | null>(null);
  const [related, setRelated] = useState<MediaItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [resumePrompt, setResumePrompt] = useState<number | null>(null);
  const [resumeTarget, setResumeTarget] = useState<number | null>(null);
  const [selectedQuality, setSelectedQuality] = useState<string>('best');
  const [copied, setCopied] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  const progressKey = useMemo(
    () => (id ? `${id}${episodeId ? `:${episodeId}` : ''}` : ''),
    [id, episodeId],
  );

  useEffect(() => {
    if (!id) return;
    let active = true;
    setLoading(true);
    setError(null);
    setResumeTarget(null);

    Promise.all([fetchMediaDetail(id), fetchPlaybackInfo(id, episodeId)])
      .then(([det, pb]) => {
        if (!active) return;
        setDetail(det);
        setPlayback(pb);
        const saved = getWatchProgress(`${id}${episodeId ? `:${episodeId}` : ''}`);
        setResumePrompt(saved ? saved.position : null);

        fetchCatalog({
          type: det.media.content_type,
          genre: det.genres[0]?.slug || undefined,
          limit: 10,
        })
          .then((rel) => {
            if (active) {
              setRelated((rel.items ?? []).filter((m) => m.id !== id).slice(0, 8));
            }
          })
          .catch(() => {});
      })
      .catch(() => {
        if (active) setError('Unable to load movie stream.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [id, episodeId, reloadTick]);

  const activeLocal = useMemo(() => {
    if (!playback || playback.local_files.length === 0) return null;
    return (
      playback.local_files.find((f) => !f.is_mpegts_in_mp4) ?? playback.local_files[0]
    );
  }, [playback]);

  const currentEpisode = useMemo(() => {
    if (!detail || !episodeId) return null;
    return detail.episodes.find((ep) => ep.id === episodeId) ?? null;
  }, [detail, episodeId]);

  const handleProgress = useCallback(
    (pos: number, dur: number) => {
      if (!progressKey || !detail) return;
      saveWatchProgress(progressKey, pos, dur, {
        title: displayTitle(detail.media),
        posterUrl: detail.media.backdrop_url || detail.media.poster_url,
        episodeLabel: currentEpisode?.identity_code ?? null,
      });
    },
    [progressKey, detail, currentEpisode],
  );

  if (loading && !detail) {
    return (
      <div className="page">
        <LoadingState label="Opening cinema theater…" />
      </div>
    );
  }

  if (error || !detail || !playback || !id) {
    return (
      <div className="page">
        <ErrorState
          message={error ?? 'Movie not found'}
          onRetry={() => setReloadTick((k) => k + 1)}
        />
      </div>
    );
  }

  const { media, episodes, genres } = detail;
  const isSeries = media.content_type.toUpperCase() === 'TV_SERIES';
  const hasAnySource = Boolean(activeLocal || playback.can_live_stream);
  const saved = isSaved(media.id);
  const bestRating =
    media.imdb_rating ?? media.khdiamond_rating ?? media.tmdb_rating ?? null;
  const synopsis = media.synopsis_khmer || media.synopsis_english;

  async function handleShare() {
    try {
      if (navigator.share) {
        await navigator.share({ title: displayTitle(media), url: window.location.href });
        return;
      }
      await navigator.clipboard?.writeText(window.location.href);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore
    }
  }

  return (
    <div className="watch-page">
      {/* Sticky / Edge-to-Edge Cinema Theater Stage */}
      <div className="watch-stage-wrap">
        {!hasAnySource ? (
          <div className="glass-panel watch-empty">
            <Film size={34} />
            <h2>Stream coming soon</h2>
            <p className="muted">
              This title is currently being prepared for streaming. Try another title below.
            </p>
          </div>
        ) : (
          <CinemaPlayer
            mediaId={media.id}
            episodeId={episodeId}
            title={displayTitle(media)}
            subtitle={
              currentEpisode
                ? `${currentEpisode.identity_code}${
                    currentEpisode.title ? ` · ${currentEpisode.title}` : ''
                  }`
                : media.title_english && media.title_english !== displayTitle(media)
                  ? media.title_english
                  : media.year
                    ? String(media.year)
                    : null
            }
            posterUrl={media.backdrop_url || media.poster_url}
            localSource={activeLocal}
            canLiveStream={playback.can_live_stream}
            initialAvailableQualities={playback.available_qualities}
            initialResolvedQuality={playback.resolved_quality}
            initialPosition={resumeTarget}
            onProgress={handleProgress}
            onQualityChange={(q) => setSelectedQuality(q === 'auto' ? 'best' : q)}
            onBack={() => navigate(-1)}
          />
        )}
      </div>

      {/* Resume Playback Prompt Pill */}
      {resumePrompt != null ? (
        <div className="watch-resume glass-panel">
          <span>
            {t('resumeFrom')} <strong>{formatClock(resumePrompt)}</strong>?
          </span>
          <div className="row gap-sm">
            <button
              type="button"
              className="btn btn--primary btn--sm"
              onClick={() => {
                setResumeTarget(resumePrompt);
                setResumePrompt(null);
              }}
            >
              <Play size={13} /> Resume {formatClock(resumePrompt)}
            </button>
            <button
              type="button"
              className="btn btn--glass btn--sm"
              onClick={() => setResumePrompt(null)}
            >
              {t('startOver')}
            </button>
          </div>
        </div>
      ) : null}

      {/* Sleek Glass Info & Action Bar Under Video */}
      <section className="watch-meta glass-panel">
        <div className="watch-meta__top">
          <div className="watch-meta__titles">
            <h1 className="watch-meta__title">
              {displayTitle(media)}
              {currentEpisode ? ` · ${currentEpisode.identity_code}` : ''}
            </h1>
            <div className="watch-meta__chips">
              {media.year ? <span>{media.year}</span> : null}
              {media.age_rating ? (
                <>
                  <span className="mcard__dot">·</span>
                  <span>{media.age_rating}</span>
                </>
              ) : null}
              {bestRating != null && bestRating > 0 ? (
                <span className="watch-meta__star">
                  <Star size={13} fill="currentColor" /> {bestRating.toFixed(1)}
                </span>
              ) : null}
              {genres.slice(0, 4).map((g) => (
                <Link
                  key={g.id}
                  to={`/catalog?type=${encodeURIComponent(media.content_type)}&genre=${encodeURIComponent(g.slug)}`}
                  className="genre-pill genre-pill--sm"
                >
                  {g.name}
                </Link>
              ))}
            </div>
          </div>

          <div className="watch-meta__actions">
            <FastDownloadButton
              mediaId={media.id}
              episodeId={episodeId}
              readyFileId={activeLocal?.file_id ?? null}
              quality={selectedQuality}
              variant="primary"
              label={`${t('download')} MP4`}
              onFileReady={() => setReloadTick((k) => k + 1)}
            />

            <button
              type="button"
              className={`btn btn--glass${saved ? ' is-saved' : ''}`}
              onClick={() => toggleSaved(media.id)}
            >
              {saved ? <Check size={15} /> : <Bookmark size={15} />}
              <span>{saved ? t('inMyList') : t('addToList')}</span>
            </button>

            <button
              type="button"
              className="btn btn--glass btn--icon-pill"
              onClick={() => void handleShare()}
              title={copied ? 'Copied!' : 'Share'}
              aria-label="Share"
            >
              <Share2 size={15} />
            </button>

            <Link
              to={`/media/${media.id}`}
              className="btn btn--glass btn--icon-pill"
              title={t('details')}
              aria-label={t('details')}
            >
              <Info size={16} />
            </Link>
          </div>
        </div>

        {synopsis ? <p className="watch-meta__synopsis">{synopsis}</p> : null}
      </section>

      {/* Series Episode Switcher */}
      {isSeries && episodes.length > 0 ? (
        <section className="glass-panel mdetail-section">
          <h2 className="mdetail-section__title">
            <Tv size={17} /> {t('episodes')} ({episodes.length})
          </h2>
          <div className="watch-ep-pills">
            {episodes.map((ep) => {
              const active = ep.id === episodeId;
              return (
                <button
                  key={ep.id}
                  type="button"
                  className={`watch-ep-pill${active ? ' is-active' : ''}`}
                  onClick={() => setSearchParams({ episode: ep.id })}
                >
                  <span className="watch-ep-pill__code">{ep.identity_code}</span>
                  <span className="watch-ep-pill__name">
                    {ep.title || ep.episode_label || 'Play'}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* Related Movies / Up Next */}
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

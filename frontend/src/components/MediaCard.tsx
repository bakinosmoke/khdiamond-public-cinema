import { Link, useNavigate } from 'react-router-dom';
import { Bookmark, Check, Play, Star } from 'lucide-react';
import { useCinemaPrefs } from '../i18n';
import type { MediaItem } from '../types';
import { displayTitle } from '../utils';
import FastDownloadButton from './FastDownloadButton';
import PosterImage from './PosterImage';
import { SabayFlixBadge } from './SabayFlixBadge';

interface MediaCardProps {
  item: MediaItem;
  rank?: number;
  progressPct?: number;
  eager?: boolean;
}

export default function MediaCard({ item, rank, progressPct, eager = false }: MediaCardProps) {
  const navigate = useNavigate();
  const { isSaved, toggleSaved, t } = useCinemaPrefs();

  const isSeries = item.content_type?.toUpperCase() === 'TV_SERIES';
  const isSabayFlix = (item.source_site ?? '').toLowerCase().includes('sabayflix');
  const saved = isSaved(item.id);
  const title = displayTitle(item);
  const bestRating =
    item.imdb_rating ?? item.khdiamond_rating ?? item.tmdb_rating ?? null;
  const watchTarget = isSeries ? `/media/${item.id}` : `/watch/${item.id}`;

  return (
    <article
      className={`mcard${rank != null ? ' mcard--ranked' : ''}`}
      onClick={() => navigate(`/media/${item.id}`)}
    >
      {rank != null ? (
        <span className="mcard__rank" aria-hidden="true">
          {rank}
        </span>
      ) : null}

      <div className="mcard__frame">
        <div className="mcard__poster">
          <PosterImage
            src={item.poster_url}
            mediaId={item.id}
            alt={title}
            seed={item.id}
            title={title}
            year={item.year}
            isSeries={isSeries}
            width={480}
            eager={eager}
          />

          {/* Top badges */}
          <div className="mcard__top">
            <span
              className={`mcard__chip ${
                item.has_local_file
                  ? 'mcard__chip--instant'
                  : isSeries
                    ? 'mcard__chip--series'
                    : 'mcard__chip--hd'
              }`}
            >
              {item.has_local_file
                ? t('instantHd')
                : isSeries
                  ? t('series')
                  : t('ultraHd')}
            </span>

            <button
              type="button"
              className={`mcard__save${saved ? ' is-saved' : ''}`}
              onClick={(e) => {
                e.stopPropagation();
                toggleSaved(item.id);
              }}
              title={saved ? t('inMyList') : t('addToList')}
              aria-label={saved ? t('inMyList') : t('addToList')}
            >
              {saved ? <Check size={13} /> : <Bookmark size={13} />}
            </button>
          </div>

          {/* Hover Glass Play Center Button */}
          <div className="mcard__hover-play" aria-hidden="true">
            <span className="mcard__play-circle">
              <Play size={18} />
            </span>
          </div>

          {/* Rating pill bottom-left & tight SabayFlix logo badge bottom-right (normal for KhDiamond) */}
          {bestRating != null && bestRating > 0 ? (
            <span className="mcard__rating">
              <Star size={11} fill="currentColor" />
              {bestRating.toFixed(1)}
            </span>
          ) : null}

          {isSabayFlix ? (
            <span className="mcard__sf-tag">
              <SabayFlixBadge compact />
            </span>
          ) : null}

          {progressPct != null && progressPct > 0 ? (
            <div className="mcard__progress">
              <div
                className="mcard__progress-fill"
                style={{ width: `${Math.min(100, Math.max(4, progressPct))}%` }}
              />
            </div>
          ) : null}
        </div>

        <div className="mcard__body">
          <h3 className="mcard__title">{title}</h3>
          <div className="mcard__meta">
            {item.year ? <span>{item.year}</span> : <span>HD</span>}
            {item.age_rating ? (
              <>
                <span className="mcard__dot">·</span>
                <span>{item.age_rating}</span>
              </>
            ) : null}
          </div>

          <div className="mcard__actions" onClick={(e) => e.stopPropagation()}>
            <Link to={watchTarget} className="btn btn--primary btn--sm mcard__watch-btn">
              <Play size={13} />
              <span>{t('watch')}</span>
            </Link>
            {!isSeries ? (
              <FastDownloadButton
                mediaId={item.id}
                readyFileId={item.local_file_id ?? null}
                size="sm"
                variant="glass"
                iconOnly
                label={t('download')}
              />
            ) : null}
          </div>
        </div>
      </div>
    </article>
  );
}

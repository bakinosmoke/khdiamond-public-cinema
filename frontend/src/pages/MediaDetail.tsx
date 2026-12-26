import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Calendar,
  ClipboardList,
  Clock,
  Download,
  ExternalLink,
  Film,
  HardDrive,
  Lock,
  Play,
  RefreshCw,
  Tv,
  Users,
} from 'lucide-react';
import { buildPlan, fetchMediaDetail, fetchMetadata, mediaFileDownloadUrl } from '../api';
import FastDownloadButton from '../components/FastDownloadButton';
import PlanView from '../components/PlanView';
import {
  Alert,
  Badge,
  ErrorState,
  LoadingState,
  Rating,
  StatusBadge,
} from '../components/ui';
import { useAppActions } from '../context';
import { useApi } from '../hooks/useApi';
import type { DownloadPlan } from '../types';
import {
  displayTitle,
  formatBytes,
  formatRuntime,
  humanize,
} from '../utils';

export function MediaDetail() {
  const { id } = useParams<{ id: string }>();
  const { isAdmin, requestAdminUnlock } = useAppActions();
  const { data, error, loading, reload } = useApi(
    () => (id ? fetchMediaDetail(id) : Promise.reject(new Error('Missing media ID'))),
    [id],
  );
  const [selectedEpisodes, setSelectedEpisodes] = useState<string[]>([]);
  const [quality, setQuality] = useState('720');
  const [plan, setPlan] = useState<DownloadPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  if (loading && !data) {
    return (
      <div className="page">
        <LoadingState label="Loading media details…" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="page">
        <ErrorState message={error ?? 'Media item not found.'} onRetry={reload} />
      </div>
    );
  }

  const { media, movie, series, seasons, episodes, directors, cast, genres, files } = data;
  const isSeries = media.content_type.toUpperCase() === 'TV_SERIES';
  const readyMovieFile = files.find((f) => !f.episode_id && f.exists_on_disk !== false) ?? null;

  function toggleEpisode(epId: string) {
    setSelectedEpisodes((prev) =>
      prev.includes(epId) ? prev.filter((x) => x !== epId) : [...prev, epId],
    );
  }

  async function handleBuildPlan() {
    if (!isAdmin) {
      requestAdminUnlock();
      return;
    }
    setBusy(true);
    setActionError(null);
    setPlan(null);
    try {
      const built = await buildPlan(
        isSeries
          ? {
              mode: 'series',
              series_id: media.id,
              episode_ids: selectedEpisodes.length > 0 ? selectedEpisodes : undefined,
              quality,
            }
          : {
              mode: 'movies',
              media_id: media.id,
              quality,
            },
      );
      setPlan(built);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleRefreshMetadata() {
    if (!media.canonical_url) return;
    if (!isAdmin) {
      requestAdminUnlock(() => {
        void handleRefreshMetadata();
      });
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await fetchMetadata(media.canonical_url);
      setNotice('Metadata refreshed from KhDiamond.');
      reload();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const synopsisText = media.synopsis_khmer || media.synopsis_english;

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <Link to="/catalog" className="btn btn--ghost btn--sm" style={{ marginBottom: 10 }}>
            <ArrowLeft size={14} /> Back to Movies &amp; Series
          </Link>
          <h1 className="page__title">{displayTitle(media)}</h1>
          <p className="page__sub">
            {[media.title_english, media.title_original]
              .filter((t): t is string => Boolean(t && t !== displayTitle(media)))
              .join(' · ') || media.source_id}
          </p>
        </div>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <button
            className="btn btn--ghost btn--sm"
            onClick={handleRefreshMetadata}
            disabled={busy || !media.canonical_url}
          >
            {!isAdmin ? <Lock size={13} /> : <RefreshCw size={14} />} Refresh metadata
          </button>
          {media.canonical_url ? (
            <a
              className="btn btn--ghost btn--sm"
              href={media.canonical_url}
              target="_blank"
              rel="noreferrer"
            >
              <ExternalLink size={14} /> Source page
            </a>
          ) : null}
        </div>
      </div>

      {actionError ? <Alert kind="error">{actionError}</Alert> : null}
      {notice ? <Alert kind="success">{notice}</Alert> : null}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card__body" style={{ display: 'flex', gap: 22, flexWrap: 'wrap' }}>
          {media.poster_url ? (
            <img
              src={media.poster_url}
              alt={displayTitle(media)}
              style={{
                width: 190,
                borderRadius: 10,
                objectFit: 'cover',
                flexShrink: 0,
              }}
            />
          ) : null}
          <div style={{ flex: 1, minWidth: 260 }}>
            <div className="row" style={{ gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
              <Badge tone="blue">
                {isSeries ? <Tv size={12} /> : <Film size={12} />} {humanize(media.content_type)}
              </Badge>
              {readyMovieFile ? (
                <Badge tone="green">Instant Local MP4</Badge>
              ) : !isSeries ? (
                <Badge tone="blue">Shared Stream Ready</Badge>
              ) : null}
              {media.age_rating ? <Badge tone="neutral">{media.age_rating}</Badge> : null}
              {media.year ? (
                <span className="muted">
                  <Calendar size={13} /> {media.year}
                </span>
              ) : null}
              {movie?.runtime_minutes ? (
                <span className="muted">
                  <Clock size={13} /> {formatRuntime(movie.runtime_minutes)}
                </span>
              ) : null}
            </div>

            <div className="row" style={{ gap: 10, flexWrap: 'wrap', marginBottom: 14 }}>
              <Rating value={media.khdiamond_rating} label="KhDiamond" />
              <Rating value={media.imdb_rating} label="IMDb" />
              <Rating value={media.tmdb_rating} label="TMDb" />
            </div>

            {/* Public Watch & Fast Download Hero Actions */}
            {!isSeries ? (
              <div
                className="row"
                style={{ gap: 10, flexWrap: 'wrap', marginBottom: 16, alignItems: 'flex-start' }}
              >
                <Link to={`/watch/${media.id}`} className="btn btn--primary">
                  <Play size={16} /> Watch Movie Now
                </Link>
                <FastDownloadButton
                  mediaId={media.id}
                  readyFileId={readyMovieFile?.id ?? null}
                  quality={quality}
                  label="Fast Download MP4"
                  onFileReady={() => reload()}
                />
              </div>
            ) : episodes.length > 0 ? (
              <div className="row" style={{ gap: 10, flexWrap: 'wrap', marginBottom: 16 }}>
                <Link
                  to={`/watch/${media.id}?episode=${encodeURIComponent(episodes[0].id)}`}
                  className="btn btn--primary"
                >
                  <Play size={16} /> Watch {episodes[0].identity_code}
                </Link>
              </div>
            ) : null}

            {movie?.tagline ? (
              <p className="muted" style={{ fontStyle: 'italic', marginBottom: 10 }}>
                {movie.tagline}
              </p>
            ) : null}

            {genres.length > 0 ? (
              <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginBottom: 12 }}>
                {genres.map((g) => (
                  <Badge key={g.id} tone="gray">
                    {g.name}
                  </Badge>
                ))}
              </div>
            ) : null}

            {synopsisText ? (
              <div style={{ whiteSpace: 'pre-line', lineHeight: 1.7 }}>{synopsisText}</div>
            ) : (
              <p className="muted">
                Ready to watch or download using the default shared account pool.
              </p>
            )}
          </div>
        </div>
      </div>

      {directors.length > 0 || cast.length > 0 ? (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card__title">
            <Users size={16} /> Credits
          </div>
          <div className="card__body">
            {directors.length > 0 ? (
              <p style={{ marginBottom: 8 }}>
                <strong>Director: </strong>
                {directors.map((d) => d.name).join(', ')}
              </p>
            ) : null}
            {cast.length > 0 ? (
              <p className="muted" style={{ margin: 0 }}>
                <strong>Cast: </strong>
                {cast
                  .map((c) => (c.character_name ? `${c.name} (${c.character_name})` : c.name))
                  .join(', ')}
              </p>
            ) : null}
          </div>
        </div>
      ) : null}

      {isSeries ? (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card__title">
            <Tv size={16} /> Seasons ({seasons.length}) &amp; Episodes ({episodes.length})
          </div>
          <div className="card__body">
            {series?.series_status ? (
              <p className="muted" style={{ marginTop: 0, marginBottom: 10 }}>
                Status: {series.series_status}
              </p>
            ) : null}
            {episodes.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>
                {isAdmin
                  ? 'No episodes extracted yet. Click "Refresh metadata" above to pull episodes from KhDiamond.'
                  : 'Episodes have not been synced for this series yet.'}
              </p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      {isAdmin ? <th style={{ width: 32 }}></th> : null}
                      <th>Episode</th>
                      <th>Title</th>
                      <th>Runtime</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {episodes.map((ep) => {
                      const epFile =
                        files.find((f) => f.episode_id === ep.id && f.exists_on_disk !== false) ??
                        null;
                      return (
                        <tr key={ep.id}>
                          {isAdmin ? (
                            <td>
                              <input
                                type="checkbox"
                                checked={selectedEpisodes.includes(ep.id)}
                                onChange={() => toggleEpisode(ep.id)}
                                aria-label={`Select ${ep.identity_code}`}
                              />
                            </td>
                          ) : null}
                          <td className="mono strong">{ep.identity_code}</td>
                          <td>{ep.title || ep.episode_label}</td>
                          <td className="muted">{formatRuntime(ep.runtime_minutes)}</td>
                          <td>
                            <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                              <Link
                                to={`/watch/${media.id}?episode=${encodeURIComponent(ep.id)}`}
                                className="btn btn--primary btn--sm"
                              >
                                <Play size={13} /> Watch
                              </Link>
                              <FastDownloadButton
                                mediaId={media.id}
                                episodeId={ep.id}
                                readyFileId={epFile?.id ?? null}
                                size="sm"
                                label="Download"
                                onFileReady={() => reload()}
                              />
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      ) : null}

      {files.length > 0 ? (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card__title">
            <HardDrive size={16} /> Ready Local Files ({files.length})
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>File</th>
                  <th>Quality</th>
                  <th>Size</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {files.map((f) => (
                  <tr key={f.id}>
                    <td className="mono break-all">
                      {f.file_path.split('/').pop() || f.file_path}
                    </td>
                    <td>{f.quality || '—'}</td>
                    <td className="muted">{formatBytes(f.file_size_bytes)}</td>
                    <td>
                      <StatusBadge
                        status={f.exists_on_disk === false ? 'missing' : f.verification_status}
                      />
                    </td>
                    <td>
                      {f.exists_on_disk !== false ? (
                        <div
                          className="row"
                          style={{ gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}
                        >
                          <Link
                            to={
                              f.episode_id
                                ? `/watch/${media.id}?episode=${encodeURIComponent(f.episode_id)}`
                                : `/watch/${media.id}`
                            }
                            className="btn btn--primary btn--sm"
                          >
                            <Play size={13} /> Watch
                          </Link>
                          <a
                            href={mediaFileDownloadUrl(f.id)}
                            download
                            className="btn btn--ghost btn--sm"
                          >
                            <Download size={13} /> Download
                          </a>
                        </div>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {isAdmin ? (
        <>
          <div className="card" style={{ marginBottom: 16 }}>
            <div className="card__title">
              <ClipboardList size={16} /> Admin Download Planner
            </div>
            <div className="card__body">
              <div className="row" style={{ gap: 10 }}>
                <label className="row" style={{ gap: 6 }}>
                  <span className="muted">Quality</span>
                  <select
                    className="input"
                    style={{ width: 120 }}
                    value={quality}
                    onChange={(e) => setQuality(e.target.value)}
                  >
                    <option value="1080">1080p</option>
                    <option value="720">720p</option>
                    <option value="480">480p</option>
                    <option value="360">360p</option>
                  </select>
                </label>
                <button className="btn btn--primary" onClick={handleBuildPlan} disabled={busy}>
                  {busy ? <span className="spinner spinner--sm" /> : <ClipboardList size={16} />}
                  {isSeries && selectedEpisodes.length > 0
                    ? `Build plan (${selectedEpisodes.length} selected)`
                    : 'Build download plan'}
                </button>
              </div>
            </div>
          </div>

          {plan ? <PlanView plan={plan} /> : null}
        </>
      ) : null}
    </div>
  );
}

export default MediaDetail;

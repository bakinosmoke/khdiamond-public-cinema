import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Compass,
  Download,
  Film,
  HardDrive,
  Play,
  Search,
  ShieldCheck,
  Star,
  Tv,
} from 'lucide-react';
import {
  fetchCatalog,
  fetchLibrary,
  fetchPublicSummary,
  mediaFileDownloadUrl,
} from '../api';
import FastDownloadButton from '../components/FastDownloadButton';
import { Badge, ErrorState, LoadingState } from '../components/ui';
import type { LibraryFile, MediaItem, PublicSummaryResponse } from '../types';
import { displayTitle, formatBytes } from '../utils';

interface HomeData {
  summary: PublicSummaryResponse;
  readyFiles: LibraryFile[];
  movies: MediaItem[];
  series: MediaItem[];
}

function StatCard({
  icon,
  value,
  label,
}: {
  icon: React.ReactNode;
  value: string | number;
  label: string;
}) {
  return (
    <div className="stat-card">
      <div className="stat-card__top">
        <span className="stat-card__label">{label}</span>
        <span className="stat-card__icon">{icon}</span>
      </div>
      <div className="stat-card__value">{value}</div>
    </div>
  );
}

export default function Overview() {
  const navigate = useNavigate();
  const [data, setData] = useState<HomeData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [searchText, setSearchText] = useState('');
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    Promise.all([
      fetchPublicSummary(),
      fetchLibrary({ limit: 12 }),
      fetchCatalog({ type: 'MOVIE', limit: 12 }),
      fetchCatalog({ type: 'TV_SERIES', limit: 6 }),
    ])
      .then(([summary, lib, moviesRes, seriesRes]) => {
        if (!active) return;
        setData({
          summary,
          readyFiles: (lib.files ?? []).filter((f) => f.exists_on_disk !== false),
          movies: moviesRes.items ?? [],
          series: seriesRes.items ?? [],
        });
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : 'Cannot connect to KhDiamond server.',
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [reloadKey]);

  function handleQuickSearch(e: React.FormEvent) {
    e.preventDefault();
    const q = searchText.trim();
    navigate(q ? `/catalog?q=${encodeURIComponent(q)}` : '/catalog');
  }

  if (loading) return <LoadingState label="Loading movies & library…" />;
  if (error || !data) {
    return (
      <ErrorState
        message={error ?? 'Failed to load movies'}
        onRetry={() => setReloadKey((k) => k + 1)}
      />
    );
  }

  const { summary, readyFiles, movies, series } = data;
  const activePool = summary.shared_accounts_valid || summary.shared_accounts_enabled;

  return (
    <div className="page">
      {/* Hero Banner */}
      <div
        className="card"
        style={{
          padding: '26px 28px',
          background:
            'radial-gradient(700px 260px at 0% 0%, rgba(109, 141, 255, 0.2), transparent 65%), var(--surface)',
        }}
      >
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 20,
            flexWrap: 'wrap',
          }}
        >
          <div style={{ flex: 1, minWidth: 260 }}>
            <div className="row" style={{ gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
              <Badge tone="green">
                <ShieldCheck size={12} /> Public Free Access
              </Badge>
              {activePool > 0 ? (
                <Badge tone="blue">{activePool} Shared Accounts Ready</Badge>
              ) : null}
            </div>
            <h1 style={{ margin: '0 0 6px', fontSize: 26, fontWeight: 800 }}>
              Watch &amp; Download Movies Instantly
            </h1>
            <p className="muted" style={{ margin: 0, maxWidth: 620 }}>
              Everyone can stream movies directly in the browser or download full MP4 files at top speed—powered automatically by the shared default account pool. No login required.
            </p>
          </div>

          <form
            onSubmit={handleQuickSearch}
            className="row"
            style={{ gap: 8, minWidth: 280, flex: '0 1 380px' }}
          >
            <div style={{ position: 'relative', flex: 1 }}>
              <Search
                size={15}
                style={{
                  position: 'absolute',
                  left: 11,
                  top: '50%',
                  transform: 'translateY(-50%)',
                  opacity: 0.55,
                }}
              />
              <input
                className="input"
                style={{ paddingLeft: 34, width: '100%' }}
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Search movies or series…"
              />
            </div>
            <button type="submit" className="btn btn--primary">
              Search
            </button>
          </form>
        </div>
      </div>

      {/* Stats */}
      <div className="stat-grid">
        <StatCard icon={<Film size={18} />} value={summary.movies} label="Movies Available" />
        <StatCard icon={<Tv size={18} />} value={summary.series} label="TV Series" />
        <StatCard
          icon={<HardDrive size={18} />}
          value={summary.playable_files}
          label="Instant Local Files"
        />
        <StatCard
          icon={<Download size={18} />}
          value={formatBytes(summary.total_library_bytes)}
          label="Cached Library"
        />
        <StatCard
          icon={<ShieldCheck size={18} />}
          value={activePool}
          label="Default Shared Accounts"
        />
      </div>

      {/* Instant Local Files Section */}
      {readyFiles.length > 0 ? (
        <div className="card">
          <div className="card__header">
            <h2 className="card__title">
              <HardDrive size={17} /> Ready on Server Disk (Zero-Wait Stream &amp; Fast Download)
            </h2>
            <Link className="btn btn--sm btn--ghost" to="/library">
              View all <ArrowRight size={14} />
            </Link>
          </div>
          <div className="card__body">
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))',
                gap: 12,
              }}
            >
              {readyFiles.map((f) => (
                <div
                  key={f.id}
                  className="card"
                  style={{
                    padding: 14,
                    background: 'var(--surface-2)',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'space-between',
                    gap: 12,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 4 }}>
                      {f.title || f.file_path.split('/').pop()}
                    </div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {f.quality ? `${f.quality} · ` : ''}
                      {formatBytes(f.file_size_bytes)}
                    </div>
                  </div>
                  <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                    <Link
                      to={
                        f.episode_id
                          ? `/watch/${f.media_item_id}?episode=${encodeURIComponent(f.episode_id)}`
                          : `/watch/${f.media_item_id}`
                      }
                      className="btn btn--primary btn--sm"
                    >
                      <Play size={14} /> Watch Now
                    </Link>
                    <a
                      href={mediaFileDownloadUrl(f.id)}
                      download
                      className="btn btn--ghost btn--sm"
                    >
                      <Download size={14} /> Fast Download
                    </a>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : null}

      {/* Movies Grid */}
      <div>
        <div
          className="row"
          style={{ justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}
        >
          <h2 style={{ margin: 0, fontSize: 19 }}>
            Movies ({summary.movies})
          </h2>
          <Link to="/catalog" className="btn btn--ghost btn--sm">
            <Compass size={14} /> Browse Full Catalog
          </Link>
        </div>

        <div className="media-grid">
          {movies.map((item) => (
            <div
              key={item.id}
              className="poster-card"
              onClick={() => navigate(`/media/${item.id}`)}
            >
              <span className="poster-card__type">
                {item.has_local_file ? (
                  <span className="badge badge--green">Instant</span>
                ) : (
                  <span className="badge badge--blue">Stream</span>
                )}
              </span>
              {item.poster_url ? (
                <div className="poster">
                  <img src={item.poster_url} alt={displayTitle(item)} loading="lazy" />
                </div>
              ) : (
                <div className="poster">
                  <Film size={34} />
                </div>
              )}
              <div className="poster-card__body">
                <div className="poster-card__title">{displayTitle(item)}</div>
                <div className="poster-card__meta" style={{ marginBottom: 8 }}>
                  {item.year ? <span>{item.year}</span> : null}
                  {item.imdb_rating != null ? (
                    <span className="rating">
                      <Star fill="currentColor" />
                      {item.imdb_rating.toFixed(1)}
                    </span>
                  ) : null}
                </div>
                <div
                  className="row"
                  style={{ gap: 6, flexWrap: 'wrap' }}
                  onClick={(e) => e.stopPropagation()}
                >
                  <Link
                    to={`/watch/${item.id}`}
                    className="btn btn--primary btn--sm"
                    style={{ flex: 1, justifyContent: 'center' }}
                  >
                    <Play size={13} /> Watch
                  </Link>
                  <FastDownloadButton
                    mediaId={item.id}
                    readyFileId={item.local_file_id ?? null}
                    size="sm"
                    label="DL"
                  />
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Series Preview */}
      {series.length > 0 ? (
        <div>
          <div
            className="row"
            style={{ justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}
          >
            <h2 style={{ margin: 0, fontSize: 19 }}>TV Series ({summary.series})</h2>
            <Link to="/catalog?type=TV_SERIES" className="btn btn--ghost btn--sm">
              Browse Series <ArrowRight size={14} />
            </Link>
          </div>
          <div className="media-grid">
            {series.map((item) => (
              <div
                key={item.id}
                className="poster-card"
                onClick={() => navigate(`/media/${item.id}`)}
              >
                <span className="poster-card__type">
                  <span className="badge badge--gray">Series</span>
                </span>
                {item.poster_url ? (
                  <div className="poster">
                    <img src={item.poster_url} alt={displayTitle(item)} loading="lazy" />
                  </div>
                ) : (
                  <div className="poster">
                    <Tv size={34} />
                  </div>
                )}
                <div className="poster-card__body">
                  <div className="poster-card__title">{displayTitle(item)}</div>
                  <div className="poster-card__meta">
                    {item.year ? <span>{item.year}</span> : null}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

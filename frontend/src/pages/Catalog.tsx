import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Clapperboard,
  Download,
  Film,
  Globe,
  Lock,
  Play,
  RefreshCw,
  Search,
  Star,
  Tv,
} from 'lucide-react';
import { fetchCatalog, fetchGenres, fetchMetadata, startScan } from '../api';
import FastDownloadButton from '../components/FastDownloadButton';
import { Alert, EmptyState, ErrorState, LoadingState, Spinner } from '../components/ui';
import { useAppActions } from '../context';
import type { CatalogResponse, Genre, MediaItem } from '../types';
import { displayTitle } from '../utils';

const PAGE_SIZE = 24;

function Poster({ item }: { item: MediaItem }) {
  if (item.poster_url) {
    return (
      <div className="poster">
        <img src={item.poster_url} alt={displayTitle(item)} loading="lazy" />
      </div>
    );
  }
  return (
    <div className="poster">
      {item.content_type === 'TV_SERIES' ? <Tv size={34} /> : <Film size={34} />}
    </div>
  );
}

export default function Catalog() {
  const navigate = useNavigate();
  const [urlParams] = useSearchParams();
  const { isAdmin, requestAdminUnlock } = useAppActions();

  const initialType =
    urlParams.get('type')?.toUpperCase() === 'TV_SERIES' ? 'TV_SERIES' : 'MOVIE';
  const initialQuery = urlParams.get('q') ?? '';

  const [type, setType] = useState<'MOVIE' | 'TV_SERIES'>(initialType);
  const [query, setQuery] = useState(initialQuery);
  const [debouncedQuery, setDebouncedQuery] = useState(initialQuery);
  const [year, setYear] = useState('');
  const [genre, setGenre] = useState('');
  const [offset, setOffset] = useState(0);
  const [genres, setGenres] = useState<Genre[]>([]);
  const [reloadKey, setReloadKey] = useState(0);

  const [data, setData] = useState<CatalogResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [fetchUrl, setFetchUrl] = useState('');
  const [fetchingUrl, setFetchingUrl] = useState(false);
  const [scanningScope, setScanningScope] = useState<'movies' | 'tvshows' | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleFetchUrl(e: React.FormEvent) {
    e.preventDefault();
    const cleaned = fetchUrl.trim();
    if (!cleaned) return;
    if (!isAdmin) {
      requestAdminUnlock();
      return;
    }
    setFetchingUrl(true);
    setActionError(null);
    setActionNotice(null);
    try {
      const detail = await fetchMetadata(cleaned);
      setFetchUrl('');
      navigate(`/media/${detail.media.id}`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setFetchingUrl(false);
    }
  }

  async function handleScan(scope: 'movies' | 'tvshows') {
    if (!isAdmin) {
      requestAdminUnlock(() => {
        void handleScan(scope);
      });
      return;
    }
    setScanningScope(scope);
    setActionError(null);
    setActionNotice(null);
    try {
      const scan = await startScan(scope, 5);
      setActionNotice(
        `Scanned ${scope}: status=${scan.status}, discovered=${scan.items_discovered}, new=${scan.items_new}.`,
      );
      setReloadKey((k) => k + 1);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setScanningScope(null);
    }
  }

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query.trim()), 300);
    return () => clearTimeout(t);
  }, [query]);

  useEffect(() => {
    fetchGenres()
      .then((res) => setGenres(res.genres ?? []))
      .catch(() => setGenres([]));
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    fetchCatalog({
      type,
      query: debouncedQuery || undefined,
      year: year || undefined,
      genre: genre || undefined,
      limit: PAGE_SIZE,
      offset,
    })
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [type, debouncedQuery, year, genre, offset, reloadKey]);

  const total = data?.total ?? 0;
  const totalPages = Math.max(0, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.floor(offset / PAGE_SIZE);

  const items = useMemo(() => data?.items ?? [], [data]);

  const setFilter = (fn: () => void) => {
    setOffset(0);
    fn();
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Movies &amp; Series</h1>
          <p className="page-sub">
            Watch any movie immediately in your browser or download full MP4 files fast.
          </p>
        </div>
        {isAdmin ? (
          <div className="flex gap-sm">
            <button
              className="btn btn--sm"
              disabled={scanningScope !== null}
              onClick={() => handleScan('movies')}
            >
              {scanningScope === 'movies' ? <Spinner small /> : <RefreshCw size={14} />}
              Scan movies
            </button>
            <button
              className="btn btn--sm"
              disabled={scanningScope !== null}
              onClick={() => handleScan('tvshows')}
            >
              {scanningScope === 'tvshows' ? <Spinner small /> : <RefreshCw size={14} />}
              Scan series
            </button>
          </div>
        ) : (
          <button
            className="btn btn--ghost btn--sm"
            onClick={() => requestAdminUnlock()}
            title="Unlock admin tools to add URLs or run scans"
          >
            <Lock size={13} /> Admin Tools
          </button>
        )}
      </div>

      {actionError ? <Alert kind="error">{actionError}</Alert> : null}
      {actionNotice ? <Alert kind="success">{actionNotice}</Alert> : null}

      {isAdmin ? (
        <div className="card" style={{ marginBottom: 8, padding: 14 }}>
          <form className="flex gap-sm" onSubmit={handleFetchUrl} style={{ flexWrap: 'wrap' }}>
            <div style={{ position: 'relative', flex: 1, minWidth: 260 }}>
              <Globe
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
                value={fetchUrl}
                onChange={(e) => setFetchUrl(e.target.value)}
                placeholder="Admin: Paste KhDiamond URL (https://khdiamond.net/movies/... or /tvshows/...)"
              />
            </div>
            <button
              className="btn btn--primary"
              type="submit"
              disabled={fetchingUrl || !fetchUrl.trim()}
            >
              {fetchingUrl ? <Spinner small /> : <Download size={15} />}
              Add / Fetch URL
            </button>
          </form>
        </div>
      ) : null}

      <div className="toolbar">
        <div className="tabs">
          <button
            className={`tab${type === 'MOVIE' ? ' active' : ''}`}
            onClick={() => setFilter(() => setType('MOVIE'))}
          >
            Movies
          </button>
          <button
            className={`tab${type === 'TV_SERIES' ? ' active' : ''}`}
            onClick={() => setFilter(() => setType('TV_SERIES'))}
          >
            Series
          </button>
        </div>

        <div className="search">
          <Search size={16} />
          <input
            className="input"
            placeholder="Search Khmer or English titles…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setOffset(0);
            }}
          />
        </div>

        <input
          className="input"
          style={{ width: 110 }}
          placeholder="Year"
          value={year}
          onChange={(e) => setFilter(() => setYear(e.target.value.replace(/\D/g, '')))}
        />

        {genres.length > 0 ? (
          <select
            className="select"
            style={{ width: 170 }}
            value={genre}
            onChange={(e) => setFilter(() => setGenre(e.target.value))}
          >
            <option value="">All genres</option>
            {genres.map((g) => (
              <option key={g.id} value={g.slug}>
                {g.name}
              </option>
            ))}
          </select>
        ) : null}
      </div>

      {loading ? (
        <LoadingState label="Loading catalog…" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => setReloadKey((k) => k + 1)} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Clapperboard size={22} />}
          title="No matching titles"
          message="Try clearing your search filter."
        />
      ) : (
        <>
          <div className="media-grid">
            {items.map((item) => {
              const isMovie = item.content_type !== 'TV_SERIES';
              return (
                <div
                  key={item.id}
                  className="poster-card"
                  onClick={() => navigate(`/media/${item.id}`)}
                >
                  <span className="poster-card__type">
                    {item.has_local_file ? (
                      <span className="badge badge--green">Instant</span>
                    ) : isMovie ? (
                      <span className="badge badge--blue">Stream</span>
                    ) : (
                      <span className="badge badge--gray">Series</span>
                    )}
                  </span>
                  <Poster item={item} />
                  <div className="poster-card__body">
                    <div className="poster-card__title">{displayTitle(item)}</div>
                    <div className="poster-card__meta" style={{ marginBottom: isMovie ? 8 : 0 }}>
                      {item.year ? <span>{item.year}</span> : null}
                      {item.imdb_rating != null ? (
                        <span className="rating">
                          <Star fill="currentColor" />
                          {item.imdb_rating.toFixed(1)}
                        </span>
                      ) : null}
                    </div>
                    {isMovie ? (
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
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="flex flex--between mt">
            <span className="muted">
              {total} item{total === 1 ? '' : 's'}
              {totalPages > 1 ? ` · page ${currentPage + 1} of ${totalPages}` : ''}
            </span>
            <div className="flex gap-sm">
              <button
                className="btn btn--sm"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
              >
                Previous
              </button>
              <button
                className="btn btn--sm"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

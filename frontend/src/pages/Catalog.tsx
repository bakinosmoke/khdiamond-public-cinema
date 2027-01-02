import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Clapperboard, RotateCcw, Search, SlidersHorizontal, X } from 'lucide-react';
import { fetchCatalog, fetchGenres } from '../api';
import MediaCard from '../components/MediaCard';
import { EmptyState, ErrorState, LoadingState } from '../components/ui';
import { useCinemaPrefs } from '../i18n';
import type { CatalogResponse, Genre } from '../types';

const PAGE_SIZE = 24;
const YEAR_PRESETS = [
  '2026',
  '2025',
  '2024',
  '2023',
  '2022',
  '2021',
  '2020',
  '2019',
  '2018',
  '2017',
  '2016',
  '2015',
];

type TabKind = 'ALL' | 'MOVIE' | 'TV_SERIES' | 'LOCAL';

function parseTab(params: URLSearchParams): TabKind {
  if (params.get('local') === '1') return 'LOCAL';
  const rawType = (params.get('type') ?? '').trim().toUpperCase();
  if (rawType === 'TV_SERIES' || rawType === 'SERIES' || rawType === 'TVSHOWS') {
    return 'TV_SERIES';
  }
  if (rawType === 'MOVIE' || rawType === 'MOVIES') {
    return 'MOVIE';
  }
  return 'ALL';
}

export default function Catalog() {
  const [urlParams, setUrlParams] = useSearchParams();
  const { t } = useCinemaPrefs();

  const tab = parseTab(urlParams);
  const urlQ = urlParams.get('q') ?? '';
  const genre = urlParams.get('genre') ?? '';
  const provider = urlParams.get('provider') ?? '';
  const year = urlParams.get('year') ?? '';
  const minRating = urlParams.get('rating') ?? '';
  const sort = urlParams.get('sort') || 'latest';
  const rawPage = Number.parseInt(urlParams.get('page') ?? '1', 10);
  const currentPage = Number.isFinite(rawPage) && rawPage > 1 ? rawPage : 1;
  const offset = (currentPage - 1) * PAGE_SIZE;

  const [queryInput, setQueryInput] = useState(urlQ);
  const [genres, setGenres] = useState<Genre[]>([]);
  const [genresLoadedKey, setGenresLoadedKey] = useState('');
  const [reloadKey, setReloadKey] = useState(0);

  const [data, setData] = useState<CatalogResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Sync controlled search input when user navigates via header search or Clear All
  useEffect(() => {
    setQueryInput(urlQ);
  }, [urlQ]);

  const updateParams = useCallback(
    (patch: Record<string, string | null>, replace = false) => {
      const next = new URLSearchParams(urlParams);
      for (const [key, val] of Object.entries(patch)) {
        if (val === null || val === '') {
          next.delete(key);
        } else {
          next.set(key, val);
        }
      }
      if (!('page' in patch)) {
        next.delete('page');
      }
      setUrlParams(next, { replace });
    },
    [urlParams, setUrlParams],
  );

  // Debounce typed search query into URL parameter `q`
  useEffect(() => {
    const trimmed = queryInput.trim();
    if (trimmed === urlQ.trim()) return;
    const timer = window.setTimeout(() => {
      updateParams({ q: trimmed || null }, true);
    }, 260);
    return () => window.clearTimeout(timer);
  }, [queryInput, urlQ, updateParams]);

  function selectTab(nextTab: TabKind) {
    if (nextTab === 'LOCAL') {
      updateParams({ local: '1', type: null });
    } else if (nextTab === 'MOVIE' || nextTab === 'TV_SERIES') {
      updateParams({ type: nextTab, local: null });
    } else {
      updateParams({ type: null, local: null });
    }
  }

  // Load only non-empty genres matching the active content type & platform
  const genreScopeKey = `${tab}|${provider}`;
  useEffect(() => {
    let active = true;
    fetchGenres({
      type: tab === 'MOVIE' || tab === 'TV_SERIES' ? tab : undefined,
      provider: provider || undefined,
      local_only: tab === 'LOCAL' ? true : undefined,
      active_only: true,
    })
      .then((res) => {
        if (!active) return;
        const nextGenres = res.genres ?? [];
        setGenres(nextGenres);
        setGenresLoadedKey(genreScopeKey);
      })
      .catch(() => {
        if (!active) return;
        setGenres([]);
        setGenresLoadedKey(genreScopeKey);
      });
    return () => {
      active = false;
    };
  }, [tab, provider, genreScopeKey]);

  // If the user switches Movies <-> Series or Platform and the active genre doesn't exist in that scope,
  // auto-clear the incompatible genre so they aren't stranded on an empty result grid.
  const effectiveGenre = useMemo(() => {
    if (!genre) return '';
    if (genresLoadedKey !== genreScopeKey) return genre;
    const exists = genres.some(
      (g) => g.slug === genre || g.name.toLowerCase() === genre.toLowerCase(),
    );
    return exists ? genre : '';
  }, [genre, genres, genresLoadedKey, genreScopeKey]);

  useEffect(() => {
    if (genre && genresLoadedKey === genreScopeKey && !effectiveGenre) {
      updateParams({ genre: null }, true);
    }
  }, [genre, genresLoadedKey, genreScopeKey, effectiveGenre, updateParams]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);

    fetchCatalog({
      type: tab === 'MOVIE' || tab === 'TV_SERIES' ? tab : undefined,
      local_only: tab === 'LOCAL' ? true : undefined,
      query: urlQ.trim() || undefined,
      year: year || undefined,
      genre: effectiveGenre || undefined,
      provider: provider || undefined,
      min_rating: minRating || undefined,
      sort,
      limit: PAGE_SIZE,
      offset,
    })
      .then((res) => {
        if (active) setData(res);
      })
      .catch(() => {
        if (active) setError('Unable to load titles right now.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [
    tab,
    urlQ,
    year,
    effectiveGenre,
    provider,
    minRating,
    sort,
    offset,
    reloadKey,
  ]);

  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const items = useMemo(() => data?.items ?? [], [data]);
  const hasFilters = Boolean(
    tab !== 'ALL' ||
      queryInput.trim() ||
      effectiveGenre ||
      provider ||
      year ||
      minRating ||
      sort !== 'latest',
  );

  function resetAllFilters() {
    setQueryInput('');
    setUrlParams({});
  }

  function goToPage(pageNum: number) {
    const clamped = Math.max(1, Math.min(totalPages, pageNum));
    updateParams({ page: clamped > 1 ? String(clamped) : null });
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  return (
    <div className="page">
      <div className="catalog-head glass-panel">
        <div className="catalog-head__top">
          <div className="glass-seg" role="tablist" aria-label="Content type">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'ALL'}
              className={`glass-seg__btn${tab === 'ALL' ? ' is-active' : ''}`}
              onClick={() => selectTab('ALL')}
            >
              {t('allCinema')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'MOVIE'}
              className={`glass-seg__btn${tab === 'MOVIE' ? ' is-active' : ''}`}
              onClick={() => selectTab('MOVIE')}
            >
              {t('movies')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'TV_SERIES'}
              className={`glass-seg__btn${tab === 'TV_SERIES' ? ' is-active' : ''}`}
              onClick={() => selectTab('TV_SERIES')}
            >
              {t('series')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'LOCAL'}
              className={`glass-seg__btn${tab === 'LOCAL' ? ' is-active' : ''}`}
              onClick={() => selectTab('LOCAL')}
            >
              {t('instantHd')}
            </button>
          </div>

          <div className="catalog-head__search">
            <Search size={15} className="catalog-head__search-icon" />
            <input
              type="search"
              className="input input--glass"
              placeholder={t('searchPlaceholder')}
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
            />
            {queryInput ? (
              <button
                type="button"
                className="catalog-head__clear"
                onClick={() => {
                  setQueryInput('');
                  updateParams({ q: null });
                }}
                aria-label="Clear search"
              >
                <X size={14} />
              </button>
            ) : null}
          </div>
        </div>

        {/* Rich Filters Row (Platform, Sort, Min Rating, Year, Genre, Reset) */}
        <div className="catalog-filters">
          <div className="catalog-filters__icon" aria-hidden="true">
            <SlidersHorizontal size={14} />
          </div>

          <select
            className="select select--glass"
            value={provider}
            onChange={(e) => updateParams({ provider: e.target.value || null })}
            aria-label="Platform"
          >
            <option value="">All Platforms</option>
            <option value="khdiamond">KhDiamond</option>
            <option value="sabayflix">SabayFlix</option>
          </select>

          <select
            className="select select--glass"
            value={sort}
            onChange={(e) =>
              updateParams({
                sort: e.target.value === 'latest' ? null : e.target.value,
              })
            }
            aria-label="Sort by"
          >
            <option value="latest">{t('sortLatest')}</option>
            <option value="rating">{t('sortRating')}</option>
            <option value="year">{t('sortYear')}</option>
            <option value="title">{t('sortTitle')}</option>
          </select>

          <select
            className="select select--glass"
            value={minRating}
            onChange={(e) => updateParams({ rating: e.target.value || null })}
            aria-label="Minimum rating"
          >
            <option value="">{t('allRatings')}</option>
            <option value="8">★ 8.0+</option>
            <option value="7">★ 7.0+</option>
            <option value="6">★ 6.0+</option>
            <option value="5">★ 5.0+</option>
          </select>

          <select
            className="select select--glass"
            value={year}
            onChange={(e) => updateParams({ year: e.target.value || null })}
            aria-label="Release year"
          >
            <option value="">{t('yearFilter')}: All</option>
            {YEAR_PRESETS.map((yr) => (
              <option key={yr} value={yr}>
                {yr}
              </option>
            ))}
          </select>

          {genres.length > 0 ? (
            <select
              className="select select--glass"
              value={effectiveGenre}
              onChange={(e) => updateParams({ genre: e.target.value || null })}
              aria-label="Genre"
            >
              <option value="">{t('allGenres')}</option>
              {genres.map((g) => (
                <option key={g.id} value={g.slug}>
                  {g.name}
                  {g.count != null ? ` (${g.count})` : ''}
                </option>
              ))}
            </select>
          ) : null}

          {hasFilters ? (
            <button
              type="button"
              className="btn btn--glass btn--sm"
              onClick={resetAllFilters}
            >
              <RotateCcw size={13} /> {t('clearFilters')}
            </button>
          ) : null}
        </div>

        {/* Horizontal Quick Genre Pill Strip */}
        {genres.length > 0 ? (
          <div className="genre-strip" role="list" aria-label="Quick genres">
            <button
              type="button"
              className={`genre-pill${effectiveGenre === '' ? ' is-active' : ''}`}
              onClick={() => updateParams({ genre: null })}
            >
              {t('allGenres')}
            </button>
            {genres.map((g) => (
              <button
                key={g.id}
                type="button"
                className={`genre-pill${effectiveGenre === g.slug ? ' is-active' : ''}`}
                onClick={() =>
                  updateParams({ genre: g.slug === effectiveGenre ? null : g.slug })
                }
              >
                <span>{g.name}</span>
                {g.count != null ? (
                  <span className="genre-pill__cnt">{g.count}</span>
                ) : null}
              </button>
            ))}
          </div>
        ) : null}
      </div>

      {loading ? (
        <LoadingState label="Exploring catalog…" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => setReloadKey((k) => k + 1)} />
      ) : items.length === 0 ? (
        <div className="glass-panel">
          <EmptyState
            icon={<Clapperboard size={22} />}
            title={t('noResults')}
            message="Try clearing one of the active filters or searching a different keyword."
            action={
              hasFilters ? (
                <button
                  type="button"
                  className="btn btn--primary btn--sm"
                  onClick={resetAllFilters}
                >
                  <RotateCcw size={13} /> {t('clearFilters')}
                </button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <>
          <div className="catalog-summary">
            <span>
              <strong>{total}</strong> titles available
            </span>
            {totalPages > 1 ? (
              <span>
                Page {currentPage} of {totalPages}
              </span>
            ) : null}
          </div>

          <div className="media-grid">
            {items.map((item) => (
              <MediaCard key={item.id} item={item} eager />
            ))}
          </div>

          {totalPages > 1 ? (
            <div className="glass-pagination">
              <button
                type="button"
                className="btn btn--glass btn--sm"
                disabled={currentPage <= 1}
                onClick={() => goToPage(currentPage - 1)}
              >
                Previous
              </button>

              <div className="glass-pagination__pages">
                {Array.from({ length: Math.min(5, totalPages) }, (_, idx) => {
                  const startPage = Math.max(
                    1,
                    Math.min(currentPage - 2, totalPages - 4),
                  );
                  const pageNum = startPage + idx;
                  if (pageNum > totalPages) return null;
                  return (
                    <button
                      key={pageNum}
                      type="button"
                      className={`glass-page-num${pageNum === currentPage ? ' is-active' : ''}`}
                      onClick={() => goToPage(pageNum)}
                    >
                      {pageNum}
                    </button>
                  );
                })}
              </div>

              <button
                type="button"
                className="btn btn--glass btn--sm"
                disabled={currentPage >= totalPages}
                onClick={() => goToPage(currentPage + 1)}
              >
                Next
              </button>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

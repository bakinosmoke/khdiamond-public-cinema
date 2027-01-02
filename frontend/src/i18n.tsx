import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import {
  type CinemaLang,
  type CinemaTheme,
  WATCHLIST_CHANGE_EVENT,
  getSavedLang,
  getSavedTheme,
  getWatchlistIds,
  saveLang,
  saveTheme,
  toggleWatchlistId,
} from './settings';

const DICT = {
  en: {
    home: 'Home',
    movies: 'Movies',
    series: 'Series',
    myList: 'My List',
    downloads: 'Downloads',
    explore: 'Explore',
    searchPlaceholder: 'Search movies & series…',
    watchNow: 'Watch Free',
    watch: 'Watch',
    download: 'Download',
    instantHd: 'Instant HD',
    ultraHd: '4K / HD',
    freeCinema: 'Free Cinema · No Ads',
    addToList: 'My List',
    inMyList: 'Saved',
    details: 'Details',
    continueWatching: 'Continue Watching',
    topTrending: 'Top 10 Today',
    instantDownloads: 'Instant Zero-Wait Movies',
    latestMovies: 'Featured Movies',
    popularSeries: 'TV Series & Dramas',
    seeAll: 'See all',
    allCinema: 'All Cinema',
    khmerDub: 'Khmer Cinema',
    topRated: 'Top Rated',
    instantReady: 'Instant Offline',
    sortLatest: 'Latest Added',
    sortRating: 'Highest Rated',
    sortYear: 'Newest Year',
    sortTitle: 'Title A–Z',
    allGenres: 'All Genres',
    allRatings: 'Any Rating',
    yearFilter: 'Year',
    clearFilters: 'Reset',
    noResults: 'No matching titles found',
    emptyWatchlist: 'Your personal watchlist is empty',
    emptyWatchlistSub: 'Tap the bookmark icon on any movie or series to save it here on your device.',
    emptyDownloads: 'No instant downloads cached yet',
    emptyDownloadsSub: 'Open any movie and tap Download to save an MP4 copy for instant offline viewing.',
    relatedTitles: 'More Like This',
    episodes: 'Episodes',
    credits: 'Cast & Crew',
    director: 'Director',
    cast: 'Cast',
    resumeFrom: 'Resume from',
    startOver: 'Start over',
  },
  km: {
    home: 'ទំព័រដើម',
    movies: 'ភាពយន្ត',
    series: 'រឿងភាគ',
    myList: 'បញ្ជីខ្ញុំ',
    downloads: 'ទាញយក',
    explore: 'ស្វែងរក',
    searchPlaceholder: 'ស្វែងរកភាពយន្តខ្មែរ ឬអង់គ្លេស…',
    watchNow: 'ទស្សនាដោយសេរី',
    watch: 'ទស្សនា',
    download: 'ទាញយក',
    instantHd: 'មើលភ្លាម HD',
    ultraHd: '4K / HD',
    freeCinema: 'ទស្សនាឥតគិតថ្លៃ · គ្មានពាណិជ្ជកម្ម',
    addToList: 'រក្សាទុក',
    inMyList: 'បានរក្សាទុក',
    details: 'ព័ត៌មានលម្អិត',
    continueWatching: 'បន្តទស្សនា',
    topTrending: 'ពេញនិយមទាំង ១០ ថ្ងៃនេះ',
    instantDownloads: 'ភាពយន្តទាញយកភ្លាមៗ (MP4)',
    latestMovies: 'ភាពយន្តពិសេសៗ',
    popularSeries: 'រឿងភាគពេញនិយម',
    seeAll: 'មើលទាំងអស់',
    allCinema: 'ទាំងអស់',
    khmerDub: 'ភាពយន្តខ្មែរ',
    topRated: 'ពិន្ទុខ្ពស់',
    instantReady: 'មើលភ្លាមៗ',
    sortLatest: 'ទើបបញ្ចូលថ្មី',
    sortRating: 'ពិន្ទុខ្ពស់បំផុត',
    sortYear: 'ឆ្នាំចេញផ្សាយ',
    sortTitle: 'ចំណងជើង A–Z',
    allGenres: 'គ្រប់ប្រភេទ',
    allRatings: 'គ្រប់ពិន្ទុ',
    yearFilter: 'ឆ្នាំ',
    clearFilters: 'សម្អាត',
    noResults: 'រកមិនឃើញភាពយន្តនេះទេ',
    emptyWatchlist: 'មិនទាន់មានភាពយន្តក្នុងបញ្ជីខ្ញុំទេ',
    emptyWatchlistSub: 'ចុចរូបសញ្ញារក្សាទុកលើភាពយន្តណាមួយ ដើម្បីរក្សាទុកមើលពេលក្រោយ។',
    emptyDownloads: 'មិនទាន់មានឯកសារទាញយកភ្លាមៗទេ',
    emptyDownloadsSub: 'ចូលទៅកាន់ភាពយន្តណាមួយ រួចចុច ទាញយក ដើម្បីរក្សាទុកជា MP4។',
    relatedTitles: 'ភាពយន្តស្រដៀងគ្នា',
    episodes: 'ភាគទាំងអស់',
    credits: 'តួសម្តែង និងអ្នកដឹកនាំ',
    director: 'អ្នកដឹកនាំ',
    cast: 'តួសម្តែង',
    resumeFrom: 'បន្តពីនាទី',
    startOver: 'មើលពីដើម',
  },
} as const;

export type TranslationKey = keyof typeof DICT.en;

interface CinemaPrefsValue {
  lang: CinemaLang;
  setLang: (lang: CinemaLang) => void;
  theme: CinemaTheme;
  setTheme: (theme: CinemaTheme) => void;
  t: (key: TranslationKey) => string;
  watchlistIds: string[];
  isSaved: (mediaId: string) => boolean;
  toggleSaved: (mediaId: string) => void;
}

const CinemaPrefsContext = createContext<CinemaPrefsValue | null>(null);

export function CinemaPrefsProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<CinemaLang>(() => getSavedLang());
  const [theme, setThemeState] = useState<CinemaTheme>(() => getSavedTheme());
  const [watchlistIds, setWatchlistIds] = useState<string[]>(() => getWatchlistIds());

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    document.documentElement.setAttribute('lang', lang);
  }, [theme, lang]);

  useEffect(() => {
    const sync = () => setWatchlistIds(getWatchlistIds());
    window.addEventListener(WATCHLIST_CHANGE_EVENT, sync);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener(WATCHLIST_CHANGE_EVENT, sync);
      window.removeEventListener('storage', sync);
    };
  }, []);

  const setLang = useCallback((next: CinemaLang) => {
    setLangState(next);
    saveLang(next);
  }, []);

  const setTheme = useCallback((next: CinemaTheme) => {
    setThemeState(next);
    saveTheme(next);
  }, []);

  const toggleSaved = useCallback((mediaId: string) => {
    const next = toggleWatchlistId(mediaId);
    setWatchlistIds(next);
  }, []);

  const savedSet = useMemo(() => new Set(watchlistIds), [watchlistIds]);
  const isSaved = useCallback((mediaId: string) => savedSet.has(mediaId), [savedSet]);
  const t = useCallback((key: TranslationKey) => DICT[lang][key], [lang]);

  const value = useMemo<CinemaPrefsValue>(
    () => ({
      lang,
      setLang,
      theme,
      setTheme,
      t,
      watchlistIds,
      isSaved,
      toggleSaved,
    }),
    [lang, setLang, theme, setTheme, t, watchlistIds, isSaved, toggleSaved],
  );

  return (
    <CinemaPrefsContext.Provider value={value}>{children}</CinemaPrefsContext.Provider>
  );
}

export function useCinemaPrefs(): CinemaPrefsValue {
  const ctx = useContext(CinemaPrefsContext);
  if (!ctx) {
    throw new Error('useCinemaPrefs must be used inside CinemaPrefsProvider');
  }
  return ctx;
}

import { useEffect, useRef, useState } from 'react';
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
} from 'react-router-dom';
import {
  Bookmark,
  Compass,
  Download,
  Film,
  Gem,
  Home,
  Search,
  Tv,
  X,
} from 'lucide-react';
import { useCinemaPrefs } from '../i18n';
import type { CinemaTheme } from '../settings';

const THEMES: { id: CinemaTheme; label: string }[] = [
  { id: 'gold', label: 'Cinema Gold' },
  { id: 'crimson', label: 'Crimson Noir' },
  { id: 'sapphire', label: 'iOS Sapphire' },
];

export default function Layout() {
  const navigate = useNavigate();
  const location = useLocation();
  const { lang, setLang, theme, setTheme, t, watchlistIds } = useCinemaPrefs();

  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  const isWatchPage = location.pathname.startsWith('/watch/');
  const navSearch = new URLSearchParams(location.search);
  const navCatType = (navSearch.get('type') ?? '').toUpperCase();
  const navIsLocal = navSearch.get('local') === '1';
  const isCatalogRoute = location.pathname === '/catalog';

  useEffect(() => {
    if (searchOpen) {
      searchInputRef.current?.focus();
    }
  }, [searchOpen]);

  // Global "/" or Cmd+K shortcut to focus cinema search
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchOpen(true);
      }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  function handleSearchSubmit(e: React.FormEvent) {
    e.preventDefault();
    const cleaned = searchQuery.trim();
    setSearchOpen(false);
    navigate(cleaned ? `/catalog?q=${encodeURIComponent(cleaned)}` : '/catalog');
  }

  return (
    <div className={`cinema-shell${isWatchPage ? ' cinema-shell--watch' : ''}`}>
      {/* Floating iOS 27 Liquid Glass Top Bar */}
      <header className="glass-topbar">
        <div className="glass-topbar__inner">
          <Link to="/" className="glass-brand" aria-label="KhDiamond Home">
            <span className="glass-brand__gem">
              <Gem size={17} />
            </span>
            <span className="glass-brand__text">
              <span className="glass-brand__name">KhDiamond</span>
              <span className="glass-brand__tag">4K Cinema</span>
            </span>
          </Link>

          {/* Desktop Center Glass Pill Nav */}
          <nav className="glass-nav-pills" aria-label="Primary navigation">
            <NavLink
              to="/"
              end
              className={({ isActive }) => `glass-nav-link${isActive ? ' is-active' : ''}`}
            >
              <Home size={15} />
              <span>{t('home')}</span>
            </NavLink>
            <NavLink
              to="/catalog"
              className={() =>
                `glass-nav-link${
                  isCatalogRoute && !navCatType && !navIsLocal ? ' is-active' : ''
                }`
              }
            >
              <Compass size={15} />
              <span>{t('explore')}</span>
            </NavLink>
            <NavLink
              to="/catalog?type=MOVIE"
              className={() =>
                `glass-nav-link${
                  isCatalogRoute && navCatType === 'MOVIE' && !navIsLocal ? ' is-active' : ''
                }`
              }
            >
              <Film size={15} />
              <span>{t('movies')}</span>
            </NavLink>
            <NavLink
              to="/catalog?type=TV_SERIES"
              className={() =>
                `glass-nav-link${
                  isCatalogRoute && navCatType === 'TV_SERIES' && !navIsLocal
                    ? ' is-active'
                    : ''
                }`
              }
            >
              <Tv size={15} />
              <span>{t('series')}</span>
            </NavLink>
            <NavLink
              to="/watchlist"
              className={({ isActive }) => `glass-nav-link${isActive ? ' is-active' : ''}`}
            >
              <Bookmark size={15} />
              <span>{t('myList')}</span>
              {watchlistIds.length > 0 ? (
                <span className="glass-nav-count">{watchlistIds.length}</span>
              ) : null}
            </NavLink>
            <NavLink
              to="/library"
              className={({ isActive }) => `glass-nav-link${isActive ? ' is-active' : ''}`}
            >
              <Download size={15} />
              <span>{t('downloads')}</span>
            </NavLink>
          </nav>

          {/* Right Quick Actions: Glass Search + Theme Dots + Khmer/EN Toggle */}
          <div className="glass-topbar__actions">
            <form
              onSubmit={handleSearchSubmit}
              className={`glass-search${searchOpen ? ' is-open' : ''}`}
            >
              <Search size={15} className="glass-search__icon" />
              <input
                ref={searchInputRef}
                type="search"
                className="glass-search__input"
                placeholder={t('searchPlaceholder')}
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                aria-label="Search movies and series"
              />
              {searchQuery ? (
                <button
                  type="button"
                  className="glass-search__clear"
                  onClick={() => setSearchQuery('')}
                  aria-label="Clear search"
                >
                  <X size={13} />
                </button>
              ) : null}
            </form>

            <button
              type="button"
              className="glass-icon-pill glass-mobile-search-btn"
              onClick={() => setSearchOpen((v) => !v)}
              aria-label="Toggle search"
            >
              {searchOpen ? <X size={16} /> : <Search size={16} />}
            </button>

            {/* Theme Accent Dots */}
            <div className="glass-theme-dots" role="group" aria-label="Accent color">
              {THEMES.map((th) => (
                <button
                  key={th.id}
                  type="button"
                  className={`glass-theme-dot glass-theme-dot--${th.id}${
                    theme === th.id ? ' is-active' : ''
                  }`}
                  onClick={() => setTheme(th.id)}
                  title={th.label}
                  aria-label={th.label}
                />
              ))}
            </div>

            {/* Bilingual Khmer / EN Switcher */}
            <button
              type="button"
              className="glass-lang-pill"
              onClick={() => setLang(lang === 'en' ? 'km' : 'en')}
              title="Switch language (Khmer / English)"
            >
              {lang === 'en' ? 'ខ្មែរ' : 'EN'}
            </button>
          </div>
        </div>

        {/* Mobile Expandable Glass Search Drawer */}
        {searchOpen ? (
          <form onSubmit={handleSearchSubmit} className="glass-mobile-search-bar">
            <Search size={16} />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder={t('searchPlaceholder')}
              autoFocus
            />
            <button type="submit" className="btn btn--primary btn--sm">
              Go
            </button>
          </form>
        ) : null}
      </header>

      <main className="cinema-main">
        <Outlet />
      </main>

      {/* Subtle Anonymous Public Footer */}
      <footer className="cinema-footer">
        <div className="cinema-footer__inner">
          <div className="cinema-footer__brand">
            <Gem size={15} />
            <span>KhDiamond Cinema</span>
          </div>
          <p className="cinema-footer__copy">
            Free Khmer &amp; International Movies · Instant 4K/HD Streaming &amp; Direct MP4 Downloads
          </p>
        </div>
      </footer>

      {/* Mobile Floating iOS 27 Liquid Glass Bottom Tab Dock */}
      <nav className="glass-bottom-dock" aria-label="Bottom navigation">
        <NavLink
          to="/"
          end
          className={({ isActive }) => `glass-dock-item${isActive ? ' is-active' : ''}`}
        >
          <Home size={19} />
          <span>{t('home')}</span>
        </NavLink>
        <NavLink
          to="/catalog"
          className={() =>
            `glass-dock-item${
              isCatalogRoute && navCatType !== 'TV_SERIES' ? ' is-active' : ''
            }`
          }
        >
          <Compass size={19} />
          <span>{t('explore')}</span>
        </NavLink>
        <NavLink
          to="/catalog?type=TV_SERIES"
          className={() =>
            `glass-dock-item${
              isCatalogRoute && navCatType === 'TV_SERIES' ? ' is-active' : ''
            }`
          }
        >
          <Tv size={19} />
          <span>{t('series')}</span>
        </NavLink>
        <NavLink
          to="/watchlist"
          className={({ isActive }) => `glass-dock-item${isActive ? ' is-active' : ''}`}
        >
          <Bookmark size={19} />
          <span>{t('myList')}</span>
          {watchlistIds.length > 0 ? (
            <span className="glass-dock-badge">{watchlistIds.length}</span>
          ) : null}
        </NavLink>
        <NavLink
          to="/library"
          className={({ isActive }) => `glass-dock-item${isActive ? ' is-active' : ''}`}
        >
          <Download size={19} />
          <span>{t('downloads')}</span>
        </NavLink>
      </nav>
    </div>
  );
}

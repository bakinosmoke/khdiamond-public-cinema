import { Suspense, lazy } from 'react';
import { Link, Route, Routes } from 'react-router-dom';
import Layout from './components/Layout';
import { LoadingState } from './components/ui';
import { CinemaPrefsProvider } from './i18n';
import Catalog from './pages/Catalog';
import Library from './pages/Library';
import MediaDetail from './pages/MediaDetail';
import Overview from './pages/Overview';
import Watchlist from './pages/Watchlist';

// Lazy-load the heavy hls.js Watch player and hidden Admin portal so Home & Catalog paint ~4x faster on mobile
const Watch = lazy(() => import('./pages/Watch'));
const AdminPortal = lazy(() => import('./pages/AdminPortal'));

function NotFound() {
  return (
    <div className="page">
      <div className="glass-panel empty-state">
        <h2>Page not found</h2>
        <p>The page you requested does not exist.</p>
        <Link to="/" className="btn btn--primary">
          Back to Cinema Home
        </Link>
      </div>
    </div>
  );
}

export default function App() {
  return (
    <CinemaPrefsProvider>
      <Suspense fallback={<LoadingState label="Loading cinema…" />}>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Overview />} />
            <Route path="catalog" element={<Catalog />} />
            <Route path="watchlist" element={<Watchlist />} />
            <Route path="library" element={<Library />} />
            <Route path="media/:id" element={<MediaDetail />} />
            <Route path="watch/:id" element={<Watch />} />
            <Route path="admin" element={<AdminPortal />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
      </Suspense>
    </CinemaPrefsProvider>
  );
}

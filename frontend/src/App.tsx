import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Route, Routes } from 'react-router-dom';
import { AUTH_ERROR_EVENT, fetchAdminStatus } from './api';
import { AdminGate, AdminUnlockModal } from './components/AdminGuard';
import Layout from './components/Layout';
import { AppActionsContext } from './context';
import Accounts from './pages/Accounts';
import Catalog from './pages/Catalog';
import Diagnostics from './pages/Diagnostics';
import Library from './pages/Library';
import MediaDetail from './pages/MediaDetail';
import Overview from './pages/Overview';
import Planner from './pages/Planner';
import Queue from './pages/Queue';
import Settings from './pages/Settings';
import Watch from './pages/Watch';
import { clearAdminSession, clearToken, hasToken } from './settings';

function NotFound() {
  return (
    <div className="page">
      <div className="empty-state">
        <h2>Page not found</h2>
        <p>The route you requested does not exist.</p>
      </div>
    </div>
  );
}

export default function App() {
  const [isAdmin, setIsAdmin] = useState<boolean>(hasToken());
  const [sharedAccountsEnabled, setSharedAccountsEnabled] = useState<number>(0);
  const [sharedAccountsValid, setSharedAccountsValid] = useState<number>(0);
  const [unlockModalOpen, setUnlockModalOpen] = useState<boolean>(false);
  const pendingCallbackRef = useRef<(() => void) | undefined>(undefined);

  const refreshAdminStatus = useCallback(() => {
    fetchAdminStatus()
      .then((st) => {
        setIsAdmin(Boolean(st.unlocked));
        setSharedAccountsEnabled(st.shared_accounts_enabled ?? 0);
        setSharedAccountsValid(st.shared_accounts_valid ?? 0);
      })
      .catch(() => {
        setIsAdmin(hasToken());
      });
  }, []);

  useEffect(() => {
    refreshAdminStatus();
  }, [refreshAdminStatus]);

  useEffect(() => {
    const handleAuthError = () => {
      clearAdminSession();
      setIsAdmin(false);
    };
    window.addEventListener(AUTH_ERROR_EVENT, handleAuthError);
    return () => window.removeEventListener(AUTH_ERROR_EVENT, handleAuthError);
  }, []);

  const requestAdminUnlock = useCallback((onUnlocked?: () => void) => {
    pendingCallbackRef.current = onUnlocked;
    setUnlockModalOpen(true);
  }, []);

  const lockAdmin = useCallback(() => {
    clearToken();
    setIsAdmin(false);
    refreshAdminStatus();
  }, [refreshAdminStatus]);

  const actions = useMemo(
    () => ({
      isAdmin,
      sharedAccountsEnabled,
      sharedAccountsValid,
      requestAdminUnlock,
      lockAdmin,
      refreshAdminStatus,
      onDisconnect: () => {
        clearToken();
        setIsAdmin(false);
      },
    }),
    [
      isAdmin,
      sharedAccountsEnabled,
      sharedAccountsValid,
      requestAdminUnlock,
      lockAdmin,
      refreshAdminStatus,
    ],
  );

  return (
    <AppActionsContext.Provider value={actions}>
      <Routes>
        <Route element={<Layout />}>
          {/* Public routes — open to everyone for watching & fast downloading */}
          <Route index element={<Overview />} />
          <Route path="catalog" element={<Catalog />} />
          <Route path="media/:id" element={<MediaDetail />} />
          <Route path="watch/:id" element={<Watch />} />
          <Route path="library" element={<Library />} />

          {/* Admin-protected routes — require password 1122 (or API bearer token) */}
          <Route
            path="accounts"
            element={
              <AdminGate title="Accounts">
                <Accounts />
              </AdminGate>
            }
          />
          <Route
            path="plan"
            element={
              <AdminGate title="Download Planner">
                <Planner />
              </AdminGate>
            }
          />
          <Route
            path="queue"
            element={
              <AdminGate title="Download Queue">
                <Queue />
              </AdminGate>
            }
          />
          <Route
            path="diagnostics"
            element={
              <AdminGate title="Diagnostics">
                <Diagnostics />
              </AdminGate>
            }
          />
          <Route
            path="settings"
            element={
              <AdminGate title="Settings">
                <Settings />
              </AdminGate>
            }
          />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>

      <AdminUnlockModal
        open={unlockModalOpen}
        onClose={() => {
          pendingCallbackRef.current = undefined;
          setUnlockModalOpen(false);
        }}
        onSuccess={() => {
          setUnlockModalOpen(false);
          setIsAdmin(true);
          refreshAdminStatus();
          const cb = pendingCallbackRef.current;
          pendingCallbackRef.current = undefined;
          cb?.();
        }}
      />
    </AppActionsContext.Provider>
  );
}

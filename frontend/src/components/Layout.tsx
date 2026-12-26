import { useState } from 'react';
import { NavLink, Outlet } from 'react-router-dom';
import {
  Activity,
  Compass,
  Gem,
  HardDrive,
  Home,
  ListChecks,
  ListOrdered,
  Lock,
  Menu,
  Settings,
  ShieldCheck,
  Unlock,
  Users,
  X,
} from 'lucide-react';
import { useAppActions } from '../context';

const PUBLIC_NAV = [
  { to: '/', label: 'Home & Watch', icon: Home, end: true },
  { to: '/catalog', label: 'Movies & Series', icon: Compass },
  { to: '/library', label: 'Ready Downloads', icon: HardDrive },
];

const ADMIN_NAV = [
  { to: '/accounts', label: 'Accounts', icon: Users },
  { to: '/plan', label: 'Planner', icon: ListChecks },
  { to: '/queue', label: 'Queue', icon: ListOrdered },
  { to: '/diagnostics', label: 'Diagnostics', icon: Activity },
  { to: '/settings', label: 'Settings', icon: Settings },
];

export default function Layout() {
  const [open, setOpen] = useState(false);
  const {
    isAdmin,
    sharedAccountsEnabled,
    sharedAccountsValid,
    requestAdminUnlock,
    lockAdmin,
  } = useAppActions();
  const close = () => setOpen(false);

  const poolCount = sharedAccountsValid || sharedAccountsEnabled;

  const nav = (
    <>
      <div className="sidebar__brand">
        <div className="brand-mark">
          <Gem size={20} />
        </div>
        <div>
          <div className="brand-name">KhDiamond</div>
          <div className="brand-sub">Public Cinema</div>
        </div>
      </div>

      {poolCount > 0 ? (
        <div
          style={{
            margin: '0 14px 10px',
            padding: '8px 10px',
            borderRadius: 10,
            background: 'var(--green-soft)',
            color: 'var(--green)',
            fontSize: 12,
            fontWeight: 600,
            display: 'flex',
            alignItems: 'center',
            gap: 7,
          }}
        >
          <ShieldCheck size={15} />
          <span>{poolCount} Shared Accounts Active</span>
        </div>
      ) : null}

      <nav className="sidebar__nav">
        <div
          style={{
            fontSize: 11,
            fontWeight: 600,
            textTransform: 'uppercase',
            letterSpacing: '0.5px',
            color: 'var(--text-dim)',
            padding: '6px 12px 4px',
          }}
        >
          Watch &amp; Download
        </div>
        {PUBLIC_NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            onClick={close}
            className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}
          >
            <span className="nav-icon">
              <item.icon size={19} />
            </span>
            {item.label}
          </NavLink>
        ))}

        <div
          style={{
            fontSize: 11,
            fontWeight: 600,
            textTransform: 'uppercase',
            letterSpacing: '0.5px',
            color: 'var(--text-dim)',
            padding: '14px 12px 4px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
          }}
        >
          <span>Admin</span>
          {isAdmin ? <Unlock size={12} /> : <Lock size={12} />}
        </div>
        {ADMIN_NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            onClick={close}
            className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}
          >
            <span className="nav-icon">
              <item.icon size={19} />
            </span>
            <span style={{ flex: 1 }}>{item.label}</span>
            {!isAdmin ? <Lock size={13} style={{ opacity: 0.5 }} /> : null}
          </NavLink>
        ))}
      </nav>

      <div className="sidebar__foot" style={{ justifyContent: 'space-between' }}>
        {isAdmin ? (
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            style={{ width: '100%', justifyContent: 'center' }}
            onClick={lockAdmin}
          >
            <Lock size={14} /> Lock Admin
          </button>
        ) : (
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            style={{ width: '100%', justifyContent: 'center' }}
            onClick={() => requestAdminUnlock()}
          >
            <Unlock size={14} /> Admin Unlock
          </button>
        )}
      </div>
    </>
  );

  return (
    <div className="app-shell">
      <aside className={`sidebar${open ? ' open' : ''}`}>{nav}</aside>
      {open ? (
        <div className="sidebar-overlay" onClick={close} aria-hidden="true" />
      ) : null}

      <div className="main">
        <header className="topbar" style={{ justifyContent: 'space-between' }}>
          <div className="row" style={{ gap: 10, alignItems: 'center' }}>
            <button
              className="btn btn--icon"
              onClick={() => setOpen((v) => !v)}
              aria-label="Toggle navigation"
            >
              {open ? <X size={18} /> : <Menu size={18} />}
            </button>
            <span className="topbar__title">KhDiamond Cinema</span>
          </div>
          {isAdmin ? (
            <button className="btn btn--ghost btn--sm" onClick={lockAdmin}>
              <Lock size={13} /> Lock
            </button>
          ) : (
            <button className="btn btn--ghost btn--sm" onClick={() => requestAdminUnlock()}>
              <Unlock size={13} /> Admin
            </button>
          )}
        </header>
        <div className="content">
          <Outlet />
        </div>
      </div>
    </div>
  );
}

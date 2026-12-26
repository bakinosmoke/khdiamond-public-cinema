import { createContext, useContext } from 'react';

export interface AppActions {
  isAdmin: boolean;
  sharedAccountsEnabled: number;
  sharedAccountsValid: number;
  requestAdminUnlock: (onUnlocked?: () => void) => void;
  lockAdmin: () => void;
  refreshAdminStatus: () => void;
  onDisconnect: () => void;
}

export const AppActionsContext = createContext<AppActions>({
  isAdmin: false,
  sharedAccountsEnabled: 0,
  sharedAccountsValid: 0,
  requestAdminUnlock: () => {},
  lockAdmin: () => {},
  refreshAdminStatus: () => {},
  onDisconnect: () => {},
});

export function useAppActions(): AppActions {
  return useContext(AppActionsContext);
}

/** The site the user is looking at (null = all of their sites), remembered per user. */
import AsyncStorage from '@react-native-async-storage/async-storage';
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react';

import { useMe } from '@/lib/auth';
import type { SiteAccess } from '@/lib/types';

type SiteContextValue = {
  siteId: string | null;
  site: SiteAccess | null;
  sites: SiteAccess[];
  setSiteId: (id: string | null) => void;
};

const SiteContext = createContext<SiteContextValue | null>(null);

export function SiteProvider({ children }: { children: ReactNode }) {
  const me = useMe();
  const storageKey = `itw.site:${me.user.id}`;
  const [siteId, setSiteIdState] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    AsyncStorage.getItem(storageKey)
      .then((stored) => {
        if (!cancelled && stored && me.sites.some((s) => s.id === stored)) setSiteIdState(stored);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [storageKey, me.sites]);

  const setSiteId = useCallback(
    (id: string | null) => {
      setSiteIdState(id);
      void (id ? AsyncStorage.setItem(storageKey, id) : AsyncStorage.removeItem(storageKey)).catch(() => {});
    },
    [storageKey],
  );

  const value = useMemo<SiteContextValue>(() => {
    const site = me.sites.find((s) => s.id === siteId) ?? null;
    return { siteId: site ? siteId : null, site, sites: me.sites, setSiteId };
  }, [me.sites, siteId, setSiteId]);
  return <SiteContext.Provider value={value}>{children}</SiteContext.Provider>;
}

export function useSite(): SiteContextValue {
  const ctx = useContext(SiteContext);
  if (!ctx) throw new Error('useSite must be used inside <SiteProvider>');
  return ctx;
}

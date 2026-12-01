import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

/**
 * Privacy mode.
 *
 * Balances are personal even on a self-hosted app: a shared screen, a demo, a
 * screenshot in a support thread. Every amount is rendered with
 * `data-money` (see `Money` / `StatCard`) and CSS blurs those nodes while
 * `<html data-privacy="on">`. The text stays in the DOM, so screen readers and
 * copy/paste still work and nothing has to re-fetch.
 */

const STORAGE_KEY = "pecunia.privacy";

interface PrivacyState {
  masked: boolean;
  setMasked: (value: boolean) => void;
  toggle: () => void;
}

const PrivacyContext = createContext<PrivacyState | null>(null);

function apply(masked: boolean) {
  document.documentElement.dataset.privacy = masked ? "on" : "off";
}

export function PrivacyProvider({ children }: { children: ReactNode }) {
  const [masked, setMaskedState] = useState<boolean>(() => {
    if (typeof localStorage === "undefined") return false;
    return localStorage.getItem(STORAGE_KEY) === "1";
  });

  useEffect(() => {
    apply(masked);
    localStorage.setItem(STORAGE_KEY, masked ? "1" : "0");
  }, [masked]);

  const setMasked = useCallback((value: boolean) => setMaskedState(value), []);
  const toggle = useCallback(() => setMaskedState((prev) => !prev), []);

  return <PrivacyContext.Provider value={{ masked, setMasked, toggle }}>{children}</PrivacyContext.Provider>;
}

export function usePrivacy(): PrivacyState {
  const ctx = useContext(PrivacyContext);
  if (!ctx) throw new Error("usePrivacy must be used within PrivacyProvider");
  return ctx;
}

import { useCallback, useEffect, useMemo, useState } from "react";

/**
 * PWA plumbing: service-worker lifecycle, install prompt, offline status.
 *
 * The browser-facing pieces are deliberately split from the decision helpers
 * (`isStandalone`, `shouldOfferInstall`, `isIosSafari`) so the rules can be
 * unit-tested without a browser.
 */

export const SW_PATH = "/sw.js";
export const MANIFEST_PATH = "/manifest.webmanifest";
export const STANDALONE_QUERY = "(display-mode: standalone)";
export const INSTALL_DISMISSED_KEY = "pecunia.pwa.install-dismissed";
export const INSTALL_SNOOZE_MS = 30 * 24 * 60 * 60 * 1000;
/** Cache key prefix shared with public/sw.js. */
export const CACHE_PREFIX = "pecunia-";
const API_CACHE_PREFIX = "pecunia-api-";

export type PwaEvent = "install-available" | "installed" | "offline-ready" | "update-ready";

export interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

type Listener = (event: PwaEvent) => void;

const listeners = new Set<Listener>();
let deferredPrompt: BeforeInstallPromptEvent | null = null;
let registration: ServiceWorkerRegistration | null = null;
let updateReady = false;

export function subscribePwa(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function emit(event: PwaEvent) {
  listeners.forEach((listener) => listener(event));
}

/* ------------------------------------------------------------------ helpers */

/** Installed to the home screen / app window, as opposed to a browser tab. */
export function isStandalone(
  matchMediaFn: ((query: string) => { matches: boolean }) | undefined = typeof window === "undefined" ||
  typeof window.matchMedia !== "function"
    ? undefined
    : (query: string) => window.matchMedia(query),
  nav: { standalone?: boolean } | undefined = typeof navigator === "undefined"
    ? undefined
    : (navigator as { standalone?: boolean }),
): boolean {
  if (nav?.standalone === true) return true;
  return Boolean(matchMediaFn?.(STANDALONE_QUERY).matches);
}

/**
 * iOS only installs from Safari's Share sheet — Chrome/Firefox on iOS cannot
 * prompt, so a button there would be a dead end. iPadOS reports itself as a Mac,
 * hence the touch-points check.
 */
export function isIosSafari(
  userAgent = typeof navigator === "undefined" ? "" : navigator.userAgent,
  nav: { platform?: string; maxTouchPoints?: number } = typeof navigator === "undefined" ? {} : navigator,
): boolean {
  const ios =
    /iPad|iPhone|iPod/.test(userAgent) || (nav.platform === "MacIntel" && (nav.maxTouchPoints ?? 0) > 1);
  if (!ios) return false;
  const otherBrowser = /CriOS|FxiOS|EdgiOS|OPiOS|Chrome\/|Firefox\//.test(userAgent);
  return !otherBrowser;
}

export interface InstallOfferInput {
  standalone: boolean;
  canPrompt: boolean;
  ios: boolean;
  dismissedAt: number | null;
  now: number;
}

/**
 * `canPrompt` is false until the browser fires beforeinstallprompt, so the
 * Android/Chrome banner must wait for it. iOS has no such event — instructions
 * are always available — but a previous dismissal still snoozes for 30 days.
 */
export function shouldOfferInstall({
  standalone,
  canPrompt,
  ios,
  dismissedAt,
  now,
}: InstallOfferInput): boolean {
  if (standalone) return false;
  if (!canPrompt && !ios) return false;
  if (dismissedAt && now - dismissedAt < INSTALL_SNOOZE_MS) return false;
  return true;
}

export function readInstallDismissedAt(
  storage: Pick<Storage, "getItem"> | undefined = safeStorage(),
): number | null {
  const raw = storage?.getItem(INSTALL_DISMISSED_KEY);
  if (!raw) return null;
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? value : null;
}

export function dismissInstall(
  storage: Pick<Storage, "setItem"> | undefined = safeStorage(),
  now = Date.now(),
): void {
  storage?.setItem(INSTALL_DISMISSED_KEY, String(now));
}

function safeStorage(): Storage | undefined {
  try {
    return typeof localStorage === "undefined" ? undefined : localStorage;
  } catch {
    return undefined;
  }
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 KB";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/* -------------------------------------------------------------- registration */

function canUseServiceWorker(): boolean {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return false;
  if (!window.isSecureContext) return false;
  // Vite HMR and a cache-first worker fight over the same URLs, so dev stays
  // clean unless explicitly opted in for testing.
  return import.meta.env.PROD || safeStorage()?.getItem("pecunia.pwa.dev") === "1";
}

/**
 * Call once, before the first render, so `beforeinstallprompt` (fired early by
 * Chrome on repeat visits) is never missed.
 */
export function registerPwa(): void {
  if (typeof window === "undefined") return;

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event as BeforeInstallPromptEvent;
    emit("install-available");
  });
  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    updateReady = false;
    emit("installed");
  });

  if (!canUseServiceWorker()) return;

  navigator.serviceWorker
    .register(SW_PATH, { scope: "/" })
    .then((reg) => {
      registration = reg;

      const markInstalled = (worker: ServiceWorker | null) => {
        if (!worker) return;
        worker.addEventListener("statechange", () => {
          if (worker.state !== "installed") return;
          if (navigator.serviceWorker.controller) {
            updateReady = true;
            emit("update-ready");
          } else {
            emit("offline-ready");
          }
        });
      };

      markInstalled(reg.installing);
      reg.addEventListener("updatefound", () => markInstalled(reg.installing));
      if (reg.waiting && navigator.serviceWorker.controller) {
        updateReady = true;
        emit("update-ready");
      }

      // Ask the browser to keep the cache through storage pressure. Best effort.
      void navigator.storage?.persist?.().catch(() => false);

      // One daily-ish check is enough for a household app that is usually open.
      window.setInterval(() => void reg.update().catch(() => undefined), 60 * 60 * 1000);
    })
    .catch(() => undefined);
}

export function applyUpdate(onReload: () => void = () => window.location.reload()): void {
  const waiting = registration?.waiting;
  if (!waiting) {
    onReload();
    return;
  }
  let reloaded = false;
  const reload = () => {
    if (reloaded) return;
    reloaded = true;
    onReload();
  };
  navigator.serviceWorker.addEventListener("controllerchange", reload, { once: true });
  waiting.postMessage({ type: "SKIP_WAITING" });
  // If controllerchange never lands (no controller, e.g. first install), don't
  // leave the user staring at a dead button.
  window.setTimeout(reload, 3000);
}

/* ---------------------------------------------------------------- cache info */

export interface OfflineCacheStats {
  entries: number;
  bytes: number;
}

async function ownCacheNames(): Promise<string[]> {
  if (typeof caches === "undefined") return [];
  const names = await caches.keys();
  return names.filter((name) => name.startsWith(CACHE_PREFIX));
}

/** Cached GET responses only — the shell/asset caches are not user data. */
export async function readOfflineStats(): Promise<OfflineCacheStats> {
  if (typeof caches === "undefined") return { entries: 0, bytes: 0 };
  const names = (await ownCacheNames()).filter((name) => name.startsWith(API_CACHE_PREFIX));
  let entries = 0;
  let bytes = 0;
  for (const name of names) {
    const cache = await caches.open(name);
    for (const request of await cache.keys()) {
      const response = await cache.match(request, { ignoreVary: true });
      if (!response) continue;
      entries += 1;
      const length = Number(response.headers.get("content-length") ?? 0);
      bytes += Number.isFinite(length) && length > 0 ? length : (await response.clone().blob()).size;
    }
  }
  return { entries, bytes };
}

/**
 * Wipes every Pecunia cache. Called on logout and from Settings, because the
 * API cache contains real balances.
 */
export async function clearOfflineCaches(): Promise<number> {
  const names = await ownCacheNames();
  await Promise.all(names.map((name) => caches.delete(name)));
  return names.length;
}

/**
 * Drops cached responses but keeps the app shell, so a sign-in on a shared
 * device never leaves the previous member's balances readable offline.
 */
export async function clearApiCache(): Promise<number> {
  if (typeof caches === "undefined") return 0;
  const names = (await ownCacheNames()).filter((name) => name.startsWith(API_CACHE_PREFIX));
  await Promise.all(names.map((name) => caches.delete(name)));
  return names.length;
}

export async function hasPersistedStorage(): Promise<boolean> {
  try {
    return (await navigator.storage?.persisted?.()) ?? false;
  } catch {
    return false;
  }
}

/* --------------------------------------------------------------------- hooks */

export function useOnlineStatus(): boolean {
  const [online, setOnline] = useState(() => (typeof navigator === "undefined" ? true : navigator.onLine));
  useEffect(() => {
    const goOnline = () => setOnline(true);
    const goOffline = () => setOnline(false);
    window.addEventListener("online", goOnline);
    window.addEventListener("offline", goOffline);
    return () => {
      window.removeEventListener("online", goOnline);
      window.removeEventListener("offline", goOffline);
    };
  }, []);
  return online;
}

export interface InstallPromptState {
  /** A platform install dialog can be triggered right now. */
  canPrompt: boolean;
  /** Banner should be rendered. */
  visible: boolean;
  /** iOS Safari: show Share-sheet instructions instead of a button. */
  ios: boolean;
  installed: boolean;
  prompt: () => Promise<"accepted" | "dismissed" | "unavailable">;
  dismiss: () => void;
}

export function useInstallPrompt(): InstallPromptState {
  const [canPrompt, setCanPrompt] = useState(() => deferredPrompt !== null);
  const [installed, setInstalled] = useState(() => isStandalone());
  const [dismissedAt, setDismissedAt] = useState<number | null>(() => readInstallDismissedAt());
  const ios = useMemo(() => isIosSafari(), []);

  useEffect(
    () =>
      subscribePwa((event) => {
        if (event === "install-available") setCanPrompt(true);
        if (event === "installed") {
          setCanPrompt(false);
          setInstalled(true);
        }
      }),
    [],
  );

  const prompt = useCallback(async () => {
    if (!deferredPrompt) return "unavailable" as const;
    const event = deferredPrompt;
    deferredPrompt = null;
    setCanPrompt(false);
    await event.prompt();
    const choice = await event.userChoice;
    if (choice.outcome === "accepted") setInstalled(true);
    return choice.outcome;
  }, []);

  const dismiss = useCallback(() => {
    const now = Date.now();
    dismissInstall(undefined, now);
    setDismissedAt(now);
  }, []);

  const visible = shouldOfferInstall({ standalone: installed, canPrompt, ios, dismissedAt, now: Date.now() });

  return { canPrompt, visible, ios, installed, prompt, dismiss };
}

/** True once an updated worker is installed and waiting for a reload. */
export function usePwaUpdate(): { ready: boolean; reload: () => void } {
  const [ready, setReady] = useState(updateReady);
  useEffect(() => subscribePwa((event) => event === "update-ready" && setReady(true)), []);
  return { ready, reload: applyUpdate };
}

/** Fires `flag` true after `delayMs`, for "has the user actually engaged?" gates. */
export function useDelayedFlag(delayMs: number): boolean {
  const [flag, setFlag] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setFlag(true), delayMs);
    return () => window.clearTimeout(timer);
  }, [delayMs]);
  return flag;
}

export interface OfflineState extends OfflineCacheStats {
  loading: boolean;
  persisted: boolean;
  refresh: () => void;
  clear: () => Promise<void>;
}

export function useOfflineCache(): OfflineState {
  const [stats, setStats] = useState<OfflineCacheStats>({ entries: 0, bytes: 0 });
  const [persisted, setPersisted] = useState(false);
  const [loading, setLoading] = useState(true);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    void Promise.all([readOfflineStats(), hasPersistedStorage()])
      .then(([next, isPersisted]) => {
        if (cancelled) return;
        setStats(next);
        setPersisted(isPersisted);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [nonce]);

  const refresh = useCallback(() => setNonce((n) => n + 1), []);
  const clear = useCallback(async () => {
    await clearOfflineCaches();
    setStats({ entries: 0, bytes: 0 });
  }, []);

  return { ...stats, loading, persisted, refresh, clear };
}

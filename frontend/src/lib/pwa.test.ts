import { describe, expect, it } from "vitest";
import {
  INSTALL_DISMISSED_KEY,
  INSTALL_SNOOZE_MS,
  dismissInstall,
  formatBytes,
  isIosSafari,
  isStandalone,
  readInstallDismissedAt,
  shouldOfferInstall,
} from "@/lib/pwa";

function fakeStorage(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
  };
}

describe("isStandalone", () => {
  it("detects the display-mode media query", () => {
    expect(isStandalone(() => ({ matches: true }), {})).toBe(true);
    expect(isStandalone(() => ({ matches: false }), {})).toBe(false);
  });

  it("detects iOS navigator.standalone", () => {
    expect(isStandalone(() => ({ matches: false }), { standalone: true })).toBe(true);
  });

  it("does not blow up where matchMedia is missing", () => {
    expect(isStandalone(undefined, {})).toBe(false);
  });
});

describe("isIosSafari", () => {
  const iphoneSafari =
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1";

  it("recognises Safari on iOS", () => {
    expect(isIosSafari(iphoneSafari, { platform: "iPhone", maxTouchPoints: 5 })).toBe(true);
  });

  it("rejects iOS browsers that cannot install", () => {
    expect(isIosSafari(iphoneSafari.replace("Safari/604.1", "CriOS/126.0"), {})).toBe(false);
  });

  it("recognises iPadOS, which reports a Mac platform", () => {
    expect(
      isIosSafari("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", {
        platform: "MacIntel",
        maxTouchPoints: 5,
      }),
    ).toBe(true);
  });

  it("rejects desktop Safari and desktop Chrome", () => {
    expect(
      isIosSafari("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15", {
        platform: "MacIntel",
        maxTouchPoints: 0,
      }),
    ).toBe(false);
    expect(
      isIosSafari("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/126.0 Safari/537.36", {
        platform: "MacIntel",
        maxTouchPoints: 0,
      }),
    ).toBe(false);
  });
});

describe("shouldOfferInstall", () => {
  const base = { standalone: false, canPrompt: true, ios: false, dismissedAt: null, now: 1_700_000_000_000 };

  it("offers when a prompt is available", () => {
    expect(shouldOfferInstall(base)).toBe(true);
  });

  it("stays quiet once installed", () => {
    expect(shouldOfferInstall({ ...base, standalone: true })).toBe(false);
  });

  it("waits for beforeinstallprompt on desktop/Android", () => {
    expect(shouldOfferInstall({ ...base, canPrompt: false })).toBe(false);
  });

  it("still offers on iOS without a prompt event, because instructions work there", () => {
    expect(shouldOfferInstall({ ...base, canPrompt: false, ios: true })).toBe(true);
  });

  it("honours a fresh dismissal", () => {
    expect(shouldOfferInstall({ ...base, dismissedAt: base.now - 1000 })).toBe(false);
  });

  it("forgets a dismissal after the snooze window", () => {
    expect(shouldOfferInstall({ ...base, dismissedAt: base.now - INSTALL_SNOOZE_MS - 1 })).toBe(true);
  });

  it("offers again when the snooze is exactly one tick stale", () => {
    expect(shouldOfferInstall({ ...base, dismissedAt: base.now - INSTALL_SNOOZE_MS })).toBe(true);
  });
});

describe("dismissal storage", () => {
  it("persists a timestamp that round-trips", () => {
    const storage = fakeStorage();
    dismissInstall(storage, 1234);
    expect(storage.getItem(INSTALL_DISMISSED_KEY)).toBe("1234");
    expect(readInstallDismissedAt(storage)).toBe(1234);
  });

  it("treats junk as no dismissal", () => {
    expect(readInstallDismissedAt(fakeStorage({ [INSTALL_DISMISSED_KEY]: "not-a-number" }))).toBeNull();
    expect(readInstallDismissedAt(fakeStorage())).toBeNull();
  });
});

describe("formatBytes", () => {
  it("scales to human units", () => {
    expect(formatBytes(0)).toBe("0 KB");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2 KB");
    expect(formatBytes(3 * 1024 * 1024)).toBe("3.0 MB");
  });
});

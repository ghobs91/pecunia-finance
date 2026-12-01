import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { InstallPrompt } from "@/components/install-prompt";
import { INSTALL_DISMISSED_KEY, registerPwa } from "@/lib/pwa";

/**
 * Mocked layer, deliberately: jsdom never fires beforeinstallprompt, so the
 * event is synthesised. The real browser path is covered by
 * `npm run verify:pwa`, which asserts Chrome's own installability verdict.
 */
function fireInstallPrompt(outcome: "accepted" | "dismissed" = "accepted") {
  const event = new Event("beforeinstallprompt") as Event & {
    prompt: () => Promise<void>;
    userChoice: Promise<{ outcome: string; platform: string }>;
    promptCalls: number;
  };
  event.prompt = vi.fn(async () => undefined);
  event.userChoice = Promise.resolve({ outcome, platform: "web" });
  window.dispatchEvent(event);
  return event;
}

describe("InstallPrompt", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    registerPwa();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("waits for engagement before asking", () => {
    fireInstallPrompt();
    render(<InstallPrompt />);
    expect(screen.queryByText("Install Pecunia")).not.toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(20_000);
    });
    expect(screen.getByText("Install Pecunia")).toBeInTheDocument();
  });

  it("dismissal is remembered so the card stops nagging", () => {
    fireInstallPrompt();
    render(<InstallPrompt />);
    act(() => {
      vi.advanceTimersByTime(20_000);
    });

    fireEvent.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByText("Install Pecunia")).not.toBeInTheDocument();
    expect(Number(localStorage.getItem(INSTALL_DISMISSED_KEY))).toBeGreaterThan(0);
  });
});

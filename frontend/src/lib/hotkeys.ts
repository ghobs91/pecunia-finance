import { useEffect, useRef } from "react";

export interface HotkeyMatch {
  key: string;
  meta?: boolean;
  ctrl?: boolean;
  shift?: boolean;
  alt?: boolean;
}

function isEditable(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

/**
 * Global keyboard shortcut.
 *
 * Modifier combos fire everywhere (⌘K while typing should still open search);
 * bare keys are ignored inside inputs and textareas so typing a payee never
 * triggers navigation. The handler is stored in a ref so re-renders do not
 * re-register the listener on every keystroke.
 */
export function useHotkey(match: HotkeyMatch, handler: (event: KeyboardEvent) => void) {
  const handlerRef = useRef(handler);
  handlerRef.current = handler;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const hasModifier = match.meta || match.ctrl || match.alt;
      if (event.key.toLowerCase() !== match.key.toLowerCase()) return;
      if (match.meta && !(event.metaKey || event.ctrlKey)) return;
      if (match.ctrl && !event.ctrlKey) return;
      if (match.shift !== undefined && event.shiftKey !== match.shift) {
        // Shift is only enforced when explicitly requested.
        if (match.shift) return;
      }
      if (match.alt && !event.altKey) return;
      if (!hasModifier) {
        if (isEditable(event.target)) return;
        if (event.metaKey || event.ctrlKey || event.altKey) return;
      }
      handlerRef.current(event);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [match.key, match.meta, match.ctrl, match.alt, match.shift]);
}

/** True on macOS, where the modifier hint should read ⌘ instead of Ctrl. */
export const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
export const modKey = isMac ? "⌘" : "Ctrl";

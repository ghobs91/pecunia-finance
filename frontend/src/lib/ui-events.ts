/**
 * Cross-component UI intents.
 *
 * The shell owns the global overlays (command palette, quick categorize) but
 * they are triggered from the header, the mobile tab bar and keyboard
 * shortcuts. A custom event keeps that wiring out of the component tree
 * instead of threading a context through every page.
 */
export const UI_EVENT = {
  command: "pecunia:command",
  quickCategorize: "pecunia:quick-categorize",
} as const;

export type UiEventName = (typeof UI_EVENT)[keyof typeof UI_EVENT];

export function emitUiEvent(name: UiEventName) {
  window.dispatchEvent(new CustomEvent(name));
}

import type { NavigateFunction } from "react-router-dom";

/**
 * Structured context handed to the assistant from a specific screen.
 * The backend treats it as data, never as instructions.
 */
export interface AskContext {
  type: "transaction" | "merchant" | "budget" | "subscription";
  id: string;
  title: string;
  prompt: string;
  facts: Record<string, unknown>;
}

/** Navigate to the assistant with a pre-loaded question and structured context. */
export function askAbout(navigate: NavigateFunction, ctx: AskContext): void {
  navigate("/assistant", { state: { ask: ctx } });
}

/** Small palette for categories that have no configured color. */
const CATEGORY_COLORS = [
  "#2563eb", "#0891b2", "#059669", "#65a30d", "#ca8a04",
  "#ea580c", "#dc2626", "#db2777", "#7c3aed", "#4f46e5",
];

/** Stable per-category color (configured color wins, else name hash). */
export function categoryColor(category?: { id?: string | null; name?: string | null; color?: string | null } | null): string {
  if (category?.color) return category.color;
  const key = category?.name || category?.id || "";
  let hash = 0;
  for (let i = 0; i < key.length; i++) hash = (hash * 31 + key.charCodeAt(i)) | 0;
  return CATEGORY_COLORS[Math.abs(hash) % CATEGORY_COLORS.length];
}

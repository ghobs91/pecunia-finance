import { describe, expect, it } from "vitest";
import {
  activeChipKeys,
  defaultRange,
  isFiltered,
  parseTxnFilters,
  serializeTxnFilters,
  toApiQuery,
} from "@/lib/txn-filters";

const TODAY = new Date(2026, 10, 25); // 2026-11-25

describe("parseTxnFilters", () => {
  it("defaults to the last 12 months and the table view", () => {
    const filters = parseTxnFilters(new URLSearchParams(), TODAY);
    expect(filters.account).toBe("all");
    expect(filters.category).toBe("all");
    expect(filters.uncategorized).toBe(false);
    expect(filters.view).toBe("table");
    expect(filters.end).toBe("2026-11-25");
    expect(filters.start).toBe("2025-11-25");
  });

  it("reads deep links from the command palette and sidebar", () => {
    const filters = parseTxnFilters(
      new URLSearchParams("account_id=abc&uncategorized=true&q=safeway&view=calendar&min=200"),
      TODAY,
    );
    expect(filters.account).toBe("abc");
    expect(filters.uncategorized).toBe(true);
    expect(filters.q).toBe("safeway");
    expect(filters.view).toBe("calendar");
    expect(filters.min).toBe("200");
  });

  it("rejects an unknown view", () => {
    expect(parseTxnFilters(new URLSearchParams("view=spreadsheet"), TODAY).view).toBe("table");
  });
});

describe("serializeTxnFilters", () => {
  it("round-trips filters through the URL", () => {
    const original = parseTxnFilters(new URLSearchParams("account_id=a1&include_transfers=true&min=200"), TODAY);
    const roundTripped = parseTxnFilters(serializeTxnFilters({ ...original, q: "ignored" }), TODAY);
    expect(roundTripped.account).toBe("a1");
    expect(roundTripped.includeTransfers).toBe(true);
    expect(roundTripped.min).toBe("200");
    // Free-text search is deliberately not serialised, so links stay stable.
    expect(roundTripped.q).toBe("");
  });

  it("omits defaults so URLs stay short", () => {
    const params = serializeTxnFilters(parseTxnFilters(new URLSearchParams(), TODAY));
    expect(params.get("account_id")).toBeNull();
    expect(params.get("view")).toBeNull();
    expect(params.get("start")).toBe(defaultRange(TODAY).start);
  });
});

describe("toApiQuery", () => {
  it("maps UI filters onto the documented query parameters", () => {
    const query = toApiQuery(
      parseTxnFilters(new URLSearchParams("account_id=a1&uncategorized=true&include_transfers=true"), TODAY),
    );
    expect(query).toContain("account_id=a1");
    expect(query).toContain("uncategorized_only=true");
    expect(query).toContain("include_transfers=true");
    expect(query).toContain("start_date=2025-11-25");
    expect(query).toContain("limit=300");
  });
});

describe("chips", () => {
  it("marks the applied chips as active", () => {
    const filters = parseTxnFilters(new URLSearchParams("uncategorized=true&min=200"), TODAY);
    const active = activeChipKeys(filters, TODAY);
    expect(active.has("uncategorized")).toBe(true);
    expect(active.has("large")).toBe(true);
    expect(active.has("this_month")).toBe(false);
  });

  it("reports whether the view is filtered", () => {
    expect(isFiltered(parseTxnFilters(new URLSearchParams(), TODAY), TODAY)).toBe(false);
    expect(isFiltered(parseTxnFilters(new URLSearchParams("q=coffee"), TODAY), TODAY)).toBe(true);
    expect(isFiltered(parseTxnFilters(new URLSearchParams("account_id=a1"), TODAY), TODAY)).toBe(true);
  });
});

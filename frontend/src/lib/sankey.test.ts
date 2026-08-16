import { describe, expect, it } from "vitest";
import {
  buildCategoriesToMerchants,
  buildIncomeToCategories,
  TOP_CATEGORIES,
  TOP_MERCHANTS,
} from "@/lib/sankey";

describe("buildIncomeToCategories", () => {
  const categories = [
    { category_name: "Housing", total: 1200 },
    { category_name: "Groceries", total: 500 },
    { category_name: "Dining", total: 200 },
  ];

  it("routes income into categories and a residual node", () => {
    const graph = buildIncomeToCategories(2000, categories);
    expect(graph.nodes.map((n) => n.name)).toContain("Income");
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Housing", value: 1200 },
        { source: "Income", target: "Groceries", value: 500 },
        { source: "Income", target: "Net cash flow (residual)", value: 100 },
      ]),
    );
    expect(graph.caveats.length).toBeGreaterThan(0);
  });

  it("folds categories beyond the top-N into Other categories", () => {
    const many = Array.from({ length: TOP_CATEGORIES + 3 }, (_, i) => ({
      category_name: `Cat ${i}`,
      total: 100 - i,
    }));
    const graph = buildIncomeToCategories(2000, many);
    const other = graph.links.find((l) => l.target === "Other categories");
    expect(other).toBeDefined();
    expect(other!.value).toBeGreaterThan(0);
  });

  it("omits the residual node when spending exceeds income", () => {
    const graph = buildIncomeToCategories(1000, categories);
    expect(graph.nodes.some((n) => n.name === "Net cash flow (residual)")).toBe(false);
    expect(graph.caveats.some((c) => c.includes("exceeded income"))).toBe(true);
  });

  it("returns an empty graph with a caveat when income is missing", () => {
    const graph = buildIncomeToCategories(null, categories);
    expect(graph.nodes).toEqual([]);
    expect(graph.caveats.length).toBe(1);
  });
});

describe("buildCategoriesToMerchants", () => {
  const flows = Array.from({ length: 30 }, (_, i) => ({
    category_name: `Cat ${i % 10}`,
    merchant_name: `Merchant ${i}`,
    total: 50 + i,
  }));

  it("keeps links within the merchant cap", () => {
    const graph = buildCategoriesToMerchants(flows);
    expect(graph.links.length).toBeLessThanOrEqual(TOP_MERCHANTS);
    expect(graph.nodes.length).toBeGreaterThan(0);
    // Every link endpoint exists as a node.
    const names = new Set(graph.nodes.map((n) => n.name));
    for (const l of graph.links) {
      expect(names.has(l.source)).toBe(true);
      expect(names.has(l.target)).toBe(true);
    }
  });

  it("aggregates categories beyond the top-N", () => {
    const graph = buildCategoriesToMerchants(flows);
    const hasOther = graph.links.some((l) => l.source === "Other categories");
    expect(hasOther).toBe(true);
  });

  it("handles empty input", () => {
    const graph = buildCategoriesToMerchants([]);
    expect(graph.nodes).toEqual([]);
    expect(graph.links).toEqual([]);
    expect(graph.caveats.length).toBe(1);
  });

  it("preserves deterministic totals", () => {
    const simple = [
      { category_name: "Groceries", merchant_name: "Safeway", total: 120.5 },
      { category_name: "Groceries", merchant_name: "Trader Joe's", total: 80.25 },
    ];
    const graph = buildCategoriesToMerchants(simple);
    const link = graph.links.find((l) => l.target === "Safeway");
    expect(link?.value).toBe(120.5);
  });
});

import { describe, expect, it } from "vitest";
import {
  buildCategoriesToMerchants,
  buildCategoryGroupBreakdown,
  buildIncomeAllocationSankey,
  buildIncomeToCategories,
  buildMerchantBreakdown,
  focusSankey,
  TOP_ALLOCATION_CATEGORIES,
  TOP_BREAKDOWN_MERCHANTS,
  TOP_CATEGORIES,
  TOP_MERCHANTS,
  type IncomeAllocationPeriod,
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

function allocationPeriod(overrides: Partial<IncomeAllocationPeriod> = {}): IncomeAllocationPeriod {
  return {
    period: "2025-01",
    label: "Jan 2025",
    start: "2025-01-01",
    end: "2025-01-31",
    is_partial: false,
    income: 6000,
    investments: 1200,
    mortgage_principal: 300,
    wealth_total: 1500,
    spending_total: 3500,
    spending_categories: [
      { name: "Housing", total: 1800 },
      { name: "Groceries", total: 500 },
      { name: "Dining", total: 300 },
      { name: "Transport", total: 400 },
      { name: "Utilities", total: 300 },
      { name: "Insurance", total: 200 },
    ],
    unallocated: 1000,
    total_outflows: 5000,
    ...overrides,
  };
}

describe("buildIncomeAllocationSankey", () => {
  it("splits income into spending and saving, then saving into cash and wealth", () => {
    const graph = buildIncomeAllocationSankey(allocationPeriod());
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Saving", value: 2500 },
        { source: "Income", target: "Spending", value: 3500 },
        { source: "Saving", target: "Builds wealth", value: 1500 },
        { source: "Saving", target: "Cash retained", value: 1000 },
        { source: "Builds wealth", target: "Investments", value: 1200 },
        { source: "Builds wealth", target: "Mortgage principal", value: 300 },
        { source: "Spending", target: "Housing", value: 1800 },
      ]),
    );
    const nodes = new Map(graph.nodes.map((node) => [node.name, node]));
    expect(nodes.get("Income")?.value).toBe(6000);
    expect(nodes.get("Saving")?.value).toBe(2500);
    expect(nodes.get("Builds wealth")?.value).toBe(1500);
    expect(nodes.get("Spending")?.value).toBe(3500);
    expect(nodes.get("Cash retained")?.value).toBe(1000);
    expect(graph.nodes.every((node) => typeof node.value === "number")).toBe(true);
    // Every bar states its share of income so the width is a number too.
    expect(nodes.get("Spending")?.share).toBeCloseTo(3500 / 6000, 5);
    expect(nodes.get("Saving")?.share).toBeCloseTo(2500 / 6000, 5);
    expect(nodes.get("Cash retained")?.share).toBeCloseTo(1000 / 6000, 5);
    expect(nodes.get("Income")?.share).toBeUndefined();
    expect(graph.caveats.some((c) => c.includes("not investment growth"))).toBe(true);
  });

  it("shows cash reserves used when outflows exceed income", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 3000,
        investments: 400,
        mortgage_principal: 100,
        wealth_total: 500,
        spending_total: 3500,
        unallocated: -1000,
        total_outflows: 4000,
      }),
    );
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Builds wealth", value: 500 },
        { source: "Income", target: "Spending", value: 2500 },
        { source: "Cash reserves used", target: "Spending", value: 1000 },
      ]),
    );
    expect(graph.nodes.find((n) => n.name === "Cash reserves used")?.value).toBe(1000);
    expect(graph.caveats.some((c) => c.includes("Outflows exceeded income"))).toBe(true);
  });

  it("folds spending categories beyond the top-N into Other categories", () => {
    const categories = Array.from({ length: TOP_ALLOCATION_CATEGORIES + 2 }, (_, i) => ({
      name: `Cat ${i}`,
      total: 100,
    }));
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 2000,
        investments: 0,
        mortgage_principal: 0,
        wealth_total: 0,
        spending_total: 1000,
        spending_categories: categories,
        unallocated: 1000,
      }),
    );
    const other = graph.links.find((link) => link.target === "Other categories");
    expect(other?.value).toBe(200);
    const spendingLinks = graph.links.filter((link) => link.source === "Spending");
    expect(spendingLinks).toHaveLength(TOP_ALLOCATION_CATEGORIES + 1);
  });

  it("does not draw a wealth branch when nothing builds wealth", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        investments: 0,
        mortgage_principal: 0,
        wealth_total: 0,
        spending_total: 500,
        spending_categories: [{ name: "Groceries", total: 500 }],
        unallocated: 5500,
      }),
    );
    expect(graph.nodes.some((node) => node.name === "Builds wealth")).toBe(false);
    expect(graph.caveats.some((c) => c.includes("No wealth-building"))).toBe(true);
  });

  it("marks partial periods and avoids name collisions with category names", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        is_partial: true,
        spending_categories: [
          { name: "Investments", total: 100 },
          { name: "Spending", total: 50 },
        ],
        spending_total: 150,
        unallocated: 4350,
      }),
    );
    expect(graph.caveats.some((c) => c.includes("partial"))).toBe(true);
    expect(graph.nodes.some((node) => node.name === "Investments (category)")).toBe(true);
    expect(graph.nodes.some((node) => node.name === "Spending (category)")).toBe(true);
    // A category called "Saving" must not collide with the saving bucket.
    expect(new Set(graph.nodes.map((node) => node.name)).size).toBe(graph.nodes.length);
  });

  it("returns an empty graph when there is no income", () => {
    const graph = buildIncomeAllocationSankey(allocationPeriod({ income: 0 }));
    expect(graph.nodes).toEqual([]);
    expect(graph.links).toEqual([]);
    expect(graph.caveats).toHaveLength(1);
  });

  it("names income as the base for every share", () => {
    expect(buildIncomeAllocationSankey(allocationPeriod()).shareOf).toBe("income");
  });

  it("tags spending leaves with the raw category name for drill-down", () => {
    const graph = buildIncomeAllocationSankey(allocationPeriod());
    const housing = graph.nodes.find((node) => node.name === "Housing");
    expect(housing?.drillKey).toBe("Housing");
    // Buckets are not categories, so they carry no drill key.
    expect(graph.nodes.find((node) => node.name === "Saving")?.drillKey).toBeUndefined();
  });

  it("marks the folded Other categories band as drillable", () => {
    const categories = Array.from({ length: TOP_ALLOCATION_CATEGORIES + 2 }, (_, i) => ({
      name: `Cat ${i}`,
      total: 100,
    }));
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({ spending_categories: categories, spending_total: 1000 }),
    );
    const other = graph.nodes.find((node) => node.name === "Other categories");
    expect(other?.drillable).toBe(true);
  });

  it("draws every category when uncapped", () => {
    const categories = Array.from({ length: TOP_ALLOCATION_CATEGORIES + 2 }, (_, i) => ({
      name: `Cat ${i}`,
      total: 100,
    }));
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 2000,
        investments: 0,
        mortgage_principal: 0,
        wealth_total: 0,
        spending_total: 1000,
        spending_categories: categories,
        unallocated: 1000,
      }),
      { maxCategories: Infinity },
    );
    expect(graph.links.some((link) => link.target === "Other categories")).toBe(false);
    expect(graph.links.filter((link) => link.source === "Spending")).toHaveLength(
      categories.length,
    );
  });
});

describe("focusSankey", () => {
  const graph = buildIncomeAllocationSankey(allocationPeriod());

  it("keeps only the focused node's subtree and reports its path", () => {
    const focused = focusSankey(graph, "Builds wealth");
    expect(focused).not.toBeNull();
    expect(focused!.path).toEqual(["Income", "Saving", "Builds wealth"]);
    const names = new Set(focused!.graph.nodes.map((node) => node.name));
    expect(names.has("Income")).toBe(false);
    expect(names.has("Spending")).toBe(false);
    expect(names.has("Investments")).toBe(true);
    // The focused node becomes the root of the rendered view.
    expect(focused!.graph.nodes.find((n) => n.name === "Builds wealth")?.depth).toBe(0);
    expect(focused!.graph.nodes.find((n) => n.name === "Investments")?.depth).toBe(1);
    for (const link of focused!.graph.links) {
      expect(names.has(link.source)).toBe(true);
      expect(names.has(link.target)).toBe(true);
    }
  });

  it("returns null when the node is not in the graph", () => {
    expect(focusSankey(graph, "Not a node")).toBeNull();
  });

  it("re-expresses shares against the focused section", () => {
    const saving = graph.nodes.find((node) => node.name === "Saving")!;
    const focused = focusSankey(graph, "Saving")!;
    expect(focused.graph.shareOf).toBe("Saving");
    const investments = focused.graph.nodes.find((node) => node.name === "Investments")!;
    expect(investments.share).toBeCloseTo(
      (investments.value ?? 0) / (saving.value ?? 1),
      6,
    );
    // The focused root is the whole view, so it carries no share.
    expect(focused.graph.nodes.find((node) => node.name === "Saving")?.share).toBeUndefined();
  });
});

describe("buildMerchantBreakdown", () => {
  const flows = [
    { category_name: "Groceries", merchant_name: "Safeway", total: 120 },
    { category_name: "Groceries", merchant_name: "Trader Joe's", total: 80 },
    { category_name: "Dining", merchant_name: "Cafe", total: 50 },
  ];

  it("roots the graph at the category and lists its merchants only", () => {
    const graph = buildMerchantBreakdown("Groceries", flows);
    expect(graph.nodes[0]).toMatchObject({ name: "Groceries", value: 200, depth: 0 });
    expect(graph.links).toEqual([
      { source: "Groceries", target: "Safeway", value: 120 },
      { source: "Groceries", target: "Trader Joe's", value: 80 },
    ]);
    expect(graph.nodes.some((node) => node.name === "Cafe")).toBe(false);
  });

  it("folds merchants beyond the limit into Other merchants", () => {
    const many = Array.from({ length: TOP_BREAKDOWN_MERCHANTS + 2 }, (_, i) => ({
      category_name: "Groceries",
      merchant_name: `Merchant ${i}`,
      total: 100 - i,
    }));
    const graph = buildMerchantBreakdown("Groceries", many);
    const other = graph.links.find((link) => link.target === "Other merchants");
    expect(other).toBeDefined();
    expect(other!.value).toBeGreaterThan(0);
    expect(graph.links).toHaveLength(TOP_BREAKDOWN_MERCHANTS + 1);
  });

  it("says so when the parent figure does not match the merchant total", () => {
    const graph = buildMerchantBreakdown("Groceries", flows, { expectedTotal: 250 });
    expect(graph.caveats.some((c) => c.includes("differ"))).toBe(true);
  });

  it("shares sum to the category, not to income", () => {
    const graph = buildMerchantBreakdown("Groceries", flows);
    expect(graph.shareOf).toBe("Groceries");
    const safeway = graph.nodes.find((node) => node.name === "Safeway")!;
    expect(safeway.share).toBeCloseTo(0.6, 6);
  });

  it("returns an empty graph with a caveat when there are no flows", () => {
    const graph = buildMerchantBreakdown("Travel", flows);
    expect(graph.nodes).toEqual([]);
    expect(graph.caveats).toHaveLength(1);
  });
});

describe("buildCategoryGroupBreakdown", () => {
  it("expands a fold into its member categories", () => {
    const graph = buildCategoryGroupBreakdown("Other categories", [
      { name: "Pets", total: 30 },
      { name: "Gifts", total: 20 },
    ]);
    expect(graph.nodes[0]).toMatchObject({ name: "Other categories", value: 50, depth: 0 });
    expect(graph.links).toEqual([
      { source: "Other categories", target: "Pets", value: 30 },
      { source: "Other categories", target: "Gifts", value: 20 },
    ]);
  });

  it("handles an empty fold", () => {
    const graph = buildCategoryGroupBreakdown("Other categories", []);
    expect(graph.nodes).toEqual([]);
    expect(graph.caveats).toHaveLength(1);
  });
});

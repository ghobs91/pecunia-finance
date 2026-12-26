import { describe, expect, it } from "vitest";
import {
  buildCategoriesToMerchants,
  buildCategoryGroupBreakdown,
  buildIncomeAllocationSankey,
  buildIncomeToCategories,
  buildMerchantBreakdown,
  focusSankey,
  sankeyHeight,
  sankeyLabelFits,
  TOP_ALLOCATION_CATEGORIES,
  TOP_BREAKDOWN_MERCHANTS,
  TOP_CATEGORIES,
  TOP_MERCHANTS,
  type IncomeAllocationPeriod,
  type SankeyGraph,
} from "@/lib/sankey";

describe("buildIncomeToCategories", () => {
  const categories = [
    { category_name: "Housing", total: 1200, is_essential: true },
    { category_name: "Groceries", total: 500, is_essential: true },
    { category_name: "Dining", total: 200, is_essential: false },
  ];

  it("routes income through essential and non-essential groups and a residual node", () => {
    const graph = buildIncomeToCategories(2000, categories);
    expect(graph.nodes.map((n) => n.name)).toContain("Income");
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Essential spending", value: 1700 },
        { source: "Income", target: "Non-essential spending", value: 200 },
        { source: "Essential spending", target: "Housing", value: 1200 },
        { source: "Essential spending", target: "Groceries", value: 500 },
        { source: "Non-essential spending", target: "Dining", value: 200 },
        { source: "Income", target: "Net cash flow (residual)", value: 100 },
      ]),
    );
    expect(graph.caveats.length).toBeGreaterThan(0);
  });

  it("folds categories beyond the top-N within their group", () => {
    const many = [
      ...Array.from({ length: TOP_CATEGORIES + 3 }, (_, i) => ({
        category_name: `Essential ${i}`,
        total: 100 - i,
        is_essential: true,
      })),
      ...Array.from({ length: TOP_CATEGORIES + 2 }, (_, i) => ({
        category_name: `Non-essential ${i}`,
        total: 90 - i,
        is_essential: false,
      })),
    ];
    const graph = buildIncomeToCategories(2000, many);
    const essentialFold = graph.links.find((l) => l.target === "Other essential categories");
    const nonEssentialFold = graph.links.find(
      (l) => l.target === "Other non-essential categories",
    );
    expect(essentialFold).toBeDefined();
    expect(essentialFold!.source).toBe("Essential spending");
    expect(nonEssentialFold).toBeDefined();
    expect(nonEssentialFold!.source).toBe("Non-essential spending");
    expect(essentialFold!.value + nonEssentialFold!.value).toBeGreaterThan(0);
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

  it("keeps the merchant row behind each band so it can be opened", () => {
    const graph = buildCategoriesToMerchants([
      { category_name: "Groceries", merchant_name: "Safeway", merchant_id: "m-safeway", total: 120 },
      { category_name: "Groceries", merchant_name: "Corner shop (uncategorized payee)", merchant_id: null, total: 20 },
    ]);
    expect(graph.nodes.find((n) => n.name === "Safeway")?.merchantId).toBe("m-safeway");
    expect(
      graph.nodes.find((n) => n.name === "Corner shop (uncategorized payee)")?.merchantId,
    ).toBeNull();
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

describe("buildMerchantBreakdown merchant identity", () => {
  it("carries the merchant id and leaves payee-only bands null", () => {
    const graph = buildMerchantBreakdown("Groceries", [
      { category_name: "Groceries", merchant_name: "Safeway", merchant_id: "m-safeway", total: 120 },
      { category_name: "Groceries", merchant_name: "Kiosk (uncategorized payee)", merchant_id: null, total: 10 },
    ]);
    expect(graph.nodes.find((n) => n.name === "Safeway")?.merchantId).toBe("m-safeway");
    expect(graph.nodes.find((n) => n.name === "Kiosk (uncategorized payee)")?.merchantId).toBeNull();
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
    investing_total: 1500,
    investment_contributions: 1200,
    mortgage_payments: 300,
    spending_total: 3500,
    spending_essential: 2700,
    spending_non_essential: 800,
    spending_categories: [
      { name: "Groceries", total: 1800, is_essential: true },
      { name: "Dining", total: 500, is_essential: false },
      { name: "Transport", total: 400, is_essential: true },
      { name: "Utilities", total: 300, is_essential: true },
      { name: "Insurance", total: 200, is_essential: true },
      { name: "Pets", total: 100, is_essential: false },
    ],
    saving_total: 1000,
    cash_reserves_used: 0,
    unallocated: 1000,
    total_outflows: 5000,
    ...overrides,
  };
}

describe("buildIncomeAllocationSankey", () => {
  it("splits income into investing, spending, and saving", () => {
    const graph = buildIncomeAllocationSankey(allocationPeriod());
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Investing", value: 1500 },
        { source: "Income", target: "Spending", value: 3500 },
        { source: "Income", target: "Saving", value: 1000 },
        { source: "Investing", target: "Investment contributions", value: 1200 },
        { source: "Investing", target: "Mortgage payments", value: 300 },
        { source: "Spending", target: "Essential spending", value: 2700 },
        { source: "Spending", target: "Non-essential spending", value: 800 },
        { source: "Essential spending", target: "Groceries", value: 1800 },
        { source: "Non-essential spending", target: "Dining", value: 500 },
      ]),
    );
    const nodes = new Map(graph.nodes.map((node) => [node.name, node]));
    expect(nodes.get("Income")?.value).toBe(6000);
    expect(nodes.get("Investing")?.value).toBe(1500);
    expect(nodes.get("Spending")?.value).toBe(3500);
    expect(nodes.get("Essential spending")?.value).toBe(2700);
    // Unclassified spending falls into the non-essential group.
    expect(nodes.get("Non-essential spending")?.value).toBe(800);
    expect(nodes.get("Saving")?.value).toBe(1000);
    expect(nodes.get("Mortgage payments")?.value).toBe(300);
    expect(graph.nodes.every((node) => typeof node.value === "number")).toBe(true);
    // Every bar states its share of income so the width is a number too.
    expect(nodes.get("Spending")?.share).toBeCloseTo(3500 / 6000, 5);
    expect(nodes.get("Saving")?.share).toBeCloseTo(1000 / 6000, 5);
    expect(nodes.get("Investing")?.share).toBeCloseTo(1500 / 6000, 5);
    expect(nodes.get("Income")?.share).toBeUndefined();
    expect(graph.caveats.some((c) => c.includes("not investment growth"))).toBe(true);
    expect(graph.caveats.some((c) => c.includes("not split"))).toBe(true);
  });

  it("keeps income as the sole 100% source when outflows exceed income", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 3000,
        investing_total: 500,
        investment_contributions: 400,
        mortgage_payments: 100,
        spending_total: 3500,
        saving_total: 0,
        cash_reserves_used: 1000,
        unallocated: -1000,
        total_outflows: 4000,
      }),
    );
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Investing", value: 500 },
        { source: "Income", target: "Spending", value: 3500 },
      ]),
    );
    expect(graph.nodes.some((n) => n.name === "Cash reserves used")).toBe(false);
    const nodes = new Map(graph.nodes.map((node) => [node.name, node]));
    expect(nodes.get("Income")?.share).toBeUndefined();
    // Outflows keep their full value and their share is still against income,
    // so the ratio reads above 100% when cash covers the shortfall.
    expect(nodes.get("Spending")?.share).toBeCloseTo(3500 / 3000, 5);
    expect(nodes.get("Investing")?.share).toBeCloseTo(500 / 3000, 5);
    expect(graph.caveats.some((c) => c.includes("Outflows exceeded income"))).toBe(true);
  });

  it("folds spending categories beyond the top-N within each group", () => {
    const categories = Array.from({ length: TOP_ALLOCATION_CATEGORIES + 2 }, (_, i) => ({
      name: `Cat ${i}`,
      total: 100,
    }));
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 2000,
        investing_total: 0,
        investment_contributions: 0,
        mortgage_payments: 0,
        spending_total: 1000,
        spending_categories: categories,
        saving_total: 1000,
        cash_reserves_used: 0,
        unallocated: 1000,
      }),
    );
    const other = graph.links.find((link) => link.target === "Other non-essential categories");
    expect(other?.value).toBe(200);
    const spendingLinks = graph.links.filter((link) => link.source === "Spending");
    expect(spendingLinks).toEqual([
      { source: "Spending", target: "Non-essential spending", value: 1000 },
    ]);
    const categoryLinks = graph.links.filter(
      (link) => link.source === "Non-essential spending",
    );
    expect(categoryLinks).toHaveLength(TOP_ALLOCATION_CATEGORIES + 1);
  });

  it("does not draw an investing branch when nothing is invested", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        investing_total: 0,
        investment_contributions: 0,
        mortgage_payments: 0,
        spending_total: 500,
        spending_categories: [{ name: "Groceries", total: 500 }],
        saving_total: 5500,
        unallocated: 5500,
      }),
    );
    expect(graph.nodes.some((node) => node.name === "Investing")).toBe(false);
    expect(graph.caveats.some((c) => c.includes("No investing outflows"))).toBe(true);
  });

  it("marks partial periods and avoids name collisions with category names", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        is_partial: true,
        spending_categories: [
          { name: "Investing", total: 100 },
          { name: "Spending", total: 50 },
        ],
        spending_total: 150,
        saving_total: 4350,
        unallocated: 4350,
      }),
    );
    expect(graph.caveats.some((c) => c.includes("partial"))).toBe(true);
    expect(graph.nodes.some((node) => node.name === "Investing (category)")).toBe(true);
    expect(graph.nodes.some((node) => node.name === "Spending (category)")).toBe(true);
    // A category called "Saving" must not collide with the saving bucket.
    expect(new Set(graph.nodes.map((node) => node.name)).size).toBe(graph.nodes.length);
  });

  it("returns an empty graph when there is no income or outflow", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 0,
        investing_total: 0,
        investment_contributions: 0,
        mortgage_payments: 0,
        spending_total: 0,
        spending_categories: [],
        saving_total: 0,
        cash_reserves_used: 0,
        unallocated: 0,
      }),
    );
    expect(graph.nodes).toEqual([]);
    expect(graph.links).toEqual([]);
    expect(graph.caveats).toHaveLength(1);
  });

  it("returns an empty graph when there is no income but there are outflows", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 0,
        investing_total: 0,
        investment_contributions: 0,
        mortgage_payments: 0,
        spending_total: 500,
        spending_categories: [{ name: "Groceries", total: 500 }],
        saving_total: 0,
        cash_reserves_used: 500,
        unallocated: -500,
        total_outflows: 500,
      }),
    );
    expect(graph.nodes).toEqual([]);
    expect(graph.links).toEqual([]);
    expect(graph.caveats).toHaveLength(1);
    expect(graph.caveats[0]).toContain("funded from existing cash");
  });

  it("names income as the base for every share", () => {
    expect(buildIncomeAllocationSankey(allocationPeriod()).shareOf).toBe("income");
  });

  it("caps the drawing depth so a phone can show just the first split", () => {
    const graph = buildIncomeAllocationSankey(allocationPeriod(), { maxDepth: 1 });
    expect(graph.nodes.map((node) => node.name).sort()).toEqual([
      "Income",
      "Investing",
      "Saving",
      "Spending",
    ]);
    expect(graph.links).toHaveLength(3);
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Investing", value: 1500 },
        { source: "Income", target: "Spending", value: 3500 },
        { source: "Income", target: "Saving", value: 1000 },
      ]),
    );
    // Shares still read against income even with the deeper levels dropped.
    expect(graph.nodes.find((node) => node.name === "Saving")?.share).toBeCloseTo(1000 / 6000, 5);
    // No link may point at a node the cap removed.
    const kept = new Set(graph.nodes.map((node) => node.name));
    expect(graph.links.every((link) => kept.has(link.source) && kept.has(link.target))).toBe(true);
  });

  it("keeps a two-level graph connected when outflows exceed income", () => {
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({
        income: 3000,
        investing_total: 500,
        investment_contributions: 400,
        mortgage_payments: 100,
        spending_total: 3500,
        saving_total: 0,
        cash_reserves_used: 1000,
        unallocated: -1000,
        total_outflows: 4000,
      }),
      { maxDepth: 1 },
    );
    const names = graph.nodes.map((node) => node.name);
    expect(names).toEqual(expect.arrayContaining(["Income", "Investing", "Spending"]));
    expect(names).not.toContain("Cash reserves used");
    expect(graph.links).toEqual(
      expect.arrayContaining([
        { source: "Income", target: "Investing", value: 500 },
        { source: "Income", target: "Spending", value: 3500 },
      ]),
    );
    const kept = new Set(names);
    expect(graph.links.every((link) => kept.has(link.source) && kept.has(link.target))).toBe(true);
  });

  it("tags spending leaves with the raw category name for drill-down", () => {
    const graph = buildIncomeAllocationSankey(allocationPeriod());
    const groceries = graph.nodes.find((node) => node.name === "Groceries");
    expect(groceries?.drillKey).toBe("Groceries");
    // Divisions are not categories, so they carry no drill key.
    expect(graph.nodes.find((node) => node.name === "Investing")?.drillKey).toBeUndefined();
  });

  it("marks the folded Other categories band as drillable", () => {
    const categories = Array.from({ length: TOP_ALLOCATION_CATEGORIES + 2 }, (_, i) => ({
      name: `Cat ${i}`,
      total: 100,
    }));
    const graph = buildIncomeAllocationSankey(
      allocationPeriod({ spending_categories: categories, spending_total: 1000 }),
    );
    const other = graph.nodes.find(
      (node) => node.name === "Other non-essential categories",
    );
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
        investing_total: 0,
        investment_contributions: 0,
        mortgage_payments: 0,
        spending_total: 1000,
        spending_categories: categories,
        saving_total: 1000,
        cash_reserves_used: 0,
        unallocated: 1000,
      }),
      { maxCategories: Infinity },
    );
    expect(
      graph.links.some((link) => link.target === "Other non-essential categories"),
    ).toBe(false);
    expect(graph.links.find((link) => link.source === "Spending")?.target).toBe(
      "Non-essential spending",
    );
    expect(graph.links.filter((link) => link.source === "Non-essential spending")).toHaveLength(
      categories.length,
    );
  });
});

describe("focusSankey", () => {
  const graph = buildIncomeAllocationSankey(allocationPeriod());

  it("keeps only the focused node's subtree and reports its path", () => {
    const focused = focusSankey(graph, "Investing");
    expect(focused).not.toBeNull();
    expect(focused!.path).toEqual(["Income", "Investing"]);
    const names = new Set(focused!.graph.nodes.map((node) => node.name));
    expect(names.has("Income")).toBe(false);
    expect(names.has("Spending")).toBe(false);
    expect(names.has("Investment contributions")).toBe(true);
    // The focused node becomes the root of the rendered view.
    expect(focused!.graph.nodes.find((n) => n.name === "Investing")?.depth).toBe(0);
    expect(focused!.graph.nodes.find((n) => n.name === "Investment contributions")?.depth).toBe(1);
    for (const link of focused!.graph.links) {
      expect(names.has(link.source)).toBe(true);
      expect(names.has(link.target)).toBe(true);
    }
  });

  it("returns null when the node is not in the graph", () => {
    expect(focusSankey(graph, "Not a node")).toBeNull();
  });

  it("re-expresses shares against the focused section", () => {
    const investing = graph.nodes.find((node) => node.name === "Investing")!;
    const focused = focusSankey(graph, "Investing")!;
    expect(focused.graph.shareOf).toBe("Investing");
    const mortgage = focused.graph.nodes.find((node) => node.name === "Mortgage payments")!;
    expect(mortgage.share).toBeCloseTo((mortgage.value ?? 0) / (investing.value ?? 1), 6);
    // The focused root is the whole view, so it carries no share.
    expect(focused.graph.nodes.find((node) => node.name === "Investing")?.share).toBeUndefined();
  });
});

describe("buildCategoriesToMerchants folding", () => {
  it("labels a folded band with its category and the number of merchants", () => {
    const flows = [
      { category_name: "Uncategorized", merchant_name: "A", total: 50 },
      { category_name: "Uncategorized", merchant_name: "B", total: 40 },
      { category_name: "Uncategorized", merchant_name: "C", total: 30 },
      { category_name: "Uncategorized", merchant_name: "D", total: 20 },
      { category_name: "Uncategorized", merchant_name: "E", total: 10 },
      { category_name: "Uncategorized", merchant_name: "F", total: 5 },
    ];
    const graph = buildCategoriesToMerchants(flows);
    const fold = graph.nodes.find((node) => node.name === "Other merchants · Uncategorized");
    expect(fold).toBeDefined();
    expect(fold!.foldedCount).toBe(2);
    expect(fold!.foldedOf).toBe("Uncategorized");
    // Named merchants stay individual bands with no fold marker.
    expect(graph.nodes.find((node) => node.name === "A")?.foldedCount).toBeUndefined();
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

  it("marks the folded band with how many merchants it hides", () => {
    const many = Array.from({ length: TOP_BREAKDOWN_MERCHANTS + 3 }, (_, i) => ({
      category_name: "Uncategorized",
      merchant_name: `Merchant ${i}`,
      total: 100 - i,
    }));
    const graph = buildMerchantBreakdown("Uncategorized", many);
    const fold = graph.nodes.find((node) => node.name === "Other merchants")!;
    // The wizard is opened for this band, so it must carry its own count and
    // the category the queue belongs to.
    expect(fold.foldedCount).toBe(3);
    expect(fold.foldedOf).toBe("Uncategorized");
    expect(graph.nodes.find((node) => node.name === "Merchant 0")?.foldedCount).toBeUndefined();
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

describe("sankeyHeight", () => {
  const column = (count: number, name = "Groceries"): SankeyGraph => ({
    nodes: Array.from({ length: count }, (_, index) => ({
      name: `${name} ${index}`,
      depth: 1,
      share: 0.12,
    })),
    links: [],
    caveats: [],
  });

  it("keeps the caller's height when the labels fit", () => {
    expect(sankeyHeight(column(2), { minHeight: 380 })).toBe(380);
  });

  it("grows for a crowded column instead of overlapping labels", () => {
    // 17 two-line labels in one column is the reported case: fixed 380px
    // squeezed them into each other. 17 * (2 * 16 + 8) + 16 gaps + 24 padding.
    const height = sankeyHeight(column(17), { minHeight: 380 });
    expect(height).toBe(864);
    expect(height).toBeLessThanOrEqual(380 * 3);
  });

  it("bounds the growth so a phone does not need several screens", () => {
    expect(sankeyHeight(column(40), { minHeight: 300, maxGrowth: 2 })).toBe(600);
  });

  it("measures each depth separately and uses the busiest column", () => {
    const graph: SankeyGraph = {
      nodes: [
        { name: "Spending", depth: 0 },
        { name: "Groceries", depth: 1, share: 0.4 },
        ...Array.from({ length: 12 }, (_, index) => ({
          name: `Merchant ${index}`,
          depth: 2,
          share: 0.1,
        })),
      ],
      links: [],
      caveats: [],
    };
    expect(sankeyHeight(graph, { minHeight: 380 })).toBeGreaterThan(
      sankeyHeight(column(3), { minHeight: 380 }),
    );
  });

  it("falls back to the minimum for an empty graph", () => {
    expect(sankeyHeight({ nodes: [], links: [], caveats: [] }, { minHeight: 320 })).toBe(320);
  });
});

describe("sankeyLabelFits", () => {
  // Band heights observed in the real "Categories → Merchants" chart at the
  // 1140px cap the reported case earns.
  it("keeps a short label beside a small flow", () => {
    expect(sankeyLabelFits("Brightwheel", 18)).toBe(true);
    expect(sankeyLabelFits("Whole Foods", 29)).toBe(true);
  });

  it("drops a long descriptor that would wrap past its band", () => {
    // Four wrapped lines of bank text against a 21px band: this is the pair
    // that smeared "ALLY ALLY PAYMT" over "NEWREZ-SHELLPOIN".
    expect(sankeyLabelFits("ALLY ALLY PAYMT ACH WEB-RECUR xxxxxxxx2517", 21)).toBe(false);
    expect(sankeyLabelFits("BRGHTWHL* CREATI PURCHASE B ACH WEB ST-G9H7H9G2A8X6", 18)).toBe(false);
    expect(sankeyLabelFits("Massapequa Soppa", 31)).toBe(true);
  });

  it("keeps two lines on a band that can hold them", () => {
    expect(sankeyLabelFits("Other merchants · Other categories", 44)).toBe(true);
    expect(sankeyLabelFits("Other merchants · Other categories", 20)).toBe(false);
  });
});

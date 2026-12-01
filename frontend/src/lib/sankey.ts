/**
 * Deterministic Sankey graph builders for the Spending page.
 *
 * Two views, both computed client-side from analytics API results:
 *  1. incomeToCategories: Income → spending categories → residual net cash flow
 *  2. categoriesToMerchants: categories → merchants/payees
 *
 * Aggregation rules are deterministic: top-N categories by total, top-N
 * merchants per view; everything else folds into "Other" nodes.
 */

export interface SankeyNode {
  name: string;
  value?: number;
  color?: string;
  depth?: number;
  /** Fraction of the parent total (0-1) shown next to the label. */
  share?: number;
  /**
   * Key to ask a drill-down resolver about. Display names are de-duplicated
   * (`Housing (category)`), so the raw category name may differ from `name`.
   */
  drillKey?: string;
  /**
   * Mark a leaf whose breakdown lives behind a resolver that keys off its name
   * (e.g. the "Other categories" fold), so it still reads as clickable.
   */
  drillable?: boolean;
}

export interface SankeyLink {
  source: string;
  target: string;
  value: number;
}

export interface SankeyGraph {
  nodes: SankeyNode[];
  links: SankeyLink[];
  caveats: string[];
  /** What `share` is a fraction of, e.g. "income" or "Spending". */
  shareOf?: string;
}

export interface CategorySpend {
  category_name: string;
  total: number;
}

export interface CategoryMerchantFlow {
  category_name: string;
  merchant_name: string;
  total: number;
}

export interface IncomeAllocationCategory {
  name: string;
  total: number;
}

export interface IncomeAllocationPeriod {
  period: string;
  label: string;
  /** The dates the period was actually measured on, e.g. "Sep 1 – Nov 27, 2026". */
  window_label?: string;
  start: string;
  end: string;
  is_partial: boolean;
  income: number;
  investments: number;
  mortgage_principal: number;
  wealth_total: number;
  spending_total: number;
  spending_categories: IncomeAllocationCategory[];
  unallocated: number;
  total_outflows: number;
  caveats?: string[];
}

export const TOP_CATEGORIES = 8;
export const TOP_MERCHANTS = 20;
export const TOP_ALLOCATION_CATEGORIES = 8;
export const TOP_BREAKDOWN_MERCHANTS = 12;

const ALLOCATION_COLORS = {
  income: "#0ea5e9",
  saving: "#22c55e",
  wealth: "#10b981",
  investments: "#059669",
  mortgage: "#0d9488",
  otherWealth: "#14b8a6",
  spending: "#f59e0b",
  cash: "#94a3b8",
  cashUsed: "#b45309",
  otherCategory: "#64748b",
  uncategorized: "#a8a29e",
};

const SPENDING_COLORS = [
  "#6366f1",
  "#ec4899",
  "#f97316",
  "#8b5cf6",
  "#eab308",
  "#ef4444",
  "#06b6d4",
  "#84cc16",
];

export function buildIncomeToCategories(
  income: number | null | undefined,
  categories: CategorySpend[],
): SankeyGraph {
  const caveats: string[] = [];
  if (!income || income <= 0) {
    return {
      nodes: [],
      links: [],
      caveats: ["No positive income in the selected period, so the income flow view is empty."],
    };
  }

  const sorted = [...categories].sort((a, b) => b.total - a.total);
  const top = sorted.slice(0, TOP_CATEGORIES);
  const rest = sorted.slice(TOP_CATEGORIES);
  const otherTotal = rest.reduce((s, c) => s + c.total, 0);
  const spending = sorted.reduce((s, c) => s + c.total, 0);
  const residual = income - spending;

  const nodes: SankeyNode[] = [{ name: "Income", depth: 0 }];
  const links: SankeyLink[] = [];
  for (const c of top) {
    nodes.push({ name: c.category_name, depth: 1, drillKey: c.category_name });
    links.push({ source: "Income", target: c.category_name, value: round2(c.total) });
  }
  if (otherTotal > 0) {
    nodes.push({ name: "Other categories", depth: 1 });
    links.push({ source: "Income", target: "Other categories", value: round2(otherTotal) });
  }
  if (residual > 0) {
    nodes.push({ name: "Net cash flow (residual)", depth: 1 });
    links.push({ source: "Income", target: "Net cash flow (residual)", value: round2(residual) });
    caveats.push(
      "The residual node is income minus spending over the period (transfers excluded); it is net cash flow, not a savings figure.",
    );
  } else if (residual < 0) {
    caveats.push(
      `Spending exceeded income by ${Math.abs(residual).toFixed(2)} in this period, so no residual node is drawn.`,
    );
  }
  return { nodes, links, caveats };
}

export function buildCategoriesToMerchants(flows: CategoryMerchantFlow[]): SankeyGraph {
  if (flows.length === 0) {
    return { nodes: [], links: [], caveats: ["No spending flows in the selected period."] };
  }

  const catTotals = new Map<string, number>();
  for (const f of flows) {
    catTotals.set(f.category_name, (catTotals.get(f.category_name) ?? 0) + f.total);
  }
  const topCats = [...catTotals.entries()]
    .sort((a, b) => b[1] - a[1])
    .slice(0, TOP_CATEGORIES)
    .map(([name]) => name);
  const topCatSet = new Set(topCats);
  const includedCats = new Set<string>([...topCats, "Other categories"]);

  // Per-category merchant ranking: keep top merchants per category,
  // globally capped at TOP_MERCHANTS by value.
  const byCat = new Map<string, CategoryMerchantFlow[]>();
  for (const f of flows) {
    const cat = topCatSet.has(f.category_name) ? f.category_name : "Other categories";
    const list = byCat.get(cat) ?? [];
    list.push({ ...f, category_name: cat });
    byCat.set(cat, list);
  }

  const candidateLinks: { source: string; target: string; value: number }[] = [];
  for (const [cat, list] of byCat) {
    list.sort((a, b) => b.total - a.total);
    const topMerchants = list.slice(0, 4);
    const restValue = list.slice(4).reduce((s, f) => s + f.total, 0);
    for (const m of topMerchants) {
      candidateLinks.push({ source: cat, target: m.merchant_name, value: round2(m.total) });
    }
    if (restValue > 0) {
      candidateLinks.push({ source: cat, target: `Other merchants · ${cat}`, value: round2(restValue) });
    }
  }
  candidateLinks.sort((a, b) => b.value - a.value);
  const links = candidateLinks.slice(0, TOP_MERCHANTS);

  const nodes: SankeyNode[] = [];
  const nodeNames = new Set<string>();
  for (const cat of includedCats) {
    if (byCat.has(cat) || links.some((l) => l.source === cat)) {
      // "Other categories" is a fold, not a real category, so it has no key.
      const drillKey = cat === "Other categories" ? undefined : cat;
      nodes.push({ name: cat, depth: 0, drillKey });
      nodeNames.add(cat);
    }
  }
  for (const l of links) {
    if (!nodeNames.has(l.target)) {
      nodes.push({ name: l.target, depth: 1 });
      nodeNames.add(l.target);
    }
  }

  const caveats: string[] = [
    `Shows the ${TOP_MERCHANTS} largest category→merchant flows; smaller flows fold into "Other merchants" per category.`,
  ];
  if (topCats.length < catTotals.size) {
    caveats.push(
      `Categories beyond the top ${TOP_CATEGORIES} are aggregated into "Other categories".`,
    );
  }
  return { nodes, links, caveats };
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function money(value: number): string {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);
}

/**
 * Income → (wealth building | spending | cash retained) → detail nodes.
 *
 * Wealth building is the money that stays in the household: investment
 * contributions and mortgage principal. Spending is money that leaves.
 * Cash retained is the part of income that did neither in the period.
 */
export function buildIncomeAllocationSankey(
  period: IncomeAllocationPeriod,
  options: {
    /**
     * How many spending categories to draw under Spending. `Infinity` draws
     * every category (used when drilling into the Spending branch).
     */
    maxCategories?: number;
  } = {},
): SankeyGraph {
  const maxCategories = options.maxCategories ?? TOP_ALLOCATION_CATEGORIES;
  const income = Math.max(0, period.income);
  if (income <= 0.005) {
    return {
      nodes: [],
      links: [],
      caveats: ["No positive income in this period, so there is no income allocation to draw."],
    };
  }

  const investments = Math.max(0, period.investments);
  const mortgagePrincipal = Math.max(0, period.mortgage_principal);
  let wealth = Math.max(period.wealth_total, investments + mortgagePrincipal);
  wealth = Math.max(0, wealth);
  let spending = Math.max(0, period.spending_total);

  const nodes: SankeyNode[] = [
    { name: "Income", value: round2(income), depth: 0, color: ALLOCATION_COLORS.income },
  ];
  const links: SankeyLink[] = [];
  const caveats: string[] = [];
  const usedNames = new Set([
    "Income",
    "Saving",
    "Builds wealth",
    "Spending",
    "Cash retained",
    "Cash reserves used",
  ]);
  const uniqueName = (name: string, suffix: string) => {
    if (!usedNames.has(name)) {
      usedNames.add(name);
      return name;
    }
    const candidate = `${name} (${suffix})`;
    usedNames.add(candidate);
    return candidate;
  };

  // ---- Wealth building -------------------------------------------------
  let wealthRemainder = wealth - investments - mortgagePrincipal;
  if (wealthRemainder < 0.005) wealthRemainder = 0;
  const wealthParts = [
    { name: "Investments", value: investments, color: ALLOCATION_COLORS.investments },
    { name: "Mortgage principal", value: mortgagePrincipal, color: ALLOCATION_COLORS.mortgage },
    { name: "Other wealth building", value: wealthRemainder, color: ALLOCATION_COLORS.otherWealth },
  ].filter((part) => part.value > 0.005);
  // "Builds wealth" is pushed by the saving branch, which decides whether it
  // hangs under Saving (normal case) or directly off Income (overspent case).
  const hasWealth = wealthParts.length > 0;
  if (!hasWealth) wealth = 0;
  // Reserve these names before spending categories are named, so a category
  // called "Investments" cannot steal the wealth part's node.
  for (const part of wealthParts) usedNames.add(part.name);

  // ---- Spending --------------------------------------------------------
  const sortedCategories = [...period.spending_categories]
    .filter((category) => category.total > 0.005)
    .sort((a, b) => b.total - a.total);
  const topCategories = Number.isFinite(maxCategories)
    ? sortedCategories.slice(0, maxCategories)
    : sortedCategories;
  const rest = Number.isFinite(maxCategories)
    ? sortedCategories.slice(maxCategories)
    : [];
  const otherCategoryTotal = rest.reduce((sum, category) => sum + category.total, 0);
  const categoryTotal = topCategories.reduce((sum, category) => sum + category.total, 0) +
    otherCategoryTotal;

  const spendingLeaves: {
    name: string;
    value: number;
    color: string;
    drillKey?: string;
    drillable?: boolean;
  }[] = [];
  topCategories.forEach((category, index) => {
    spendingLeaves.push({
      name: uniqueName(category.name, "category"),
      value: category.total,
      color: SPENDING_COLORS[index % SPENDING_COLORS.length],
      // The raw name is what the merchant-flow API returns; the displayed
      // name may carry a de-duplication suffix.
      drillKey: category.name,
    });
  });
  if (otherCategoryTotal > 0.005) {
    spendingLeaves.push({
      name: uniqueName("Other categories", "spending"),
      value: otherCategoryTotal,
      color: ALLOCATION_COLORS.otherCategory,
      // The fold has no merchant key, but its members can be listed.
      drillable: true,
    });
  }
  let unclassifiedSpending = spending - categoryTotal;
  if (unclassifiedSpending > 0.005) {
    spendingLeaves.push({
      name: "Uncategorized spending",
      value: unclassifiedSpending,
      color: ALLOCATION_COLORS.uncategorized,
    });
  } else if (unclassifiedSpending < -0.005) {
    // Category detail should never exceed the reported total; trust the detail.
    spending = categoryTotal;
    unclassifiedSpending = 0;
  }
  if (spendingLeaves.length === 0 && spending > 0.005) {
    spendingLeaves.push({
      name: "Uncategorized spending",
      value: spending,
      color: ALLOCATION_COLORS.uncategorized,
    });
  }
  if (spendingLeaves.length > 0) {
    nodes.push({
      name: "Spending",
      value: round2(spending),
      depth: 1,
      color: ALLOCATION_COLORS.spending,
    });
    for (const leaf of spendingLeaves) {
      nodes.push({
        name: leaf.name,
        value: round2(leaf.value),
        depth: 2,
        color: leaf.color,
        drillKey: leaf.drillKey,
        drillable: leaf.drillable,
      });
      links.push({ source: "Spending", target: leaf.name, value: round2(leaf.value) });
    }
  }

  // ---- Saving ----------------------------------------------------------
  // Everything the household kept is one thing called Saving: cash that stayed
  // put plus money moved into investments and mortgage principal. Spending is
  // the only other use of income, so Income -> {Spending, Saving} is exhaustive
  // and Saving's children explain what "kept" actually means.
  const retained = income - wealth - spending;
  const saving = Math.max(0, income - spending);
  const savingIsShort = wealth + Math.max(0, retained) > saving + 0.005;
  const wealthShown = wealth;

  const pushWealth = (depth: number) => {
    if (!hasWealth) return;
    nodes.push({
      name: "Builds wealth",
      value: round2(wealthShown),
      depth,
      color: ALLOCATION_COLORS.wealth,
    });
    for (const part of wealthParts) {
      nodes.push({ name: part.name, value: round2(part.value), depth: depth + 1, color: part.color });
      usedNames.add(part.name);
      links.push({ source: "Builds wealth", target: part.name, value: round2(part.value) });
    }
  };

  if (saving > 0.005) {
    nodes.push({
      name: "Saving",
      value: round2(saving),
      depth: 1,
      color: ALLOCATION_COLORS.saving,
    });
    links.push({ source: "Income", target: "Saving", value: round2(saving) });
    const wealthFromSaving = Math.min(wealthShown, saving);
    if (hasWealth && wealthFromSaving > 0.005) {
      pushWealth(2);
      links.push({ source: "Saving", target: "Builds wealth", value: round2(wealthFromSaving) });
    }
    const cashRetained = saving - (hasWealth ? wealthFromSaving : 0);
    if (cashRetained > 0.005) {
      nodes.push({
        name: "Cash retained",
        value: round2(cashRetained),
        depth: 2,
        color: ALLOCATION_COLORS.cash,
      });
      links.push({ source: "Saving", target: "Cash retained", value: round2(cashRetained) });
      caveats.push(
        "Cash retained is income that was neither spent nor moved to investments or mortgage principal. It is not investment growth.",
      );
    }
    if (spending > 0.005) {
      links.push({ source: "Income", target: "Spending", value: round2(spending) });
    }
  } else {
    // Nothing was saved: each bucket is funded by income and then by cash.
    const fundedWealth = Math.min(wealth, income);
    const fundedSpending = Math.min(spending, Math.max(0, income - fundedWealth));
    if (hasWealth) {
      pushWealth(1);
      if (fundedWealth > 0.005) {
        links.push({ source: "Income", target: "Builds wealth", value: round2(fundedWealth) });
      }
    }
    if (fundedSpending > 0.005) {
      links.push({ source: "Income", target: "Spending", value: round2(fundedSpending) });
    }
  }

  const outflow = wealth + spending;
  if (outflow > income + 0.005) {
    // Outflows exceed income: show how much of each bucket came from existing cash.
    const fundedWealth = Math.min(wealth, income);
    const fundedSpending = Math.min(spending, Math.max(0, income - fundedWealth));
    const cashUsed = outflow - fundedWealth - fundedSpending;
    if (cashUsed > 0.005) {
      nodes.push({
        name: "Cash reserves used",
        value: round2(cashUsed),
        depth: 0,
        color: ALLOCATION_COLORS.cashUsed,
      });
      const wealthFromCash = wealth - fundedWealth;
      const spendingFromCash = spending - fundedSpending;
      if (wealthFromCash > 0.005) {
        links.push({
          source: "Cash reserves used",
          target: "Builds wealth",
          value: round2(wealthFromCash),
        });
      }
      if (spendingFromCash > 0.005) {
        links.push({
          source: "Cash reserves used",
          target: "Spending",
          value: round2(spendingFromCash),
        });
      }
    }
    caveats.push(
      `Outflows exceeded income by ${money(Math.abs(income - outflow))}; the shortfall is drawn from existing cash.`,
    );
  }
  if (savingIsShort) {
    caveats.push(
      "Wealth building exceeds what was saved from income, so part of it was funded from existing cash.",
    );
  }

  if (period.is_partial) {
    caveats.push("This period is clipped to the selected date range and may be partial.");
  }
  if (wealth > 0.005) {
    caveats.push(
      "Wealth building counts transfers into investment accounts plus mortgage principal repaid; it is not investment growth.",
    );
    if (mortgagePrincipal > 0.005) {
      caveats.push(
        "Mortgage principal is the reduction in the mortgage balance. Interest, escrow, and fees remain spending.",
      );
    }
  } else {
    caveats.push("No wealth-building outflows were recorded in this period.");
  }

  // Bars carry their share of income so a wide band is readable as a number,
  // not just as a height. Cash reserves are outside income and get no share.
  for (const node of nodes) {
    if (node.name === "Income" || node.depth === 0) continue;
    if (typeof node.value === "number" && income > 0) {
      node.share = Math.max(0, Math.min(1, node.value / income));
    }
  }

  return { nodes, links, caveats: [...new Set(caveats)], shareOf: "income" };
}

/**
 * Narrow a graph to one node and everything downstream of it.
 *
 * Used by the click-to-drill-down view: the focused section becomes the root of
 * the rendered graph, so its branches can be read as the whole picture.
 * Depths are rebased to the focused node; caveats are carried through.
 */
export function focusSankey(
  graph: SankeyGraph,
  name: string,
): { graph: SankeyGraph; path: string[] } | null {
  const root = graph.nodes.find((node) => node.name === name);
  if (!root) return null;

  const parentOf = new Map<string, string>();
  for (const link of graph.links) {
    if (!parentOf.has(link.target)) parentOf.set(link.target, link.source);
  }

  const path = [name];
  const ancestors = new Set(path);
  let cursor = name;
  while (parentOf.has(cursor)) {
    const parent = parentOf.get(cursor)!;
    if (ancestors.has(parent)) break;
    ancestors.add(parent);
    path.unshift(parent);
    cursor = parent;
  }

  const keep = new Set<string>([name]);
  const queue = [name];
  while (queue.length > 0) {
    const current = queue.shift()!;
    for (const link of graph.links) {
      if (link.source === current && !keep.has(link.target)) {
        keep.add(link.target);
        queue.push(link.target);
      }
    }
  }

  const depthBase = root.depth ?? 0;
  const focusedValue = root.value ?? 0;
  const nodes = graph.nodes.filter((node) => keep.has(node.name)).map((node) => {
    const base = node.depth === undefined ? node : { ...node, depth: node.depth - depthBase };
    // Shares are recomputed against the focused section, so a category reads as
    // "59% of Spending" here instead of "42% of income" in the full view. The
    // focused root is the whole view, so it carries no share of itself.
    if (base.depth === 0) {
      const { share: _dropped, ...rootNode } = base;
      return rootNode;
    }
    if (focusedValue <= 0 || typeof node.value !== "number") return base;
    return { ...base, share: Math.max(0, Math.min(1, node.value / focusedValue)) };
  });
  const links = graph.links.filter(
    (link) => keep.has(link.source) && keep.has(link.target),
  );
  return { graph: { nodes, links, caveats: graph.caveats, shareOf: name }, path };
}

/**
 * One category broken down by merchant/payee — the deepest level of the
 * spending hierarchy. `expectedTotal` is the figure the parent level showed so
 * the graph can say, honestly, when the two disagree.
 */
export function buildMerchantBreakdown(
  categoryKey: string,
  flows: CategoryMerchantFlow[],
  options: {
    displayName?: string;
    limit?: number;
    expectedTotal?: number;
  } = {},
): SankeyGraph {
  const limit = options.limit ?? TOP_BREAKDOWN_MERCHANTS;
  const displayName = options.displayName ?? categoryKey;
  const rows = flows
    .filter((flow) => flow.category_name === categoryKey && flow.total > 0.005)
    .sort((a, b) => b.total - a.total);
  if (rows.length === 0) {
    return {
      nodes: [],
      links: [],
      caveats: [`No merchant-level detail for ${displayName} in this period.`],
    };
  }

  const total = rows.reduce((sum, row) => sum + row.total, 0);
  const top = rows.slice(0, limit);
  const folded = rows.slice(limit);
  const nodes: SankeyNode[] = [{ name: displayName, value: round2(total), depth: 0 }];
  const links: SankeyLink[] = [];
  top.forEach((row, index) => {
    nodes.push({
      name: row.merchant_name,
      value: round2(row.total),
      depth: 1,
      color: SPENDING_COLORS[index % SPENDING_COLORS.length],
      share: total > 0 ? round2(row.total / total) : undefined,
    });
    links.push({ source: displayName, target: row.merchant_name, value: round2(row.total) });
  });
  const other = folded.reduce((sum, row) => sum + row.total, 0);
  if (other > 0.005) {
    nodes.push({
      name: "Other merchants",
      value: round2(other),
      depth: 1,
      color: ALLOCATION_COLORS.otherCategory,
      share: total > 0 ? round2(other / total) : undefined,
    });
    links.push({ source: displayName, target: "Other merchants", value: round2(other) });
  }

  const caveats: string[] = [];
  if (folded.length > 0) {
    caveats.push(
      `Showing the ${limit} largest merchants; ${folded.length} smaller ${
        folded.length === 1 ? "merchant is" : "merchants are"
      } folded into "Other merchants".`,
    );
  }
  if (
    typeof options.expectedTotal === "number" &&
    Math.abs(options.expectedTotal - total) > 0.5
  ) {
    caveats.push(
      `Merchant totals (${money(total)}) differ from the ${displayName} figure ` +
        `(${money(options.expectedTotal)}) because the allocation view reclassifies ` +
        "mortgage principal and synthesized mortgage interest.",
    );
  }
  return { nodes, links, caveats, shareOf: displayName };
}

/**
 * A named group (e.g. "Other categories") expanded into its member categories.
 * Used when drilling into a fold that has no leaf of its own.
 */
export function buildCategoryGroupBreakdown(
  rootName: string,
  categories: IncomeAllocationCategory[],
): SankeyGraph {
  const rows = categories
    .filter((category) => category.total > 0.005)
    .sort((a, b) => b.total - a.total);
  if (rows.length === 0) {
    return {
      nodes: [],
      links: [],
      caveats: [`No category-level detail for ${rootName} in this period.`],
    };
  }

  const used = new Set([rootName]);
  const groupTotal = rows.reduce((sum, row) => sum + row.total, 0);
  const nodes: SankeyNode[] = [
    { name: rootName, value: round2(groupTotal), depth: 0 },
  ];
  const links: SankeyLink[] = [];
  rows.forEach((row, index) => {
    let name = row.name;
    if (used.has(name)) name = `${name} (category)`;
    used.add(name);
    nodes.push({
      name,
      value: round2(row.total),
      depth: 1,
      color: SPENDING_COLORS[index % SPENDING_COLORS.length],
      share: groupTotal > 0 ? round2(row.total / groupTotal) : undefined,
    });
    links.push({ source: rootName, target: name, value: round2(row.total) });
  });
  return { nodes, links, caveats: [], shareOf: rootName };
}

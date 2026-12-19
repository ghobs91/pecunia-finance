/**
 * Deterministic Sankey graph builders for the Spending page.
 *
 * Two views, both computed client-side from analytics API results:
 *  1. incomeToCategories: Income → essential / non-essential spending → categories
 *     (plus residual net cash flow)
 *  2. categoriesToMerchants: categories → merchants/payees
 *
 * Aggregation rules are deterministic: top-N categories by total, top-N
 * merchants per view; everything else folds into "Other" nodes.
 */

export type SankeySegmentType =
  | "income"
  | "investing"
  | "investment_contributions"
  | "mortgage_payments"
  | "other_investing"
  | "spending"
  | "essential"
  | "non_essential"
  | "category"
  | "other_categories"
  | "uncategorized"
  | "saving"
  | "cash_reserves"
  | "merchant"
  | "other_merchants";

/**
 * Semantic identity of a Sankey band, used to ask the backend for the
 * transactions behind it. Display names are de-duplicated for the chart, so
 * the band itself carries the raw key/category it came from.
 */
export interface SankeySegment {
  type: SankeySegmentType;
  category?: string;
  essential?: boolean;
  merchantId?: string | null;
  merchantName?: string;
  excludeCategories?: string[];
}

export interface SankeyNode {
  name: string;
  /** Queryable identity for the transactions behind this band. */
  segment?: SankeySegment;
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
  /**
   * Merchant row behind a merchant/payee band. Null (or absent) for payees
   * that were never resolved to a merchant, which have no editable default.
   */
  merchantId?: string | null;
  /**
   * How many merchants were folded into this band. A folded band stands for a
   * crowd, not one payee, so clicking it opens the categorizer for the whole
   * group instead of a single merchant.
   */
  foldedCount?: number;
  /** Category whose smaller merchants this band folds together. */
  foldedOf?: string;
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
  is_essential?: boolean;
}

export interface CategoryMerchantFlow {
  category_name: string;
  merchant_name: string;
  merchant_id?: string | null;
  total: number;
}

export interface IncomeAllocationCategory {
  name: string;
  total: number;
  is_essential?: boolean;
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
  investing_total: number;
  investment_contributions: number;
  mortgage_payments: number;
  spending_total: number;
  spending_essential?: number;
  spending_non_essential?: number;
  spending_categories: IncomeAllocationCategory[];
  saving_total: number;
  cash_reserves_used: number;
  unallocated: number;
  total_outflows: number;
  caveats?: string[];
}

export const TOP_CATEGORIES = 8;
export const TOP_MERCHANTS = 20;
export const TOP_ALLOCATION_CATEGORIES = 8;
export const TOP_BREAKDOWN_MERCHANTS = 12;

export const ESSENTIAL_COLOR = "#059669";
export const NON_ESSENTIAL_COLOR = "#f59e0b";
export const ESSENTIAL_GROUP_NAME = "Essential spending";
export const NON_ESSENTIAL_GROUP_NAME = "Non-essential spending";
export const OTHER_ESSENTIAL_NAME = "Other essential categories";
export const OTHER_NON_ESSENTIAL_NAME = "Other non-essential categories";

const ALLOCATION_COLORS = {
  income: "#0ea5e9",
  saving: "#22c55e",
  investing: "#14b8a6",
  investments: "#059669",
  mortgage: "#0d9488",
  otherInvesting: "#0891b2",
  spending: "#f59e0b",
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

  const sorted = [...categories].filter((c) => c.total > 0).sort((a, b) => b.total - a.total);
  const spending = sorted.reduce((s, c) => s + c.total, 0);
  const residual = income - spending;
  const usedNames = new Set([
    "Income",
    "Net cash flow (residual)",
    ESSENTIAL_GROUP_NAME,
    NON_ESSENTIAL_GROUP_NAME,
  ]);
  const uniqueName = (name: string) => {
    if (!usedNames.has(name)) {
      usedNames.add(name);
      return name;
    }
    let candidate = `${name} (category)`;
    let n = 2;
    while (usedNames.has(candidate)) candidate = `${name} (category ${n++})`;
    usedNames.add(candidate);
    return candidate;
  };

  const nodes: SankeyNode[] = [{ name: "Income", depth: 0 }];
  const links: SankeyLink[] = [];

  const groups = [
    {
      name: ESSENTIAL_GROUP_NAME,
      color: ESSENTIAL_COLOR,
      otherName: OTHER_ESSENTIAL_NAME,
      items: sorted.filter((c) => c.is_essential === true),
    },
    {
      name: NON_ESSENTIAL_GROUP_NAME,
      color: NON_ESSENTIAL_COLOR,
      otherName: OTHER_NON_ESSENTIAL_NAME,
      items: sorted.filter((c) => c.is_essential !== true),
    },
  ];

  for (const group of groups) {
    const groupTotal = group.items.reduce((sum, c) => sum + c.total, 0);
    if (groupTotal <= 0) continue;
    nodes.push({ name: group.name, value: round2(groupTotal), depth: 1, color: group.color });
    links.push({ source: "Income", target: group.name, value: round2(groupTotal) });

    const top = group.items.slice(0, TOP_CATEGORIES);
    const rest = group.items.slice(TOP_CATEGORIES);
    top.forEach((c, index) => {
      const displayName = uniqueName(c.category_name);
      nodes.push({
        name: displayName,
        value: round2(c.total),
        depth: 2,
        color: SPENDING_COLORS[index % SPENDING_COLORS.length],
        drillKey: c.category_name,
      });
      links.push({ source: group.name, target: displayName, value: round2(c.total) });
    });
    const otherTotal = rest.reduce((sum, c) => sum + c.total, 0);
    if (otherTotal > 0) {
      const otherName = uniqueName(group.otherName);
      nodes.push({
        name: otherName,
        value: round2(otherTotal),
        depth: 2,
        color: ALLOCATION_COLORS.otherCategory,
      });
      links.push({ source: group.name, target: otherName, value: round2(otherTotal) });
    }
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

  // Merchant bands are keyed by display name, but the editable entity is the
  // merchant row. Keep the strongest id we saw for each name.
  const merchantIds = new Map<string, string | null>();
  for (const f of flows) {
    const known = merchantIds.get(f.merchant_name);
    if (known === undefined || (known === null && f.merchant_id)) {
      merchantIds.set(f.merchant_name, f.merchant_id ?? null);
    }
  }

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
  const folded: Record<string, { count: number; category: string }> = {};
  for (const [cat, list] of byCat) {
    list.sort((a, b) => b.total - a.total);
    const topMerchants = list.slice(0, 4);
    const rest = list.slice(4);
    const restValue = rest.reduce((s, f) => s + f.total, 0);
    for (const m of topMerchants) {
      candidateLinks.push({ source: cat, target: m.merchant_name, value: round2(m.total) });
    }
    if (restValue > 0) {
      const target = `Other merchants · ${cat}`;
      folded[target] = { count: rest.length, category: cat };
      candidateLinks.push({ source: cat, target, value: round2(restValue) });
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
      const fold = folded[l.target];
      nodes.push({
        name: l.target,
        depth: 1,
        merchantId: merchantIds.get(l.target) ?? null,
        ...(fold ? { foldedCount: fold.count, foldedOf: fold.category } : {}),
      });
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
 * Income → (Investing | Spending | Saving) → detail nodes.
 *
 * Investing is money moved into assets: every mortgage payment plus
 * contributions to investment, retirement, and education savings accounts.
 * Spending is money that leaves the household. Saving is income left in
 * checking or savings after both.
 */
export function buildIncomeAllocationSankey(
  period: IncomeAllocationPeriod,
  options: {
    /**
     * How many spending categories to draw under Spending. `Infinity` draws
     * every category (used when drilling into the Spending branch).
     */
    maxCategories?: number;
    /**
     * Deepest level to draw (0 = sources only, 1 = sources → divisions).
     * A phone gets 1: deeper levels collapse into unreadable overlapping
     * labels, so each branch is drilled into on demand.
     */
    maxDepth?: number;
  } = {},
): SankeyGraph {
  const maxCategories = options.maxCategories ?? TOP_ALLOCATION_CATEGORIES;
  const maxDepth = options.maxDepth;
  const income = Math.max(0, period.income);
  const investing = Math.max(0, period.investing_total);
  const spending = Math.max(0, period.spending_total);
  const saving = Math.max(
    0,
    typeof period.saving_total === "number"
      ? period.saving_total
      : income - investing - spending,
  );
  const outflows = investing + spending;

  if (income <= 0.005 && outflows <= 0.005) {
    return {
      nodes: [],
      links: [],
      caveats: ["No income or outflows in this period, so there is no income allocation to draw."],
    };
  }

  const nodes: SankeyNode[] = [];
  const links: SankeyLink[] = [];
  const caveats: string[] = [];

  if (income > 0.005) {
    nodes.push({
      name: "Income",
      value: round2(income),
      depth: 0,
      color: ALLOCATION_COLORS.income,
      segment: { type: "income" },
    });
  }

  // Split the funding of each division between income and existing cash.
  const incomeToInvesting = Math.min(investing, income);
  const incomeToSpending = Math.min(spending, Math.max(0, income - incomeToInvesting));
  const incomeToSaving = Math.min(
    saving,
    Math.max(0, income - incomeToInvesting - incomeToSpending),
  );
  const cashToInvesting = Math.max(0, investing - incomeToInvesting);
  const cashToSpending = Math.max(0, spending - incomeToSpending);
  const cashUsed = cashToInvesting + cashToSpending;

  if (cashUsed > 0.005) {
    nodes.push({
      name: "Cash reserves used",
      value: round2(cashUsed),
      depth: 0,
      color: ALLOCATION_COLORS.cashUsed,
      segment: { type: "cash_reserves" },
    });
  }

  const usedNames = new Set([
    "Income",
    "Investing",
    "Spending",
    "Saving",
    "Cash reserves used",
    "Investment contributions",
    "Mortgage payments",
    "Other investing",
    ESSENTIAL_GROUP_NAME,
    NON_ESSENTIAL_GROUP_NAME,
    "Other categories",
  ]);
  const uniqueName = (name: string, suffix: string) => {
    if (!usedNames.has(name)) {
      usedNames.add(name);
      return name;
    }
    let candidate = `${name} (${suffix})`;
    let n = 2;
    while (usedNames.has(candidate)) candidate = `${name} (${suffix} ${n++})`;
    usedNames.add(candidate);
    return candidate;
  };

  const addFundingLinks = (target: string) => {
    if (target === "Investing") {
      if (incomeToInvesting > 0.005) {
        links.push({ source: "Income", target, value: round2(incomeToInvesting) });
      }
      if (cashToInvesting > 0.005) {
        links.push({ source: "Cash reserves used", target, value: round2(cashToInvesting) });
      }
    } else if (target === "Spending") {
      if (incomeToSpending > 0.005) {
        links.push({ source: "Income", target, value: round2(incomeToSpending) });
      }
      if (cashToSpending > 0.005) {
        links.push({ source: "Cash reserves used", target, value: round2(cashToSpending) });
      }
    } else if (target === "Saving" && incomeToSaving > 0.005) {
      links.push({ source: "Income", target, value: round2(incomeToSaving) });
    }
  };

  // ---- Investing -------------------------------------------------------
  if (investing > 0.005) {
    nodes.push({
      name: "Investing",
      value: round2(investing),
      depth: 1,
      color: ALLOCATION_COLORS.investing,
      segment: { type: "investing" },
    });
    addFundingLinks("Investing");

    let contributions = Math.max(0, period.investment_contributions);
    let mortgagePayments = Math.max(0, period.mortgage_payments);
    const detailSum = contributions + mortgagePayments;
    if (detailSum > investing + 0.005) {
      const scale = investing / detailSum;
      contributions *= scale;
      mortgagePayments *= scale;
    }
    const otherInvesting = Math.max(0, investing - contributions - mortgagePayments);
    const investingParts = [
      {
        name: "Investment contributions",
        value: contributions,
        color: ALLOCATION_COLORS.investments,
        segment: { type: "investment_contributions" } as SankeySegment,
      },
      {
        name: "Mortgage payments",
        value: mortgagePayments,
        color: ALLOCATION_COLORS.mortgage,
        segment: { type: "mortgage_payments" } as SankeySegment,
      },
      {
        name: "Other investing",
        value: otherInvesting,
        color: ALLOCATION_COLORS.otherInvesting,
        segment: { type: "other_investing" } as SankeySegment,
      },
    ].filter((part) => part.value > 0.005);
    for (const part of investingParts) {
      nodes.push({
        name: part.name,
        value: round2(part.value),
        depth: 2,
        color: part.color,
        segment: part.segment,
      });
      links.push({ source: "Investing", target: part.name, value: round2(part.value) });
    }
  }

  // ---- Spending --------------------------------------------------------
  if (spending > 0.005) {
    nodes.push({
      name: "Spending",
      value: round2(spending),
      depth: 1,
      color: ALLOCATION_COLORS.spending,
      segment: { type: "spending" },
    });
    addFundingLinks("Spending");

    const sortedCategories = [...period.spending_categories]
      .filter((category) => category.total > 0.005)
      .sort((a, b) => b.total - a.total);
    const categoryTotal = sortedCategories.reduce((sum, category) => sum + category.total, 0);
    let unclassifiedSpending = spending - categoryTotal;
    if (unclassifiedSpending < -0.005) {
      // Category detail should never exceed the reported total; trust the detail.
      unclassifiedSpending = 0;
    }

    const groups = [
      {
        name: ESSENTIAL_GROUP_NAME,
        color: ESSENTIAL_COLOR,
        otherName: OTHER_ESSENTIAL_NAME,
        categories: sortedCategories.filter((category) => category.is_essential === true),
        unclassified: 0,
        essential: true,
      },
      {
        name: NON_ESSENTIAL_GROUP_NAME,
        color: NON_ESSENTIAL_COLOR,
        otherName: OTHER_NON_ESSENTIAL_NAME,
        categories: sortedCategories.filter((category) => category.is_essential !== true),
        unclassified: Math.max(0, unclassifiedSpending),
        essential: false,
      },
    ];

    for (const group of groups) {
      const topCategories = Number.isFinite(maxCategories)
        ? group.categories.slice(0, maxCategories)
        : group.categories;
      const rest = Number.isFinite(maxCategories)
        ? group.categories.slice(maxCategories)
        : [];
      const otherCategoryTotal = rest.reduce((sum, category) => sum + category.total, 0);
      const groupTotal =
        topCategories.reduce((sum, category) => sum + category.total, 0) +
        otherCategoryTotal +
        group.unclassified;
      if (groupTotal <= 0.005) continue;

      nodes.push({
        name: group.name,
        value: round2(groupTotal),
        depth: 2,
        color: group.color,
        segment: {
          type: group.essential ? "essential" : "non_essential",
        },
      });
      links.push({ source: "Spending", target: group.name, value: round2(groupTotal) });

      const topCategoryNames = topCategories.map((category) => category.name);
      topCategories.forEach((category, index) => {
        const displayName = uniqueName(category.name, "category");
        nodes.push({
          name: displayName,
          value: round2(category.total),
          depth: 3,
          color: SPENDING_COLORS[index % SPENDING_COLORS.length],
          drillKey: category.name,
          segment: {
            type: "category",
            category: category.name,
            essential: category.is_essential === true,
          },
        });
        links.push({
          source: group.name,
          target: displayName,
          value: round2(category.total),
        });
      });
      if (otherCategoryTotal > 0.005) {
        const otherName = uniqueName(group.otherName, "spending");
        nodes.push({
          name: otherName,
          value: round2(otherCategoryTotal),
          depth: 3,
          color: ALLOCATION_COLORS.otherCategory,
          drillable: true,
          segment: {
            type: "other_categories",
            essential: group.essential,
            excludeCategories: topCategoryNames,
          },
        });
        links.push({
          source: group.name,
          target: otherName,
          value: round2(otherCategoryTotal),
        });
      }
      if (group.unclassified > 0.005) {
        const displayName = uniqueName("Uncategorized spending", "category");
        nodes.push({
          name: displayName,
          value: round2(group.unclassified),
          depth: 3,
          color: ALLOCATION_COLORS.uncategorized,
          segment: { type: "uncategorized" },
        });
        links.push({
          source: group.name,
          target: displayName,
          value: round2(group.unclassified),
        });
      }
    }
  }

  // ---- Saving ----------------------------------------------------------
  if (saving > 0.005) {
    nodes.push({
      name: "Saving",
      value: round2(saving),
      depth: 1,
      color: ALLOCATION_COLORS.saving,
      segment: { type: "saving" },
    });
    addFundingLinks("Saving");
  }

  if (cashUsed > 0.005) {
    caveats.push(
      `Outflows exceeded income by ${money(cashUsed)}; the shortfall came from existing cash reserves.`,
    );
  }
  if (period.is_partial) {
    caveats.push("This period is clipped to the selected date range and may be partial.");
  }
  if (investing > 0.005) {
    caveats.push(
      "Investing counts all mortgage payments plus transfers into investment, " +
        "retirement, and education savings accounts. It is money moved into assets, " +
        "not investment growth.",
    );
    if (period.mortgage_payments > 0.005) {
      caveats.push(
        "Mortgage payments include both principal and interest; they are not split.",
      );
    }
  } else {
    caveats.push("No investing outflows were recorded in this period.");
  }
  if (saving > 0.005) {
    caveats.push(
      "Saving is income left in checking and savings accounts after spending and investing.",
    );
  }

  // Bars carry their share of income so a wide band is readable as a number,
  // not just as a height. Sources outside income get no share.
  // Depth capping happens first so a dropped level cannot leave a dangling link.
  const visibleNodes =
    maxDepth === undefined
      ? nodes
      : nodes.filter((node) => (node.depth ?? 0) <= maxDepth);
  const visibleNames = new Set(visibleNodes.map((node) => node.name));
  const visibleLinks = links.filter(
    (link) => visibleNames.has(link.source) && visibleNames.has(link.target),
  );

  for (const node of visibleNodes) {
    if (node.name === "Income" || node.name === "Cash reserves used" || node.depth === 0) continue;
    if (typeof node.value === "number" && income > 0) {
      node.share = Math.max(0, Math.min(1, node.value / income));
    }
  }

  return {
    nodes: visibleNodes,
    links: visibleLinks,
    caveats: [...new Set(caveats)],
    shareOf: "income",
  };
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
      merchantId: row.merchant_id ?? null,
      segment: {
        type: "merchant",
        category: categoryKey,
        merchantId: row.merchant_id ?? null,
        merchantName: row.merchant_name,
      },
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
      foldedCount: folded.length,
      foldedOf: displayName,
      segment: {
        type: "other_merchants",
        category: categoryKey,
      },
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
        `(${money(options.expectedTotal)}) because the allocation view applies different ` +
        "categorization rules than merchant totals.",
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
      segment: {
        type: "category",
        category: row.name,
        essential: row.is_essential === true,
      },
    });
    links.push({ source: rootName, target: name, value: round2(row.total) });
  });
  return { nodes, links, caveats: [], shareOf: rootName };
}

/**
 * Height a Sankey needs so its label column does not overlap itself.
 *
 * ECharts sizes nodes from the flow values, not from the text beside them, so a
 * fixed container squeezes a long right-hand column (the "Spending → category"
 * and "category → merchant" views) until the 11px labels collide. Reserve the
 * wrapped label height per node in the busiest column and let the chart grow,
 * with the caller's height as the floor and a bounded factor so a phone does not
 * turn one chart into a multi-screen scroll.
 */
export const SANKEY_LABEL_CHARS_PER_LINE = 14;
export const SANKEY_LABEL_LINE_HEIGHT = 16;
const SANKEY_LABEL_ROW_PADDING = 8;
export const SANKEY_NODE_GAP = 10;
const SANKEY_CHART_PADDING = 24;

export function sankeyHeight(
  graph: SankeyGraph,
  { minHeight = 380, maxGrowth = 3 }: { minHeight?: number; maxGrowth?: number } = {},
): number {
  if (graph.nodes.length === 0) return minHeight;
  // The formatter appends "  27.0%" — six characters on top of the name.
  const busiest = new Map<number, { height: number; count: number }>();
  for (const node of graph.nodes) {
    const depth = node.depth ?? 0;
    const chars = node.name.length + (node.share === undefined ? 0 : 6);
    const lines = Math.max(1, Math.ceil(chars / SANKEY_LABEL_CHARS_PER_LINE));
    const reserved = lines * SANKEY_LABEL_LINE_HEIGHT + SANKEY_LABEL_ROW_PADDING;
    const column = busiest.get(depth) ?? { height: 0, count: 0 };
    busiest.set(depth, { height: column.height + reserved, count: column.count + 1 });
  }
  const needed = Math.max(
    ...[...busiest.values()].map(
      ({ height, count }) =>
        height + SANKEY_NODE_GAP * Math.max(0, count - 1) + SANKEY_CHART_PADDING,
    ),
  );
  return Math.round(Math.min(Math.max(minHeight, needed), minHeight * maxGrowth));
}

/**
 * Whether a node's label fits the band ECharts drew for it.
 *
 * Node heights follow the values, and a label is vertically centred, so the text
 * may spill half a node gap above and below its band. A long bank descriptor
 * ("ALLY ALLY PAYMT ACH WEB-RECUR xxxxxxxx2517") wraps to three or four 16px
 * lines and cannot fit the 20px band a small flow earns — drawing it anyway is
 * what turned the labels into a grey smear. The tooltip and the tables below the
 * chart still carry those names.
 */
export function sankeyLabelFits(name: string, bandHeight: number): boolean {
  const lines = Math.max(1, Math.ceil(name.length / SANKEY_LABEL_CHARS_PER_LINE));
  return bandHeight + SANKEY_NODE_GAP >= lines * SANKEY_LABEL_LINE_HEIGHT;
}

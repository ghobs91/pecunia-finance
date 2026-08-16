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
  depth?: 0 | 1 | 2;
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

export const TOP_CATEGORIES = 8;
export const TOP_MERCHANTS = 20;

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
    nodes.push({ name: c.category_name, depth: 1 });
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
      nodes.push({ name: cat, depth: 0 });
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

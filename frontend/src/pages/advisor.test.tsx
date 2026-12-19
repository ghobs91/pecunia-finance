import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import AdvisorPage from "@/pages/advisor";
import type {
  AllocationPlan,
  AdvisorProfileResponse,
  SavingsReview,
  TaxBreakPlan,
  TaxBreakReview,
} from "@/lib/types";

const get = vi.fn();
const post = vi.fn();
const del = vi.fn();
vi.mock("@/lib/api", () => ({
  api: {
    get: (...args: unknown[]) => get(...args),
    post: (...args: unknown[]) => post(...args),
    del: (...args: unknown[]) => del(...args),
    put: vi.fn(),
  },
}));

const derived: AdvisorProfileResponse["derived"] = {
  as_of: "2026-11-30",
  profile_exists: true,
  age: 39,
  years_to_retirement: 26,
  retirement_age: 65,
  risk_tolerance: "moderate",
  dependents: 1,
  monthly_income: 5235.58,
  monthly_essential: 3517.32,
  monthly_expenses: 3909.11,
  monthly_surplus: 1326.47,
  savings_rate: 0.2534,
  checking_balance: 13052.39,
  savings_balance: 25826.64,
  invested_balance: 61717.33,
  total_cash: 38879.03,
  checking_buffer_months: 1,
  target_emergency_months: 6,
  data_months_observed: 12,
  sources: { income: "measured" },
};

const profileResponse: AdvisorProfileResponse = {
  profile: {
    birth_year: 1987,
    partner_birth_year: null,
    retirement_age: 65,
    risk_tolerance: "moderate",
    dependents: 1,
    annual_income_override: null,
    essential_monthly_override: null,
    checking_buffer_months: 1,
    target_emergency_months: 6,
    notes: null,
  },
  derived,
};

const savings: SavingsReview = {
  inputs: {},
  date_range: { start: "2025-12-01", end: "2026-11-30" },
  metrics: {
    months_observed: 12,
    monthly_spending: 3909.11,
    monthly_essential: 3517.32,
    monthly_discretionary: 379.31,
    discretionary_share: 0.097,
    annual_income: 62826.96,
    savings_rate: 0.2534,
    opportunity_count: 1,
    potential_monthly_conservative: 226.83,
    potential_annual_conservative: 2721.94,
    potential_monthly_full: 377.28,
    potential_annual_full: 4527.39,
    projected_savings_rate_conservative: 0.2967,
    opportunities: [
      {
        id: "subscription_review:netflix",
        kind: "subscription_review",
        title: "Netflix — $15.49/mo",
        category: "Subscriptions",
        merchant: "Netflix",
        frequency: "monthly",
        current_monthly: 15.49,
        current_annual: 185.88,
        potential_monthly: 15.49,
        potential_annual: 185.88,
        confidence: "high",
        evidence: ["Recurring charge seen in 12 of the last 12 months."],
        scenario: "Cancel this charge.",
        counted_toward_total: true,
      },
    ],
    by_kind: [{ kind: "subscription_review", count: 1, potential_annual: 185.88 }],
  },
  caveats: ["Potential savings are arithmetic on your own transactions."],
  methodology: "Recurring charges plus year-over-year category growth.",
};

const plan: AllocationPlan = {
  metrics: {
    profile: derived,
    cash: {
      checking_target: 3517.32,
      checking_balance: 13052.39,
      checking_gap: 0,
      savings_target: 21103.92,
      savings_balance: 25826.64,
      savings_gap: 0,
      emergency_months: 6,
      months_covered: 11.05,
      cash_surplus_above_targets: 14257.79,
      deployable_now: 14257.79,
    },
    risk: {
      target_volatility: 0.17,
      horizon_band: "25+ years to retirement",
      expected_return: 0.0823,
      volatility: 0.1686,
      cagr: 0.0688,
      worst_year: -0.3113,
      max_drawdown: -0.4741,
    },
    target_allocation: {
      buckets: [
        {
          key: "checking",
          label: "Checking",
          current: 13052.39,
          target: 3517.32,
          change: -9535.07,
          current_share: 0.1297,
          target_share: 0.035,
          drift: -0.0947,
        },
        {
          key: "high_yield_savings",
          label: "High-yield savings",
          current: 25826.64,
          target: 21103.92,
          change: -4722.72,
          current_share: 0.2567,
          target_share: 0.2098,
          drift: -0.0469,
        },
        {
          key: "taxable_index",
          label: "S&P 500 index (taxable)",
          current: 51000,
          target: 65257.79,
          change: 14257.79,
          current_share: 0.507,
          target_share: 0.6487,
          drift: 0.1417,
        },
        {
          key: "retirement",
          label: "Retirement accounts",
          current: 10717.33,
          target: 10717.33,
          change: 0,
          current_share: 0.1065,
          target_share: 0.1065,
          drift: 0,
        },
      ],
      total_current: 100596.36,
      total_target: 100596.36,
      note: "Checking and savings are policy targets.",
    },
    goals: [
      {
        goal_id: "g1",
        name: "Emergency fund",
        state: "on_track",
        required_monthly: 382.64,
        funded_monthly: 382.64,
      },
    ],
    waterfall: [
      { step: "Emergency fund", monthly: 0, detail: "Emergency fund is already at target." },
      { step: "Long-term investing", monthly: 420.3, detail: "Everything left." },
    ],
    projection: {
      horizon_years: 26,
      initial: 75975.12,
      monthly_contribution: 420.3,
      deterministic_real_at_horizon: 1501540,
      deterministic_real_at_10y: 366417,
      goal_coverage_ratio: 2.1,
      bootstrap_real: {
        p10: 847507,
        p50: 1604088,
        p90: 2993682,
        all_cash_p50: 514878,
        note: "Block bootstrap over 1928–2025.",
      },
    },
    rolling_10y_real: { p10: 0.0133, p50: 0.0553, p90: 0.0868 },
    monthly_surplus: 1326.47,
    monthly_investing: 420.3,
    warnings: [
      "Income is measured from transactions over the last 12 complete months, not entered directly; irregular income can distort the contribution plan.",
    ],
  },
  caveats: ["Historical returns are US-only and backward-looking."],
  methodology: "Cash targets from the profile; frontier from the committed history.",
};

const tax: TaxBreakReview = {
  name: "tax_break_opportunities",
  date_range: { start: "2026-01-01", end: "2026-12-31" },
  metrics: {
    tax_year: 2026,
    as_of: "2026-11-30",
    counts: { high: 1, medium: 0, review: 1, total: 2, dismissed: 0 },
    catalog: {
      title: "Every federal tax break, 2026",
      updated: "2026-12-06",
      count: 386,
      sections: ["A full-time job", "Children"],
      source_url: "https://everytaxbreak.com/breaks.md",
      license: "CC BY 4.0",
      attribution: "Every federal tax break, everytaxbreak.com (CC BY 4.0)",
    },
    facts: {
      annual_income: 62832,
      measured_income: 62832,
      max_age: 39,
      dependents: 1,
      partner_present: false,
      properties: [],
      balances: { brokerage: 59808 },
      tax_year_to_date: { dividend: 274, interest: 0, realized_gains: 0 },
      spending_tags: { Healthcare: 119 },
      account_types: ["checking", "savings", "credit_card", "brokerage"],
    },
    sections: [
      { section: "A full-time job", count: 1 },
      { section: "Kids and family", count: 1 },
    ],
    tier_labels: {
      high: "Strong matches",
      medium: "Worth checking",
      review: "Needs facts only you know",
    },
    treatment: "Federal only. Information, not tax advice.",
    opportunities: [
      {
        id: "401k-contribution-limit",
        title: "401(k) contribution limit",
        tier: "medium",
        tier_label: "Worth checking",
        why: ["Income is $62,832 (measured, annualized)."],
        summary: "Up to $24,500 of pay goes in before tax. Up to $9,065 a year on $24,500 of pay.",
        deadline: "Dec 31",
        url: "https://everytaxbreak.com/401k-contribution-limit.md",
        irc: "IRC 402(g)",
        section: "A full-time job",
        catalog_max_savings: 9065,
        dismissed: false,
        benefit: {
          kind: "deferral",
          label: "Pre-tax 401(k) deferral",
          amount: 24500,
          cap: 24500,
          note: "Assumes an employer plan is available.",
          selectable: true,
          selected: false,
          disabled: false,
          disabled_reason: null,
          estimated_savings: 2940,
        },
      },
      {
        id: "child-tax-credit",
        title: "Child tax credit",
        tier: "high",
        tier_label: "Strong matches",
        why: ["1 dependent(s) are recorded on the profile."],
        summary: "Up to $2,200 per qualifying child.",
        deadline: "Apr 15",
        url: "https://everytaxbreak.com/child-tax-credit.md",
        irc: "IRC 24(h)",
        section: "Kids and family",
        catalog_max_savings: 2200,
        dismissed: false,
        benefit: {
          kind: "credit",
          label: "Child tax credit",
          amount: 2200,
          cap: null,
          note: "Assumes a qualifying child under 17.",
          selectable: true,
          selected: false,
          disabled: false,
          disabled_reason: null,
          estimated_savings: 2200,
        },
      },
    ],
  },
  caveats: ["Catalog amounts are top-rate illustrations, not household savings."],
  methodology: "Rules over the household's recorded facts; amounts are not computed.",
};

function taxPlan(selected: string[]): TaxBreakPlan {
  const has401k = selected.includes("401k-contribution-limit");
  const hasCtc = selected.includes("child-tax-credit");
  const items = {
    "401k-contribution-limit": {
      ...tax.metrics.opportunities[0].benefit!,
      selected: has401k,
      disabled: hasCtc,
      disabled_reason: hasCtc ? "Cannot combine with Child tax credit." : null,
      estimated_savings: has401k ? 2940 : 0,
    },
    "child-tax-credit": {
      ...tax.metrics.opportunities[1].benefit!,
      selected: hasCtc,
      estimated_savings: hasCtc ? 2200 : 0,
    },
  };
  return {
    tax_year: 2026,
    filing_status: "single",
    filing_label: "single",
    marginal_rate: 0.12,
    taxable_income: 46732,
    tax_before: 5340,
    tax_after: 5340 - (has401k ? 2940 : 0) - (hasCtc ? 2200 : 0),
    total_savings: (has401k ? 2940 : 0) + (hasCtc ? 2200 : 0),
    selected,
    items,
    assumptions: ["2026 federal brackets and standard deduction."],
  };
}

function renderPage(planOverride: AllocationPlan = plan) {
  get.mockImplementation((path: string) => {
    if (path === "/advisor/profile") return Promise.resolve(profileResponse);
    if (path === "/advisor/savings-opportunities") return Promise.resolve(savings);
    if (path === "/advisor/allocation-plan") return Promise.resolve(planOverride);
    if (path === "/advisor/tax-breaks") return Promise.resolve(tax);
    return Promise.reject(new Error(`unexpected path ${path}`));
  });
  post.mockImplementation((path: string, body?: { selected?: string[] }) => {
    if (path === "/advisor/tax-breaks/plan") return Promise.resolve(taxPlan(body?.selected ?? []));
    if (path.endsWith("/dismiss")) return Promise.resolve(undefined);
    return Promise.reject(new Error(`unexpected path ${path}`));
  });
  del.mockImplementation((path: string) => {
    if (path.endsWith("/dismiss")) return Promise.resolve(undefined);
    return Promise.reject(new Error(`unexpected path ${path}`));
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AdvisorPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("AdvisorPage", () => {
  it("renders savings totals and formatted percentages once", async () => {
    renderPage();
    expect(await screen.findByText("$2,722")).toBeInTheDocument();
    expect(screen.getByText("$4,527")).toBeInTheDocument();
    // Regression guard: shares arrive as fractions and must not be multiplied twice.
    expect(screen.getByText("9.7%")).toBeInTheDocument();
    expect(screen.getByText("25.3%")).toBeInTheDocument();
    expect(screen.queryByText("970.0%")).not.toBeInTheDocument();
    expect(await screen.findByText("Netflix — $15.49/mo")).toBeInTheDocument();
  });

  it("shows the account target and its projection statistics", async () => {
    renderPage();
    const tab = await screen.findByRole("tab", { name: "Allocation plan" });
    fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
    fireEvent.click(tab);
    await screen.findByText("Target allocation");
    expect(screen.getAllByText("S&P 500 index (taxable)").length).toBeGreaterThan(0);
    expect(screen.getAllByText("65%").length).toBeGreaterThan(0);
    expect(screen.getByText("8.2%")).toBeInTheDocument();
    expect(screen.getByText("-31.1%")).toBeInTheDocument();
    expect(screen.getByText("$1,604,088")).toBeInTheDocument();
    expect(screen.getByText("add $14,258")).toBeInTheDocument();
    expect(screen.getByText(/not a recommendation of which stocks or bonds/)).toBeInTheDocument();
  });

  it("shows the tax-break catalog grouped by section with evidence", async () => {
    renderPage();
    const tab = await screen.findByRole("tab", { name: "Tax breaks" });
    fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
    fireEvent.click(tab);

    expect(await screen.findByText("Child tax credit")).toBeInTheDocument();
    expect(screen.getAllByText("Strong matches").length).toBeGreaterThan(0);
    expect(screen.getByText("1 dependent(s) are recorded on the profile.")).toBeInTheDocument();
    expect(screen.getByText("Up to $9,065 at the top rate")).toBeInTheDocument();
    expect(screen.getByText(/top tax rate, not savings calculated for you/)).toBeInTheDocument();
    expect(screen.getByText("386")).toBeInTheDocument();
  });

  it("updates the live estimate as breaks are selected and hides a dismissed match", async () => {
    renderPage();
    const tab = await screen.findByRole("tab", { name: "Tax breaks" });
    fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
    fireEvent.click(tab);

    const ctc = await screen.findByLabelText("Include Child tax credit in the estimate");
    fireEvent.click(ctc);
    expect(await screen.findByText("Cannot combine with Child tax credit.")).toBeInTheDocument();
    expect((await screen.findAllByText(/\$2,200/)).length).toBeGreaterThan(0);

    const notApplicable = screen.getAllByRole("button", { name: "Not applicable" })[1];
    fireEvent.click(notApplicable);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/advisor/tax-breaks/child-tax-credit/dismiss"));
  });

  it("shows balances by account type when investment holdings are missing", async () => {
    const noHoldings: AllocationPlan = {
      ...plan,
      metrics: {
        ...plan.metrics,
        target_allocation: {
          ...plan.metrics.target_allocation,
          buckets: [
            plan.metrics.target_allocation.buckets[0],
            plan.metrics.target_allocation.buckets[1],
            {
              key: "taxable_index",
              label: "S&P 500 index (taxable)",
              current: 84000,
              target: 98257.79,
              change: 14257.79,
              current_share: 0.3715,
              target_share: 0.4345,
              drift: 0.063,
            },
            {
              key: "retirement",
              label: "Retirement accounts",
              current: 103264.84,
              target: 103264.84,
              change: 0,
              current_share: 0.4566,
              target_share: 0.4566,
              drift: 0,
            },
          ],
          total_current: 226143.87,
          total_target: 226143.87,
        },
      },
    };
    renderPage(noHoldings);
    const tab = await screen.findByRole("tab", { name: "Allocation plan" });
    fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
    fireEvent.click(tab);

    expect((await screen.findAllByText("Retirement accounts")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("$103,265").length).toBeGreaterThan(0);
    expect(screen.queryByText(/No asset mix to compare yet/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Unclassified/)).not.toBeInTheDocument();
  });
});

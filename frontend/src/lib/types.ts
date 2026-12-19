/** Types mirroring the backend API (see backend/app/schemas + analytics envelopes). */

export interface User {
  id: string;
  email: string;
  display_name: string;
  role: "owner" | "member" | "viewer";
  household_id: string;
}

export interface Account {
  id: string;
  household_id: string;
  institution_id: string | null;
  name: string;
  type: string;
  subtype: string | null;
  currency: string;
  account_number_last4: string | null;
  source_account_id: string | null;
  current_balance: number | null;
  is_active: boolean;
  exclude_from_reports: boolean;
  opened_at: string | null;
  closed_at: string | null;
  masked_number: string;
  institution_name: string | null;
}

export interface Category {
  id: string;
  name: string;
  parent_id: string | null;
  kind: "expense" | "income" | "transfer" | "uncategorized";
  is_essential: boolean;
  exclude_from_reports: boolean;
  color: string | null;
}

export interface Institution {
  id: string;
  name: string;
  website: string | null;
  connector_type: string;
  /** Set for a bank discovered by a multi-institution connector; null for the credential holder. */
  parent_institution_id: string | null;
  is_active: boolean;
}

export interface ConnectorStatus {
  institution_id: string;
  connector: string;
  configured: boolean;
  supported: boolean;
  /** Which credential is stored: a claimed access URL (current) or a legacy setup token. */
  credential?: "access_url" | "setup_token" | "unreadable" | null;
  last_sync: {
    id: string;
    source_type: string;
    rows_imported: number;
    rows_duplicate: number;
    rows_error: number;
    created_at: string | null;
  } | null;
}

export interface SyncSummary {
  institution_id: string;
  connector: string;
  synced_at: string;
  provider_errors: string[];
  source_accounts_found: number;
  accounts_synced: number;
  accounts_created: {
    account_id: string;
    name: string;
    source_id: string;
    inferred_type: string;
    balance: string | null;
    balance_date: string | null;
  }[];
  transactions_imported: number;
  transactions_duplicate: number;
  transaction_errors: number;
  balances_updated: number;
  accounts_reassigned: {
    account_id: string;
    name: string;
    institution_id: string;
    institution_name: string;
  }[];
  unmatched_source_accounts: {
    source_id: string | null;
    name: string;
    reason: string;
  }[];
}

export interface Transaction {
  id: string;
  account_id: string;
  posted_date: string;
  authorized_date: string | null;
  amount: number;
  currency: string;
  merchant_id: string | null;
  merchant_name: string | null;
  payee: string | null;
  original_description: string | null;
  category_id: string | null;
  category_name: string | null;
  category_source: string;
  split_count: number;
  is_transfer: boolean;
  status: string;
  is_recurring: boolean;
  source_transaction_id: string | null;
  refund_of_id?: string | null;
  refund_of_payee?: string | null;
  refund_of_date?: string | null;
  refund_of_amount?: number | null;
  import_batch_id: string | null;
  notes: string | null;
}

/** The deterministic analytics envelope returned by every /api/analytics endpoint. */
export interface Split {
  category_id: string | null;
  amount: number;
  notes?: string | null;
}

export interface CategorizationRule {
  id: string;
  household_id: string;
  merchant_id: string | null;
  description_pattern: string | null;
  category_id: string;
  category_name: string | null;
  priority: number;
  is_active: boolean;
  created_at: string | null;
  match_count: number;
}

export interface RulePreview {
  pattern: string;
  matches: number;
  examples: {
    transaction_id: string;
    posted_date: string;
    payee: string;
    amount: number;
    category_id: string | null;
  }[];
}

export interface RuleApplyResult {
  evaluated: number;
  matched: number;
  dry_run: boolean;
  sample: {
    transaction_id: string;
    posted_date: string;
    payee: string | null;
    amount: number;
    category: string;
    rule: string | null;
  }[];
  per_rule: Record<string, number>;
}

export interface RecurringCandidate {
  account_id: string | null;
  merchant_id: string | null;
  name: string;
  distinct_months: number;
  transaction_count: number;
  average_amount: number | null;
  last_date: string | null;
  suggested_frequency: string | null;
  latest_transactions: { id: string; date: string; amount: number }[];
}

export interface RecurringRule {
  id: string;
  account_id: string | null;
  account_name: string | null;
  merchant_id: string | null;
  category_id: string | null;
  category_name: string | null;
  description_pattern: string | null;
  expected_amount: number | null;
  amount_tolerance: number;
  frequency: string;
  day_of_month: number | null;
  confidence: number;
  last_matched_date: string | null;
  next_expected_date: string | null;
  is_active: boolean;
  source: string;
  status: string | null;
}

export interface RecurringOverview {
  candidates: RecurringCandidate[];
  rules: RecurringRule[];
  dismissed_count: number;
}

export interface ManagedMerchant {
  id: string;
  name: string;
  default_category_id: string | null;
  category_name: string | null;
  exclude_from_reports: boolean;
  transaction_count: number;
}

export interface MerchantAccountSummary {
  id: string;
  name: string;
  transaction_count: number;
  total: number;
}

export interface MerchantDescriptorSummary {
  text: string;
  transaction_count: number;
  last_seen: string | null;
}

/** GET /merchants/{id}?start_date&end_date — the merchant sheet payload. */
export interface MerchantDetail extends ManagedMerchant {
  first_seen: string | null;
  last_seen: string | null;
  period_transactions: number;
  period_total: number;
  uncategorized_transactions: number;
  accounts: MerchantAccountSummary[];
  descriptors: MerchantDescriptorSummary[];
}

export interface AlertItem {
  key: string;
  kind: string;
  severity: "high" | "medium" | "low";
  title: string;
  detail: string;
  amount: number | null;
  date: string | null;
  route: string;
  evidence: Record<string, unknown>;
}

export interface AlertsResponse extends AnalyticResult {
  metrics: {
    alerts: AlertItem[];
    counts: { high: number; medium: number; low: number };
    total: number;
    kinds: string[];
  };
}

export interface AnalyticResult {
  name: string;
  inputs: Record<string, unknown>;
  date_range: { start: string | null; end: string | null };
  included_accounts: { id?: string; name: string; type?: string }[];
  excluded_accounts: { id?: string; name: string; type?: string; exclusion_reason?: string }[];
  metrics: Record<string, unknown>;
  caveats: string[];
  methodology: string;
}

export interface AccountRef {
  id: string;
  name: string;
  type: string;
  is_liability?: boolean;
  balance?: number | null;
}

export interface OverviewResponse {
  period: { start: string; end: string };
  /** Date the balances in this payload belong to: the range end, capped at today. */
  as_of: string;
  balances_are_historical: boolean;
  /** Headline: cash + investments + retirement + property equity. */
  total_assets: TotalAssets;
  net_worth: { net_worth: number | null; assets: number | null; liabilities: number | null };
  cash_available: number | null;
  investment_value: number | null;
  liabilities: number | null;
  cash_flow: {
    income: number;
    expenses: number;
    net_cash_flow: number;
    transaction_count: number;
    is_complete_period: boolean;
    /** Earliest/latest posted transaction on record for the household. */
    coverage_start: string | null;
    coverage_end: string | null;
    /** Months in the requested range vs months that actually contain transactions. */
    months_in_range: number;
    months_with_data: number;
    /** Months containing income, and the first date income appears at all. */
    months_with_income: number;
    income_starts: string | null;
    missing_months: string[];
  };
  savings_rate: { savings_rate: number | null; income: number; expenses: number; net_cash_flow: number };
  data_freshness: { overall_quality: string; latest_import_at: string | null; issues: string[] };
  methodology: Record<string, string>;
  caveats: string[];
}

export interface AssetBreakdownRow {
  key: string;
  label: string;
  value: number;
}

export interface PropertySummary {
  property_id: string;
  name: string;
  market_value: number | null;
  mortgage_balance: number | null;
  equity: number | null;
  market_value_as_of: string | null;
  market_value_source: string | null;
  mortgage_linked: boolean;
}

export interface TotalAssets {
  total_assets: number;
  cash: number;
  investments: number;
  retirement: number;
  other_assets: number;
  property_equity: number;
  property_value: number;
  mortgage_balance: number;
  other_liabilities: number;
  net_worth: number;
  property_count: number;
  valued_property_count: number;
  breakdown: AssetBreakdownRow[];
  properties: PropertySummary[];
}

export interface Property {
  id: string;
  name: string;
  address: string;
  address_line1: string;
  address_line2: string | null;
  city: string;
  state: string;
  postal_code: string;
  country: string;
  apn: string | null;
  latitude: number | null;
  longitude: number | null;
  market_value: number | null;
  market_value_source: string | null;
  market_value_as_of: string | null;
  mortgage_account_id: string | null;
  mortgage_account_name: string | null;
  mortgage_balance: number | null;
  equity: number | null;
  last_synced_at: string | null;
  last_sync_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface RealtyConfig {
  configured: boolean;
  api_key_present: boolean;
  zillow_base_url: string;
  redfin_base_url: string;
  usable_for_valuation: boolean;
}

export interface RealtyProviderCheck {
  provider: string;
  path: string;
  ok: boolean;
  status_code: number | null;
  message: string | null;
}

export interface RealtyCheck {
  key_ok: boolean;
  providers: RealtyProviderCheck[];
  summary: string;
}

export interface SpendingCategoryRow {
  category_id: string | null;
  category_name: string;
  is_essential: boolean;
  category_group: "essential" | "non_essential";
  total: number;
  transaction_count: number;
  share_of_spending: number | null;
  essential_share: number | null;
}

export interface SpendingMerchantRow {
  merchant_id: string | null;
  merchant_name: string;
  total: number;
  transaction_count: number;
  share_of_spending: number | null;
}

export interface Budget {
  id: string;
  name: string;
  category_id: string | null;
  category_name: string | null;
  amount: number;
  period: string;
  is_active: boolean;
  rollover: boolean;
  notes: string | null;
}

export interface BudgetStatusRow {
  budget_id: string;
  category_id: string | null;
  name: string;
  amount: number;
  spent: number;
  remaining: number;
  percent_used: number | null;
  pace: number;
  pace_delta: number;
  projected_spend: number;
  status: "over" | "watch" | "on_track";
  is_overall: boolean;
}

export interface BudgetStatus {
  month: string;
  is_current_month: boolean;
  days_in_month: number;
  days_elapsed: number;
  budgets: BudgetStatusRow[];
  total_spending: number;
  budgeted_amount: number;
  spent_against_budgets: number;
  unbudgeted: { category_id: string | null; name: string; spent: number }[];
  unbudgeted_spending: number;
  over_count: number;
  watch_count: number;
  has_overall_budget: boolean;
}

export interface SpendingResponse {
  period: { start: string; end: string };
  by_category: AnalyticResult & {
    metrics: {
      total_spending: number;
      essential_spending: number;
      non_essential_spending: number;
      essential_share: number | null;
      non_essential_share: number | null;
      categories: SpendingCategoryRow[];
    };
  };
  by_merchant: AnalyticResult & { metrics: { total_spending: number; merchants: SpendingMerchantRow[] } };
  growth: AnalyticResult;
  concentration: AnalyticResult;
  methodology: Record<string, string>;
  caveats: string[];
}

export interface CashPlanningResponse {
  reserve_position: AnalyticResult;
  essential_spend: AnalyticResult;
  projection: AnalyticResult;
  cash_allocation: AnalyticResult;
  recurring: AnalyticResult;
  methodology: Record<string, string>;
  caveats: string[];
}

export interface InvestmentsResponse {
  allocation: AnalyticResult;
  drift: AnalyticResult;
  performance: AnalyticResult;
  data_quality: AnalyticResult;
  methodology: Record<string, string>;
  caveats: string[];
}

export interface Policy {
  id: string;
  target_months: number;
  included_account_types: string[];
  brokerage_cash_fraction: number;
  notes: string | null;
}

export type Role = "owner" | "member" | "viewer";

export interface Member {
  id: string;
  email: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  created_at: string | null;
  last_login_at: string | null;
}

export interface HouseholdSummary {
  id: string;
  name: string;
  currency: string;
  timezone: string;
  member_count: number;
  account_count: number;
}

export interface Goal {
  id: string;
  name: string;
  goal_type: string;
  target_amount: number | null;
  target_date: string | null;
  account_id: string | null;
  account_name: string | null;
  notes: string | null;
  status: string;
}

export interface GoalProgress {
  goal_id: string;
  name: string;
  goal_type: string;
  status: string;
  state:
    | "reached"
    | "on_track"
    | "behind"
    | "overdue"
    | "no_deadline"
    | "no_target"
    | "not_linked"
    | "achieved"
    | "archived"
    | "paused";
  target_amount: number | null;
  target_date: string | null;
  account_id: string | null;
  account_name: string | null;
  current_amount: number | null;
  remaining_amount: number | null;
  progress: number | null;
  months_left: number | null;
  required_monthly: number | null;
  average_monthly_saving: number | null;
  projected_completion: string | null;
}

export interface GoalProgressResponse extends AnalyticResult {
  metrics: {
    goals: GoalProgress[];
    goal_count: number;
    active_count: number;
    reached_count: number;
    behind_count: number;
    overdue_count: number;
    unlinked_count: number;
    required_monthly_total: number;
    target_total: number;
    current_total: number;
  };
}

export interface AllocationTarget {
  id: string;
  name: string;
  asset_class: string;
  target_percent: number;
  is_active: boolean;
}

export interface ImportBatchOut {
  id: string;
  source_type: string;
  file_name: string | null;
  account_id: string | null;
  status: string;
  rows_total: number;
  rows_imported: number;
  rows_duplicate: number;
  rows_error: number;
  created_at: string;
  completed_at: string | null;
}

export interface ImportMapping {
  id: string;
  name: string;
  institution_id: string | null;
  account_id: string | null;
  config: ImportConfig;
  is_default: boolean;
}

/** Column-mapping config shared by the import wizard and backend. */
export interface ImportConfig {
  account_id?: string | null;
  institution_id?: string | null;
  columns: Record<string, string | null>;
  date_format: string;
  amount_mode: "signed" | "debit_credit";
  debit_negative?: boolean;
  skip_rows?: number;
  invert_amounts?: boolean;
}

export interface PreviewRow {
  row_number: number;
  status: "new" | "duplicate" | "probable" | "error";
  error?: string;
  external_id: string | null;
  posted_date: string | null;
  amount: string | null;
  payee: string | null;
  description: string | null;
  dedupe_hash: string | null;
  matched_transaction_id: string | null;
  raw: Record<string, string>;
}

export interface ImportPreviewResponse {
  rows: PreviewRow[];
  duplicate_count: number;
  probable_count?: number;
  error_count: number;
  new_count: number;
  total_rows: number;
}

export interface ChatResponse {
  conversation_id: string;
  reply: string;
  llm_available: boolean;
}

export interface ConversationMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  tool_calls: { name: string }[] | null;
  created_at: string;
}

/** Where the analyst's answers come from. Configured per installation, not per household. */
export interface ModelConfigView {
  provider: string;
  base_url: string;
  model: string;
  temperature: number;
  timeout_seconds: number;
  source: string;
  has_api_key: boolean;
}

export interface ModelEndpoint {
  id: string;
  name: string;
  provider: string;
  base_url: string;
  model: string;
  temperature: number;
  timeout_seconds: number;
  is_active: boolean;
  has_api_key: boolean;
}

export interface ModelSettings {
  mock_mode: boolean;
  active: (ModelEndpoint & { masked?: boolean }) | null;
  config: ModelConfigView;
  endpoints: ModelEndpoint[];
  providers: { id: string; label: string; hint: string }[];
  env_default: ModelConfigView;
}

export interface ModelDiscovery {
  base_url: string;
  models: string[];
}

export interface ModelTestResult {
  ok: boolean;
  latency_ms: number | null;
  reply: string | null;
  error: string | null;
}

// ---- Advisor -------------------------------------------------------------

export type RiskTolerance = "conservative" | "moderate" | "aggressive";

export interface AdvisorProfileFields {
  birth_year: number | null;
  partner_birth_year: number | null;
  retirement_age: number | null;
  risk_tolerance: RiskTolerance;
  dependents: number | null;
  annual_income_override: number | null;
  essential_monthly_override: number | null;
  checking_buffer_months: number;
  target_emergency_months: number;
  notes: string | null;
}

export interface AdvisorDerived {
  as_of: string;
  profile_exists: boolean;
  age: number | null;
  years_to_retirement: number | null;
  retirement_age: number | null;
  risk_tolerance: RiskTolerance;
  dependents: number;
  monthly_income: number;
  monthly_essential: number;
  monthly_expenses: number;
  monthly_surplus: number;
  savings_rate: number | null;
  checking_balance: number;
  savings_balance: number;
  invested_balance: number;
  total_cash: number;
  checking_buffer_months: number;
  target_emergency_months: number;
  data_months_observed: number;
  sources: Record<string, string>;
}

export interface AdvisorProfileResponse {
  profile: AdvisorProfileFields | null;
  derived: AdvisorDerived;
}

export interface SavingsOpportunity {
  id: string;
  kind:
    "subscription_review" | "overlapping_subscriptions" | "spending_growth" | "fees" | "purchase_frequency";
  title: string;
  category: string;
  merchant: string | null;
  frequency: string;
  current_monthly: number;
  current_annual: number;
  potential_monthly: number;
  potential_annual: number;
  confidence: "high" | "medium" | "low";
  evidence: string[];
  scenario: string;
  counted_toward_total: boolean;
}

export interface SavingsReview {
  inputs: Record<string, unknown>;
  date_range: { start: string; end: string };
  metrics: {
    months_observed: number;
    monthly_spending: number;
    monthly_essential: number;
    monthly_discretionary: number;
    discretionary_share: number;
    annual_income: number;
    savings_rate: number | null;
    opportunity_count: number;
    potential_monthly_conservative: number;
    potential_annual_conservative: number;
    potential_monthly_full: number;
    potential_annual_full: number;
    projected_savings_rate_conservative: number | null;
    opportunities: SavingsOpportunity[];
    by_kind: { kind: string; count: number; potential_annual: number }[];
  };
  caveats: string[];
  methodology: string;
}

export interface AllocationBucket {
  key: string;
  label: string;
  current: number;
  target: number;
  /** target − current, in dollars. */
  change: number;
  current_share: number;
  target_share: number;
  /** target_share − current_share, in share points. */
  drift: number;
}

export interface FundLabelEntry {
  label: string;
  notes: string | null;
}

export interface FundLabelsResponse {
  sleeves: string[];
  labels: Record<string, FundLabelEntry>;
}

export interface AllocationPlan {
  metrics: {
    profile: AdvisorDerived;
    cash: {
      checking_target: number;
      checking_balance: number;
      checking_gap: number;
      savings_target: number;
      savings_balance: number;
      savings_gap: number;
      emergency_months: number;
      months_covered: number;
      cash_surplus_above_targets: number;
      deployable_now: number;
    };
    risk: {
      target_volatility: number;
      horizon_band: string;
      expected_return: number;
      volatility: number;
      cagr: number;
      worst_year: number;
      max_drawdown: number;
    };
    target_allocation: {
      buckets: AllocationBucket[];
      total_current: number;
      total_target: number;
      note: string;
    };
    goals: {
      goal_id: string;
      name: string;
      state: string;
      required_monthly: number | null;
      funded_monthly: number;
    }[];
    waterfall: { step: string; monthly: number; detail: string }[];
    projection: {
      horizon_years: number;
      initial: number;
      monthly_contribution: number;
      deterministic_real_at_horizon: number;
      deterministic_real_at_10y: number;
      goal_coverage_ratio: number | null;
      bootstrap_real: {
        p10: number;
        p50: number;
        p90: number;
        all_cash_p50: number;
        note: string;
      };
    };
    rolling_10y_real: { p10: number; p50: number; p90: number };
    monthly_surplus: number;
    monthly_investing: number;
    warnings: string[];
  };
  caveats: string[];
  methodology: string;
}

export interface TaxBreakBenefit {
  kind: "deduction" | "credit" | "deferral" | "none";
  label: string;
  amount: number;
  cap: number | null;
  note: string;
  selectable: boolean;
  selected: boolean;
  disabled: boolean;
  disabled_reason: string | null;
  estimated_savings: number;
}

export interface TaxBreakOpportunity {
  id: string;
  title: string;
  tier: "high" | "medium" | "review";
  tier_label: string;
  why: string[];
  summary: string;
  deadline: string | null;
  url: string;
  irc: string | null;
  section: string;
  catalog_max_savings: number | null;
  dismissed: boolean;
  benefit: TaxBreakBenefit | null;
}

export interface TaxBreakPlan {
  tax_year: number | null;
  filing_status: "single" | "mfj";
  filing_label: string;
  marginal_rate: number;
  taxable_income: number;
  tax_before: number;
  tax_after: number;
  total_savings: number;
  selected: string[];
  items: Record<string, TaxBreakBenefit>;
  assumptions: string[];
}

export interface TaxBreakReview {
  name: string;
  date_range: { start: string; end: string };
  metrics: {
    tax_year: number | null;
    as_of: string;
    counts: { high: number; medium: number; review: number; total: number; dismissed: number };
    catalog: {
      title: string;
      updated: string | null;
      count: number;
      sections: string[];
      source_url: string;
      license: string;
      attribution: string;
    };
    facts: Record<string, unknown>;
    sections: { section: string; count: number }[];
    opportunities: TaxBreakOpportunity[];
    tier_labels: Record<TaxBreakOpportunity["tier"], string>;
    treatment: string;
  };
  caveats: string[];
  methodology: string;
}

export interface AdvisorReportResponse {
  report_id: string | null;
  narrative: string;
  llm_available: boolean;
  model_name: string;
  deterministic_bundle: {
    spending?: SavingsReview;
    allocation?: AllocationPlan & { error?: string };
    tax?: TaxBreakReview & { error?: string };
  };
}


// ---- Copilot-style decision surfaces (P1–P7) ----

export interface RuleTranslateResponse {
  description: string;
  pattern: string;
  rationale: string;
  confidence: number;
  matches: number;
  category_id: string | null;
  category_name: string | null;
  examples: { transaction_id: string; posted_date: string; payee: string | null; amount: number }[];
}

export interface BudgetTemplateItem {
  category_id: string;
  category_name: string;
  amount: number;
  basis: string;
}

export interface BudgetTemplate {
  id: string;
  name: string;
  description: string;
  total: number;
  items: BudgetTemplateItem[];
}

export interface BudgetTemplateApplyResponse {
  template_id: string;
  created: Budget[];
  skipped: { category_id: string; category_name: string; reason: string }[];
}

export interface BudgetSuggestion {
  category_id: string;
  category_name: string;
  average_monthly: number;
  suggested_amount: number;
  months_considered: number;
}

export interface TriageAction {
  id: string;
  label: string;
  kind: "navigate" | "dismiss" | "categorize" | "link_refund" | "apply_keep" | "apply_cancel";
  route: string | null;
  endpoint: string | null;
  method: string | null;
  payload: Record<string, unknown>;
}

export interface TriageSuggestion {
  category_id: string | null;
  category_name: string | null;
  confidence: number;
  reason: string;
}

export interface TriageItem {
  key: string;
  kind: string;
  section: string;
  severity: string;
  title: string;
  detail: string;
  amount: number | null;
  date: string | null;
  route: string | null;
  actions: TriageAction[];
  suggestion: TriageSuggestion | null;
  evidence: Record<string, unknown>;
}

export interface TriageSection {
  id: string;
  label: string;
  description: string;
  count: number;
  items: TriageItem[];
}

export interface TriageInbox {
  generated_at: string;
  total: number;
  dismissed_count: number;
  sections: TriageSection[];
}

export interface PriceChange {
  date: string;
  transaction_id?: string;
  previous_amount: number;
  new_amount: number;
  change_amount: number;
  change_pct: number;
  direction: "increase" | "decrease";
}

export interface Subscription {
  rule_id: string;
  name: string;
  merchant_id: string | null;
  category_id: string | null;
  frequency: string;
  expected_amount: number;
  monthly_cost: number;
  yearly_cost: number;
  triage_status: "undecided" | "keep" | "cancel";
  notes: string | null;
  charge_count: number;
  first_charge_date: string | null;
  last_charge_date: string | null;
  next_expected_date: string | null;
  median_previous_amount: number | null;
  price_increase: PriceChange | null;
  price_changes: PriceChange[];
  is_price_increase: boolean;
  is_active: boolean;
}

export interface SubscriptionMetrics {
  count: number;
  monthly_total: number;
  yearly_total: number;
  marked_cancel_monthly: number;
  marked_keep_count: number;
  marked_cancel_count: number;
  undecided_count: number;
  price_increase_count: number;
}

export interface SubscriptionOverview {
  as_of: string;
  subscriptions: Subscription[];
  metrics: SubscriptionMetrics;
}

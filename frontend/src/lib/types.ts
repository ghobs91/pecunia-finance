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
  is_active: boolean;
}

export interface ConnectorStatus {
  institution_id: string;
  connector: string;
  configured: boolean;
  supported: boolean;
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
  transactions_imported: number;
  transactions_duplicate: number;
  transaction_errors: number;
  balances_updated: number;
  unmatched_source_accounts: {
    source_id: string;
    name: string;
    currency: string;
    balance: string | null;
    balance_date: string | null;
    transaction_count: number;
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
  is_transfer: boolean;
  status: string;
  is_recurring: boolean;
  source_transaction_id: string | null;
  import_batch_id: string | null;
  notes: string | null;
}

/** The deterministic analytics envelope returned by every /api/analytics endpoint. */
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
  net_worth: { net_worth: number | null; assets: number | null; liabilities: number | null };
  cash_available: number | null;
  investment_value: number | null;
  liabilities: number | null;
  cash_flow: { income: number; expenses: number; net_cash_flow: number; transaction_count: number; is_complete_period: boolean };
  savings_rate: { savings_rate: number | null; income: number; expenses: number; net_cash_flow: number };
  data_freshness: { overall_quality: string; latest_import_at: string | null; issues: string[] };
  methodology: Record<string, string>;
  caveats: string[];
}

export interface SpendingCategoryRow {
  category_id: string | null;
  category_name: string;
  is_essential: boolean;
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

export interface SpendingResponse {
  period: { start: string; end: string };
  by_category: AnalyticResult & { metrics: { total_spending: number; categories: SpendingCategoryRow[] } };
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

export interface Goal {
  id: string;
  name: string;
  goal_type: string;
  target_amount: number | null;
  target_date: string | null;
  notes: string | null;
  status: string;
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
  status: "new" | "duplicate" | "error";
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

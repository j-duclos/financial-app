/** Model default when a credit account has no saved utilization preference. */
export const DEFAULT_TARGET_UTILIZATION_PERCENT = 10;

/** Account types matching backend AccountType enum */
export type AccountType =
  | "CHECKING"
  | "SAVINGS"
  | "CREDIT"
  | "CASH"
  | "INVESTMENT"
  | "RETIREMENT_401K"
  | "OTHER";

/** Account role/purpose for forecasting and safe-to-spend (matches backend AccountRole). */
export type AccountRole =
  | "spending"
  | "bills"
  | "savings"
  | "emergency_fund"
  | "credit_card"
  | "loan"
  | "investment"
  | "cash_reserve"
  | "other";

export type MinimumPaymentMode = "automatic" | "manual";
export type MinimumPaymentSource = "plaid" | "manual" | "none";
export type MinimumPaymentFreshness =
  | "fresh"
  | "stale"
  | "manual"
  | "unavailable"
  | "unsupported"
  | "reauthorization_required"
  | "sync_failed"
  | "product_not_enabled";

export type PlaidLiabilitySyncStatus =
  | "success"
  | "unsupported"
  | "reauthorization_required"
  | "product_not_enabled"
  | "failed"
  | "disabled"
  | "no_eligible_accounts";

export interface PlaidLiabilitySyncWarning {
  code: string;
  account_id: number | null;
  message: string;
}

export interface PlaidLiabilitySyncResult {
  item_id: number;
  status: PlaidLiabilitySyncStatus | string;
  observed_at: string;
  accounts_seen: number;
  accounts_updated: number;
  accounts_unchanged: number;
  accounts_missing_liability: number;
  warnings: PlaidLiabilitySyncWarning[];
  elapsed_ms?: number;
  message?: string;
}

export interface PlaidHouseholdLiabilitySyncResult {
  household_id: number;
  items: PlaidLiabilitySyncResult[];
  item_count: number;
  success_count?: number;
  reauthorization_required_count?: number;
  failed_count?: number;
  accounts_updated?: number;
}

/** Category types */
export type CategoryType = "INCOME" | "EXPENSE";

/** Transaction direction for display */
export type TransactionDirection = "INFLOW" | "OUTFLOW";

export interface Household {
  id: number;
  name: string;
  /** Bumped when balances or forecasts change; used to invalidate What-If results. */
  financial_revision?: number;
  created_at: string;
  updated_at: string;
}

export interface Account {
  id: number;
  household: Household;
  account_type: AccountType;
  role: AccountRole;
  role_display?: string;
  /** Amount to keep untouched in this account for safety. */
  minimum_buffer?: string;
  name: string;
  /** Short custom label shown throughout the app. */
  display_name?: string;
  /** How this account is mainly used (user-defined). */
  purpose?: string;
  /** Optional freeform notes (account detail / reminders). */
  notes?: string;
  /** Resolved UI label (display_name → legacy nickname → name). */
  effective_display_name?: string;
  /** Compact role + purpose for subtitles. */
  short_description?: string;
  /** @deprecated Use display_name. Kept for API compatibility. */
  nickname?: string | null;
  institution: string;
  /** Last four digits (digits only); used to attach Plaid imports to this account — not matched by name. */
  last_four?: string;
  currency: string;
  starting_balance?: string | null;
  apr?: string | null;
  /** APY % for savings accounts (interest paid/earned). */
  interest_rate?: string | null;
  /** Day of month (1-31) when interest is credited; for savings accounts. */
  interest_cycle_end_day?: number | null;
  /** Credit limit for credit cards; used to show available credit. */
  credit_limit?: string | null;
  /** Target utilization % for credit health scoring (account preference; model default 10). */
  target_utilization_percent?: string | null;
  /** Day of month (1-31) when billing cycle ends; for credit card interest. */
  billing_cycle_end_day?: number | null;
  /** Day of month (1-31) when the statement closes. */
  statement_closing_day?: number | null;
  /** Day of month (1-31) when payment is due. */
  payment_due_day?: number | null;
  /** Total amount currently owed (positive). Credit cards only. */
  current_balance?: string;
  /** Amount from last closed statement (positive owed). */
  statement_balance?: string | null;
  minimum_payment_amount?: string | null;
  effective_minimum_payment_amount?: string | null;
  minimum_payment_mode?: MinimumPaymentMode | null;
  minimum_payment_source?: MinimumPaymentSource | null;
  manual_minimum_payment_amount?: string | null;
  provider_minimum_payment_amount?: string | null;
  provider_minimum_payment_observed_at?: string | null;
  provider_minimum_payment_statement_date?: string | null;
  provider_minimum_payment_due_date?: string | null;
  provider_minimum_payment_sync_status?: string | null;
  provider_minimum_payment_sync_message?: string | null;
  minimum_payment_freshness?: MinimumPaymentFreshness | null;
  minimum_payment_warning?: string | null;
  minimum_payment_warning_code?: string | null;
  /** Local PlaidItem primary key when this account is linked. */
  plaid_item_id?: number | null;
  last_statement_date?: string | null;
  next_statement_date?: string | null;
  /** Next billing cycle close (YYYY-MM-DD); mirrors next_statement_date when closing day is set. */
  billing_cycle_end_date?: string | null;
  next_payment_due_date?: string | null;
  /** True when stored due date is older than one typical statement cycle. */
  payment_due_is_stale?: boolean;
  /** Minimum payment if known, else last statement amount; null when unavailable. */
  payment_due_amount?: string | null;
  payment_due_amount_unavailable?: boolean;
  /** Forecasted balance owed at billing_cycle_end_date (ledger + projected activity). */
  projected_statement_balance?: string | null;
  autopay_enabled?: boolean;
  autopay_account?: number | null;
  autopay_type?: string;
  autopay_fixed_amount?: string;
  available_credit?: string | null;
  utilization_percent?: string | null;
  payoff_to_avoid_interest?: string | null;
  estimated_monthly_interest?: string | null;
  projected_interest_if_unpaid?: string | null;
  is_payment_due_soon?: boolean;
  days_until_due?: number | null;
  /** Promotional APR % (e.g. 0 for interest-free) until promotional_end_date. */
  promotional_apr?: string | null;
  /** Last date promotional APR applies (e.g. end of 0% intro period). */
  promotional_end_date?: string | null;
  is_active: boolean;
  /** Lifecycle: active | archived | closed | deleted */
  status?: "active" | "archived" | "closed" | "deleted";
  archived_at?: string | null;
  closed_at?: string | null;
  deleted_at?: string | null;
  is_hidden?: boolean;
  close_reason?: string;
  archive_reason?: string;
  preserve_in_net_worth?: boolean;
  plaid_sync_enabled?: boolean;
  /** When true, account is archived (inactive). Legacy; mirrors status. */
  archived?: boolean;
  /** When true, account is included in timeline scenarios. */
  include_in_forecast?: boolean;
  /** When false, card is omitted from dashboard Available Credit totals. */
  include_in_available_credit?: boolean;
  /**
   * When true, this ledger is manual-only (e.g. bank not on Plaid). Deleting or clearing the other
   * account's side of a linked transfer keeps this account's row and removes only the link.
   */
  preserve_partner_transfer_legs?: boolean;
  /** Display order in list (lower = higher). */
  position?: number;
  /** When true, this account is pinned to the Home preview. Household-wide. */
  pinned_to_home?: boolean;
  /** Pin slot 1–4 when pinned; null when unpinned. */
  home_pin_order?: number | null;
  created_at: string;
  updated_at: string;
  /** Today's balance (signed; for CREDIT, negative = debt). Used for calculations. */
  balance?: string;
  /** For bank: today's balance. For credit: available credit (credit_limit - debt). */
  available_balance?: string | null;
  /** For credit: amount owed (positive). For bank: null (show N/A). */
  balance_owed?: string | null;
  /** Forecast-aware spendable cash (cash accounts only). */
  available_to_spend?: string | null;
  projected_balance_30_days?: string | null;
  lowest_projected_balance_30_days?: string | null;
  lowest_projected_balance_date_30_days?: string | null;
  first_negative_balance?: string | null;
  first_negative_date?: string | null;
  first_below_buffer_balance?: string | null;
  upcoming_inflows_30_days?: string | null;
  upcoming_outflows_30_days?: string | null;
  risk_status?: "healthy" | "watch" | "risk" | "critical" | null;
  risk_date?: string | null;
  risk_reason?: string | null;
  /** Computed account health (all account types). */
  health_status?: "healthy" | "watch" | "risk" | "critical" | null;
  health_score?: number | null;
  health_reason?: string | null;
  /** Canonical machine-readable health cause (e.g. forecast_negative, near_limit). */
  health_reason_code?: string | null;
  health_risk_date?: string | null;
  health_details?: AccountHealthDetails | null;
  health_recommended_action?: string | null;
  outgoing_relationships?: AccountRelationship[];
  incoming_relationships?: AccountRelationship[];
  /** Most recent ledger-visible transaction date (YYYY-MM-DD), if any. */
  last_activity_date?: string | null;
  /** Compact payoff projection at minimum payment (when ?balance=true). */
  payoff_estimate?: PayoffEstimateSummary | null;
  /**
   * Nested forecast summary payload when ?forecast_summary=true.
   * Includes canonical `current_balance` (before pending) used for Current vs After pending.
   */
  forecast_summary?: {
    current_balance?: string | null;
    available_to_spend?: string | null;
    [key: string]: unknown;
  } | null;
}

export interface PayoffEstimateSummary {
  label: string;
  payoff_possible?: boolean;
  months_to_payoff?: number | null;
  payment_amount?: string;
  payoff_date?: string | null;
  total_interest?: string;
  estimated_monthly_interest?: string | null;
  min_payment_to_reduce_principal?: string | null;
}

export type PayoffStrategy =
  | "minimum_payment"
  | "statement_balance"
  | "fixed_amount"
  | "current_balance"
  | "custom_amount";

export interface PayoffScheduleRow {
  month: number;
  starting_balance: string;
  interest_charged: string;
  payment: string;
  principal_paid: string;
  ending_balance: string;
}

export interface PayoffProjection {
  payoff_possible: boolean;
  message?: string;
  starting_balance: string;
  apr: string;
  monthly_interest_rate: string;
  payment_amount: string;
  strategy?: PayoffStrategy;
  payoff_date: string | null;
  months_to_payoff: number;
  total_interest: string;
  total_paid: string;
  schedule: PayoffScheduleRow[];
  estimated_monthly_interest?: string;
  min_payment_to_reduce_principal?: string;
  /** @deprecated Legacy field; use starting_balance */
  current_balance?: string;
}

export interface PayoffStrategyComparison {
  account_id: number;
  starting_balance: string;
  strategies: Record<string, PayoffProjection>;
}

export type DebtPayoffStrategy = "avalanche" | "snowball" | "utilization_target" | "custom";
export type DebtPayoffMode = "survival" | "aggressive" | "credit_score" | "balanced";

export type DebtPayoffPriorityReasonCode =
  | "highest_apr"
  | "lowest_balance"
  | "highest_utilization"
  | "custom_priority"
  | "next_in_plan";

export interface DebtPayoffCardPriorityReason {
  code: DebtPayoffPriorityReasonCode;
  label: string;
}

export interface DebtPayoffCardSummary {
  account_id: number;
  name: string;
  balance: string;
  apr: string;
  credit_limit: string | null;
  utilization_percent: string | null;
  minimum_payment: string;
  minimum_payment_available?: boolean;
  suggested_payment: string;
  payoff_date: string | null;
  months_remaining: number | null;
  total_projected_interest: string | null;
  interest_this_month: string;
  payoff_order: number | null;
  /** projected | non_amortizing | unresolved | paid_off */
  payoff_status?: string | null;
  priority_reason?: DebtPayoffCardPriorityReason | null;
  promotional_apr: string | null;
  promotional_end_date: string | null;
  autopay_enabled: boolean;
}

export interface DebtMilestone {
  id: string;
  label: string;
  achieved: boolean;
  description: string;
}

export interface DebtRecommendation {
  id: string;
  priority: string;
  message: string;
}

export interface DebtPayoffPlan {
  as_of: string;
  strategy: DebtPayoffStrategy;
  mode: DebtPayoffMode;
  extra_monthly: string;
  monthly_payment_budget: string;
  total_debt: string;
  weighted_apr: string;
  monthly_interest_burn: string;
  debt_free_date: string | null;
  months_to_debt_free: number | null;
  debt_free_possible: boolean;
  /** debt_free | non_amortizing | unresolved */
  simulation_status?: string;
  total_interest: string;
  total_paid?: string;
  /** payoffable | baseline_not_payoffable */
  baseline_status?: string;
  total_interest_minimums_only?: string | null;
  /** Null when minimum-only baseline never amortizes (no finite savings). */
  interest_saved_vs_minimums: string | null;
  non_amortizing_account_ids?: number[];
  payoff_order: number[];
  cards: DebtPayoffCardSummary[];
  timeline: Array<{
    month: number;
    date: string;
    total_balance: string;
    interest_charged: string;
    total_paid: string;
    balances_by_account: Record<string, string>;
  }>;
  milestones: DebtMilestone[];
  recommendations: DebtRecommendation[];
  utilization_forecast: Array<{
    month: number;
    date?: string;
    by_account: Record<string, string>;
  }>;
}

export interface DashboardDebtSummary {
  label: string;
  debt_free_date: string | null;
  total_debt: string;
  monthly_interest_burn: string;
  interest_saved_vs_minimums: string | null;
  message: string | null;
  planner_url: string;
}

export interface CreditCardInterestReport {
  month: string;
  by_card: Array<{
    account_id: number;
    account_name: string;
    interest_paid: string;
    projected_interest_remaining: string;
    apr?: string | null;
    utilization_percent?: string | null;
    balance_owed?: string;
  }>;
  total_interest_paid: string;
  total_projected_interest_remaining: string;
  /** Backend sum of card balances owed — do not re-sum by_card client-side. */
  total_balance_owed?: string;
  highest_apr_card?: {
    account_id: number;
    account_name: string;
    apr: string;
  } | null;
  highest_utilization_card?: {
    account_id: number;
    account_name: string;
    utilization_percent: string;
  } | null;
  interest_trend?: Array<{ month: string; interest_paid: string }>;
}

export type AccountRelationshipType =
  | "autopay"
  | "transfer"
  | "savings_funding"
  | "debt_payment"
  | "credit_card_payment"
  | "loan_payment"
  | "investment_contribution"
  | "bill_funding"
  | "paycheck_deposit"
  | "other";

export type AccountRelationshipFrequency =
  | "one_time"
  | "weekly"
  | "biweekly"
  | "monthly"
  | "twice_monthly"
  | "quarterly"
  | "yearly"
  | "custom";

export interface AccountRelationship {
  id: number;
  source_account: number;
  source_account_name: string;
  destination_account: number;
  destination_account_name: string;
  relationship_type: AccountRelationshipType;
  relationship_type_display: string;
  default_amount?: string | null;
  default_day?: number | null;
  frequency: AccountRelationshipFrequency;
  is_active: boolean;
  notes?: string;
  created_at?: string;
  updated_at?: string;
}

export interface AccountHealthDetails {
  lowest_projected_balance?: string | null;
  lowest_projected_balance_date?: string | null;
  first_negative_balance?: string | null;
  first_negative_date?: string | null;
  first_below_buffer_balance?: string | null;
  available_to_spend?: string | null;
  minimum_buffer?: string | null;
  utilization_percent?: string | null;
  target_utilization_percent?: string | null;
  /** Soft credit label when util is above target but below severity floors. */
  utilization_state?: string | null;
  utilization_label?: string | null;
  days_until_due?: number | null;
  payment_due_is_stale?: boolean;
  past_due_amount?: string | null;
  unmatched_import_count?: number | null;
  payoff_impossible?: boolean;
  estimated_monthly_interest?: string | null;
  min_payment_to_reduce_principal?: string | null;
  planned_payment_amount?: string | null;
}

export interface AccountForecastSummary {
  account_id: number;
  available_to_spend: string | null;
  projected_balance_30_days: string | null;
  lowest_projected_balance_30_days: string | null;
  upcoming_inflows_30_days: string | null;
  upcoming_outflows_30_days: string | null;
  risk_status: string | null;
  risk_date: string | null;
  risk_reason: string | null;
  forecast_summary?: Record<string, unknown>;
}

export interface SafeToSpendDashboard {
  days: number;
  total_safe_to_spend: string;
  accounts_at_risk_count: number;
  accounts_at_risk: Array<{
    account_id: number;
    account_name: string;
    risk_status: string;
    available_to_spend: string;
    risk_date: string | null;
    risk_reason: string | null;
  }>;
  next_risk_date: string | null;
  worst_projected_account: {
    account_id: number;
    account_name: string;
    lowest_projected_balance: string;
    risk_date: string | null;
  } | null;
  accounts_needing_attention_count?: number;
  critical_accounts_count?: number;
  accounts_needing_attention?: Array<{
    account_id: number;
    account_name: string;
    health_status: string;
    health_score?: number;
    health_reason: string | null;
    health_risk_date: string | null;
  }>;
  next_health_risk_date?: string | null;
  next_health_issue_text?: string | null;
  worst_health_account?: {
    account_id: number;
    account_name: string;
    health_status: string;
    health_score?: number;
    health_reason: string | null;
    health_risk_date: string | null;
  } | null;
}

export interface DashboardAttentionAction {
  label: string;
  type: "open_ledger" | "move_money" | "make_payment" | "view_account";
  url: string;
}

export interface DashboardAttentionItem {
  account_id: number;
  account_name: string;
  account_role: AccountRole;
  account_type: AccountType;
  status: "healthy" | "watch" | "risk" | "critical";
  reason: string;
  /** Credit utilization target % when reason involves card utilization. */
  target_utilization_percent?: string | null;
  recommended_action: string | null;
  amount: string | null;
  risk_date: string | null;
  /** Persisted transaction that first crosses below zero (cash risk deep links). */
  first_negative_transaction_id?: number | null;
  primary_action: DashboardAttentionAction;
  secondary_action: DashboardAttentionAction | null;
  url: string;
}

export interface DashboardUpcomingItem {
  date: string;
  account_id: number;
  account_name: string;
  description: string;
  amount: string | null;
  kind: "income" | "bill" | "transfer" | "credit_card" | "risk";
  projected_balance: string | null;
  is_risk?: boolean;
}

export interface DashboardUpcomingTransaction {
  id: string;
  date: string;
  account_id: number;
  account_name: string;
  description: string;
  amount: string | null;
  kind: "income" | "bill" | "transfer" | "credit_card" | "risk";
  category: string | null;
  balance_after: string | null;
  is_transfer: boolean;
  is_internal_transfer: boolean;
  is_credit_card_payment: boolean;
  /** Set for transfer-rule legs: paying account name. */
  transfer_from_account_name?: string | null;
  /** Set for transfer-rule legs: receiving account name. */
  transfer_to_account_name?: string | null;
  /** Persisted transaction id when the upcoming row maps to a ledger row. */
  transaction_id?: number | null;
  /** Recurring rule id for forecast rows without a persisted transaction. */
  rule_id?: number | null;
  /** Source leg balance after an internal transfer (collapsed pair). */
  transfer_from_balance_after?: string | null;
  /** Destination leg balance after an internal transfer (collapsed pair). */
  transfer_to_balance_after?: string | null;
  source: string | null;
  status: string | null;
  risk_flag: boolean;
}

export type DayHeatLevel = "neutral" | "healthy" | "tight" | "dangerous";

export interface DayHeatSummary {
  heat_level: DayHeatLevel;
  heat_label: string;
  heat_reason: string | null;
  affected_account_name: string | null;
  lowest_projected_balance: string | null;
  below_buffer_amount: string | null;
  is_negative: boolean;
}

/** Intra-day worst cash balance marker (Timeline / Dashboard upcoming). */
export interface DayLowestBalanceMarker {
  lowest_projected_balance?: string | null;
  lowest_projected_balance_account_id?: number | null;
  lowest_projected_balance_account_name?: string | null;
  lowest_projected_balance_transaction_id?: string | number | null;
  lowest_projected_balance_after_description?: string | null;
  lowest_projected_balance_date?: string | null;
  /** First future day this marker account went negative (for First vs later shortfall copy). */
  first_account_shortfall_date?: string | null;
  amount_needed_to_zero?: string | null;
  amount_needed_to_buffer?: string | null;
  show_lowest_balance_marker?: boolean;
}

export type DashboardUpcomingHeatLevel = "healthy" | "tight" | "dangerous" | "neutral";

export interface DashboardUpcomingLowestBalance {
  account_name: string;
  balance: string;
}

/** Credit-card day header warning (utilization / over limit). */
export interface CreditBalanceWarning {
  account_name: string;
  message: string;
  severity?: "dangerous" | "tight" | "watch";
}

export interface DashboardUpcomingGroup extends DayLowestBalanceMarker, DayRecoveryInfo {
  date: string;
  label: string;
  day_of_week: string;
  month_key?: string;
  month_label?: string;
  income_total: string;
  expense_total: string;
  net_total: string;
  transfer_total: string;
  transfers_excluded: boolean;
  has_risk: boolean;
  risk_reason: string | null;
  heat_level?: DashboardUpcomingHeatLevel;
  heat_label?: string;
  heat_reason?: string | null;
  affected_account_name?: string | null;
  below_buffer_amount?: string | null;
  is_negative?: boolean;
  lowest_projected_balances?: DashboardUpcomingLowestBalance[];
  credit_balance_warnings?: CreditBalanceWarning[];
  transactions: DashboardUpcomingTransaction[];
  hidden_transaction_count: number;
  total_transaction_count: number;
  visible_transaction_limit?: number;
  biggest_drivers?: TimelineDayDriver[];
}

export type FinancialGoalType =
  | "savings"
  | "debt_payoff"
  | "emergency_fund"
  | "house_down_payment"
  | "college"
  | "vacation"
  | "taxes"
  | "car"
  | "purchase"
  | "custom"
  | "emergency"
  | "house"
  | "education"
  | "retirement";

export type GoalBucketType =
  | "emergency"
  | "purchase"
  | "vacation"
  | "house"
  | "education"
  | "debt_payoff"
  | "retirement"
  | "custom";

export type GoalBucketPriority = "high" | "medium" | "low";

export interface GoalWarning {
  goal_id?: number;
  bucket_id: number;
  name: string;
  message: string;
  gap: string;
}

export type FinancialGoalStatus = "active" | "paused" | "completed" | "archived";

export type GoalOnTrackStatus = "on_track" | "behind" | "ahead" | "no_target_date";

export type GoalHealthStatus =
  | "ahead"
  | "on_track"
  | "watch"
  | "behind"
  | "completed"
  | "no_schedule";

export interface GoalMilestone {
  percent: number;
  label: string;
  threshold_amount: string;
  achieved: boolean;
}

export interface GoalsAggregateSummary {
  total_saved: string;
  total_target: string;
  monthly_needed_total: string;
  goals_on_track: number;
  goals_active_count: number;
  projected_completion: string | null;
  warnings?: GoalWarning[];
}

export interface GoalContributePreview {
  current_amount: string;
  after_amount: string;
  progress_percent: string;
  after_progress_percent: string;
  safe_to_spend_before: string | null;
  safe_to_spend_after: string | null;
  can_transfer: boolean;
  funding_account_id: number | null;
  funding_account_name: string | null;
  requires_linked_account_for_transfer: boolean;
}

export type GoalForecastStatus = "ahead" | "on_track" | "behind" | "never" | "completed";

export type GoalPaceStatus = "ahead" | "on_track" | "behind" | "stalled" | "completed";

export interface GoalLinkedRule {
  rule_id: number;
  rule_name: string;
  amount: string;
  frequency: string;
  frequency_label: string;
  label: string;
}

export interface GoalForecastScenario {
  id: string;
  label: string;
  monthly_pace: string | null;
  projected_completion_date: string | null;
  headline: string;
}

export interface GoalForecastGrowthPoint {
  month: string;
  label: string;
  amount: string;
}

export interface GoalScenarioProjection {
  scenario_id: number;
  scenario_name: string;
  projected_completion_date: string | null;
  projection_headline: string;
  contribution_pace_monthly: string | null;
}

export interface GoalForecastDetail {
  projected_completion_date: string | null;
  monthly_required: string | null;
  current_contribution_rate: string | null;
  forecast_gap: string | null;
  forecast_surplus?: string | null;
  on_track_status: GoalOnTrackStatus;
  goal_health: GoalHealthStatus;
  forecast_status?: GoalForecastStatus;
  pace_status?: GoalPaceStatus;
  projection_headline?: string | null;
  suggested_monthly?: string | null;
  suggested_biweekly?: string | null;
  suggested_weekly?: string | null;
  suggested_per_paycheck?: string | null;
  paycheck_frequency?: string | null;
  paycheck_frequency_label?: string | null;
  automatic_transfer_label?: string | null;
  pace_warnings?: string[];
  recommendation: string | null;
}

export interface GoalDetailResponse {
  goal: FinancialGoal;
  contribution_history: Array<{
    id: number;
    amount: string;
    date: string;
    source: string;
    account_id: number;
    account_name: string | null;
    notes: string;
  }>;
  linked_rules: GoalLinkedRule[];
  forecast_growth: GoalForecastGrowthPoint[];
  forecast_scenarios: GoalForecastScenario[];
  scenario_projection?: GoalScenarioProjection;
}

export interface GoalMonthlyFunding {
  month: string;
  total: string;
  contributed?: string;
  released?: string;
  kind?: "actual" | "projected";
}

export interface GoalsReport {
  buckets: FinancialGoal[];
  contribution_history: Array<{
    id: number;
    bucket_id: number;
    bucket_name: string;
    account_id: number;
    amount: string;
    date: string;
    source: string;
  }>;
  monthly_funding: GoalMonthlyFunding[];
  projected_monthly_funding?: GoalMonthlyFunding[];
  summary: GoalsAggregateSummary;
  report_month?: string;
  progress_as_of?: string;
  history_start?: string;
  history_end?: string;
}

export interface FinancialGoal {
  id: number;
  household: number;
  name: string;
  goal_type: FinancialGoalType;
  target_amount: string;
  current_amount: string;
  starting_debt_amount?: string | null;
  target_date: string | null;
  linked_account: number | null;
  linked_credit_account: number | null;
  linked_account_name?: string | null;
  linked_credit_account_name?: string | null;
  monthly_contribution: string;
  contribution_rule?: number | null;
  priority: number | GoalBucketPriority;
  status: FinancialGoalStatus;
  allocated_amount?: string;
  include_in_safe_to_spend?: boolean;
  forecast_enabled?: boolean;
  auto_fund_enabled?: boolean;
  forecast_status?: GoalForecastStatus;
  description?: string;
  start_date?: string | null;
  monthly_target?: string;
  notes: string;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  remaining_amount: string;
  progress_percent: string;
  projected_completion_date: string | null;
  on_track_status: GoalOnTrackStatus;
  recommended_monthly_contribution: string | null;
  linked_account_balance?: string | null;
  linked_debt_balance?: string | null;
  is_debt_goal: boolean;
  goal_health: GoalHealthStatus;
  monthly_required: string | null;
  current_contribution_rate: string | null;
  forecast_gap: string | null;
  forecast_surplus?: string | null;
  funding_account: string | null;
  funding_account_id?: number | null;
  funding_account_name?: string | null;
  funding_source_label?: string | null;
  pace_status?: GoalPaceStatus;
  projection_headline?: string | null;
  contribution_recommendation?: string | null;
  suggested_monthly?: string | null;
  suggested_biweekly?: string | null;
  suggested_weekly?: string | null;
  suggested_per_paycheck?: string | null;
  paycheck_frequency?: string | null;
  paycheck_frequency_label?: string | null;
  suggested_contribution_amount?: string | null;
  automatic_transfer_label?: string | null;
  has_automatic_funding?: boolean;
  linked_rules?: GoalLinkedRule[];
  pace_warnings?: string[];
  contribution_pace_monthly?: string | null;
  pace_avg_3mo?: string | null;
  pace_avg_6mo?: string | null;
  milestones: GoalMilestone[];
}

export interface DashboardGoalSummary {
  id: number;
  name: string;
  goal_type: FinancialGoalType;
  current_amount: string;
  target_amount: string;
  remaining_amount: string;
  progress_percent: string;
  projected_completion_date: string | null;
  on_track_status: GoalOnTrackStatus;
  recommended_monthly_contribution: string | null;
  priority: number;
  status: FinancialGoalStatus;
  target_date: string | null;
  linked_account_name: string | null;
  is_debt_goal: boolean;
  linked_debt_balance?: string | null;
  goal_health?: GoalHealthStatus;
  pace_status?: GoalPaceStatus;
  projection_headline?: string | null;
  contribution_recommendation?: string | null;
  funding_account_name?: string | null;
  automatic_transfer_label?: string | null;
  monthly_required?: string | null;
}

export type DashboardInsightSeverity = "critical" | "warning" | "info" | "positive";

export interface DashboardInsight {
  id: string;
  severity: DashboardInsightSeverity;
  title: string;
  message: string;
  metric_label: string | null;
  metric_value: string | null;
  action_label: string | null;
  action_url: string | null;
  secondary_action_label: string | null;
  secondary_action_url: string | null;
}

export type RecommendationType =
  | "move_money"
  | "pay_credit_card"
  | "reduce_utilization"
  | "delay_bill"
  | "reduce_spending"
  | "pause_subscription"
  | "increase_goal_contribution"
  | "decrease_goal_contribution"
  | "avoid_purchase"
  | "survival_mode"
  | "debt_payoff"
  | "restore_buffer"
  | "reconcile_account";

export interface DashboardRecommendation {
  id: string;
  severity: DashboardInsightSeverity;
  title: string;
  why: string;
  recommended_action: string | null;
  impact_label: string | null;
  impact_value: string | null;
  primary_action_label: string | null;
  primary_action_url: string | null;
  primary_action_type: string | null;
  secondary_action_label: string | null;
  secondary_action_url: string | null;
  secondary_action_type: string | null;
  type?: RecommendationType | string | null;
  priority_score?: number;
  recommended_amount?: string | null;
  recommended_date?: string | null;
  account_id?: number | null;
  related_account_id?: number | null;
  rule_id?: number | null;
  goal_id?: number | null;
  impact_type?: string | null;
  projected_improvement?: string | null;
  /** Presentation context from backend — avoids client account-list fetch for labels. */
  account_name?: string | null;
  /** Ledger focus highlight when opening Transactions from a cash-risk recommendation. */
  transaction_id?: number | null;
}

export type RecommendationPreferenceState = "dismissed" | "snoozed";

export interface RecommendationPreferences {
  dismissed: string[];
  snoozed: string[];
}

export interface RecommendationTimelineHint {
  date: string;
  recommendation_id: string;
  title: string;
  severity: string;
  type?: string | null;
}

export interface DashboardTopSummary {
  liquid_cash: string;
  /** Audit field — same value as liquid_cash (Available Cash card). */
  available_cash?: string;
  available_credit: string;
  /** Sum of credit limits on active credit accounts (same scope as available_credit). */
  total_credit_limit: string | null;
  credit_utilization: string | null;
  /** Audit field — same scope as dashboard debt summary total_debt. */
  total_debt?: string;
  /** Cash After Debt = available_cash − total_debt (alias of net_position). */
  cash_after_debt?: string;
  net_position: string;
}

export interface DashboardForecastRisk {
  next_risk_date: string | null;
  lowest_projected_balance: string | null;
  lowest_projected_balance_account_id?: number | null;
  lowest_projected_balance_account_name?: string | null;
}

/** Lowest projected cash balance in the dashboard forecast window (one account, one date). */
export interface DashboardLowestProjectedCash {
  amount: string;
  account_id: number | null;
  account_name: string | null;
  date: string | null;
  is_negative: boolean;
}

/** Earliest projected below-zero among cash accounts in the selected forecast window. */
export interface DashboardFirstCashShortfall {
  amount: string;
  account_id: number | null;
  account_name: string | null;
  date: string | null;
  is_negative: boolean;
  first_negative_transaction_id?: number | null;
}

/** One additional cash account that also goes negative on the same extended-risk date. */
export interface ExtendedCashRiskAccount {
  account_id: number;
  account_name: string;
  projected_balance: string;
}

/** Earliest projected cash-account negative in the application 6-month warning period. */
export interface ExtendedCashRisk {
  account_id: number;
  account_name: string;
  first_negative_date: string;
  projected_balance: string;
  days_from_as_of: number;
  additional_accounts: ExtendedCashRiskAccount[];
}

export interface ExtendedCashRiskResponse {
  as_of: string;
  horizon_days: number;
  risk: ExtendedCashRisk | null;
}

/** Above-the-fold dashboard payload for fast first paint. */
export interface DashboardSummaryFast {
  lowest_projected_cash: DashboardLowestProjectedCash | null;
  first_cash_shortfall?: DashboardFirstCashShortfall | null;
  /** @deprecated Use lowest_projected_cash for the dashboard top bar. */
  safe_to_spend: DashboardSummary["safe_to_spend"];
  top_summary?: DashboardTopSummary;
  attention: DashboardAttentionItem[];
  attention_total_count: number;
  debt?: DashboardDebtSummary;
  insights: DashboardInsight[];
  recommendations?: DashboardRecommendation[];
  forecast_risk: DashboardForecastRisk;
}

/** Lazy-loaded dashboard sections loaded after first paint. */
export interface DashboardSummaryDetails {
  upcoming: DashboardUpcomingItem[];
  upcoming_groups: DashboardUpcomingGroup[];
  upcoming_truncated?: boolean;
  upcoming_total_count?: number;
  upcoming_days: number;
  snapshot: DashboardSnapshot;
  goals: DashboardGoalSummary[];
  goal_warnings?: GoalWarning[];
  goals_summary?: GoalsAggregateSummary;
  bills?: DashboardBillsSummary;
  recommendation_hints?: RecommendationTimelineHint[];
  recommendations?: DashboardRecommendation[];
  net_worth: string;
  month_to_date: DashboardSummary["month_to_date"];
}

export interface DashboardSummary {
  lowest_projected_cash: DashboardLowestProjectedCash | null;
  first_cash_shortfall?: DashboardFirstCashShortfall | null;
  /** @deprecated Use lowest_projected_cash for the dashboard top bar. */
  safe_to_spend: {
    window_days: number;
    amount: string;
    status: "healthy" | "watch" | "critical";
    next_issue: {
      account_id: number;
      account_name: string;
      risk_date: string | null;
      reason: string;
      recommended_action: string | null;
    } | null;
  };
  top_summary?: DashboardTopSummary;
  forecast_risk?: DashboardForecastRisk;
  net_worth: string;
  month_to_date: {
    month: string;
    income: string;
    expenses: string;
    net: string;
  };
  attention: DashboardAttentionItem[];
  attention_total_count: number;
  upcoming: DashboardUpcomingItem[];
  upcoming_groups: DashboardUpcomingGroup[];
  upcoming_truncated?: boolean;
  upcoming_total_count?: number;
  upcoming_days: number;
  snapshot: DashboardSnapshot;
  goals: DashboardGoalSummary[];
  goal_warnings?: GoalWarning[];
  goals_summary?: GoalsAggregateSummary;
  insights: DashboardInsight[];
  recommendations?: DashboardRecommendation[];
  recommendation_hints?: RecommendationTimelineHint[];
  bills?: DashboardBillsSummary;
  debt?: DashboardDebtSummary;
}

/** Compact dashboard snapshot strip (Section 5). */
export interface DashboardSnapshot {
  cash: string;
  cash_change_pct: string | null;
  credit_debt: string;
  utilization: string | null;
  savings: string;
  savings_change_pct: string | null;
  net_position: string;
  net_position_change_pct: string | null;
  /** Average active-goal progress %; omitted when no goals. */
  savings_goal_progress_pct?: string | null;
  /** @deprecated Removed from dashboard snapshot footer — use Reports for MTD. */
  net_position_mtd_positive?: boolean | null;
  /** @deprecated Use utilization */
  credit_utilization?: string;
}

export interface Category {
  id: number;
  household: number;
  parent: number | null;
  name: string;
  category_type: CategoryType;
  is_system: boolean;
  is_archived: boolean;
  sort_order: number;
  /** Machine-readable semantic code (e.g. BANK_TRANSFER). Null for user categories. */
  system_code?: string | null;
  /** Backend-owned: category may bind a transfer destination account. */
  allows_transfer_destination?: boolean;
  created_at: string;
  updated_at: string;
}

export interface Transaction {
  id: number;
  account: Account;
  account_id?: number;
  date: string;
  payee: string;
  memo: string;
  amount: string;
  direction: TransactionDirection;
  category: Category | null;
  category_id?: number | null;
  cleared: boolean;
  reconciled: boolean;
  reconciled_at?: string | null;
  reconciliation_id?: number | null;
  tags: string[];
  /** The other account in a linked transfer (destination when this is the outflow leg, source when this is the inflow leg). */
  transfer_to_account?: Account | null;
  /** Set on PATCH to change the transfer's destination account (credit account). */
  transfer_to_account_id?: number | null;
  status?: string;
  source?: string;
  /** Billing cycle end this interest charge belongs to (INTEREST source); display date may differ. */
  interest_cycle_end_date?: string | null;
  rule_id?: number | null;
  /** Other leg of the same transfer (Transfer row or rule-matched pair), when present. */
  linked_transaction_id?: number | null;
  /** Plaid server transaction id when source is PLAID (dedupe / sync). */
  plaid_transaction_id?: string | null;
  import_match_status?: string | null;
  is_bill?: boolean;
  /** Canonical ledger balance after this row when requested via include_running_balance. */
  running_balance?: string | null;
  created_at: string;
  updated_at: string;
}

export interface Budget {
  id: number;
  household: number;
  category: Category;
  year: number;
  month: number;
  planned_amount: string;
  created_at: string;
  updated_at: string;
}

export type SpendingTargetPeriod = "weekly" | "monthly" | "quarterly" | "yearly";

export type SpendingTargetType = "fixed" | "variable";

export type SpendingTargetForecastMethod = "scheduled_only";

export type SpendingTargetStatus =
  | "within_target"
  | "approaching_target"
  | "above_target"
  | "risky";

export interface SpendingTargetMetrics {
  target_id: number;
  category_id: number;
  category_name: string;
  name: string;
  period: SpendingTargetPeriod;
  target_type: SpendingTargetType;
  forecast_method: SpendingTargetForecastMethod;
  period_start: string;
  period_end: string;
  target_amount: string;
  spent_so_far: string;
  /** Known future scheduled amounts in the period. */
  scheduled_in_period: string;
  /** Backend-owned: spent_so_far + scheduled_in_period. */
  committed_amount: string;
  /** @deprecated alias of committed_amount */
  forecast_amount: string;
  remaining_to_target: string;
  /** Backend-owned utilization of committed spend vs target (may exceed 100). */
  percent_used: string;
  status: SpendingTargetStatus;
  recommendation: string | null;
  forecast_summary: string | null;
  forecast_impact: string | null;
  account_id: number | null;
  warning_threshold_percent: string;
  hard_limit: boolean;
  active: boolean;
}

export interface SpendingTarget {
  id: number;
  household: number;
  category: Category;
  name: string;
  target_amount: string;
  period: SpendingTargetPeriod;
  target_type: SpendingTargetType;
  account: number | null;
  active: boolean;
  warning_threshold_percent: string;
  hard_limit: boolean;
  notes: string;
  metrics?: SpendingTargetMetrics;
  created_at: string;
  updated_at: string;
}

export interface SpendingTargetsSummary {
  anchor_date: string;
  total_monthly_targets: string;
  spent_so_far_total: string;
  scheduled_in_period_total: string;
  /** Backend-owned: total_monthly_targets − spent − scheduled. */
  remaining_to_targets_total: string;
  above_target_count: number;
  approaching_target_count: number;
  targets: SpendingTargetMetrics[];
}

export interface MonthComparisonMetric {
  current: string;
  previous: string;
  delta: string;
  percent_change: string | null;
}

export interface MonthlySummary {
  month: string;
  total_income: string;
  total_expenses: string;
  net: string;
  previous_month?: string;
  comparison?: {
    total_income: MonthComparisonMetric;
    total_expenses: MonthComparisonMetric;
    net: MonthComparisonMetric;
  };
}

export interface CategoryBreakdownItem {
  category_id: number | null;
  category_name: string;
  total: string;
  /** Backend-owned share of month expense subtotal (expenses only). */
  expense_share_percent?: string | null;
  previous_total?: string;
  delta?: string;
  /** Backend-owned MoM percent change when previous is non-zero. */
  percent_change?: string | null;
  /** Backend policy: whether MoM comparison is material enough to display. */
  show_comparison?: boolean;
}

export interface MonthlyReportsPeriod {
  start: string;
  end: string;
  previous_start: string;
  previous_end: string;
  history_start: string;
  history_end: string;
}

export interface MonthlyReportsOverview extends MonthlySummary {
  trend: MonthlySummary[];
  top_expense_categories: CategoryBreakdownItem[];
  goals_snapshot: {
    total_saved: string | null;
    total_target: string | null;
    monthly_needed_total: string | null;
    goals_on_track: number | null;
    goals_active_count: number | null;
  };
  debt_snapshot: {
    total_interest_paid: string | null;
    total_projected_interest_remaining: string | null;
    highest_apr_card: CreditCardInterestReport["highest_apr_card"];
    highest_utilization_card: CreditCardInterestReport["highest_utilization_card"];
  };
}

export interface MonthlyReports {
  month: string;
  period: MonthlyReportsPeriod;
  overview: MonthlyReportsOverview;
  category_breakdown: { month: string; breakdown: CategoryBreakdownItem[] };
  goals: GoalsReport;
  spending_limits: SpendingTargetsSummary;
  debt: CreditCardInterestReport;
}

export interface AccountBalance {
  account_id: number;
  account_name: string;
  balance: string;
}

// Timeline / Rules / Scenarios
export type RecurringRuleDirection = "INCOME" | "EXPENSE" | "TRANSFER";
export type RecurringRuleFrequency =
  | "WEEKLY"
  | "BIWEEKLY"
  | "MONTHLY_DAY"
  | "MONTHLY_NTH_WEEKDAY"
  | "YEARLY";

/** Future-dated schedule segment (amount/cadence change not yet active on the rule row). */
export interface RecurringRuleScheduledChange {
  effective_from: string;
  account_id: number;
  transfer_to_account_id: number | null;
  category_id: number | null;
  direction: RecurringRuleDirection;
  amount: string;
  currency: string;
  frequency: RecurringRuleFrequency;
  interval: number;
  day_of_week: number | null;
  day_of_month: number | null;
  nth_week: number | null;
  start_date: string;
  end_date: string | null;
}

export type RecurringPaymentStatus =
  | "scheduled"
  | "due_soon"
  | "paid"
  | "missed"
  | "skipped"
  | "paused"
  | "inactive";

export interface RecurringRule {
  id: number;
  household: number;
  name: string;
  account: Account;
  account_id?: number;
  transfer_to_account?: Account | null;
  transfer_to_account_id?: number | null;
  category: Category | null;
  category_id?: number | null;
  direction: RecurringRuleDirection;
  amount: string;
  currency: string;
  frequency: RecurringRuleFrequency;
  interval: number;
  day_of_week: number | null;
  day_of_month: number | null;
  nth_week: number | null;
  start_date: string;
  end_date: string | null;
  active: boolean;
  paused_at: string | null;
  notes: string | null;
  is_bill?: boolean;
  payment_flexibility_days?: number;
  scheduled_change?: RecurringRuleScheduledChange | null;
  /** Canonical next occurrence (YYYY-MM-DD) from backend recurrence engine; null when none. */
  next_occurrence_date?: string | null;
  /** Signed monthly equivalent from backend frequency normalization (Automation summaries). */
  estimated_monthly_amount?: string | null;
  /** Canonical payment status from backend (due-soon threshold owned server-side). */
  payment_status?: RecurringPaymentStatus | null;
  created_at: string;
  updated_at: string;
}

export interface RecurringRulesSummary {
  active_rule_count: number;
  monthly_recurring_obligations: string;
  upcoming_count: number;
  missed_count: number;
  due_soon_count: number;
  due_soon_days: number;
}

export interface RecurringOccurrencePreview {
  due_date: string;
  status: RecurringPaymentStatus | string;
  amount?: string | null;
}

export interface RecurringRuleDetailResponse {
  rule: RecurringRule;
  next_occurrence_date: string | null;
  payment_status: RecurringPaymentStatus | string;
  upcoming_occurrences: RecurringOccurrencePreview[];
}

export type BillChecklistStatus =
  | "projected"
  | "due_soon"
  | "paid"
  | "reconciled"
  | "late"
  | "likely_forgotten"
  | "missed"
  | "skipped";

export interface BillWarning {
  id: string;
  severity: "critical" | "warning" | "info";
  message: string;
}

export interface BillChecklistItem {
  id: number;
  name: string;
  account: { id: number; name: string };
  due_date: string;
  amount: string;
  average_amount?: string | null;
  category: { id: number; name: string } | null;
  source_type: "rule" | "manual" | "imported";
  transaction_id: number | null;
  rule_id: number | null;
  status: BillChecklistStatus;
  base_status?: string;
  paid_date: string | null;
  matched_transaction_id: number | null;
  is_overdue: boolean;
  days_until_due: number;
  skipped: boolean;
  notes: string;
  payment_confidence?: "high" | "medium" | "low";
  payment_confidence_score?: number;
  likely_forgotten?: boolean;
  autopay_mode?: "manual" | "autopay" | "unknown";
  autopay_confidence?: "high" | "medium" | "low";
  autopay_label?: string | null;
  autopay_risk?: boolean;
  warnings?: BillWarning[];
}

export interface MonthlyBillChecklist {
  month: string;
  total_projected: string;
  total_paid: string;
  total_remaining: string;
  missed_count: number;
  late_count?: number;
  due_soon_count?: number;
  forgotten_count?: number;
  overdue_count?: number;
  total_count: number;
  paid_count: number;
  remaining_count?: number;
  warnings?: BillWarning[];
  items: BillChecklistItem[];
  is_projection_month?: boolean;
}

export interface BillsOverviewResponse {
  center_month: string;
  months: MonthlyBillChecklist[];
  checklist: MonthlyBillChecklist;
  warnings: BillWarning[];
}

export interface BillOccurrenceDetail {
  occurrence: BillChecklistItem;
  payment_history: Array<{
    id: number;
    date: string;
    amount: string;
    payee: string;
    status: string;
    source: string;
    reconciled: boolean;
  }>;
  amount_trend: Array<{ month: string; label: string; amount: string | null }>;
  linked_transactions: Array<{ id: number; date: string; amount: string; payee: string }>;
  rule: { id: number; name: string; frequency: string; amount: string } | null;
}

export interface DashboardBillsSummary {
  month: string;
  paid_count: number;
  total_count: number;
  missed_count: number;
  late_count?: number;
  forgotten_count?: number;
  due_soon_count?: number;
  remaining_count?: number;
  total_remaining?: string;
  label: string;
  missed_message: string | null;
  checklist_url: string;
  warnings?: BillWarning[];
}

export type SubscriptionIntelligenceSource = "recurring_rule" | "detected";

export interface SubscriptionIntelligenceItem {
  id: string;
  source: SubscriptionIntelligenceSource;
  rule_id: number | null;
  name: string;
  monthly_amount: string;
  category: string | null;
  account_name: string | null;
  active: boolean;
  charge_count: number | null;
  last_charge_date: string | null;
  confidence: "high" | "medium" | "low" | null;
}

export interface SubscriptionIntelligenceResponse {
  monthly_commitments_total: string;
  subscription_count: number;
  subscriptions: SubscriptionIntelligenceItem[];
  suggested: SubscriptionIntelligenceItem[];
  suggested_monthly_total: string;
}

export type ScenarioTemplateKey =
  | "blank"
  | "buy_house"
  | "lose_job"
  | "move"
  | "raise_income"
  | "pay_off_debt"
  | "new_car"
  | "custom";

export interface Scenario {
  id: number;
  household: number;
  name: string;
  description: string;
  template: ScenarioTemplateKey;
  horizon_months: number;
  created_at: string;
  updated_at: string;
}

export interface ScenarioRuleOverride {
  id: number;
  scenario: number;
  rule: RecurringRule;
  rule_id?: number;
  override_amount: string | null;
  override_active: boolean | null;
  override_start_date: string | null;
  override_end_date: string | null;
  override_account: Account | null;
  override_account_id?: number | null;
  override_category: Category | null;
  override_category_id?: number | null;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface ScenarioAddedRecurring {
  id: number;
  scenario: number;
  name: string;
  account: Account;
  account_id?: number;
  transfer_to_account?: Account | null;
  transfer_to_account_id?: number | null;
  category: Category | null;
  category_id?: number | null;
  direction: "INCOME" | "EXPENSE" | "TRANSFER";
  amount: string;
  currency: string;
  frequency: RecurringRuleFrequency;
  interval: number;
  day_of_week: number | null;
  day_of_month: number | null;
  nth_week: number | null;
  start_date: string;
  end_date: string | null;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface ScenarioOneTimeEvent {
  id: number;
  scenario: number;
  date: string;
  account: Account;
  account_id?: number;
  transfer_to_account?: Account | null;
  transfer_to_account_id?: number | null;
  description: string;
  category: Category | null;
  category_id?: number | null;
  direction: "INCOME" | "EXPENSE" | "TRANSFER";
  amount: string;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface ScenarioCategoryShock {
  id: number;
  scenario: number;
  category: Category;
  category_id?: number;
  percent_change: string;
  start_date: string;
  end_date: string | null;
  created_at: string;
  updated_at: string;
}

/** Aggregate read payload for `/api/scenarios/{id}/changes/`. */
export interface ScenarioChangesResponse {
  overrides: ScenarioRuleOverride[];
  one_time_events: ScenarioOneTimeEvent[];
  category_shocks: ScenarioCategoryShock[];
  added_recurring: ScenarioAddedRecurring[];
}

export interface ScenarioComparisonMetric {
  base: string | number | null;
  scenario: string | number | null;
  delta: string | null;
}

export interface ScenarioForecastChange {
  date: string | null;
  account_id: number | null;
  account_name: string;
  event: string;
  base_amount: string;
  scenario_amount: string;
  delta: string;
  effect_kind: "cash_flow" | "debt" | "savings" | "transfer_only";
  rule_id: number | null;
  is_recurring: boolean;
  source?: string | null;
}

export interface ScenarioForecastChangeGroup {
  event: string;
  account_id: number | null;
  account_name: string;
  rule_id: number | null;
  frequency: string;
  occurrence_count: number;
  delta_per_occurrence: string;
  /** Backend-normalized monthly equivalent of delta_per_occurrence. */
  delta_monthly?: string;
  total_delta: string;
  first_date: string | null;
  effect_kind: string;
  base_amount: string;
  scenario_amount: string;
}

export interface ScenarioRiskExplanation {
  is_risky: boolean;
  /** credit_only = change hits credit card only; cash checking unaffected */
  impact_scope?: "cash" | "credit_only" | "mixed";
  cash_lowest_unchanged?: boolean;
  first_problem_date: string | null;
  first_problem_account_id: number | null;
  first_problem_account_name: string | null;
  triggering_event: string | null;
  base_lowest_balance: string | null;
  base_lowest_balance_date: string | null;
  base_first_problem_date?: string | null;
  scenario_first_problem_date?: string | null;
  /** Account that first goes negative in the scenario window, even if the plan improved. */
  scenario_first_problem_account_name?: string | null;
  /** True when the scenario still has a cash shortfall in the selected period. */
  scenario_has_cash_shortfall?: boolean;
  scenario_lowest_balance: string | null;
  scenario_lowest_balance_date: string | null;
  shortfall_amount: string | null;
  amount_needed_to_stay_safe: string | null;
  /** Sum of changed credit-card charge deltas (excludes interest). */
  traceable_credit_charge_delta?: string | null;
  traceable_occurrence_count?: number | null;
  traceable_per_occurrence?: string | null;
  traceable_event?: string | null;
  traceable_account_name?: string | null;
}

export interface ScenarioCreditUtilizationAtHorizon {
  account_id: number;
  account_name: string;
  base_balance_owed: string;
  scenario_balance_owed: string;
  base_utilization_percent: string;
  scenario_utilization_percent: string;
}

export interface ScenarioComparisonResponse {
  scenario_id: number;
  scenario_name: string;
  horizon: string;
  start_date: string;
  end_date: string;
  metrics: Record<string, ScenarioComparisonMetric>;
  summary: {
    overall: "better" | "worse" | "riskier" | "neutral";
    messages: string[];
  };
  forecast_changes?: ScenarioForecastChange[];
  forecast_change_groups?: ScenarioForecastChangeGroup[];
  risk_explanation?: ScenarioRiskExplanation;
  /** Credit card utilization at end of the forecast window (base vs scenario). */
  credit_utilization_at_horizon?: ScenarioCreditUtilizationAtHorizon[];
  /** Present when a guided strategy is configured; null otherwise. */
  guided_strategy_result?: GuidedStrategyResult | null;
}

export interface ScenarioAffordabilityResult {
  affordable: boolean;
  lowest_projected_balance: string | null;
  lowest_projected_balance_date: string | null;
  safe_to_spend_after: string | null;
  base_lowest_projected_balance: string;
  amount: string;
  date: string;
  account_id: number;
  description: string;
}

/** Guided What-If strategy type. Extensible; first supported strategy is Debt First vs. Save First. */
export type GuidedScenarioStrategyType = "debt_first_vs_save_first";

/** Payoff order for guided strategies — same constants as Payment Planner `DebtPayoffStrategy`. */
export type GuidedDebtPayoffStrategy = DebtPayoffStrategy;

/** Nested account reference on a guided-strategy response. */
export interface ScenarioGuidedAccountRef {
  id: number;
  name: string;
  effective_display_name: string;
  account_type: AccountType;
  priority?: number;
}

/** Nested recurring-rule reference on a guided-strategy response. */
export interface ScenarioGuidedRuleRef {
  id: number;
  name: string;
  account_id: number;
  transfer_to_account_id: number | null;
}

export interface ScenarioGuidedStrategy {
  id: number;
  scenario_id: number;
  strategy_type: GuidedScenarioStrategyType;
  source_account: ScenarioGuidedAccountRef;
  savings_account: ScenarioGuidedAccountRef;
  included_debt_accounts: ScenarioGuidedAccountRef[];
  savings_transfer_rules: ScenarioGuidedRuleRef[];
  start_date: string;
  minimum_cash_buffer: string;
  allocation_percent: string;
  payoff_strategy: GuidedDebtPayoffStrategy;
  custom_debt_order: ScenarioGuidedAccountRef[];
  resume_savings_after_payoff: boolean;
  created_at: string;
  updated_at: string;
}

export interface ScenarioGuidedStrategyWritePayload {
  strategy_type: GuidedScenarioStrategyType;
  source_account_id: number;
  savings_account_id: number;
  included_debt_account_ids: number[];
  savings_transfer_rule_ids: number[];
  start_date: string;
  minimum_cash_buffer?: string;
  allocation_percent?: string;
  payoff_strategy?: GuidedDebtPayoffStrategy;
  custom_debt_order_ids?: number[];
  resume_savings_after_payoff?: boolean;
}

/** Status of one selected savings-transfer occurrence after guided allocation. */
export type GuidedTransferOccurrenceStatus =
  | "redirected"
  | "split"
  | "resumed_savings"
  | "buffer_limited"
  | "skipped";

export interface GuidedStrategyHorizonSnapshot {
  savings_at_horizon: string;
  selected_debt_at_horizon: string;
}

export interface GuidedStrategyDebtPayment {
  date: string;
  source_account_id: number;
  debt_account_id: number;
  amount: string;
  original_transfer_rule_id: number;
  original_transfer_amount: string;
  priority_at_payment: number;
}

export interface GuidedStrategyTransferOccurrence {
  date: string;
  rule_id: number;
  original_amount: string;
  affordable_amount: string;
  redirected_to_debt: string;
  sent_to_savings: string;
  left_in_source: string;
  source_balance_before: string;
  source_balance_after: string;
  status: GuidedTransferOccurrenceStatus;
}

export interface GuidedStrategyDebtAccountSummary {
  account_id: number;
  name: string;
  opening_owed: string;
  ending_owed: string;
  guided_payments: string;
  payoff_date: string | null;
}

/**
 * Hypothetical Debt First vs. Save First comparison extras.
 *
 * `net_position_break_even_date` is the first date guided (savings − selected debt)
 * catches up to baseline after previously trailing. It is not a savings-only catch-up.
 * `break_even_date` is the same net-position date (contract alias).
 * `savings_balance_catch_up_date` is savings balances only.
 */
export interface GuidedStrategyResult {
  strategy_type: GuidedScenarioStrategyType;
  start_date: string;
  end_date: string;
  source_account_id: number;
  savings_account_id: number;
  payoff_strategy: GuidedDebtPayoffStrategy;
  allocation_percent: string;
  minimum_cash_buffer: string;
  baseline: GuidedStrategyHorizonSnapshot;
  debt_first: GuidedStrategyHorizonSnapshot;
  total_planned_for_savings: string;
  total_redirected_to_debt: string;
  total_sent_to_savings: string;
  total_left_in_source_due_to_buffer: string;
  total_unallocated_after_payoff: string;
  interest_avoided_within_horizon: string;
  debt_free_date: string | null;
  savings_resumed_date: string | null;
  net_position_break_even_date: string | null;
  savings_balance_catch_up_date: string | null;
  break_even_date: string | null;
  lowest_source_balance: string | null;
  lowest_source_balance_date: string | null;
  debt_payments: GuidedStrategyDebtPayment[];
  transfer_occurrences: GuidedStrategyTransferOccurrence[];
  debt_accounts: GuidedStrategyDebtAccountSummary[];
}

/** Deterministic what-if transfer simulation (calendar drawer). */
export type TransferSimulationResultStatus = "resolved" | "partial" | "failed";

export interface ResolveRiskSimulationPreview {
  base_lowest_projected_balance?: string | null;
  simulated_lowest_projected_balance?: string | null;
  simulated_lowest_date?: string | null;
  base_horizon_lowest_projected_balance?: string | null;
  base_horizon_lowest_date?: string | null;
  simulated_horizon_lowest_projected_balance?: string | null;
  simulated_horizon_lowest_date?: string | null;
  risk_resolved?: boolean;
  result_status?: "resolved" | "partial" | "failed" | string;
  improvement_amount?: string | null;
  recovery_insight?: string | null;
  transfer_date?: string | null;
}

export interface ResolveRiskAction {
  id: string;
  kind: string;
  severity: string;
  title: string;
  why: string;
  recommended_action: string;
  priority_score: number;
  account_id?: number | null;
  related_account_id?: number | null;
  rule_id?: number | null;
  recommended_amount?: string | null;
  recommended_date?: string | null;
  primary_action_label?: string | null;
  primary_action_url?: string | null;
  primary_action_type?: string | null;
  simulation: ResolveRiskSimulationPreview;
}

export interface ResolveRiskSummary {
  account_id: number;
  account_name: string;
  forecast_days: number;
  risk_date: string | null;
  risk_date_label: string | null;
  lowest_projected_balance: string;
  minimum_buffer: string;
  available_to_spend: string | null;
  risk_status: string | null;
  headline: string;
}

export interface ResolveRiskPlan {
  eligible: boolean;
  account_id?: number;
  account_name?: string;
  message?: string;
  summary?: ResolveRiskSummary;
  actions?: ResolveRiskAction[];
  snooze_id?: string;
}

export interface TransferSimulationResult {
  from_account_id: number;
  to_account_id: number;
  amount: string;
  transfer_date: string;
  focus_date: string;
  result_status: TransferSimulationResultStatus;
  risk_resolved: boolean;
  base_lowest_projected_balance: string | null;
  simulated_lowest_projected_balance: string | null;
  horizon_lowest_projected_balance: string | null;
  horizon_lowest_date: string | null;
  base_horizon_lowest_date: string | null;
  base_next_risk_date: string | null;
  simulated_next_risk_date: string | null;
  safe_to_spend_after: string | null;
  base_safe_to_spend: string | null;
  recovery_date: string | null;
  recovery_days_until: number | null;
  recovery_description: string | null;
  recovery_is_payroll: boolean;
  recovery_insight: string;
  source_account_id: number;
  source_account_name: string;
  source_lowest_projected_balance: string | null;
  source_minimum_buffer: string;
  source_buffer_warning: boolean;
  to_account_name: string;
}

export interface TimelineRow {
  date: string;
  description: string;
  account_id: number;
  account_name: string;
  category_id: number | null;
  category_name: string | null;
  amount: string;
  type: string;
  status: string;
  source: "actual" | "rule" | "interest";
  rule_id: number | null;
  transaction_id: number | null;
  running_balance: string;
  /**
   * Canonical forecast balance after this row (Pending/Upcoming).
   * Django still sends this for parity and fallback. In `client` financial-engine
   * mode the display adapter may replace it with the local walk.
   */
  balance_after?: string | null;
  /** Authoritative: False when superseded/shadowed — excluded from ledger walk and Bal column. */
  financially_active?: boolean;
  /** Why this row does not carry an independent financial effect (debug / support). */
  suppression_reason?:
    | "superseded_by_posting"
    | "shadow_rule_sibling"
    | "import_match_fulfilled"
    | null;
  /** Transaction id that carries the canonical financial effect when this row is suppressed. */
  canonical_transaction_id?: number | null;
  /** Cleared/imported transaction that fulfilled a planned occurrence. */
  fulfilled_by_transaction_id?: number | null;
  /** Whether this transaction has been reconciled. */
  reconciled?: boolean;
  /** Running balance stored when this row was reconciled (signed; credit = negative debt). */
  reconciled_balance?: string | number | null;
  /** Raw Transaction.source (plaid, actual, rule, …). */
  txn_source?: string | null;
  import_match_status?: string | null;
  plaid_transaction_id?: string | null;
}

export interface TimelineResponse {
  timeline: TimelineRow[];
  account_summary: { account_id: number; account_name: string; ending_balance: string }[];
  /** When exclude_reconciled_past: opening balance for the unreconciled past ledger list. */
  past_opening_balance?: string;
  /**
   * Opt-in inputs for the client financial engine.
   * Shadow: `include_engine_shadow=true` — anchors + server `balance_after`.
   * Client: `balance_walk=client` — anchors + `balance_walk_source: "client"`;
   * row `balance_after` is JSON null (server walk skipped).
   */
  engine_shadow?: {
    as_of: string;
    balance_walk_source?: "server" | "client";
    accounts: { account_id: number; posted_balance_before_pending: string }[];
  };
}

export type TimelineCalendarRiskLevel = "none" | "watch" | "critical";

/**
 * Canonical day presentation status for Calendar coloring.
 * Derived only from future canonical account balances vs zero/buffer.
 * Past days are always "healthy" for presentation (never warning/critical).
 */
export type TimelineCalendarPresentationStatus = "healthy" | "warning" | "critical";

export interface TimelineCalendarTransaction {
  id: string | number | null;
  date?: string;
  account_id?: number | null;
  description: string;
  account_name: string;
  amount: string | null;
  category: string | null;
  kind: string;
  source: string | null;
  /** Ledger row status (PLANNED, CLEARED, RECONCILED, …). */
  status?: string | null;
  rule_id?: number | null;
  transaction_id?: number | null;
  reconciled?: boolean;
  cleared?: boolean;
  balance_after: string | null;
  is_transfer: boolean;
  is_internal_transfer?: boolean;
  is_credit_card_payment?: boolean;
  risk_flag?: boolean;
  transfer_from_account_name?: string | null;
  transfer_to_account_name?: string | null;
}

/** Top cash-flow line items for a day (sorted by |amount|). */
export interface TimelineDayDriver {
  description: string;
  amount: string;
  kind: string;
  is_transfer?: boolean;
  account_name?: string;
}

/** When a stressed day is expected to recover (zero or buffer). */
export interface DayRecoveryInfo {
  recovery_date?: string | null;
  recovery_days_until?: number | null;
  recovery_target?: "zero" | "buffer" | null;
  recovery_description?: string | null;
  recovery_is_payroll?: boolean;
  recovery_balance?: string | null;
}

export interface TimelineCalendarDay extends DayLowestBalanceMarker, DayRecoveryInfo {
  date: string;
  /** True for today and future forecast days; false for historical lookback. */
  is_forecast?: boolean;
  /** household_cash when unfiltered; account when account filter is active. */
  balance_scope?: "household_cash" | "account";
  income_total: string;
  expense_total: string;
  transfer_total: string;
  net_total: string;
  ending_balance: string;
  lowest_balance: string;
  /**
   * Canonical presentation: healthy | warning | critical.
   * critical = future account balance < 0; warning = future below buffer; else healthy.
   * Past days are always healthy. Prefer this over risk_level / heat_level / is_negative.
   */
  presentation_status?: TimelineCalendarPresentationStatus;
  risk_level: TimelineCalendarRiskLevel;
  risk_reason: string | null;
  has_risk: boolean;
  /** Legacy heatmap label; kept in sync with presentation_status (not an independent risk engine). */
  heat_level?: DayHeatLevel;
  heat_label?: string;
  heat_reason?: string | null;
  affected_account_name?: string | null;
  below_buffer_amount?: string | null;
  is_negative?: boolean;
  credit_balance_warnings?: CreditBalanceWarning[];
  biggest_drivers?: TimelineDayDriver[];
  transactions: TimelineCalendarTransaction[];
}

export interface TimelineCalendarRiskyAccount {
  account_id: number;
  account_name: string;
  lowest_projected_balance: string | null;
  risk_date: string | null;
  risk_status: string | null;
}

export interface TimelineCalendarSummary {
  lowest_balance: string | null;
  lowest_balance_date: string | null;
  next_risk_date: string | null;
  best_balance: string | null;
  best_balance_date: string | null;
  total_income: string;
  total_expenses: string;
  total_net: string;
  risky_accounts: TimelineCalendarRiskyAccount[];
  /** Always present on loaded Calendar summary payloads. */
  safe_until: CalendarSafeUntil;
}

export type CalendarSafeUntilStatus = "available" | "no_upcoming_income" | "unavailable";

export interface CalendarSafeUntil {
  status: CalendarSafeUntilStatus;
  /** Machine-readable detail when status is not `available`. */
  reason: string | null;
  next_income_date: string | null;
  safe_amount: string | null;
  unsafe_date: string | null;
  obligations_before_income: string | null;
  current_balance: string | null;
}

export interface TimelineCalendarResponse {
  start_date: string;
  end_date: string;
  scenario_id: number | null;
  scenario_name: string | null;
  account_id: number | null;
  summary: TimelineCalendarSummary;
  days: TimelineCalendarDay[];
}

export interface TimelineCalendarSummaryResponse {
  start_date: string;
  end_date: string;
  scenario_id: number | null;
  scenario_name: string | null;
  account_id: number | null;
  summary: TimelineCalendarSummary;
}

export interface CalendarContinuation {
  end_date: string;
  balances_by_account: Record<string, string>;
}

export interface TimelineCalendarChunkResponse {
  start_date: string;
  end_date: string;
  range_start: string;
  range_end: string;
  scenario_id: number | null;
  scenario_name: string | null;
  account_id: number | null;
  days: TimelineCalendarDay[];
  continuation: CalendarContinuation;
}

export interface StatementTransaction {
  id: number;
  household?: number;
  account: Account;
  account_id?: number;
  posted_date: string;
  description: string;
  amount: string;
  external_id?: string | null;
  raw?: unknown;
  created_at: string;
}

export interface ReconciliationMatch {
  id: number;
  statement_txn: StatementTransaction;
  matched_transaction: Transaction | null;
  matched_transaction_id?: number | null;
  status: "MATCHED" | "UNMATCHED";
  matched_at: string | null;
}

/** Ledger row shown on the bank reconciliation checklist. */
export interface ReconcileTransactionRow {
  id: number;
  date: string;
  payee: string;
  memo: string;
  amount: string;
  direction: TransactionDirection;
  category: string | null;
  source: string;
  cleared: boolean;
  reconciled: boolean;
  running_balance: string | null;
  plaid_transaction_id?: string | null;
  import_match_status?: string | null;
  rule_id?: number | null;
}

export interface ReconcileSetupResponse {
  account_id: number;
  /** Account is reconciled through today with no remaining unreconciled ledger rows. */
  all_reconciled_through_today?: boolean;
  last_reconciled_balance: string;
  period_opening_balance: string;
  app_current_balance: string;
  is_first_reconciliation: boolean;
  account_starting_balance: string | null;
  min_start_date: string;
  period_start_date: string;
  period_end_date: string;
  last_reconcile_period_end: string | null;
  max_end_date: string;
  latest_session_id?: number | null;
  unreconciled_transactions: ReconcileTransactionRow[];
}

/** Canonical live totals from POST /api/reconcile/preview/ (no writes). */
export interface ReconcilePreviewResponse {
  account_id: number;
  period_start_date: string;
  period_end_date: string;
  period_opening_balance: string;
  bank_current_balance: string;
  cleared_balance: string;
  difference: string;
  can_complete: boolean;
  checked_count: number;
  tolerance: string;
}

export interface ReconcileCompleteResponse {
  id: number;
  account_id: number;
  bank_current_balance: string;
  app_current_balance: string;
  last_reconciled_balance: string;
  final_reconciled_balance: string;
  difference: string;
  period_start_date: string | null;
  period_end_date: string | null;
  status: string;
  completed_at: string | null;
  transaction_count?: number;
  checked_transaction_ids: number[];
}

export interface ReconciliationSessionSummary {
  id: number;
  account_id: number;
  period_start_date: string | null;
  period_end_date: string | null;
  opening_balance: string;
  app_balance: string;
  calculated_ending_balance?: string;
  bank_balance: string;
  difference: string;
  transaction_count: number;
  is_active: boolean;
  is_balanced: boolean;
  completed_at: string | null;
  completed_by: string | null;
  undone_at: string | null;
  undone_by: string | null;
  can_undo?: boolean;
}

export interface ReconciliationSessionDetail extends ReconciliationSessionSummary {
  account_name: string;
  transactions: Array<{
    id: number;
    date: string;
    payee: string;
    memo: string;
    category: string | null;
    amount: string;
    reconciled_balance: string | null;
    source: string;
    plaid_transaction_id?: string | null;
    import_match_status?: string | null;
    rule_id?: number | null;
  }>;
}

export interface ReconciliationSessionListResponse {
  results: ReconciliationSessionSummary[];
}

export interface ReconciliationUndoResponse {
  success: boolean;
  account_id: number;
  undone_session_id: number;
  transactions_unreconciled_count: number;
  new_last_reconciled_through: string | null;
}

/** In-app notification for a recurring rule charge due within the next few days. */
export interface UpcomingChargeNotification {
  id: number;
  rule_id: number;
  rule_name: string;
  rule_amount: string;
  rule_currency: string;
  account_name: string;
  due_date: string;
  created_at: string;
  read_at: string | null;
}

/** Organizational labels only; inclusion is user-controlled. */
export const DTI_INCOME_TYPES = [
  "employment",
  "self_employment",
  "contract",
  "rental",
  "retirement",
  "social_security",
  "disability",
  "alimony",
  "child_support",
  "other",
] as const;
export type DtiIncomeType = (typeof DTI_INCOME_TYPES)[number];

export const DTI_DEBT_TYPES = [
  "credit_card",
  "auto_loan",
  "student_loan",
  "mortgage",
  "home_equity",
  "personal_loan",
  "installment_loan",
  "alimony",
  "child_support",
  "other",
] as const;
export type DtiDebtType = (typeof DTI_DEBT_TYPES)[number];

export const DTI_PAYMENT_SOURCES = ["manual", "linked_account_minimum"] as const;
export type DtiPaymentSource = (typeof DTI_PAYMENT_SOURCES)[number];

export const DTI_STUDENT_LOAN_STATUSES = [
  "repayment",
  "deferred",
  "forbearance",
  "unknown",
] as const;
export type DtiStudentLoanStatus = (typeof DTI_STUDENT_LOAN_STATUSES)[number];

export const DTI_STUDENT_LOAN_PAYMENT_METHODS = [
  "manual",
  "fha_deferred_balance_percent",
] as const;
export type DtiStudentLoanPaymentMethod = (typeof DTI_STUDENT_LOAN_PAYMENT_METHODS)[number];

export type DtiCalculationStatus = "calculated" | "gross_income_required";

export interface DtiCalculationWarning {
  code: string;
  message: string;
  debt_item_id?: number | null;
  linked_account_id?: number | null;
}

export interface DtiPaymentCalculation {
  method: DtiStudentLoanPaymentMethod | DtiPaymentSource | string;
  label: string;
  balance?: string;
  percentage?: string;
  multiplier?: string;
  calculated_monthly_payment?: string;
  configured_monthly_payment?: string;
}

export interface DtiLinkedAccountRef {
  id: number;
  name: string;
  effective_display_name: string;
  account_type: AccountType;
  status: string;
  minimum_payment_amount: string | null;
  minimum_payment_source?: MinimumPaymentSource | string | null;
  minimum_payment_freshness?: MinimumPaymentFreshness | string | null;
  minimum_payment_warning?: string | null;
  minimum_payment_warning_code?: string | null;
  provider_minimum_payment_observed_at?: string | null;
}

export interface DtiProfile {
  id: number | null;
  household_id: number;
  /** Planning target (%). User-editable; not an approval limit. Decimal string. */
  target_back_end_dti_percent: string;
  /** Optional planning target (%). Decimal string, or null when unused. */
  target_front_end_dti_percent: string | null;
  current_housing_payment: string;
  current_housing_label: string;
  include_current_housing_in_current_dti: boolean;
  is_saved: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface DtiProfileWritePayload {
  target_back_end_dti_percent?: string;
  target_front_end_dti_percent?: string | null;
  current_housing_payment?: string;
  current_housing_label?: string;
  include_current_housing_in_current_dti?: boolean;
}

export interface DtiIncomeSource {
  id: number;
  household_id: number;
  name: string;
  gross_monthly_amount: string;
  income_type: DtiIncomeType;
  included: boolean;
  notes: string;
  position: number;
  created_at: string;
  updated_at: string;
}

export interface DtiIncomeSourceWritePayload {
  household_id: number;
  name: string;
  gross_monthly_amount: string;
  income_type?: DtiIncomeType;
  included?: boolean;
  notes?: string;
  position?: number;
}

export interface DtiDebtItem {
  id: number;
  household_id: number;
  name: string;
  debt_type: DtiDebtType;
  monthly_payment: string;
  payment_source: DtiPaymentSource;
  effective_monthly_payment: string;
  outstanding_balance: string | null;
  linked_account_id: number | null;
  linked_account: DtiLinkedAccountRef | null;
  included: boolean;
  months_remaining: number | null;
  notes: string;
  position: number;
  student_loan_status?: DtiStudentLoanStatus | null;
  student_loan_payment_method?: DtiStudentLoanPaymentMethod | null;
  payment_calculation?: DtiPaymentCalculation | null;
  warnings?: DtiCalculationWarning[];
  created_at: string;
  updated_at: string;
}

export interface DtiDebtItemWritePayload {
  household_id: number;
  name: string;
  debt_type?: DtiDebtType;
  monthly_payment?: string;
  outstanding_balance?: string | null;
  linked_account_id?: number | null;
  payment_source?: DtiPaymentSource;
  student_loan_status?: DtiStudentLoanStatus | null;
  student_loan_payment_method?: DtiStudentLoanPaymentMethod | null;
  included?: boolean;
  months_remaining?: number | null;
  notes?: string;
  position?: number;
}

export interface DtiProposedHousingInput {
  principal_and_interest?: string;
  property_taxes?: string;
  homeowners_insurance?: string;
  mortgage_insurance?: string;
  hoa_dues?: string;
  other_required_housing_costs?: string;
}

export interface DtiProposedHousingBreakdown extends Required<DtiProposedHousingInput> {
  total: string;
}

export const DTI_PROPOSED_HOUSING_MODES = ["monthly_payment", "purchase"] as const;
export type DtiProposedHousingMode = (typeof DTI_PROPOSED_HOUSING_MODES)[number];

export const DTI_DOWN_PAYMENT_TYPES = ["dollars", "percent"] as const;
export type DtiDownPaymentType = (typeof DTI_DOWN_PAYMENT_TYPES)[number];

export const DTI_LOAN_ESTIMATE_TYPES = ["fha", "fixed_rate_manual"] as const;
export type DtiLoanEstimateType = (typeof DTI_LOAN_ESTIMATE_TYPES)[number];

export interface DtiProposedPurchaseInput {
  purchase_price: string;
  down_payment_type: DtiDownPaymentType;
  down_payment_value: string;
  annual_interest_rate: string;
  loan_term_years: number;
  annual_property_taxes?: string;
  annual_homeowners_insurance?: string;
  monthly_mortgage_insurance?: string;
  monthly_hoa_dues?: string;
  other_required_monthly_housing_costs?: string;
  loan_estimate_type?: DtiLoanEstimateType;
  finance_upfront_mip?: boolean;
}

export interface DtiPurchaseEstimateResult {
  purchase_price: string;
  down_payment_type: DtiDownPaymentType | string;
  down_payment_value: string;
  down_payment_amount: string;
  down_payment_percent: string;
  loan_amount: string;
  annual_interest_rate: string;
  loan_term_years: number;
  number_of_payments: number;
  monthly: DtiProposedHousingBreakdown;
  loan_estimate_type?: DtiLoanEstimateType | string;
  base_loan_amount?: string;
  total_financed_loan_amount?: string;
  finance_upfront_mip?: boolean | null;
  upfront_mip_rate?: string | null;
  upfront_mip_amount?: string | null;
  annual_mip_rate?: string | null;
  estimated_monthly_mip?: string | null;
  annual_mip_duration?: string | null;
  monthly_mip_method?: string | null;
  mip_source_label?: string | null;
  mip_source_url?: string | null;
  mortgage_insurance_source?: string | null;
}

export interface DtiProposedEquation {
  estimated_housing_payment: string;
  other_included_monthly_debt: string;
  total_proposed_obligations: string;
  gross_monthly_income: string;
  proposed_front_end_dti_percent: string | null;
  proposed_back_end_dti_percent: string | null;
}

type DtiCalculationRequestBase = {
  household_id: number;
  target_back_end_dti_percent?: string;
  target_front_end_dti_percent?: string | null;
  excluded_debt_item_ids?: number[];
};

export type DtiMonthlyPaymentCalculationRequest = DtiCalculationRequestBase & {
  proposed_housing_mode?: "monthly_payment" | null;
  proposed_housing: DtiProposedHousingInput;
  proposed_purchase?: null;
};

export type DtiPurchaseCalculationRequest = DtiCalculationRequestBase & {
  proposed_housing_mode: "purchase";
  proposed_purchase: DtiProposedPurchaseInput;
  proposed_housing?: null;
};

/** Flexible calculate payload. Older clients may omit `proposed_housing_mode`. */
export type DtiCalculationRequest = DtiCalculationRequestBase & {
  proposed_housing_mode?: DtiProposedHousingMode | null;
  proposed_housing?: DtiProposedHousingInput | null;
  proposed_purchase?: DtiProposedPurchaseInput | null;
};

export interface DtiCalculationInputs {
  gross_monthly_income: string;
  current_housing_payment: string;
  non_housing_monthly_debt: string;
  target_back_end_dti_percent: string;
  target_front_end_dti_percent: string | null;
}

export interface DtiBucketResult {
  front_end_dti_percent: string | null;
  back_end_dti_percent: string | null;
  total_monthly_obligations: string;
  remaining_capacity_at_target: string;
  amount_over_target: string;
  housing?: DtiProposedHousingBreakdown;
}

export interface DtiCapacityResult {
  /** Planning estimate at the selected target DTI; not an approved mortgage payment. */
  target_total_obligation_capacity: string;
  max_proposed_housing_payment_at_target: string;
}

export interface DtiPayoffImpact {
  debt_item_id: number | null;
  name: string;
  effective_monthly_payment: string;
  current_back_end_dti: string | null;
  back_end_dti_after_payoff: string | null;
  dti_reduction_percentage_points: string | null;
  additional_housing_capacity_at_target: string;
  linked_account_id: number | null;
  warnings: DtiCalculationWarning[];
}

export interface DtiCreditCardSuggestion {
  account_id: number;
  name: string;
  effective_display_name: string;
  current_balance: string;
  minimum_payment_amount: string | null;
  minimum_payment_usable: boolean;
  suggested_debt_type: DtiDebtType;
}

export interface DtiCalculationResponse {
  household_id: number;
  status: DtiCalculationStatus;
  inputs: DtiCalculationInputs;
  current: DtiBucketResult;
  proposed: DtiBucketResult | null;
  proposed_equation?: DtiProposedEquation | null;
  proposed_housing_mode?: DtiProposedHousingMode | null;
  purchase_estimate?: DtiPurchaseEstimateResult | null;
  capacity: DtiCapacityResult;
  income_sources: Array<
    Pick<
      DtiIncomeSource,
      "id" | "name" | "gross_monthly_amount" | "income_type" | "included" | "notes" | "position"
    >
  >;
  debt_items: Array<
    Pick<
      DtiDebtItem,
      | "id"
      | "name"
      | "debt_type"
      | "monthly_payment"
      | "payment_source"
      | "effective_monthly_payment"
      | "outstanding_balance"
      | "linked_account_id"
      | "linked_account"
      | "included"
      | "months_remaining"
      | "notes"
      | "position"
    > & { warnings?: DtiCalculationWarning[] }
  >;
  payoff_impacts: DtiPayoffImpact[];
  credit_card_suggestions?: DtiCreditCardSuggestion[];
  warnings: DtiCalculationWarning[];
  disclaimer: string;
}

/** Billing plan stored by the backend (Stripe-synchronized). */
export type BillingPlan = "FREE" | "PREMIUM";

/** Development-only simulated plan. Null means use real Stripe billing. */
export type TestPlanOverride = BillingPlan | null;

export interface BillingStatus {
  plan: BillingPlan;
  is_premium: boolean;
  status: string;
  cancel_at_period_end: boolean;
  current_period_end: string | null;
  has_stripe_customer: boolean;
  entitlements?: BillingEntitlements;
  /** Admin-granted beta Premium. Independent of Stripe. */
  complimentary_premium?: boolean;
  complimentary_premium_until?: string | null;
  /** Present only when the backend allows development plan simulation. */
  test_override_available?: boolean;
  test_plan_override?: TestPlanOverride;
  effective_plan?: BillingPlan;
}

export interface TestPlanOverrideResponse {
  test_plan_override: TestPlanOverride;
  effective_plan: BillingPlan;
}

export type ComplimentaryInvitationPreviewStatus =
  | "pending"
  | "invalid"
  | "expired"
  | "revoked"
  | "accepted";

export interface ComplimentaryInvitationPreview {
  status: ComplimentaryInvitationPreviewStatus;
  email?: string;
  complimentary_premium_until?: string;
  expires_at?: string;
}

export interface ComplimentaryInvitationAcceptResponse {
  status: "accepted";
  complimentary_premium_until: string;
  plan: BillingPlan;
  is_premium: boolean;
  entitlements?: BillingEntitlements;
}

export interface BillingPlanLimits {
  linked_institutions: number | null;
  manual_accounts: number | null;
  recurring_rules: number | null;
  operational_forecast_days: number;
  goals: number | null;
}

export interface BillingPlanUsage {
  linked_institutions: number;
  manual_accounts: number;
  recurring_rules: number;
  goals: number;
}

export interface BillingEntitlements {
  plan: BillingPlan;
  is_premium: boolean;
  plaid_bank_sync: boolean;
  payment_planner_full: boolean;
  reports_advanced: boolean;
  limits: BillingPlanLimits;
  usage: BillingPlanUsage;
}

export interface CheckoutSessionResponse {
  url: string;
  session_id: string;
}

export interface PortalSessionResponse {
  url: string;
}


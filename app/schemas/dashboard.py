from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.core.income import IncomeBucket


class DashboardBankQuote(BaseModel):
    bank_code: str
    bank_name: str
    channel_label: str
    buy_unit_rate: Decimal | None = None
    sell_unit_rate: Decimal | None = None
    quoted_at: datetime | None = None
    fetched_at: datetime | None = None
    stale: bool = False


class DashboardCurrencyRate(BaseModel):
    currency: str
    display_scale: int
    display_rate: Decimal | None
    rate_date: date | None
    change_pct: float | None
    bank_rates: list[DashboardBankQuote] = Field(default_factory=list)


class DashboardCurrencyPosition(BaseModel):
    currency: str
    quantity: Decimal
    average_buy_rate: Decimal
    current_rate: Decimal
    current_rate_date: str | None = None
    current_value: Decimal
    result_value: Decimal
    realized_result_value: Decimal = Decimal("0")
    total_result_value: Decimal = Decimal("0")


class DashboardDebtTotals(BaseModel):
    debt_lend_outstanding: Decimal
    debt_borrow_outstanding: Decimal
    debt_net_position: Decimal
    active_debt_cards: int
    debt_summary_available: bool = True


class DashboardSummary(DashboardDebtTotals):
    date_from: str
    date_to: str
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    debt_cashflow_total: Decimal = Decimal("0")
    fx_cashflow_total: Decimal = Decimal("0")
    cashflow_total: Decimal = Decimal("0")
    balance_with_currency_result: Decimal = Decimal("0")
    currency_book_value: Decimal = Decimal("0")
    currency_current_value: Decimal = Decimal("0")
    currency_result_value: Decimal = Decimal("0")
    currency_unrealized_result_value: Decimal = Decimal("0")
    currency_realized_result_value: Decimal = Decimal("0")
    currency_total_result_value: Decimal = Decimal("0")
    currency_buy_trades_count: int = 0
    currency_sell_trades_count: int = 0
    currency_buy_volume_base: Decimal = Decimal("0")
    currency_sell_volume_base: Decimal = Decimal("0")
    currency_buy_average_rate: Decimal = Decimal("0")
    currency_sell_average_rate: Decimal = Decimal("0")
    active_currency_positions: int = 0
    tracked_currency_positions: list[DashboardCurrencyPosition] = Field(default_factory=list)
    currency_summary_available: bool = True


class DashboardLatencyStats(BaseModel):
    samples: int
    avg_ms: float
    min_ms: float
    max_ms: float
    p50_ms: float
    p95_ms: float


class DashboardResponseSizeStats(BaseModel):
    samples: int
    avg_bytes: int
    max_bytes: int


class DashboardCacheRuntime(BaseModel):
    backend: str
    redis_available: bool
    redis_host: str
    redis_port: int
    local_entry_count: int
    namespace_ttls: dict[str, int]


class DashboardSummaryMetrics(BaseModel):
    cache_hit_total: int
    cache_miss_total: int
    cache_invalidate_total: int
    cache_invalidated_keys_total: int
    cache_hit_ratio: float
    latency_total: DashboardLatencyStats
    latency_miss_compute: DashboardLatencyStats
    endpoint_request_totals: dict[str, int]
    endpoint_response_bytes: dict[str, DashboardResponseSizeStats]
    database_query_total: int
    database_query_error_total: int
    database_query_latency: DashboardLatencyStats
    cache_runtime: DashboardCacheRuntime


class DashboardDebtPreviewDebt(BaseModel):
    id: int
    direction: str
    principal: Decimal
    original_principal: Decimal
    currency: str = "BYN"
    base_currency: str = "BYN"
    current_rate: Decimal | None = None
    current_rate_date: date | None = None
    current_base_principal: Decimal = Decimal("0")
    repaid_total: Decimal
    current_base_repaid_total: Decimal = Decimal("0")
    outstanding_total: Decimal
    current_base_outstanding_total: Decimal = Decimal("0")
    start_date: date
    due_date: date | None = None
    note: str | None = None
    created_at: datetime


class DashboardDebtPreviewCard(BaseModel):
    counterparty_id: int
    counterparty: str
    principal_total: Decimal
    principal_lend_total: Decimal
    principal_borrow_total: Decimal
    repaid_total: Decimal
    outstanding_total: Decimal
    status: str
    nearest_due_date: date | None = None
    debts: list[DashboardDebtPreviewDebt]


class AnalyticsCalendarDay(BaseModel):
    date: str
    in_month: bool
    cashflow_income_total: Decimal | None = None
    cashflow_expense_total: Decimal | None = None
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    operations_count: int
    debt_cashflow_total: Decimal = Decimal("0")
    debt_events_count: int = 0
    fx_cashflow_total: Decimal = Decimal("0")
    fx_events_count: int = 0
    cashflow_total: Decimal = Decimal("0")
    cashflow_events_count: int = 0


class AnalyticsCalendarWeek(BaseModel):
    week_start: str
    week_end: str
    cashflow_income_total: Decimal | None = None
    cashflow_expense_total: Decimal | None = None
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    operations_count: int
    debt_cashflow_total: Decimal = Decimal("0")
    debt_events_count: int = 0
    fx_cashflow_total: Decimal = Decimal("0")
    fx_events_count: int = 0
    cashflow_total: Decimal = Decimal("0")
    cashflow_events_count: int = 0
    days: list[AnalyticsCalendarDay]


class AnalyticsCalendarOut(BaseModel):
    month: str
    month_start: str
    month_end: str
    cashflow_income_total: Decimal | None = None
    cashflow_expense_total: Decimal | None = None
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    operations_count: int
    debt_cashflow_total: Decimal = Decimal("0")
    debt_events_count: int = 0
    fx_cashflow_total: Decimal = Decimal("0")
    fx_events_count: int = 0
    cashflow_total: Decimal = Decimal("0")
    cashflow_events_count: int = 0
    weeks: list[AnalyticsCalendarWeek]


class AnalyticsCalendarYearMonth(BaseModel):
    month: str
    month_start: str
    month_end: str
    cashflow_income_total: Decimal | None = None
    cashflow_expense_total: Decimal | None = None
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    operations_count: int
    debt_cashflow_total: Decimal = Decimal("0")
    debt_events_count: int = 0
    fx_cashflow_total: Decimal = Decimal("0")
    fx_events_count: int = 0
    cashflow_total: Decimal = Decimal("0")
    cashflow_events_count: int = 0


class AnalyticsCalendarYearOut(BaseModel):
    year: int
    year_start: str
    year_end: str
    cashflow_income_total: Decimal | None = None
    cashflow_expense_total: Decimal | None = None
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    operations_count: int
    debt_cashflow_total: Decimal = Decimal("0")
    debt_events_count: int = 0
    fx_cashflow_total: Decimal = Decimal("0")
    fx_events_count: int = 0
    cashflow_total: Decimal = Decimal("0")
    cashflow_events_count: int = 0
    months: list[AnalyticsCalendarYearMonth]


class AnalyticsTopOperation(BaseModel):
    operation_id: int
    operation_date: str
    kind: str
    amount: Decimal
    note: str | None


class AnalyticsTopPosition(BaseModel):
    name: str
    shop_name: str | None
    total_spent: Decimal
    max_unit_price: Decimal
    avg_unit_price: Decimal
    purchases_count: int


class PurchaseQuantityTotals(BaseModel):
    pieces: Decimal = Decimal("0")
    packs: Decimal = Decimal("0")
    mass_kg: Decimal = Decimal("0")
    volume_l: Decimal = Decimal("0")
    content_pieces: Decimal = Decimal("0")
    rows_count: int = 0
    unknown_rows_count: int = 0
    unmeasured_package_rows_count: int = 0


class PurchaseMetrics(BaseModel):
    quantity_totals: PurchaseQuantityTotals | None = None
    amount_totals: dict[str, Decimal] = Field(default_factory=dict)


class PurchaseMetricsSummary(PurchaseMetrics):
    purchases_count: int = 0


class AnalyticsFrequentPosition(PurchaseMetrics):
    product_id: int | None = None
    source_names: list[str] = Field(default_factory=list)
    template_id: int | None = None
    name: str
    shop_name: str | None = None
    purchases_count: int
    quantity_total: Decimal
    amount_total: Decimal


class AnalyticsPositionBucket(PurchaseMetrics):
    key: str
    label: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    purchases_count: int | None = None
    quantity_total: Decimal | None = None
    amount_total: Decimal | None = None


class AnalyticsPositionRow(PurchaseMetrics):
    template_id: int | None
    product_id: int | None = None
    name: str
    shop_name: str | None
    source_names: list[str] = Field(default_factory=list)
    sources_count: int = 0
    purchases_count: int
    quantity_total: Decimal
    amount_total: Decimal
    buckets: list[AnalyticsPositionBucket]


class AnalyticsPositionsOut(BaseModel):
    period: str
    anchor: str
    date_from: str
    date_to: str
    buckets: list[AnalyticsPositionBucket]
    positions: list[AnalyticsPositionRow]
    summary: PurchaseMetricsSummary = Field(default_factory=PurchaseMetricsSummary)


class AnalyticsTopCategory(BaseModel):
    category_id: int | None
    category_name: str
    category_kind: str
    group_id: int | None = None
    group_name: str | None = None
    brand_id: int | None = None
    brand_name: str | None = None
    brand_accent_color: str | None = None
    brand_is_archived: bool = False
    positions_count: int = 0
    purchases_count: int = 0
    item_template_ids: list[int] = Field(default_factory=list)
    total_amount: Decimal
    total_expense: Decimal
    share_pct: float
    change_amount: Decimal = Decimal("0")
    change_pct: float | None
    operations_count: int


class AnalyticsOperationAnomaly(BaseModel):
    operation_id: int
    operation_date: str
    amount: Decimal
    note: str | None
    category_name: str
    ratio_to_median: float


class AnalyticsPriceIncrease(BaseModel):
    template_id: int | None = None
    name: str
    shop_name: str | None
    previous_avg_unit_price: Decimal
    current_avg_unit_price: Decimal
    change_amount: Decimal = Decimal("0")
    change_pct: float
    previous_samples_count: int = 0
    current_samples_count: int = 0
    previous_purchases_count: int = 0
    current_purchases_count: int = 0
    timeline: list["AnalyticsPriceTimelinePoint"] = Field(default_factory=list)


class AnalyticsPriceTimelinePoint(BaseModel):
    date: str
    avg_unit_price: Decimal
    samples_count: int


class AnalyticsDiscountTypeSaving(BaseModel):
    discount_type: str | None = None
    savings_total: Decimal
    regular_total: Decimal
    actual_total: Decimal
    discount_pct: float
    purchases_count: int


class AnalyticsDiscountTimelinePoint(BaseModel):
    date: str
    discount_type: str | None = None
    savings_total: Decimal
    purchases_count: int


class AnalyticsTopDiscountSaving(PurchaseMetrics):
    template_id: int | None = None
    name: str
    shop_name: str | None
    savings_total: Decimal
    regular_total: Decimal
    actual_total: Decimal
    discount_pct: float
    quantity_total: Decimal
    purchases_count: int
    type_breakdown: list[AnalyticsDiscountTypeSaving] = Field(default_factory=list)
    timeline: list[AnalyticsDiscountTimelinePoint] = Field(default_factory=list)


class AnalyticsDiscountBreakdownItem(BaseModel):
    discount_type: str | None = None
    label: str
    savings_total: Decimal
    items_count: int


class IncomeCategoryAmount(BaseModel):
    category_id: int | None
    name: str
    amount: Decimal


class IncomeBucketTotal(BaseModel):
    bucket: IncomeBucket
    amount: Decimal
    categories: list[IncomeCategoryAmount]


class AnalyticsHighlightsOut(BaseModel):
    income_structure: list[IncomeBucketTotal] = Field(default_factory=list)
    comparison_date_from: str | None = None
    comparison_date_to: str | None = None
    cashflow_income_total: Decimal | None = None
    cashflow_expense_total: Decimal | None = None
    prev_cashflow_income_total: Decimal | None = None
    prev_cashflow_expense_total: Decimal | None = None
    cashflow_events_count: int | None = None
    period: str
    category_breakdown_kind: str
    category_breakdown_level: str = "category"
    date_from: str
    date_to: str
    month: str
    month_start: str
    month_end: str
    income_total: Decimal
    expense_total: Decimal
    personal_expense_total: Decimal
    balance: Decimal
    debt_cashflow_total: Decimal = Decimal("0")
    fx_cashflow_total: Decimal = Decimal("0")
    cashflow_total: Decimal = Decimal("0")
    prev_income_total: Decimal
    prev_expense_total: Decimal
    prev_balance: Decimal
    prev_debt_cashflow_total: Decimal = Decimal("0")
    prev_fx_cashflow_total: Decimal = Decimal("0")
    prev_cashflow_total: Decimal = Decimal("0")
    prev_operations_count: int
    surplus_total: Decimal
    deficit_total: Decimal
    discount_savings_total: Decimal = Decimal("0")
    discount_items_count: int = 0
    discount_savings_rate_pct: float | None = None
    discount_savings_by_type: list[AnalyticsDiscountBreakdownItem] = Field(default_factory=list)
    operations_count: int
    avg_daily_expense: Decimal
    max_expense_day_date: str | None
    max_expense_day_total: Decimal
    income_change_pct: float | None
    expense_change_pct: float | None
    balance_change_pct: float | None
    debt_cashflow_change_pct: float | None = None
    fx_cashflow_change_pct: float | None = None
    cashflow_change_pct: float | None = None
    operations_change_pct: float | None
    receipt_amount_total: Decimal = Decimal("0")
    branded_amount_total: Decimal = Decimal("0")
    unbranded_amount_total: Decimal = Decimal("0")
    brand_coverage_pct: float | None = None
    category_breakdown: list[AnalyticsTopCategory]
    top_operations: list[AnalyticsTopOperation]
    top_categories: list[AnalyticsTopCategory]
    anomalies: list[AnalyticsOperationAnomaly]
    top_positions: list[AnalyticsTopPosition]
    frequent_positions: list[AnalyticsFrequentPosition] = Field(default_factory=list)
    price_increases: list[AnalyticsPriceIncrease]
    top_discount_savings: list[AnalyticsTopDiscountSaving] = Field(default_factory=list)


class AnalyticsCalendarAllTimeYear(BaseModel):
    year: int
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    operations_count: int
    cashflow_income_total: Decimal
    cashflow_expense_total: Decimal
    cashflow_total: Decimal
    cashflow_events_count: int


class AnalyticsCalendarAllTimeOut(BaseModel):
    date_from: date
    date_to: date
    income_total: Decimal
    expense_total: Decimal
    balance: Decimal
    operations_count: int
    cashflow_income_total: Decimal
    cashflow_expense_total: Decimal
    cashflow_total: Decimal
    cashflow_events_count: int
    years: list[AnalyticsCalendarAllTimeYear]

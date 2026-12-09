from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.operation import (
    FxPaymentMode,
    FxRateKind,
    FxRateSource,
    OperationOut,
    TagNames,
    OperationReceiptItemIn,
    OperationReceiptItemOut,
)


class PlanCreate(BaseModel):
    tags: TagNames = Field(default_factory=list)
    kind: str
    amount: Decimal | None = None
    currency: str = Field(default="BYN", min_length=3, max_length=3)
    fx_rate_source: FxRateSource = "nbrb"
    fx_bank_code: str | None = Field(default=None, max_length=32)
    fx_bank_channel: str | None = Field(default=None, max_length=20)
    fx_rate_kind: FxRateKind | None = None
    fx_manual_rate: Decimal | None = Field(default=None, gt=0)
    fx_payment_mode: FxPaymentMode = "valuation"
    scheduled_date: date
    category_id: int | None = None
    note: str | None = None
    receipt_items: list[OperationReceiptItemIn] = []
    recurrence_enabled: bool = False
    recurrence_frequency: str | None = Field(default=None, pattern="^(daily|weekly|monthly|yearly)$")
    recurrence_interval: int = Field(default=1, ge=1, le=365)
    recurrence_weekdays: list[int] = Field(default_factory=list)
    recurrence_workdays_only: bool = False
    recurrence_month_end: bool = False
    recurrence_end_date: date | None = None


class PlanUpdate(BaseModel):
    tags: TagNames = Field(default_factory=list)
    resume: bool = False
    kind: str | None = None
    amount: Decimal | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    fx_rate_source: FxRateSource | None = None
    fx_bank_code: str | None = Field(default=None, max_length=32)
    fx_bank_channel: str | None = Field(default=None, max_length=20)
    fx_rate_kind: FxRateKind | None = None
    fx_manual_rate: Decimal | None = Field(default=None, gt=0)
    fx_payment_mode: FxPaymentMode | None = None
    scheduled_date: date | None = None
    category_id: int | None = None
    note: str | None = None
    receipt_items: list[OperationReceiptItemIn] | None = None
    recurrence_enabled: bool | None = None
    recurrence_frequency: str | None = Field(default=None, pattern="^(daily|weekly|monthly|yearly)$")
    recurrence_interval: int | None = Field(default=None, ge=1, le=365)
    recurrence_weekdays: list[int] | None = None
    recurrence_workdays_only: bool | None = None
    recurrence_month_end: bool | None = None
    recurrence_end_date: date | None = None


class PlanResumePreview(BaseModel):
    scheduled_date: date | None = None
    recurrence_frequency: str = Field(default="monthly", pattern="^(daily|weekly|monthly|yearly)$")
    recurrence_interval: int = Field(default=1, ge=1, le=365)
    recurrence_weekdays: list[int] = Field(default_factory=list)
    recurrence_workdays_only: bool = False
    recurrence_month_end: bool = False
    recurrence_end_date: date | None = None


class PlanResumePreviewOut(BaseModel):
    scheduled_date: date


class PlanOut(BaseModel):
    timeline_note_count: int = 0
    tags: TagNames = Field(default_factory=list)
    id: int
    kind: str
    amount: Decimal
    original_amount: Decimal
    currency: str
    base_currency: str
    fx_rate_source: FxRateSource = "nbrb"
    fx_bank_code: str | None = None
    fx_bank_name: str | None = None
    fx_bank_channel: str | None = None
    fx_rate_kind: FxRateKind | None = None
    fx_manual_rate: Decimal | None = None
    fx_payment_mode: FxPaymentMode = "valuation"
    current_rate: Decimal | None = None
    current_rate_scale: int = 1
    current_rate_display: Decimal | None = None
    current_rate_date: date | None = None
    current_rate_quoted_at: datetime | None = None
    current_rate_fetched_at: datetime | None = None
    current_rate_stale: bool = False
    current_base_amount: Decimal
    scheduled_date: date
    due_date: date
    category_id: int | None
    category_name: str | None = None
    category_icon: str | None = None
    category_accent_color: str | None = None
    note: str | None
    receipt_items: list[OperationReceiptItemOut] = []
    receipt_total: Decimal | None = None
    recurrence_enabled: bool
    recurrence_frequency: str | None = None
    recurrence_interval: int = 1
    recurrence_weekdays: list[int] = []
    recurrence_workdays_only: bool = False
    recurrence_month_end: bool = False
    recurrence_end_date: date | None = None
    recurrence_label: str
    status: str
    progress_anchor_at: datetime | None = None
    next_reminder_at: datetime | None = None
    confirmed_operation_id: int | None = None
    confirm_count: int = 0
    skip_count: int = 0
    last_confirmed_at: datetime | None = None
    last_skipped_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True, "extra": "allow"}


class PlanListOut(BaseModel):
    items: list[PlanOut]
    total: int


class PlanConfirmOut(BaseModel):
    plan: PlanOut
    operation: OperationOut


class PlanEventOut(BaseModel):
    tags: TagNames = Field(default_factory=list)
    id: int
    plan_id: int
    operation_id: int | None = None
    event_type: str
    kind: str
    amount: Decimal
    original_amount: Decimal | None = None
    currency: str | None = None
    base_currency: str | None = None
    fx_rate: Decimal | None = None
    fx_rate_source: FxRateSource | None = None
    fx_bank_code: str | None = None
    fx_bank_name: str | None = None
    fx_bank_channel: str | None = None
    fx_rate_kind: FxRateKind | None = None
    fx_rate_scale: int | None = None
    fx_rate_display: Decimal | None = None
    fx_rate_date: date | None = None
    fx_quoted_at: datetime | None = None
    fx_fetched_at: datetime | None = None
    fx_rate_stale: bool | None = None
    fx_payment_mode: FxPaymentMode | None = None
    effective_date: date
    note: str | None = None
    category_name: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True, "extra": "allow"}


class PlanEventListOut(BaseModel):
    items: list[PlanEventOut]
    total: int

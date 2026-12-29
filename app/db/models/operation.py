from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, JSON, LargeBinary, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, case, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, query_expression

from app.core.tags import TagList
from app.db.base import Base


class Operation(Base):
    __tablename__ = "operations"

    # Computed only for the money-flow journal. The stored amount is always the full receipt.
    paid_by_other: Mapped[bool | None] = query_expression()
    tags: Mapped[list[str]] = mapped_column(TagList(), nullable=False, default=list, server_default="")
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # income|expense
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    original_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(3), default="BYN")
    receipt_adjustments: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # Populated when the receipt is priced in the base currency and the card was charged in another.
    receipt_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)

    @hybrid_property
    def item_currency(self):
        return self.receipt_currency or self.currency

    @item_currency.inplace.expression
    @classmethod
    def _item_currency_expression(cls):
        return func.coalesce(cls.receipt_currency, cls.currency)

    @hybrid_property
    def receipt_fx_rate(self):
        return Decimal(1) if self.receipt_currency == self.base_currency else self.fx_rate

    @receipt_fx_rate.inplace.expression
    @classmethod
    def _receipt_fx_rate_expression(cls):
        return case((cls.receipt_currency == cls.base_currency, Decimal(1)), else_=cls.fx_rate)

    base_currency: Mapped[str] = mapped_column(String(3), default="BYN")
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(14, 6), default=Decimal("1.000000"))
    # ``fx_rate`` is always normalized to one unit of ``currency``.  The
    # remaining fields are an immutable quote/provenance snapshot; in
    # particular RUB bank quotes may have ``fx_rate_scale == 100``.
    fx_rate_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    fx_bank_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fx_bank_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    fx_bank_channel: Mapped[str | None] = mapped_column(String(20), nullable=True)
    fx_rate_kind: Mapped[str | None] = mapped_column(String(8), nullable=True)
    fx_rate_scale: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    fx_rate_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    fx_quoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fx_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fx_rate_stale: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    fx_payment_mode: Mapped[str] = mapped_column(String(24), default="valuation", server_default="valuation")
    operation_date: Mapped[date] = mapped_column(Date, index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    has_receipt_scan: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    receipt_scan_data: Mapped[dict | None] = mapped_column(JSON, nullable=True, deferred=True)
    receipt_scan_image: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

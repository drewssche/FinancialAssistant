from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.operation import MeasurementFields


class EntryHistoryQuery(MeasurementFields):
    kind: Literal["income", "expense"]
    as_of: date
    exclude_operation_id: int | None = Field(None, gt=0)
    category_id: int | None = Field(None, gt=0)
    template_id: int | None = Field(None, gt=0)
    variant_id: int | None = Field(None, gt=0)
    shop_name: str | None = Field(None, max_length=160)

    @model_validator(mode="after")
    def single_scope(self):
        if bool(self.category_id) == bool(self.template_id):
            raise ValueError("Укажите либо категорию, либо позицию каталога")
        return self


class EntryHistoryRow(MeasurementFields):
    operation_id: int
    operation_date: date
    currency: str
    amount: Decimal
    base_currency: str
    base_amount: Decimal | None = None
    note: str | None
    shop_name: str | None = None
    name: str | None = None
    quantity: Decimal | None = None
    discount: Decimal | None = None

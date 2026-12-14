"""A receipt pays the shop once. Its shares create claims, not new cash transfers."""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import invalidate_dashboard_analytics_cache, invalidate_dashboard_summary_cache, invalidate_debts_cache
from app.db.models import Debt, DebtCounterparty, DebtIssuance
from app.repositories.operation_repo import OperationRepository
from app.schemas.operation import ReceiptSplit
from app.services.activity_service import ActivityService
from app.services.debt_service import DebtService


class SplitConflict(ValueError):
    pass


class ReceiptSplitService:
    def __init__(self, db: Session, user_id: int):
        self.db = db
        self.user_id = user_id
        self.operations = OperationRepository(db)
        self.debts = DebtService(db)

    def _load(self, operation_id, *, lock=False):
        receipt = self.operations.get_by_id(self.user_id, operation_id, lock=lock)
        if not receipt:
            raise LookupError("Чек не найден")
        rows = self.operations.list_receipt_items_for_operations(
            user_id=self.user_id, operation_ids=[operation_id],
        )[operation_id]
        if not rows or receipt.kind != "expense":
            raise ValueError("Разделить можно расход с позициями")
        if receipt.receipt_currency and receipt.receipt_currency != receipt.currency:
            raise ValueError("Для разделения оплата и цены чека должны быть в одной валюте")
        if sum(row.line_total for row in rows) != receipt.original_amount:
            raise ValueError("Сначала сверьте оплату с суммой позиций чека")
        return receipt, rows

    def _links(self, operation_id):
        return self.db.execute(
            select(DebtIssuance, DebtCounterparty.name)
            .join(Debt, Debt.id == DebtIssuance.debt_id)
            .join(DebtCounterparty, DebtCounterparty.id == Debt.counterparty_id)
            .where(DebtIssuance.receipt_operation_id == operation_id, Debt.user_id == self.user_id,
                   DebtCounterparty.user_id == self.user_id)
            .order_by(DebtIssuance.id)
        ).all()

    def describe(self, operation_id):
        receipt, rows = self._load(operation_id)
        links = self._links(operation_id)
        contacts = [] if links else list(self.db.scalars(
            select(DebtCounterparty.name).where(DebtCounterparty.user_id == self.user_id)
            .order_by(DebtCounterparty.name_ci)
        ))
        return {
            "operation_id": receipt.id, "operation_date": receipt.operation_date,
            "shop": rows[0].shop_name, "currency": receipt.currency, "total": receipt.original_amount,
            "personal": receipt.original_amount - sum(link.amount for link, _ in links),
            "contacts": contacts,
            "items": [{"id": row.id, "name": row.name, "quantity": row.quantity, "unit": row.sale_unit,
                       "total": row.line_total} for row in rows],
            "shares": [{"counterparty": name, "amount": link.amount, "debt_id": link.debt_id,
                        "parts": link.receipt_parts} for link, name in links],
        }

    @staticmethod
    def _allocate(rows, shares):
        # Round cumulative allocations instead of rounding each unit price.
        # The final owner of a discounted line gets exactly the remaining cents.
        by_id = {row.id: row for row in rows}
        used = defaultdict(Decimal)
        names = set()
        allocations = []
        for share in shares:
            name, key = DebtService._normalize_counterparty_name(share.counterparty)
            if key in names or len(key) > 120:
                raise ValueError("Укажите каждого участника один раз")
            names.add(key)
            seen = set()
            total = Decimal("0")
            parts = []
            for part in share.parts:
                row = by_id.get(part.item_id)
                if not row:
                    raise SplitConflict("Позиции чека изменились. Откройте чек заново")
                if row.id in seen or used[row.id] + part.quantity > row.quantity:
                    raise ValueError(f"Проверьте количество товара «{row.name}»")
                seen.add(row.id)
                before = used[row.id]
                used[row.id] += part.quantity
                end = (row.line_total * used[row.id] / row.quantity).quantize(Decimal("0.01"), ROUND_HALF_UP)
                start = (row.line_total * before / row.quantity).quantize(Decimal("0.01"), ROUND_HALF_UP)
                total += end - start
                # Receipt row ids are replaced on edits. Keep the agreed purchase as a snapshot.
                parts.append({"name": row.name, "quantity": str(part.quantity),
                              "unit": row.sale_unit, "amount": str(end - start)})
            if share.amount != total:
                raise ValueError(f"Сумма доли не совпала с чеком. Проверьте позиции для {name}")
            allocations.append((name, total, parts))
        return allocations

    def create(self, operation_id: int, payload: ReceiptSplit, *, commit=True):
        receipt, rows = self._load(operation_id, lock=True)
        if self._links(operation_id):
            raise SplitConflict("Чек уже разделён. Откройте его заново, чтобы увидеть доли")
        if receipt.currency != payload.currency or receipt.operation_date != payload.operation_date:
            raise SplitConflict("Дата или валюта чека изменилась. Откройте чек заново")
        shares = self._allocate(rows, payload.shares)
        for name, amount, parts in shares:
            self.debts.create_debt(
                user_id=self.user_id, counterparty=name, direction="lend", principal=amount,
                currency=receipt.currency, start_date=receipt.operation_date,
                note=f"{rows[0].shop_name or 'Покупка'} · чек №{receipt.id}",
                receipt_operation_id=receipt.id, receipt_parts=parts, commit=False,
            )
        ActivityService(self.db).record(
            user_id=self.user_id, actor_user_id=self.user_id, entity_type="operation",
            entity_id=receipt.id, event_type="updated", title="Чек разделён",
            metadata={"note": " · ".join(f"{name} — {amount:.2f} {receipt.currency}" for name, amount, _ in shares)},
        )
        self.db.flush()
        result = self.describe(operation_id)
        if commit:
            self.db.commit()
            invalidate_debts_cache(self.user_id)
            invalidate_dashboard_summary_cache(self.user_id)
            invalidate_dashboard_analytics_cache(self.user_id)
        return result

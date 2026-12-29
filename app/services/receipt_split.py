"""A receipt pays the shop once. Its shares create claims, not new cash transfers."""

import json
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.money import allocate_largest_remainder
from app.core.cache import (
    invalidate_dashboard_analytics_cache,
    invalidate_dashboard_summary_cache,
    invalidate_debts_cache,
)
from app.db.models import Debt, DebtCounterparty, DebtIssuance, Operation, OperationReceiptItem
from app.repositories.operation_repo import OperationRepository
from app.schemas.operation import ReceiptSplit
from app.services.activity_service import ActivityService


class SplitConflict(ValueError):
    pass


class ReceiptSplitService:
    def __init__(self, db: Session, user_id: int):
        self.db = db
        self.user_id = user_id
        self.operations = OperationRepository(db)
        from app.services.debt_service import DebtService

        self.debts = DebtService(db)

    def _load(self, operation_id, *, lock=False):
        receipt = self.operations.get_by_id(self.user_id, operation_id, lock=lock)
        if not receipt:
            raise LookupError("Чек не найден")
        rows = self.operations.list_receipt_items_for_operations(
            user_id=self.user_id,
            operation_ids=[operation_id],
        )[operation_id]
        if not rows or receipt.kind != "expense":
            raise ValueError("Разделить можно расход с позициями")
        if receipt.receipt_currency and receipt.receipt_currency != receipt.currency:
            raise ValueError("Для разделения оплата и цены чека должны быть в одной валюте")
        reductions = sum(Decimal(v) for v in (receipt.receipt_adjustments or {}).values())
        if sum(row.line_total for row in rows) - reductions != receipt.original_amount:
            raise ValueError("Сначала сверьте оплату с суммой позиций чека")
        return receipt, rows

    @staticmethod
    def _line_totals(receipt, rows):
        totals = [row.line_total for row in rows]
        return allocate_largest_remainder(totals, receipt.original_amount) if receipt.receipt_adjustments else totals

    def _links(self, operation_id, *, lock=False):
        stmt = (
            select(DebtIssuance, DebtCounterparty.name, Debt)
            .join(Debt, Debt.id == DebtIssuance.debt_id)
            .join(DebtCounterparty, DebtCounterparty.id == Debt.counterparty_id)
            .where(
                DebtIssuance.receipt_operation_id == operation_id,
                Debt.user_id == self.user_id,
                DebtCounterparty.user_id == self.user_id,
            )
            .order_by(DebtIssuance.id)
        )
        return self.db.execute(stmt.with_for_update(of=Debt) if lock else stmt).all()

    def contacts(self):
        return list(
            self.db.scalars(
                select(DebtCounterparty.name)
                .where(DebtCounterparty.user_id == self.user_id)
                .order_by(DebtCounterparty.name_ci)
            )
        )

    def describe(self, operation_id):
        receipt, rows = self._load(operation_id)
        links = self._links(operation_id)
        payer = self._payer(links)
        contacts = [] if links else self.contacts()
        return {
            "operation_id": receipt.id,
            "operation_date": receipt.operation_date,
            "shop": rows[0].shop_name,
            "currency": receipt.currency,
            "total": receipt.original_amount,
            "personal": payer["amount"] if payer else receipt.original_amount - sum(link.amount for link, _, _ in links),
            "payer": payer,
            "contacts": contacts,
            "items": [
                {
                    "id": row.id,
                    "name": row.name,
                    "quantity": row.quantity,
                    "unit": row.sale_unit,
                    "total": total,
                }
                for row, total in zip(rows, self._line_totals(receipt, rows), strict=True)
            ],
            "shares": [
                {"counterparty": name, "amount": link.amount, "debt_id": link.debt_id, "parts": link.receipt_parts}
                for link, name, debt in links if debt.direction == "lend"
            ],
        }

    @staticmethod
    def _payer(links):
        for link, name, debt in links:
            if debt.direction == "borrow":
                return {"name": name, "debt_id": debt.id, "amount": link.amount}
        return None

    @staticmethod
    def _version(links):
        if not links:
            return None
        snapshot = [(link.id, name, link.receipt_parts) for link, name, _ in links]
        return sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()

    def _protected(self, links):
        # A receipt share must never erase a payment, a write-off or another issuance.
        ids = [debt.id for _, _, debt in links]
        protected = {debt.id for link, _, debt in links if debt.closure_reason or debt.principal != link.amount}
        for fetch in (self.debts.repo.list_repayments_for_debts, self.debts.repo.list_forgivenesses_for_debts):
            protected.update(row.debt_id for row in fetch(ids))
        return protected

    @staticmethod
    def _line_index(part, rows):
        # Item ids change when a receipt is saved. Old snapshots only had the label.
        if "line" in part:
            index = part["line"]
            if 0 <= index < len(rows) and rows[index].name == part["name"]:
                return index
        else:
            candidates = [i for i, row in enumerate(rows) if row.name == part["name"]]
            if len(candidates) == 1:
                return candidates[0]
        raise SplitConflict("Нельзя однозначно сопоставить старые доли с позициями чека")

    @staticmethod
    def _shares_by_receipt(db: Session, user_id: int, ids: list[int]):
        if not ids:
            return {}
        links = defaultdict(list)
        for link in db.execute(
            select(DebtIssuance.receipt_operation_id, DebtIssuance.amount, DebtIssuance.receipt_parts,
                   Debt.direction, Operation.original_amount, Operation.receipt_adjustments)
            .join(Debt, Debt.id == DebtIssuance.debt_id)
            .join(Operation, Operation.id == DebtIssuance.receipt_operation_id)
            .where(Debt.user_id == user_id, Operation.user_id == user_id, DebtIssuance.receipt_operation_id.in_(ids))
        ):
            links[link.receipt_operation_id].append(link)
        return links

    @classmethod
    def personal_lines(
        cls, db: Session, user_id: int, receipts: dict[int, list[OperationReceiptItem]],
    ) -> dict[int, list[tuple[OperationReceiptItem | None, Decimal]]]:
        """Personal amounts in receipt currency for shared receipts, including settled ones."""
        ids = [key for key, rows in receipts.items() if rows]
        return cls._personal_lines(receipts, cls._shares_by_receipt(db, user_id, ids))

    @classmethod
    def shared_expenses(cls, db: Session, user_id: int, operation_ids: list[int]):
        """Load only linked receipts, keeping the full line order for saved split indices."""
        links = cls._shares_by_receipt(db, user_id, operation_ids)
        receipts = OperationRepository(db).list_receipt_items_for_operations(
            user_id=user_id, operation_ids=list(links),
        )
        paid_by_other = {key for key, shares in links.items() if any(s.direction == "borrow" for s in shares)}
        return cls._personal_lines(receipts, links), paid_by_other

    @classmethod
    def _personal_lines(cls, receipts, links):
        result = {}
        for operation_id, shares in links.items():
            rows = receipts[operation_id]
            amounts = cls._line_totals(shares[0], rows)
            # For a receipt paid by someone else, the linked loan is our own
            # share. We only know its total, so apportion it after discounts.
            borrowed = sum(s.amount for s in shares if s.direction == "borrow")
            if borrowed:
                allocated = allocate_largest_remainder(amounts, borrowed)
                result[operation_id] = [(r, v) for r, v in zip(rows, allocated, strict=True) if v]
                continue
            personal = sum(amounts) - sum(share.amount for share in shares)
            if personal <= 0:
                result[operation_id] = []
                continue
            try:
                for share in shares:
                    for part in share.receipt_parts or ():
                        # Use the saved cent amounts after discounts and per-person rounding.
                        amounts[cls._line_index(part, rows)] -= Decimal(part["amount"])
                if sum(amounts) != personal or min(amounts) < 0:
                    raise SplitConflict("Доли не совпадают с позициями чека")
            except SplitConflict:
                # A legacy name can match several rows. Keep the known personal total
                # unclassified instead of assigning it to an arbitrary category or brand.
                result[operation_id] = [(None, personal)]
            else:
                result[operation_id] = [(row, amount) for row, amount in zip(rows, amounts, strict=True) if amount]
        return result

    def editor(self, operation_id, rows, output):
        links = self._links(operation_id)
        if not links:
            return {}
        payer = self._payer(links)
        if payer:
            return {"receipt_split_readonly": True, "receipt_payer": payer}
        if len({name.casefold() for _, name, _ in links}) != len(links):
            # Independently renamed debts must not be merged or deleted by a receipt edit.
            return {"receipt_split_readonly": True}
        locked = self._protected(links)
        lines = defaultdict(list)
        try:
            for link, name, debt in links:
                if not link.receipt_parts:
                    return {"receipt_split_readonly": True}
                for part in link.receipt_parts:
                    if Decimal(part["amount"]) <= 0:
                        return {"receipt_split_readonly": True}
                    index = self._line_index(part, rows)
                    lines[index].append(
                        (
                            part.get("order", 0),
                            {
                                "counterparty": name,
                                "quantity": part["quantity"],
                                "amount": part["amount"],
                                "locked": debt.id in locked,
                            },
                        )
                    )
        except SplitConflict:
            return {"receipt_split_readonly": True}
        for index, parts in lines.items():
            output[index]["debt_shares"] = [p for _, p in sorted(parts, key=lambda x: x[0])]
        return {"receipt_split_version": self._version(links)}

    def _allocate(self, receipt, rows, assignments):
        # Calculate in receipt order, with independent rounding order on each line.
        # The final owner gets the remainder of the discounted line to the cent.
        allocated = {}
        totals = self._line_totals(receipt, rows)
        for index, (row, entries) in enumerate(zip(rows, assignments, strict=True)):
            used = previous = Decimal("0")
            seen = set()
            for order, entry in enumerate(entries):
                name, key = self.debts._normalize_counterparty_name(entry["counterparty"])
                if key in seen or len(key) > 120:
                    raise ValueError(f"Укажите каждого участника один раз для «{row.name}»")
                seen.add(key)
                quantity = Decimal(entry["quantity"])
                used += quantity
                if quantity <= 0 or used > row.quantity:
                    raise ValueError(f"Проверьте количество товара «{row.name}»")
                cumulative = (totals[index] * used / row.quantity).quantize(Decimal("0.01"), ROUND_HALF_UP)
                amount = cumulative - previous
                previous = cumulative
                if amount <= 0 or (entry.get("amount") is not None and amount != Decimal(entry["amount"])):
                    raise ValueError(f"Проверьте сумму в долг для «{row.name}» · {name}")
                person = allocated.setdefault(key, {"name": name, "amount": Decimal(0), "parts": []})
                person["amount"] += amount
                person["parts"].append(
                    {
                        "line": index,
                        "order": order,
                        "name": row.name,
                        "quantity": format(quantity, ".3f"),
                        "unit": row.sale_unit,
                        "amount": str(amount),
                    }
                )
        if len(allocated) > 30:
            raise ValueError("До 30 участников на чек")
        return allocated

    def _write(self, receipt, rows, allocated, links, old_rows):
        if self._payer(links):
            raise SplitConflict("Чек оплатил другой человек. Нельзя одновременно выдать его позиции в долг")
        if len({name.casefold() for _, name, _ in links}) != len(links):
            raise SplitConflict("У нескольких долгов по чеку одно имя. Проверьте карточки долгов")
        protected = self._protected(links) if links else set()
        changed = False
        names = []
        for link, name, debt in links:
            person = allocated.pop(name.casefold(), None)
            if person:
                names.append((name, person["amount"]))
                old = {
                    self._line_index(p, old_rows): (
                        p["name"],
                        p.get("unit"),
                        Decimal(p["quantity"]),
                        Decimal(p["amount"]),
                    )
                    for p in link.receipt_parts
                }
                new = {
                    p["line"]: (p["name"], p["unit"], Decimal(p["quantity"]), Decimal(p["amount"]))
                    for p in person["parts"]
                }
                if old == new and link.amount == person["amount"]:
                    # Persist the line index on legacy shares, and keep rounding order on reopen.
                    link.receipt_parts = person["parts"]
                    continue
            if debt.id in protected:
                raise ValueError(f"{name} · доля уже имеет другие движения. Изменить её нельзя")
            changed = True
            if not person:
                self.db.delete(link)
                self.debts.delete_debt(self.user_id, debt.id, commit=False)
                continue
            before = link.amount
            debt.original_principal = debt.principal = link.amount = person["amount"]
            link.receipt_parts = person["parts"]
            self.debts.activity.record(
                user_id=self.user_id,
                actor_user_id=self.user_id,
                entity_type="debt",
                entity_id=debt.id,
                event_type="updated",
                title=f"Изменена доля чека №{receipt.id}",
                metadata={"note": f"{before:.2f} → {link.amount:.2f} {debt.currency}"},
            )
        for person in allocated.values():
            changed = True
            names.append((person["name"], person["amount"]))
            self.debts.create_debt(
                user_id=self.user_id,
                counterparty=person["name"],
                direction="lend",
                principal=person["amount"],
                currency=receipt.currency,
                start_date=receipt.operation_date,
                note=f"{rows[0].shop_name or 'Покупка'} · чек №{receipt.id}",
                receipt_operation_id=receipt.id,
                receipt_parts=person["parts"],
                commit=False,
            )
        if changed:
            ActivityService(self.db).record(
                user_id=self.user_id,
                actor_user_id=self.user_id,
                entity_type="operation",
                entity_id=receipt.id,
                event_type="updated",
                title="Доли чека изменены" if links else "Чек разделён",
                metadata={
                    "note": " · ".join(f"{name} — {amount:.2f} {receipt.currency}" for name, amount in names)
                    or "Все позиции оставлены себе"
                },
            )
        self.db.flush()

    def save_inline(self, operation_id, items, *, version=None, old_rows=None):
        # Called inside the same transaction as create/update, with the parent row already locked.
        receipt, rows = self._load(operation_id)
        links = self._links(operation_id, lock=True)
        if self._version(links) != version:
            raise SplitConflict("Доли чека уже изменились. Откройте операцию заново")
        allocations = self._allocate(receipt, rows, [item.get("debt_shares") or [] for item in items])
        self._write(receipt, rows, allocations, links, old_rows)

    def create(self, operation_id: int, payload: ReceiptSplit, *, commit=True):
        receipt, rows = self._load(operation_id, lock=True)
        if self._links(operation_id):
            raise SplitConflict("Чек уже разделён. Откройте его заново, чтобы увидеть доли")
        if receipt.currency != payload.currency or receipt.operation_date != payload.operation_date:
            raise SplitConflict("Дата или валюта чека изменилась. Откройте чек заново")
        lines = {row.id: [] for row in rows}
        expected = {}
        for share in payload.shares:
            name, key = self.debts._normalize_counterparty_name(share.counterparty)
            if key in expected:
                raise ValueError("Укажите каждого участника один раз")
            expected[key] = share.amount
            for part in share.parts:
                if part.item_id not in lines:
                    raise SplitConflict("Позиции чека изменились. Откройте чек заново")
                lines[part.item_id].append({"counterparty": name, "quantity": part.quantity})
        allocated = self._allocate(receipt, rows, lines.values())
        if any(person["amount"] != expected[key] for key, person in allocated.items()):
            raise ValueError("Сумма доли не совпала с чеком. Проверьте позиции")
        self._write(receipt, rows, {k: allocated[k] for k in expected}, [], rows)
        result = self.describe(operation_id)
        if commit:
            self.db.commit()
            invalidate_debts_cache(self.user_id)
            invalidate_dashboard_summary_cache(self.user_id)
            invalidate_dashboard_analytics_cache(self.user_id)
        return result

"""Keep the cash paid separate from the amount credited in the debt currency."""

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select, update

from app.db.models import ActivityEvent, Debt, DebtIssuance, Operation
from app.repositories.currency_repo import CurrencyRepository


def money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def settlement_quote(db, debt):
    rows = db.execute(
        select(DebtIssuance.amount, DebtIssuance.issuance_date, Operation.receipt_fx_rate)
        .outerjoin(Operation, (Operation.id == DebtIssuance.receipt_operation_id)
                   & (Operation.user_id == debt.user_id) & (Operation.item_currency == debt.currency)
                   & (Operation.base_currency == debt.base_currency))
        .where(DebtIssuance.debt_id == debt.id)
    ).all()
    total = base = Decimal("0")
    for amount, day, rate in rows or [(debt.principal, debt.start_date, None)]:
        if not rate:
            rate_row = CurrencyRepository(db).get_nbrb_rate_as_of(
                user_id=debt.user_id, currency=debt.currency, rate_date=day,
            )
            if not rate_row:
                return None
            rate = rate_row.rate
        total += amount
        base += amount * rate
    return (base / total).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP) if total else None


def apply_payment(debt, outstanding, payment, currency, rate):
    if currency == debt.currency:
        if rate is not None:
            raise ValueError("Для платежа в валюте долга курс не нужен")
        return min(payment, outstanding), max(Decimal(0), payment - outstanding), None
    if currency != debt.base_currency or not rate or rate <= 0:
        raise ValueError("Проверьте валюту и курс погашения")
    full = money(outstanding * rate)
    if full <= 0:
        raise ValueError("Для такой суммы укажите платёж в валюте долга")
    # Round the whole balance exactly once. A full transfer must not leave a phantom cent.
    credited = outstanding if payment >= full else money(payment / rate)
    if credited <= 0 or (payment < full and credited >= outstanding):
        raise ValueError("Сумма не представима в валюте долга с точностью до копейки")
    extra_cash = max(Decimal(0), payment - full)
    extra = money(extra_cash / rate)
    if extra > Decimal("999999999999.99"):
        raise ValueError("Проверьте сумму и курс платежа")
    return credited, extra, {
        "currency": currency, "amount": str(payment), "extra": str(extra_cash),
        "rate": str(rate), "balance_before": str(full),
    }


def merge_open_debts(service, user_id: int, target_id: int, other_ids: list[int], *, note=None):
    """Merge only untouched obligations. Keep every issuance and receipt allocation intact."""
    db = service.db
    ids = {target_id, *other_ids}
    if not other_ids or len(ids) != len(other_ids) + 1:
        raise ValueError("Выберите разные долги")
    rows = list(db.scalars(select(Debt).where(
        Debt.user_id == user_id, Debt.id.in_(ids),
    ).order_by(Debt.id).with_for_update()))
    if len(rows) != len(ids):
        raise LookupError("Долг не найден или уже объединён")
    target = next(row for row in rows if row.id == target_id)
    for row in rows:
        if any(getattr(row, key) != getattr(target, key) for key in (
            "counterparty_id", "direction", "currency", "base_currency", "due_date",
        )):
            raise ValueError("Должны совпадать человек, направление, валюта и срок")
        if row.closure_reason or service._current_totals(debt_id=row.id)[2] or row.original_principal != row.principal:
            raise ValueError("Объединять можно только долги без погашений и прощений")
    links = service.repo.list_issuances_for_debts(list(ids))
    receipts = [link.receipt_operation_id for link in links if link.receipt_operation_id]
    if len(set(receipts)) != len(receipts) or any(
        sum(link.amount for link in links if link.debt_id == row.id) != row.principal for row in rows
    ):
        raise ValueError("Проверьте доли чеков и историю выдач")
    text = " · ".join(row.note or f"{row.start_date:%d.%m.%Y} — {row.principal} {row.currency}" for row in rows)
    target.note = note or text
    target.start_date = min(row.start_date for row in rows)
    target.principal = target.original_principal = sum(row.principal for row in rows)
    for link in links:
        link.debt_id = target_id
    db.flush()
    db.execute(update(ActivityEvent).where(
        ActivityEvent.user_id == user_id, ActivityEvent.entity_type == "debt",
        ActivityEvent.entity_id.in_(other_ids),
    ).values(entity_id=target_id))
    for row in rows:
        if row != target:
            db.delete(row)
    service.activity.record(
        user_id=user_id, actor_user_id=user_id, entity_type="debt", entity_id=target_id, event_type="merged",
        title="Долги объединены", metadata={"merged_ids": other_ids, "amount": str(target.principal),
                                           "currency": target.currency, "note": target.note},
    )
    db.flush()
    return target

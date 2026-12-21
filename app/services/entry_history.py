"""Read-only references for the entry editor. No FX lookups or live catalog prices."""
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import aliased

from app.db.models import Operation, OperationReceiptItem
from app.schemas.entry_history import EntryHistoryQuery
from app.services.receipt_price_hint_service import shop_key


def recent_entries(db, user_id: int, query: EntryHistoryQuery) -> list[dict]:
    op, line = Operation, OperationReceiptItem
    sibling = aliased(line)
    multiple = exists().where(
        sibling.operation_id == op.id, sibling.user_id == user_id, sibling.id != line.id,
    ).correlate(op, line)
    statement = select(
        op.id, op.operation_date, op.amount, op.original_amount, op.currency,
        op.base_currency, op.item_currency.label("item_currency"), op.note,
        line.id.label("line_id"), line.note.label("line_note"), line.shop_name, line.name,
        line.quantity, line.line_total, line.line_subtotal, line.regular_unit_price,
        line.is_discounted, line.sale_unit, line.package_quantity, line.package_unit,
        multiple.label("multiple"),
    ).outerjoin(line, and_(op.id == line.operation_id, line.user_id == user_id)).where(
        op.user_id == user_id, op.kind == query.kind, op.operation_date <= query.as_of,
    )
    if query.exclude_operation_id:
        statement = statement.where(
            op.id != query.exclude_operation_id,
            or_(op.operation_date < query.as_of, op.id < query.exclude_operation_id),
        )
    if query.template_id:
        # Never substitute another shop's SKU, pack or flavour by fuzzy name.
        statement = statement.where(
            line.template_id == query.template_id, line.quantity > 0,
            line.sale_unit == query.sale_unit, line.package_unit == query.package_unit,
            line.package_quantity == query.package_quantity,
            line.variant_snapshot["variant_id"].as_integer() == query.variant_id,
        )
    else:
        # A mixed receipt's full total cannot be reused as a category expense.
        statement = statement.where(or_(
            line.category_id == query.category_id,
            and_(line.category_id.is_(None), op.category_id == query.category_id),
        ))
    statement = statement.order_by(op.operation_date.desc(), op.id.desc(), line.id.desc())
    rows = []
    shop = shop_key(query.shop_name) if query.template_id else ""
    statement = statement.execution_options(yield_per=32) if shop else statement.limit(4)
    for r in db.execute(statement).mappings():
        if shop and shop != shop_key(r.shop_name):
            continue
        unit = r.item_currency if r.line_id else r.currency
        amount = r.line_total if r.line_id else r.original_amount or r.amount
        before = r.line_subtotal
        if before is None and r.is_discounted and r.regular_unit_price:
            before = (r.regular_unit_price * r.quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        note = r.line_note or (r.note if not r.multiple else None)
        rows.append(dict(
            operation_id=r.id, operation_date=r.operation_date, currency=unit, amount=amount,
            base_currency=r.base_currency, base_amount=None if r.multiple else r.amount,
            shop_name=r.shop_name, name=r.name, quantity=r.quantity, sale_unit=r.sale_unit,
            package_quantity=r.package_quantity, package_unit=r.package_unit,
            discount=before - amount if before and before > amount else None,
            note=None if (note or "").startswith("OCR:") else note,
        ))
        if len(rows) == 4:
            break
    return rows

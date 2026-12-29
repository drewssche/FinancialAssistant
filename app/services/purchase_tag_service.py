from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import String, case, cast, func, literal, select, union

from app.core.money import allocate_largest_remainder
from app.core.receipt_pricing import CENT
from app.core.tags import normalize_tags
from app.db.models import CatalogProduct, Category, Operation, OperationReceiptItem, PlanOperation, PlanReceiptItem
from app.repositories.operation_repo import OperationRepository
from app.services.receipt_split import ReceiptSplitService

ENTRY_LIMIT = 30


def _personal_amount(row, lines, tag: str) -> Decimal | None:
    if row.whole or (not row.receipt_adjustments and row.amount == row.receipt_total):
        return sum((amount for _, amount in lines), Decimal(0))
    # Legacy shares without a unique line match only tell us the whole personal amount.
    if any(item is None for item, _ in lines):
        return None
    return sum((amount for item, amount in lines if tag in item.tags), Decimal(0))


def _add_personal(totals, key, amount):
    previous = totals.get(key, 0)
    totals[key] = None if previous is None or amount is None else previous + amount


def list_purchase_tags(db, user_id: int) -> list[str]:
    # UNION reduces repeated tag lists before TagList decodes them into individual names.
    def tagged(model):
        return select(model.tags).where(model.user_id == user_id, func.length(model.tags) > 0)

    query = union(
        tagged(Operation), tagged(OperationReceiptItem),
        tagged(PlanOperation), tagged(PlanReceiptItem),
        tagged(CatalogProduct).where(CatalogProduct.is_archived.is_(False)),
    )
    return sorted({name for tags in db.scalars(query) for name in tags})


def purchase_tag_summary(db, user_id: int, tag: str) -> dict:
    """A tag on the operation takes precedence over tags on its individual lines."""
    names = normalize_tags([tag])
    if not names:
        raise ValueError("Укажите тег")
    tag = names[0]

    def matches(column):
        return cast(column, String).concat(literal(",")).contains(f"#{tag},", autoescape=True)

    def collect(parent, line, parent_key, day, item_currency, *, planned=False):
        line_sums = (
            select(parent_key.label("entry_id"), func.sum(line.line_total).label("amount"),
                   func.count().label("item_count"), func.min(line.name).label("item_name"))
            .where(line.user_id == user_id, matches(line.tags))
            .group_by(parent_key).subquery()
        )
        whole = matches(parent.tags)
        original = case(
            ((parent.original_amount == 0) & (parent.currency == parent.base_currency), parent.amount),
            else_=parent.original_amount,
        )
        amount = case((whole, original), else_=line_sums.c.amount)
        currency = case((whole, parent.currency), else_=item_currency)
        receipt_label = (
            select(func.coalesce(func.nullif(line.shop_name, ""), line.name))
            .where(parent_key == parent.id, line.user_id == user_id)
            .order_by(line.id).limit(1).correlate(parent).scalar_subquery()
        )
        tagged_label = case(
            (line_sums.c.item_count == 1, line_sums.c.item_name),
            else_=literal("Позиций по тегу · ").concat(cast(line_sums.c.item_count, String)),
        )
        description = func.coalesce(func.nullif(func.trim(parent.note), ""), case((~whole, tagged_label)),
                                    Category.name, receipt_label)
        stmt = (
            select(parent.id, day.label("date"), parent.kind, parent.note, description.label("description"),
                   currency.label("currency"), amount.label("amount"))
            .outerjoin(line_sums, line_sums.c.entry_id == parent.id)
            .outerjoin(Category, (Category.id == parent.category_id)
                       & ((Category.user_id == user_id) | Category.user_id.is_(None)))
            .where(parent.user_id == user_id, parent.kind.in_(("income", "expense")),
                   whole | line_sums.c.entry_id.is_not(None))
        )
        if planned:
            stmt = stmt.where(parent.status == "active")
        else:
            stmt = stmt.add_columns(whole.label("whole"), original.label("receipt_total"),
                                    parent.base_currency, parent.amount.label("base_amount"),
                                    Operation.receipt_fx_rate.label("item_rate"), parent.receipt_adjustments)
        rows = db.execute(stmt.order_by(day.asc() if planned else day.desc(), parent.id)).all()
        adjusted_lines = {}
        if not planned:
            # A tag on an item must not attribute a gift certificate to spending.
            adjusted_lines = OperationRepository(db).list_receipt_items_for_operations(
                user_id=user_id, operation_ids=[r.id for r in rows if not r.whole and r.receipt_adjustments],
            )
        personal_lines, paid_by_other = {}, set()
        if not planned:
            personal_lines, paid_by_other = ReceiptSplitService.shared_expenses(
                db, user_id, [row.id for row in rows if row.kind == "expense"],
            )
        groups = {kind: {"entries": [], "count": 0, "totals": {}} for kind in ("income", "expense")}
        base_totals = {}
        if personal_lines:
            groups["expense"]["personal_totals"] = {}
        for row in rows:
            group = groups[row.kind]
            group["count"] += 1
            totals = group["totals"]
            paid = Decimal(0) if row.id in paid_by_other else row.amount
            if row.id not in paid_by_other and (lines := adjusted_lines.get(row.id)):
                shares = allocate_largest_remainder([item.line_total for item in lines], row.receipt_total)
                paid = sum((share for item, share in zip(lines, shares, strict=True) if tag in item.tags), Decimal(0))
            totals[row.currency] = totals.get(row.currency, 0) + paid
            shared = row.id in personal_lines
            personal = _personal_amount(row, personal_lines[row.id], tag) if shared else paid
            if len(group["entries"]) < ENTRY_LIMIT:
                entry = dict(id=row.id, date=row.date, note=row.note, description=row.description,
                             currency=row.currency, amount=paid)
                if shared:
                    entry.update(personal_amount=personal, paid_by_other=row.id in paid_by_other)
                group["entries"].append(entry)
            if planned:
                continue
            base_amount = row.base_amount if row.whole else (
                paid * row.item_rate
            ).quantize(CENT, rounding=ROUND_HALF_UP)
            base = base_totals.setdefault(row.base_currency, {"income": 0, "expense": 0})
            if row.id not in paid_by_other:
                base[row.kind] += base_amount
            if "personal_totals" in group:
                _add_personal(group["personal_totals"], row.currency, personal)
                # Convert the personal subtotal once per receipt, as in category analytics.
                personal_base = base_amount
                if shared:
                    personal_base = None if personal is None else (
                        personal * row.item_rate
                    ).quantize(CENT, rounding=ROUND_HALF_UP)
                _add_personal(base, "personal_expense", personal_base)
        return groups, base_totals

    posted, historical = collect(Operation, OperationReceiptItem, OperationReceiptItem.operation_id,
                                 Operation.operation_date, Operation.item_currency)
    future, _ = collect(PlanOperation, PlanReceiptItem, PlanReceiptItem.plan_id,
                        PlanOperation.scheduled_date, PlanOperation.currency, planned=True)

    income, expense = posted["income"]["totals"], posted["expense"]["totals"]
    currencies = sorted(income.keys() | expense.keys())
    # A common historical base makes amounts in different currencies comparable.
    converted = len(currencies) > 1 and len(historical) == 1
    balances = historical if converted else {
        currency: {"income": income.get(currency, 0), "expense": expense.get(currency, 0)} for currency in currencies
    }
    personal_totals = posted["expense"].get("personal_totals", {})
    for currency, amounts in balances.items():
        amounts["net"] = amounts["income"] - amounts["expense"]
        if not converted and currency in personal_totals:
            amounts["personal_expense"] = personal_totals[currency]
        if "personal_expense" in amounts:
            personal = amounts["personal_expense"]
            amounts["personal_net"] = None if personal is None else amounts["income"] - personal
    return dict(tag=tag, balances=balances, converted=converted, paid=posted["expense"], received=posted["income"],
                planned=future["expense"], planned_income=future["income"])

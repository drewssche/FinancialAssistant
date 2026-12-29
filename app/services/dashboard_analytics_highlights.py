from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.income import default_income_bucket
from app.core.receipt_pricing import discount_totals
from app.core.purchase_quantities import add_quantities, empty_quantities
from app.services.dashboard_analytics_positions import DashboardAnalyticsPositionsService
from app.core.money import allocate_largest_remainder
from app.db.models import Category, CategoryGroup, OperationReceiptItem, UserPreference
from app.repositories.item_brand_repo import ItemBrandRepository
from app.repositories.currency_repo import CurrencyRepository
from app.repositories.operation_repo import OperationRepository
from app.services.dashboard_analytics_timeline import DashboardAnalyticsTimelineService
from app.services.receipt_split import ReceiptSplitService


class DashboardAnalyticsHighlightsService:
    MONEY_Q = Decimal("0.01")

    def __init__(self, db: Session, repo: OperationRepository, timeline: DashboardAnalyticsTimelineService):
        self.db = db
        self.repo = repo
        self.timeline = timeline
        self.currency_repo = CurrencyRepository(db)
        self.brand_repo = ItemBrandRepository(db)

    def get_user_base_currency(self, user_id: int) -> str:
        prefs = self.db.scalar(select(UserPreference).where(UserPreference.user_id == user_id))
        raw_data = prefs.data if prefs and isinstance(prefs.data, dict) else {}
        raw_ui = raw_data.get("ui") if isinstance(raw_data.get("ui"), dict) else {}
        value = str(raw_ui.get("currency") or "BYN").strip().upper()
        if len(value) != 3 or not value.isalpha():
            return "BYN"
        return value

    def compute_fx_cashflow_total(
        self,
        *,
        user_id: int,
        date_from: date,
        date_to: date,
        base_currency: str,
    ) -> Decimal:
        trades = self.currency_repo.list_trades_for_period(
            user_id=user_id,
            date_from=date_from,
            date_to=date_to,
        )
        total = Decimal("0")
        for trade in trades:
            if str(getattr(trade, "trade_kind", "manual") or "manual").strip().lower() == "card_payment":
                continue
            quote_currency = str(getattr(trade, "quote_currency", "BYN") or "BYN").upper()
            if quote_currency != base_currency:
                continue
            quantity = Decimal(getattr(trade, "quantity", 0) or 0)
            unit_price = Decimal(getattr(trade, "unit_price", 0) or 0)
            quote_total = quantity * unit_price
            if trade.side == "buy":
                total -= quote_total
            elif trade.side == "sell":
                total += quote_total
        return total.quantize(Decimal("0.01"))

    def resolve_receipt_price_for_history(self, row) -> Decimal | None:
        unit_price = Decimal(getattr(row, "unit_price", 0) or 0)
        if unit_price <= 0:
            return None
        if not bool(getattr(row, "is_discounted", False)):
            return unit_price
        regular_unit_price = getattr(row, "regular_unit_price", None)
        if regular_unit_price is None:
            return None
        resolved_price = Decimal(regular_unit_price or 0)
        return resolved_price if resolved_price > 0 else None

    def build_receipt_analytics_snapshot(
        self,
        *,
        operations: list,
        personal_lines: dict[int, list[tuple[OperationReceiptItem | None, Decimal]]],
        receipt_items_by_operation: dict[int, list] | None = None,
    ) -> tuple[list[dict], dict[tuple[str, str | None], dict]]:
        grouped_receipt_items = receipt_items_by_operation or {}
        allocations: list[dict] = []
        position_stats: dict[tuple[str, str | None], dict] = defaultdict(
            lambda: {
                "name": "",
                "shop_name": None,
                "total_spent": Decimal("0"),
                "max_unit_price": Decimal("0"),
                "unit_price_sum": Decimal("0"),
                "unit_price_count": 0,
                "purchases_count": 0,
                "quantity_total": Decimal("0"),
                "operation_ids": set(),
                "template_ids": set(),
                "price_history": [],
                "comparison_keys": set(),
            }
        )
        for item in operations:
            operation_id = int(item["id"])
            amount = Decimal(item["amount"] or 0)
            allocation_amount = abs(amount)
            receipt_rows = grouped_receipt_items.get(operation_id, []) or []
            if not receipt_rows:
                allocations.append(
                    {
                        "operation_id": operation_id,
                        "operation_date": item["operation_date"],
                        "kind": item["kind"],
                        "category_id": int(item["category_id"]) if item["category_id"] is not None else None,
                        "amount": allocation_amount,
                    }
                )
                continue

            receipt_fx_rate = item["receipt_fx_rate"]
            # Product history describes what was bought at the shop, including shared purchases.
            if item.get("receipt_adjustments"):
                # Distribute only the user's actual charge. Preserve original unit
                # prices for the price history, including fully covered receipts.
                base_totals = allocate_largest_remainder([row.line_total for row in receipt_rows], allocation_amount)
            else:
                base_totals = [
                    (Decimal(row.line_total or 0) * receipt_fx_rate).quantize(self.MONEY_Q, rounding=ROUND_HALF_UP)
                    for row in receipt_rows
                ]
            for row, line_total in zip(receipt_rows, base_totals, strict=True):
                name = str(row.name or "").strip()
                if name:
                    shop_name = str(row.shop_name).strip() if row.shop_name else None
                    key = (name.casefold(), shop_name.casefold() if shop_name else None)
                    bucket = position_stats[key]
                    bucket["name"] = name
                    bucket["shop_name"] = shop_name
                    bucket["total_spent"] += line_total
                    bucket["quantity_total"] += Decimal(row.quantity or 0)
                    bucket["operation_ids"].add(operation_id)
                    bucket["purchases_count"] = len(bucket["operation_ids"])
                    if row.template_id is not None:
                        bucket["template_ids"].add(int(row.template_id))
                    price_for_history = self.resolve_receipt_price_for_history(row)
                    if price_for_history is not None:
                        bucket["comparison_keys"].add((item["receipt_currency"], getattr(row, "sale_unit", None),
                            getattr(row, "package_quantity", None), getattr(row, "package_unit", None)))
                        bucket["max_unit_price"] = max(bucket["max_unit_price"], price_for_history)
                        bucket["unit_price_sum"] += price_for_history
                        bucket["unit_price_count"] += 1
                        bucket["price_history"].append(
                            {
                                "operation_date": item["operation_date"],
                                "unit_price": price_for_history,
                            }
                        )
            # Categories and brands describe personal spending. Never put another
            # person's share back into the default category as a receipt discrepancy.
            discrepancy = Decimal("0")
            if operation_id in personal_lines and item["kind"] == "expense":
                lines = personal_lines[operation_id]
                if not lines:
                    continue
                receipt_rows, weights = zip(*lines, strict=True)
                personal_total = (sum(weights) * receipt_fx_rate).quantize(self.MONEY_Q, rounding=ROUND_HALF_UP)
                if not personal_total:
                    continue
                base_totals = allocate_largest_remainder(weights, personal_total, quantum=self.MONEY_Q)
            else:
                receipt_total = sum(base_totals)
                if 0 < allocation_amount < receipt_total:
                    base_totals = allocate_largest_remainder(base_totals, allocation_amount, quantum=self.MONEY_Q)
                else:
                    discrepancy = allocation_amount - receipt_total

            effective_categories = set()
            for row, line_total in zip(receipt_rows, base_totals, strict=True):
                if operation_id in personal_lines and not line_total:
                    continue
                if row is None:
                    category_id = None
                else:
                    category_id = row.category_id if row.category_id is not None else item["category_id"]
                effective_categories.add(category_id)
                allocations.append(
                    {
                        "operation_id": operation_id,
                        "operation_date": item["operation_date"],
                        "kind": item["kind"],
                        "category_id": category_id,
                        "template_id": row.template_id if row is not None else None,
                        "amount": line_total,
                    }
                )

            if discrepancy:
                fallback_category_id = item["category_id"]
                if fallback_category_id is None and len(effective_categories) == 1:
                    fallback_category_id = next(iter(effective_categories))
                allocations.append(
                    {
                        "operation_id": operation_id,
                        "operation_date": item["operation_date"],
                        "kind": item["kind"],
                        "category_id": fallback_category_id,
                        "amount": discrepancy,
                    }
                )
        return allocations, position_stats

    def build_brand_analytics_snapshot(self, *, user_id: int, allocations: list[dict]) -> list[dict]:
        """Only receipt lines carry a template key, including lines without a brand."""
        lines = [line for line in allocations if "template_id" in line]
        brand_meta = self.brand_repo.brand_meta_for_templates(
            user_id=user_id,
            template_ids=[line["template_id"] for line in lines if line["template_id"] is not None],
        )
        result = []
        for line in lines:
            meta = brand_meta.get(line["template_id"], {})
            result.append({
                **line,
                "brand_id": meta.get("brand_id"),
                "brand_name": meta.get("brand_name"),
                "brand_accent_color": meta.get("brand_accent_color"),
                "brand_is_archived": bool(meta.get("brand_is_archived", False)),
            })
        return result

    def load_category_maps_for_allocations(
        self,
        allocations: list[dict],
    ) -> tuple[dict[int, str], dict[int, str], dict[int, int | None], dict[int, str | None], dict[int, str]]:
        category_ids = {
            int(item["category_id"])
            for item in allocations
            if item.get("category_id") is not None
        }
        if not category_ids:
            return {}, {}, {}, {}, {}
        rows = self.db.execute(
            select(Category.id, Category.name, Category.kind, Category.group_id, CategoryGroup.name, Category.income_bucket)
            .outerjoin(CategoryGroup, Category.group_id == CategoryGroup.id)
            .where(Category.id.in_(category_ids))
        ).all()
        category_name_map = {int(row[0]): str(row[1]) for row in rows}
        category_kind_map = {int(row[0]): str(row[2] or "expense") for row in rows}
        category_group_id_map = {
            int(row[0]): (int(row[3]) if row[3] is not None else None)
            for row in rows
        }
        category_group_name_map = {
            int(row[0]): (str(row[4]) if row[4] is not None else None)
            for row in rows
        }
        income_buckets = {
            int(row[0]): row.income_bucket or default_income_bucket(row[1])
            for row in rows if row.kind == "income"
        }
        return category_name_map, category_kind_map, category_group_id_map, category_group_name_map, income_buckets

    @staticmethod
    def income_structure(allocations, names, buckets) -> list[dict]:
        # Use the same base-currency line allocations as the category chart, before
        # grouping. Cash movements from debts and currency trades are not income.
        totals = defaultdict(Decimal)
        for item in allocations:
            if item["kind"] == "income":
                totals[item["category_id"]] += item["amount"]
        groups = {"regular": [], "additional": [], "other": []}
        for category_id, amount in sorted(totals.items(), key=lambda row: -row[1]):
            groups[buckets.get(category_id, "other")].append({
                "category_id": category_id,
                "name": names.get(category_id, "Без категории"),
                "amount": amount,
            })
        return [
            {"bucket": key, "amount": sum((row["amount"] for row in rows), Decimal("0.00")), "categories": rows}
            for key, rows in groups.items()
        ]

    def get_highlights(
        self,
        *,
        user_id: int,
        period: str = "month",
        category_kind: str = "expense",
        category_breakdown_level: str = "category",
        date_from: date | None = None,
        date_to: date | None = None,
        month_anchor: date | None = None,
    ) -> dict:
        if period == "month" and month_anchor is not None:
            resolved_from, resolved_to = self.timeline.month_bounds(month_anchor)
        else:
            resolved_from, resolved_to = self.timeline.resolve_period_bounds(
                user_id=user_id,
                period=period,
                date_from=date_from,
                date_to=date_to,
            )
        month_start, month_end = self.timeline.month_bounds(resolved_from)
        requested_to = resolved_to
        if resolved_from <= date.today() < resolved_to:
            resolved_to = date.today()
        span_days = (resolved_to - resolved_from).days + 1
        prev_to = resolved_from - timedelta(days=1)
        prev_from = prev_to - timedelta(days=max(0, span_days - 1))
        if period == "month" and resolved_from.day == 1:
            prev_from = prev_to.replace(day=1)
            if resolved_to < requested_to:
                prev_to = min(prev_to, prev_from + timedelta(days=span_days - 1))
        elif period == "year" and resolved_from.month == 1 and resolved_from.day == 1:
            import calendar
            prev_from = resolved_from.replace(year=resolved_from.year - 1)
            prev_to = resolved_to.replace(year=resolved_to.year - 1,
                day=min(resolved_to.day, calendar.monthrange(resolved_to.year - 1, resolved_to.month)[1]))

        operations = self.repo.list_snapshot_for_period(user_id=user_id, date_from=resolved_from, date_to=resolved_to)
        prev_operations = self.repo.list_snapshot_for_period(user_id=user_id, date_from=prev_from, date_to=prev_to)
        current_receipt_items = self.repo.list_receipt_items_for_operations(
            user_id=user_id,
            operation_ids=[int(item["id"]) for item in operations],
        )
        previous_receipt_items = self.repo.list_receipt_items_for_operations(
            user_id=user_id,
            operation_ids=[int(item["id"]) for item in prev_operations],
        )

        current_daily = self.repo.aggregate_daily_for_period(user_id=user_id, date_from=resolved_from, date_to=resolved_to)
        income_total, expense_total, operations_count = self.repo.summary_with_count_for_period(
            user_id=user_id,
            date_from=resolved_from,
            date_to=resolved_to,
        )
        prev_income_total, prev_expense_total, prev_operations_count = self.repo.summary_with_count_for_period(
            user_id=user_id,
            date_from=prev_from,
            date_to=prev_to,
        )
        cashflow_totals = self.timeline.get_cashflow_totals(
            user_id=user_id,
            date_from=resolved_from,
            date_to=resolved_to,
        )
        prev_cashflow_totals = self.timeline.get_cashflow_totals(
            user_id=user_id,
            date_from=prev_from,
            date_to=prev_to,
        )
        debt_cashflow_total = Decimal(cashflow_totals["debt_cashflow_total"] or 0)
        fx_cashflow_total = Decimal(cashflow_totals["fx_cashflow_total"] or 0)
        prev_debt_cashflow_total = Decimal(prev_cashflow_totals["debt_cashflow_total"] or 0)
        prev_fx_cashflow_total = Decimal(prev_cashflow_totals["fx_cashflow_total"] or 0)

        max_expense_day_total = Decimal("0")
        max_expense_day_date: date | None = None
        for row in current_daily:
            expense_day_total = Decimal(row["expense_total"] or 0)
            if (expense_day_total, row["operation_date"]) >= (max_expense_day_total, max_expense_day_date or row["operation_date"]):
                max_expense_day_total = expense_day_total
                max_expense_day_date = row["operation_date"]

        avg_daily_expense = (expense_total / Decimal(span_days)) if span_days > 0 else Decimal("0")

        personal_lines = ReceiptSplitService.personal_lines(
            self.db, user_id, {**previous_receipt_items, **current_receipt_items},
        )
        current_category_allocations, current_position_stats = self.build_receipt_analytics_snapshot(
            operations=operations,
            receipt_items_by_operation=current_receipt_items,
            personal_lines=personal_lines,
        )
        previous_category_allocations, previous_position_stats = self.build_receipt_analytics_snapshot(
            operations=prev_operations,
            receipt_items_by_operation=previous_receipt_items,
            personal_lines=personal_lines,
        )
        (
            category_name_map,
            category_kind_map,
            category_group_id_map,
            category_group_name_map,
            income_buckets,
        ) = self.load_category_maps_for_allocations([*current_category_allocations, *previous_category_allocations])
        if category_breakdown_level == "brand":
            current_breakdown_allocations = self.build_brand_analytics_snapshot(
                user_id=user_id,
                allocations=current_category_allocations,
            )
            previous_breakdown_allocations = self.build_brand_analytics_snapshot(
                user_id=user_id,
                allocations=previous_category_allocations,
            )
        else:
            current_breakdown_allocations = current_category_allocations
            previous_breakdown_allocations = previous_category_allocations

        heavy_candidates = [item for item in operations if item["kind"] == "expense"] or operations
        top_operations = sorted(
            heavy_candidates,
            key=lambda item: (Decimal(item["amount"] or 0), item["operation_date"], item["id"]),
            reverse=True,
        )[:5]

        def include_category_item(item_kind: str) -> bool:
            if category_kind == "all":
                return item_kind in {"income", "expense"}
            return item_kind == category_kind

        current_category_totals: dict[tuple[str, int | None], dict] = defaultdict(
            lambda: {
                "total_amount": Decimal("0"),
                "operations_count": 0,
                "category_kind": "expense",
                "category_id": None,
                "category_name": "Без категории",
                "group_id": None,
                "group_name": None,
                "brand_id": None,
                "brand_name": None,
                "brand_accent_color": None,
                "brand_is_archived": False,
                "template_ids": set(),
            }
        )
        previous_category_totals: dict[tuple[str, int | None], Decimal] = defaultdict(lambda: Decimal("0"))

        def breakdown_key(allocation: dict) -> tuple[str, int | None]:
            # Ungrouped and uncategorized items can include both kinds, just like brands.
            kind = allocation["kind"]
            if category_breakdown_level == "brand":
                return (kind, allocation["brand_id"])
            category_id = allocation["category_id"]
            if category_breakdown_level == "group":
                return (kind, category_group_id_map.get(category_id))
            return (kind, category_id)

        for allocation in current_breakdown_allocations:
            if not include_category_item(allocation["kind"]):
                continue
            category_id = allocation.get("category_id")
            key = breakdown_key(allocation)
            bucket = current_category_totals[key]
            bucket["total_amount"] += Decimal(allocation["amount"] or 0)
            bucket.setdefault("operation_ids", set()).add(int(allocation["operation_id"]))
            bucket["operations_count"] = len(bucket["operation_ids"])
            bucket["category_kind"] = allocation["kind"]
            if category_breakdown_level == "brand":
                bucket["category_id"] = None
                bucket["category_name"] = allocation.get("brand_name") or "Без бренда"
                bucket["brand_id"] = allocation.get("brand_id")
                bucket["brand_name"] = allocation.get("brand_name") or "Без бренда"
                bucket["brand_accent_color"] = allocation.get("brand_accent_color")
                bucket["brand_is_archived"] = bool(allocation.get("brand_is_archived", False))
                if allocation.get("template_id") is not None:
                    bucket["template_ids"].add(int(allocation["template_id"]))
            elif category_breakdown_level == "group":
                bucket["group_id"] = key[1]
                bucket["group_name"] = (
                    category_group_name_map.get(category_id)
                    if category_id is not None
                    else None
                ) or "Без группы"
                bucket["category_id"] = None
                bucket["category_name"] = bucket["group_name"]
            else:
                bucket["category_id"] = category_id
                bucket["category_name"] = (
                    category_name_map.get(category_id, "Без категории")
                    if category_id is not None
                    else "Без категории"
                )
                bucket["group_id"] = category_group_id_map.get(category_id) if category_id is not None else None
                bucket["group_name"] = category_group_name_map.get(category_id) if category_id is not None else None
        for allocation in previous_breakdown_allocations:
            if not include_category_item(allocation["kind"]):
                continue
            previous_category_totals[breakdown_key(allocation)] += Decimal(allocation["amount"] or 0)

        category_breakdown_total = sum(
            (bucket["total_amount"] for bucket in current_category_totals.values()),
            start=Decimal("0"),
        )
        branded_amount_total = sum(
            (
                Decimal(allocation["amount"] or 0)
                for allocation in current_breakdown_allocations
                if include_category_item(allocation["kind"])
                and allocation.get("brand_id") is not None
            ),
            start=Decimal("0"),
        ) if category_breakdown_level == "brand" else Decimal("0")
        unbranded_amount_total = (
            category_breakdown_total - branded_amount_total
            if category_breakdown_level == "brand"
            else Decimal("0")
        )
        brand_coverage_pct = (
            float((branded_amount_total / category_breakdown_total) * Decimal("100"))
            if category_breakdown_level == "brand" and category_breakdown_total > 0
            else None
        )
        sorted_categories = sorted(
            current_category_totals.items(),
            key=lambda pair: pair[1]["total_amount"],
            reverse=True,
        )
        top_categories = sorted_categories[:5]

        expense_values = sorted(Decimal(item["amount"] or 0) for item in operations if item["kind"] == "expense")
        median_expense = Decimal("0")
        if expense_values:
            mid = len(expense_values) // 2
            if len(expense_values) % 2 == 0:
                median_expense = (expense_values[mid - 1] + expense_values[mid]) / Decimal("2")
            else:
                median_expense = expense_values[mid]
        anomalies = []
        if median_expense > 0:
            for item in operations:
                if item["kind"] != "expense":
                    continue
                amount = Decimal(item["amount"] or 0)
                ratio = float(amount / median_expense) if median_expense > 0 else 0.0
                if ratio < 2.0:
                    continue
                category_name = (
                    category_name_map.get(int(item["category_id"]), "Без категории")
                    if item["category_id"] is not None
                    else "Без категории"
                )
                anomalies.append(
                    {
                        "operation_id": int(item["id"]),
                        "operation_date": item["operation_date"].isoformat(),
                        "amount": amount,
                        "note": item["note"],
                        "category_name": category_name,
                        "ratio_to_median": ratio,
                    }
                )
        anomalies.sort(key=lambda item: item["amount"], reverse=True)

        top_positions = sorted(
            current_position_stats.values(),
            key=lambda item: (item["max_unit_price"], item["total_spent"], item["purchases_count"]),
            reverse=True,
        )[:10]
        frequent_positions = DashboardAnalyticsPositionsService(self.repo).summarize_period(
            user_id=user_id, date_from=resolved_from, date_to=resolved_to,
        )["positions"][:5]

        price_increases = []
        for key, current_item in current_position_stats.items():
            previous_item = previous_position_stats.get(key)
            if not previous_item:
                continue
            if (len(current_item["comparison_keys"]) != 1
                    or current_item["comparison_keys"] != previous_item["comparison_keys"]):
                continue
            prev_count = int(previous_item["unit_price_count"] or 0)
            curr_count = int(current_item["unit_price_count"] or 0)
            if prev_count <= 0 or curr_count <= 0:
                continue
            prev_avg = previous_item["unit_price_sum"] / Decimal(prev_count)
            curr_avg = current_item["unit_price_sum"] / Decimal(curr_count)
            change_pct = self.timeline.percent_change(curr_avg, prev_avg)
            if change_pct is None or change_pct < 10.0:
                continue
            price_increases.append(
                {
                    "template_id": next(iter(current_item["template_ids"])) if len(current_item["template_ids"]) == 1 else None,
                    "name": current_item["name"],
                    "shop_name": current_item["shop_name"],
                    "previous_avg_unit_price": prev_avg,
                    "current_avg_unit_price": curr_avg,
                    "change_amount": curr_avg - prev_avg,
                    "change_pct": change_pct,
                    "previous_samples_count": prev_count,
                    "current_samples_count": curr_count,
                    "previous_purchases_count": int(previous_item["purchases_count"] or 0),
                    "current_purchases_count": int(current_item["purchases_count"] or 0),
                    "timeline": self.build_price_timeline(current_item["price_history"]),
                }
            )

        price_increases.sort(key=lambda item: item["change_pct"], reverse=True)

        balance = income_total - expense_total
        prev_balance = prev_income_total - prev_expense_total
        cashflow_total = balance + debt_cashflow_total + fx_cashflow_total
        prev_cashflow_total = prev_balance + prev_debt_cashflow_total + prev_fx_cashflow_total
        surplus_total = cashflow_total if cashflow_total > 0 else Decimal("0")
        deficit_total = abs(cashflow_total) if cashflow_total < 0 else Decimal("0")
        discount_savings_by_type = self.compute_discount_savings_by_type(current_receipt_items, operations)
        discount_savings_total = sum((v["savings_total"] for v in discount_savings_by_type), Decimal("0.00"))
        discount_items_count = sum(v["items_count"] for v in discount_savings_by_type)
        discount_savings_rate_pct = (
            float((discount_savings_total / expense_total) * Decimal("100"))
            if expense_total > 0
            else None
        )
        return {
            "period": period,
            "comparison_date_from": prev_from.isoformat(),
            "comparison_date_to": prev_to.isoformat(),
            "cashflow_income_total": income_total + cashflow_totals["cashflow_income_total"],
            "cashflow_expense_total": expense_total + cashflow_totals["cashflow_expense_total"],
            "prev_cashflow_income_total": prev_income_total + prev_cashflow_totals["cashflow_income_total"],
            "prev_cashflow_expense_total": prev_expense_total + prev_cashflow_totals["cashflow_expense_total"],
            "cashflow_events_count": operations_count + cashflow_totals["cashflow_events_count"],
            "category_breakdown_kind": category_kind,
            "category_breakdown_level": category_breakdown_level,
            "income_structure": self.income_structure(
                current_category_allocations, category_name_map, income_buckets,
            ) if category_kind == "income" and category_breakdown_level != "brand" else [],
            "date_from": resolved_from.isoformat(),
            "date_to": resolved_to.isoformat(),
            "month": month_start.strftime("%Y-%m"),
            "month_start": month_start.isoformat(),
            "month_end": month_end.isoformat(),
            "income_total": income_total,
            "expense_total": expense_total,
            "personal_expense_total": sum(
                (a["amount"] for a in current_category_allocations if a["kind"] == "expense"),
                start=Decimal("0.00"),
            ),
            "balance": balance,
            "debt_cashflow_total": debt_cashflow_total,
            "fx_cashflow_total": fx_cashflow_total,
            "cashflow_total": cashflow_total,
            "prev_income_total": prev_income_total,
            "prev_expense_total": prev_expense_total,
            "prev_balance": prev_balance,
            "prev_debt_cashflow_total": prev_debt_cashflow_total,
            "prev_fx_cashflow_total": prev_fx_cashflow_total,
            "prev_cashflow_total": prev_cashflow_total,
            "prev_operations_count": prev_operations_count,
            "surplus_total": surplus_total,
            "deficit_total": deficit_total,
            "discount_savings_total": discount_savings_total,
            "discount_items_count": discount_items_count,
            "discount_savings_rate_pct": discount_savings_rate_pct,
            "discount_savings_by_type": discount_savings_by_type,
            "operations_count": operations_count,
            "avg_daily_expense": avg_daily_expense,
            "max_expense_day_date": max_expense_day_date.isoformat() if max_expense_day_date else None,
            "max_expense_day_total": max_expense_day_total,
            "income_change_pct": self.timeline.percent_change(income_total, prev_income_total),
            "expense_change_pct": self.timeline.percent_change(expense_total, prev_expense_total),
            "balance_change_pct": self.timeline.percent_change(balance, prev_balance),
            "debt_cashflow_change_pct": self.timeline.percent_change(debt_cashflow_total, prev_debt_cashflow_total),
            "fx_cashflow_change_pct": self.timeline.percent_change(fx_cashflow_total, prev_fx_cashflow_total),
            "cashflow_change_pct": self.timeline.percent_change(cashflow_total, prev_cashflow_total),
            "operations_change_pct": self.timeline.percent_change(Decimal(operations_count), Decimal(prev_operations_count)),
            "receipt_amount_total": category_breakdown_total if category_breakdown_level == "brand" else Decimal("0"),
            "branded_amount_total": branded_amount_total,
            "unbranded_amount_total": unbranded_amount_total,
            "brand_coverage_pct": brand_coverage_pct,
            "category_breakdown": [
                {
                    "category_id": bucket["category_id"],
                    "category_name": bucket["category_name"],
                    "group_id": bucket["group_id"],
                    "group_name": bucket["group_name"],
                    "brand_id": bucket["brand_id"],
                    "brand_name": bucket["brand_name"],
                    "brand_accent_color": bucket["brand_accent_color"],
                    "brand_is_archived": bool(bucket["brand_is_archived"]),
                    "positions_count": len(bucket["template_ids"]),
                    "purchases_count": int(bucket["operations_count"]),
                    "item_template_ids": sorted(bucket["template_ids"]),
                    "category_kind": (
                        category_kind_map.get(bucket["category_id"], bucket["category_kind"])
                        if bucket["category_id"] is not None
                        else bucket["category_kind"]
                    ),
                    "total_amount": bucket["total_amount"],
                    "total_expense": bucket["total_amount"],
                    "share_pct": (
                        float((bucket["total_amount"] / category_breakdown_total) * Decimal("100"))
                        if category_breakdown_total > 0
                        else 0.0
                    ),
                    "change_amount": bucket["total_amount"] - previous_category_totals[key],
                    "change_pct": self.timeline.percent_change(bucket["total_amount"], previous_category_totals[key]),
                    "operations_count": int(bucket["operations_count"]),
                }
                for key, bucket in sorted_categories
            ],
            "top_operations": [
                {
                    "operation_id": int(item["id"]),
                    "operation_date": item["operation_date"].isoformat(),
                    "kind": item["kind"],
                    "amount": Decimal(item["amount"] or 0),
                    "note": item["note"],
                }
                for item in top_operations
            ],
            "top_categories": [
                {
                    "category_id": bucket["category_id"],
                    "category_name": bucket["category_name"],
                    "group_id": bucket["group_id"],
                    "group_name": bucket["group_name"],
                    "brand_id": bucket["brand_id"],
                    "brand_name": bucket["brand_name"],
                    "brand_accent_color": bucket["brand_accent_color"],
                    "brand_is_archived": bool(bucket["brand_is_archived"]),
                    "positions_count": len(bucket["template_ids"]),
                    "purchases_count": int(bucket["operations_count"]),
                    "item_template_ids": sorted(bucket["template_ids"]),
                    "category_kind": (
                        category_kind_map.get(bucket["category_id"], bucket["category_kind"])
                        if bucket["category_id"] is not None
                        else bucket["category_kind"]
                    ),
                    "total_amount": bucket["total_amount"],
                    "total_expense": bucket["total_amount"],
                    "share_pct": (
                        float((bucket["total_amount"] / category_breakdown_total) * Decimal("100"))
                        if category_breakdown_total > 0
                        else 0.0
                    ),
                    "change_amount": bucket["total_amount"] - previous_category_totals[key],
                    "change_pct": self.timeline.percent_change(bucket["total_amount"], previous_category_totals[key]),
                    "operations_count": int(bucket["operations_count"]),
                }
                for key, bucket in top_categories
            ],
            "anomalies": anomalies[:5],
            "top_positions": [
                {
                    "name": item["name"],
                    "shop_name": item["shop_name"],
                    "total_spent": item["total_spent"],
                    "max_unit_price": item["max_unit_price"],
                    "avg_unit_price": (
                        item["unit_price_sum"] / Decimal(item["unit_price_count"])
                        if int(item["unit_price_count"] or 0) > 0
                        else Decimal("0")
                    ),
                    "purchases_count": int(item["purchases_count"]),
                }
                for item in top_positions
            ],
            "frequent_positions": frequent_positions,
            "price_increases": price_increases[:10],
            "top_discount_savings": self.build_top_discount_savings(
                current_receipt_items,
                operation_dates={int(item["id"]): item["operation_date"] for item in operations},
            ),
        }

    def build_price_timeline(self, history: list[dict] | None) -> list[dict]:
        buckets: dict[date, dict[str, Decimal | int]] = defaultdict(
            lambda: {"price_total": Decimal("0"), "samples_count": 0}
        )
        for item in history or []:
            operation_date = item.get("operation_date")
            unit_price = Decimal(item.get("unit_price") or 0)
            if not isinstance(operation_date, date) or unit_price <= 0:
                continue
            buckets[operation_date]["price_total"] += unit_price
            buckets[operation_date]["samples_count"] += 1
        return [
            {
                "date": operation_date.isoformat(),
                "avg_unit_price": (
                    Decimal(bucket["price_total"]) / Decimal(int(bucket["samples_count"]))
                ).quantize(self.MONEY_Q),
                "samples_count": int(bucket["samples_count"]),
            }
            for operation_date, bucket in sorted(buckets.items())
            if int(bucket["samples_count"]) > 0
        ]

    def compute_discount_savings(
        self,
        receipt_items_by_operation: dict[int, list] | None,
    ) -> tuple[Decimal, int]:
        buckets = self.compute_discount_savings_by_type(receipt_items_by_operation)
        return (sum((v["savings_total"] for v in buckets), Decimal("0.00")),
                sum(v["items_count"] for v in buckets))

    def compute_discount_savings_by_type(self, receipt_items_by_operation: dict[int, list] | None,
                                         operations: list[dict] | None = None) -> list[dict]:
        labels = {
            "promo": "Акции",
            "coupon": "Купоны",
            "loyalty_points": "Баллы",
            None: "Без типа",
        }
        order = {"promo": 0, "coupon": 1, "loyalty_points": 2, None: 3}
        buckets: dict[str | None, dict] = defaultdict(
            lambda: {"savings_total": Decimal("0"), "items_count": 0}
        )
        for item in operations or ():
            for kind, amount in (item.get("receipt_adjustments") or {}).items():
                if kind in ("promo", "coupon", "loyalty_points"):
                    buckets[kind]["savings_total"] += (Decimal(amount) * item["receipt_fx_rate"]).quantize(
                        self.MONEY_Q, rounding=ROUND_HALF_UP,
                    )
                    buckets[kind]["items_count"] += 1
        for receipt_rows in (receipt_items_by_operation or {}).values():
            for row in receipt_rows or []:
                totals = discount_totals(row)
                if totals is None:
                    continue
                regular_total, actual_total = totals
                discount_type = getattr(row, "discount_type", None)
                if discount_type not in ("promo", "coupon", "loyalty_points"):
                    discount_type = None
                bucket = buckets[discount_type]
                bucket["savings_total"] += regular_total - actual_total
                bucket["items_count"] += 1
        items = [
            {
                "discount_type": discount_type,
                "label": labels[discount_type],
                "savings_total": Decimal(bucket["savings_total"] or 0).quantize(Decimal("0.01")),
                "items_count": int(bucket["items_count"] or 0),
            }
            for discount_type, bucket in buckets.items()
            if Decimal(bucket["savings_total"] or 0) > 0
        ]
        items.sort(key=lambda item: order.get(item["discount_type"], 99))
        return items

    def build_top_discount_savings(
        self,
        receipt_items_by_operation: dict[int, list] | None,
        *,
        operation_dates: dict[int, date] | None = None,
    ) -> list[dict]:
        buckets: dict[tuple[str, str | None], dict] = defaultdict(
            lambda: {
                "name": "",
                "shop_name": None,
                "savings_total": Decimal("0"),
                "regular_total": Decimal("0"),
                "actual_total": Decimal("0"),
                "quantity_total": Decimal("0"),
                "quantity_totals": empty_quantities(),
                "operation_ids": set(),
                "template_ids": set(),
                "type_breakdown": defaultdict(
                    lambda: {
                        "savings_total": Decimal("0"),
                        "regular_total": Decimal("0"),
                        "actual_total": Decimal("0"),
                        "operation_ids": set(),
                    }
                ),
                "timeline": defaultdict(
                    lambda: {"savings_total": Decimal("0"), "operation_ids": set()}
                ),
            }
        )
        for operation_id, receipt_rows in (receipt_items_by_operation or {}).items():
            for row in receipt_rows or []:
                totals = discount_totals(row)
                if totals is None:
                    continue
                regular_total, actual_total = totals
                quantity = Decimal(getattr(row, "quantity", 0) or 0)
                name = str(getattr(row, "name", "") or "").strip()
                if not name:
                    continue
                shop_name = str(getattr(row, "shop_name", "") or "").strip() or None
                key = (name.casefold(), shop_name.casefold() if shop_name else None)
                bucket = buckets[key]
                bucket["name"] = name
                bucket["shop_name"] = shop_name
                bucket["regular_total"] += regular_total
                bucket["actual_total"] += actual_total
                bucket["savings_total"] += regular_total - actual_total
                bucket["quantity_total"] += quantity
                add_quantities(bucket["quantity_totals"], row)
                bucket["operation_ids"].add(operation_id)
                if getattr(row, "template_id", None) is not None:
                    bucket["template_ids"].add(int(row.template_id))
                discount_type = getattr(row, "discount_type", None)
                if discount_type not in ("promo", "coupon", "loyalty_points"):
                    discount_type = None
                type_bucket = bucket["type_breakdown"][discount_type]
                type_bucket["regular_total"] += regular_total
                type_bucket["actual_total"] += actual_total
                type_bucket["savings_total"] += regular_total - actual_total
                type_bucket["operation_ids"].add(operation_id)
                operation_date = (operation_dates or {}).get(int(operation_id))
                if operation_date is not None:
                    timeline_bucket = bucket["timeline"][(operation_date, discount_type)]
                    timeline_bucket["savings_total"] += regular_total - actual_total
                    timeline_bucket["operation_ids"].add(operation_id)
        items = []
        for bucket in buckets.values():
            regular_total = Decimal(bucket["regular_total"] or 0)
            if regular_total <= 0:
                continue
            items.append(
                {
                    "template_id": next(iter(bucket["template_ids"])) if len(bucket["template_ids"]) == 1 else None,
                    "name": bucket["name"],
                    "shop_name": bucket["shop_name"],
                    "savings_total": Decimal(bucket["savings_total"] or 0).quantize(Decimal("0.01")),
                    "regular_total": regular_total.quantize(Decimal("0.01")),
                    "actual_total": Decimal(bucket["actual_total"] or 0).quantize(Decimal("0.01")),
                    "discount_pct": float((Decimal(bucket["savings_total"] or 0) / regular_total) * Decimal("100")),
                    "quantity_total": Decimal(bucket["quantity_total"] or 0),
                    "quantity_totals": bucket["quantity_totals"],
                    "purchases_count": len(bucket["operation_ids"]),
                    "type_breakdown": [
                        {
                            "discount_type": discount_type,
                            "savings_total": Decimal(values["savings_total"] or 0).quantize(self.MONEY_Q),
                            "regular_total": Decimal(values["regular_total"] or 0).quantize(self.MONEY_Q),
                            "actual_total": Decimal(values["actual_total"] or 0).quantize(self.MONEY_Q),
                            "discount_pct": float(
                                (Decimal(values["savings_total"] or 0) / Decimal(values["regular_total"])) * Decimal("100")
                            ) if Decimal(values["regular_total"] or 0) > 0 else 0.0,
                            "purchases_count": len(values["operation_ids"]),
                        }
                        for discount_type, values in bucket["type_breakdown"].items()
                    ],
                    "timeline": [
                        {
                            "date": operation_date.isoformat(),
                            "discount_type": discount_type,
                            "savings_total": Decimal(values["savings_total"] or 0).quantize(self.MONEY_Q),
                            "purchases_count": len(values["operation_ids"]),
                        }
                        for (operation_date, discount_type), values in sorted(
                            bucket["timeline"].items(),
                            key=lambda item: (item[0][0], str(item[0][1] or "")),
                        )
                    ],
                }
            )
        items.sort(key=lambda item: (item["savings_total"], item["discount_pct"], item["purchases_count"]), reverse=True)
        return items[:10]

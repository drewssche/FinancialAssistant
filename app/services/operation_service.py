from app.services.receipt_scan_storage import prepare_scan, attach_scan
from app.services.receipt_scan_submission import ReceiptSubmissionConflict, reserve_submission
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.legacy_card_payment import payment_valuation
from app.core.receipt_pricing import calculate_line_pricing, guard_pricing_replacement, pricing_snapshot
from app.core.tags import preserve_receipt_tags
from app.core.receipt_variant import guard_receipt_code_replacement, receipt_code_snapshot, guard_variant_replacement, variant_snapshot
from app.core.measurement import guard_measurement_replacement, measurement_snapshot, normalize_measurement
from app.core.cache import (
    build_operations_cache_key,
    get_json,
    get_namespace_ttl_seconds,
    invalidate_dashboard_analytics_cache,
    invalidate_dashboard_summary_cache,
    invalidate_debts_cache,
    invalidate_item_templates_cache,
    invalidate_operations_cache,
    invalidate_plans_cache,
    set_json,
)
from app.core.logging import log_background_job_event
from app.db.models import Category, CategoryGroup, DebtIssuance, OperationItemTemplate, WorkPayout
from app.repositories.preference_repo import PreferenceRepository
from app.repositories.operation_repo import OperationRepository
from app.services.activity_service import ActivityService
from app.services.bank_currency_rate_registry import display_scale
from app.services.fx_rate_policy_service import FxRatePolicyService
from app.services.operation_item_template_service import OperationItemTemplateService
from app.services.operation_money_flow_service import OperationMoneyFlowService
from app.services.receipt_split import ReceiptSplitService


MONEY_Q = Decimal("0.01")
QTY_Q = Decimal("0.001")
RATE_Q = Decimal("0.000001")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class OperationService:
    LARGE_OPERATION_THRESHOLD = Decimal("100")
    ACTIVITY_FIELDS = [
        "tags",
        "kind",
        "original_amount",
        "receipt_adjustments",
        "currency",
        "fx_rate",
        "fx_rate_source",
        "fx_bank_code",
        "fx_bank_channel",
        "fx_rate_kind",
        "fx_payment_mode",
        "operation_date",
        "category_id",
        "note",
    ]
    ACTIVITY_LABELS = {
        "tags": "Теги",
        "kind": "Тип",
        "original_amount": "Сумма",
        "receipt_adjustments": "Скидки и оплата",
        "currency": "Валюта",
        "fx_rate": "Курс",
        "fx_rate_source": "Источник курса",
        "fx_bank_code": "Банк",
        "fx_bank_channel": "Канал курса",
        "fx_rate_kind": "Курс банка",
        "fx_payment_mode": "Способ оплаты",
        "operation_date": "Дата",
        "category_id": "Категория",
        "note": "Комментарий",
    }

    def __init__(self, db: Session):
        self.db = db
        self.repo = OperationRepository(db)
        self.preferences = PreferenceRepository(db)
        self.item_templates = OperationItemTemplateService(db, self.repo)
        self.activity = ActivityService(db)
        self.money_flow = OperationMoneyFlowService(self)

    @classmethod
    def _resolve_quick_view_filters(cls, quick_view: str | None) -> dict:
        view = (quick_view or "all").strip()
        if view == "receipt":
            return {"receipt_only": True, "uncategorized_only": False, "min_amount": None}
        if view == "large":
            return {"receipt_only": False, "uncategorized_only": False, "min_amount": cls.LARGE_OPERATION_THRESHOLD}
        if view == "uncategorized":
            return {"receipt_only": False, "uncategorized_only": True, "min_amount": None}
        return {"receipt_only": False, "uncategorized_only": False, "min_amount": None}

    @staticmethod
    def _normalize_quick_view_cache_token(quick_view_filters: dict) -> str:
        if quick_view_filters["receipt_only"]:
            return "receipt"
        if quick_view_filters["uncategorized_only"]:
            return "uncategorized"
        if quick_view_filters["min_amount"] is not None:
            return "large"
        return "all"

    @staticmethod
    def _normalize_currency_scope(currency_scope: str | None) -> str:
        scope = str(currency_scope or "all").strip().lower()
        if scope not in {"all", "base", "foreign"}:
            raise ValueError("currency_scope must be one of: all, base, foreign")
        return scope

    def create_operation(
        self,
        user_id: int,
        kind: str,
        amount: Decimal | None,
        operation_date: date,
        category_id: int | None,
        note: str | None,
        currency: str | None = None,
        fx_rate: Decimal | None = None,
        fx_rate_source: str | None = None,
        fx_bank_code: str | None = None,
        fx_bank_channel: str | None = None,
        fx_rate_kind: str | None = None,
        fx_manual_rate: Decimal | None = None,
        fx_payment_mode: str | None = None,
        tags: list[str] | None = None,
        receipt_items: list[dict] | None = None,
        receipt_adjustments: dict | None = None,
        fx_settlement: dict | None = None,
        receipt_scan: dict | None = None,
        fx_policy_snapshot: dict | None = None,
        commit: bool = True,
        receipt_submission: tuple[str, str] | None = None,
    ):
        submission = None
        if receipt_submission is not None:
            submission = reserve_submission(self.db, user_id, *receipt_submission)
            if submission.operation_id is not None:
                try:
                    return self.get_operation(user_id, submission.operation_id)
                except LookupError as exc:
                    raise ReceiptSubmissionConflict("Расход по этому чеку был записан и затем удалён.") from exc
        prepared_scan = prepare_scan(receipt_scan)
        self._validate_kind(kind)
        normalized_items, receipt_total = self._normalize_receipt_items(receipt_items or [])
        category_id = self._resolve_effective_operation_category_id(
            category_id=category_id,
            receipt_items=normalized_items,
        )
        adjustments, payable = self._receipt_payment(kind, receipt_total, receipt_adjustments)
        original_amount = self._resolve_operation_amount(
            amount=amount, receipt_total=payable, covered=bool(adjustments and payable == 0),
        )
        if (submission is not None or adjustments) and original_amount != payable:
            raise ValueError("Сумма позиций не совпадает с итогом проверенного чека.")
        base_currency = self._get_user_base_currency(user_id)
        normalized_currency = self._normalize_currency(currency or base_currency, default=base_currency)
        policy = FxRatePolicyService(self.db)
        effective_payment_mode = policy.normalize_payment_mode(fx_payment_mode)
        if normalized_currency == base_currency:
            normalized_fx_rate = self._rate(Decimal("1"))
            rate_snapshot = {
                "fx_rate_source": None,
                "fx_bank_code": None,
                "fx_bank_name": None,
                "fx_bank_channel": None,
                "fx_rate_kind": None,
                "fx_rate_scale": 1,
                "fx_rate_date": None,
                "fx_quoted_at": None,
                "fx_fetched_at": None,
                "fx_rate_stale": False,
                "fx_payment_mode": "valuation",
            }
        elif fx_policy_snapshot is not None:
            normalized_fx_rate = self._rate(fx_policy_snapshot.get("fx_rate"))
            if normalized_fx_rate <= 0:
                raise ValueError("fx policy snapshot rate must be positive")
            rate_snapshot = {
                "fx_rate_source": fx_policy_snapshot.get("fx_rate_source"),
                "fx_bank_code": fx_policy_snapshot.get("fx_bank_code"),
                "fx_bank_name": fx_policy_snapshot.get("fx_bank_name"),
                "fx_bank_channel": fx_policy_snapshot.get("fx_bank_channel"),
                "fx_rate_kind": fx_policy_snapshot.get("fx_rate_kind"),
                "fx_rate_scale": max(1, int(fx_policy_snapshot.get("fx_rate_scale") or 1)),
                "fx_rate_date": fx_policy_snapshot.get("fx_rate_date"),
                "fx_quoted_at": fx_policy_snapshot.get("fx_quoted_at"),
                "fx_fetched_at": fx_policy_snapshot.get("fx_fetched_at"),
                "fx_rate_stale": bool(fx_policy_snapshot.get("fx_rate_stale", False)),
                "fx_payment_mode": effective_payment_mode,
            }
        else:
            effective_source = policy.normalize_source(
                fx_rate_source,
                default="manual" if fx_rate is not None or fx_manual_rate is not None else None,
            )
            if effective_source is None:
                raise ValueError("fx_rate_source or legacy fx_rate is required for non-base currency operations")
            resolution = policy.resolve(
                user_id=user_id,
                currency=normalized_currency,
                base_currency=base_currency,
                source=effective_source,
                bank_code=fx_bank_code,
                bank_channel=fx_bank_channel,
                rate_kind=fx_rate_kind,
                manual_rate=fx_manual_rate,
                legacy_unit_rate=fx_rate,
                as_of=operation_date,
            )
            normalized_fx_rate = resolution.rate
            rate_snapshot = resolution.operation_snapshot(payment_mode=effective_payment_mode)
        base_amount = self._money(Decimal(original_amount) * Decimal(normalized_fx_rate))

        receipt_currency = None
        if fx_settlement:
            if fx_payment_mode is not None or self._money(fx_settlement["quote_total"]) != base_amount:
                raise ValueError("Проверьте валюту и сумму оплаты.")
            # Older forms sent the card charge separately from the receipt.
            charge = {**fx_settlement, "side": "sell", "quote_currency": base_currency, "trade_date": operation_date}
            values = payment_valuation(
                {"kind": kind, "base_currency": base_currency, "currency": normalized_currency,
                 "amount": base_amount, "original_amount": original_amount, "fx_rate": normalized_fx_rate,
                 "fx_rate_date": rate_snapshot["fx_rate_date"]},
                charge, has_receipt=bool(normalized_items),
            )
            normalized_currency = values.pop("currency", normalized_currency)
            original_amount = values.pop("original_amount", original_amount)
            normalized_fx_rate = values.pop("fx_rate", normalized_fx_rate)
            receipt_currency = values.pop("receipt_currency", None)
            rate_snapshot.update(values)

        item = self.repo.create(
            user_id=user_id,
            kind=kind,
            amount=base_amount,
            original_amount=original_amount,
            receipt_adjustments=adjustments,
            receipt_currency=receipt_currency,
            currency=normalized_currency,
            base_currency=base_currency,
            fx_rate=normalized_fx_rate,
            fx_rate_source=rate_snapshot["fx_rate_source"],
            fx_bank_code=rate_snapshot["fx_bank_code"],
            fx_bank_name=rate_snapshot["fx_bank_name"],
            fx_bank_channel=rate_snapshot["fx_bank_channel"],
            fx_rate_kind=rate_snapshot["fx_rate_kind"],
            fx_rate_scale=rate_snapshot["fx_rate_scale"],
            fx_rate_date=rate_snapshot["fx_rate_date"],
            fx_quoted_at=rate_snapshot["fx_quoted_at"],
            fx_fetched_at=rate_snapshot["fx_fetched_at"],
            fx_rate_stale=rate_snapshot["fx_rate_stale"],
            fx_payment_mode=rate_snapshot["fx_payment_mode"],
            operation_date=operation_date,
            category_id=category_id,
            note=note,
            tags=tags,
        )
        if normalized_items:
            storage_items = self.item_templates.resolve_templates_and_prices(
                user_id=user_id,
                operation_id=item.id,
                operation_date=operation_date,
                category_id=category_id,
                normalized_items=normalized_items,
            )
            self.repo.replace_receipt_items(user_id=user_id, operation_id=item.id, items=storage_items)
        self.activity.record_created(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="operation",
            entity_id=int(item.id),
            title="Операция создана",
            metadata={
                "kind": item.kind,
                "amount": str(item.original_amount),
                "currency": item.currency,
                "has_receipt": bool(normalized_items),
                "receipt_adjustments": adjustments,
                "note": item.note,
            },
        )
        attach_scan(item, prepared_scan)
        shared = any(row.get("debt_shares") for row in receipt_items or [])
        if shared:
            ReceiptSplitService(self.db, user_id).save_inline(item.id, receipt_items)
        if submission is not None:
            submission.operation_id = item.id
        if commit:
            self.db.commit()
            self._invalidate_caches(user_id)
            if shared:
                invalidate_debts_cache(user_id)
            self.db.refresh(item)
        else:
            self.db.flush()
        log_background_job_event(
            "operation_service",
            "operation_created",
            user_id=user_id,
            operation_id=item.id,
            kind=item.kind,
            category_id=item.category_id,
            currency=item.currency,
            has_receipt=bool(normalized_items),
        )
        return self._serialize_operation(user_id=user_id, operation=item)

    @staticmethod
    def _invalidate_caches(user_id: int) -> None:
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_item_templates_cache(user_id)
        invalidate_operations_cache(user_id)
        invalidate_plans_cache(user_id)

    def list_operations(
        self,
        user_id: int,
        page: int,
        page_size: int,
        sort_by: str,
        sort_dir: str,
        kind: str | None,
        date_from: date | None,
        date_to: date | None,
        category_id: int | None,
        q: str | None,
        brand_id: int | None = None,
        product_id: int | None = None,
        quick_view: str | None = None,
        currency_scope: str | None = None,
    ) -> tuple[list, int]:
        if date_from and date_to and date_from > date_to:
            raise ValueError("date_from must be less than or equal to date_to")
        if kind:
            self._validate_kind(kind)
        normalized_currency_scope = self._normalize_currency_scope(currency_scope)
        base_currency = self._get_user_base_currency(user_id)
        quick_view_filters = self._resolve_quick_view_filters(quick_view)
        quick_view_token = self._normalize_quick_view_cache_token(quick_view_filters)
        cache_key = build_operations_cache_key(
            user_id=user_id,
            view="list",
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_dir=sort_dir,
            kind=kind,
            date_from=date_from,
            date_to=date_to,
            category_id=category_id,
            brand_id=brand_id,
            product_id=product_id,
            q=q,
            quick_view=quick_view_token,
            currency_scope=normalized_currency_scope,
        )
        cached = get_json(cache_key)
        if cached is not None:
            return cached["items"], int(cached["total"])

        items, total = self.repo.list_filtered(
            user_id=user_id,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_dir=sort_dir,
            kind=kind,
            date_from=date_from,
            date_to=date_to,
            category_id=category_id,
            brand_id=brand_id,
            product_id=product_id,
            q=q,
            receipt_only=quick_view_filters["receipt_only"],
            uncategorized_only=quick_view_filters["uncategorized_only"],
            min_amount=quick_view_filters["min_amount"],
            currency_scope=normalized_currency_scope,
            base_currency=base_currency,
        )
        result = self._serialize_operations(user_id=user_id, items=items)
        set_json(
            cache_key,
            {"items": result, "total": total},
            ttl_seconds=get_namespace_ttl_seconds("operations"),
        )
        return result, total

    def summarize_operations(
        self,
        *,
        user_id: int,
        kind: str | None,
        date_from: date | None,
        date_to: date | None,
        category_id: int | None,
        brand_id: int | None = None,
        product_id: int | None = None,
        q: str | None,
        quick_view: str | None = None,
        currency_scope: str | None = None,
    ) -> dict:
        if date_from and date_to and date_from > date_to:
            raise ValueError("date_from must be less than or equal to date_to")
        if kind:
            self._validate_kind(kind)
        normalized_currency_scope = self._normalize_currency_scope(currency_scope)
        base_currency = self._get_user_base_currency(user_id)
        quick_view_filters = self._resolve_quick_view_filters(quick_view)
        quick_view_token = self._normalize_quick_view_cache_token(quick_view_filters)
        cache_key = build_operations_cache_key(
            user_id=user_id,
            view="summary",
            page=None,
            page_size=None,
            sort_by=None,
            sort_dir=None,
            kind=kind,
            date_from=date_from,
            date_to=date_to,
            category_id=category_id,
            brand_id=brand_id,
            product_id=product_id,
            q=q,
            quick_view=quick_view_token,
            currency_scope=normalized_currency_scope,
        )
        cached = get_json(cache_key)
        if cached is not None:
            return cached
        income_total, expense_total, total = self.repo.summary_filtered(
            user_id=user_id,
            kind=kind,
            date_from=date_from,
            date_to=date_to,
            category_id=category_id,
            brand_id=brand_id,
            product_id=product_id,
            q=q,
            receipt_only=quick_view_filters["receipt_only"],
            uncategorized_only=quick_view_filters["uncategorized_only"],
            min_amount=quick_view_filters["min_amount"],
            currency_scope=normalized_currency_scope,
            base_currency=base_currency,
        )
        payload = {
            "income_total": income_total,
            "expense_total": expense_total,
            "balance": income_total - expense_total,
            "total": total,
        }
        set_json(
            cache_key,
            payload,
            ttl_seconds=get_namespace_ttl_seconds("operations"),
        )
        return payload

    def list_money_flow(
        self,
        *,
        user_id: int,
        page: int,
        page_size: int,
        sort_by: str,
        sort_dir: str,
        date_from: date | None,
        date_to: date | None,
        q: str | None,
        direction: str | None = None,
        source: str | None = None,
        currency_scope: str | None = None,
        category_id: int | None = None,
        item_template_id: int | None = None,
        product_id: int | None = None,
        brand_id: int | None = None,
    ) -> tuple[list[dict], int]:
        items, total = self.money_flow.list(
            user_id=user_id,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_dir=sort_dir,
            date_from=date_from,
            date_to=date_to,
            q=q,
            direction=direction,
            source=source,
            currency_scope=currency_scope,
            category_id=category_id,
            item_template_id=item_template_id,
            product_id=product_id,
            brand_id=brand_id,
        )
        if q:
            operation_ids = [item["source_id"] for item in items if item["source_kind"] == "operation" and item["receipt_items"]]
            if operation_ids:
                matched = set(self.repo.receipt_items_matching_code(user_id=user_id, operation_ids=operation_ids, q=q))
                for item in items:
                    for row in item.get("receipt_items", []):
                        if row["id"] in matched:
                            row["matched_code_query"] = q
        return items, total

    def summarize_money_flow(
        self,
        *,
        user_id: int,
        date_from: date | None,
        date_to: date | None,
        q: str | None,
        direction: str | None = None,
        source: str | None = None,
        currency_scope: str | None = None,
        category_id: int | None = None,
        item_template_id: int | None = None,
        product_id: int | None = None,
        brand_id: int | None = None,
    ) -> dict:
        return self.money_flow.summarize(
            user_id=user_id,
            date_from=date_from,
            date_to=date_to,
            q=q,
            direction=direction,
            source=source,
            currency_scope=currency_scope,
            category_id=category_id,
            item_template_id=item_template_id,
            product_id=product_id,
            brand_id=brand_id,
        )

    def get_operation(self, user_id: int, operation_id: int):
        item = self.repo.get_by_id(user_id=user_id, operation_id=operation_id)
        if not item:
            raise LookupError("Operation not found")
        return self._serialize_operation(user_id=user_id, operation=item)

    @staticmethod
    def _resolve_effective_operation_category_id(
        *,
        category_id: int | None,
        receipt_items: list[dict] | None,
    ) -> int | None:
        explicit_category_id = int(category_id or 0)
        if explicit_category_id > 0:
            return explicit_category_id
        unique_receipt_category_ids = {
            int(row.get("category_id") or 0)
            for row in (receipt_items or [])
            if int(row.get("category_id") or 0) > 0
        }
        if len(unique_receipt_category_ids) == 1:
            return next(iter(unique_receipt_category_ids))
        return None

    def _has_receipt_shares(self, operation_id: int) -> bool:
        return self.db.scalar(select(DebtIssuance.id).where(
            DebtIssuance.receipt_operation_id == operation_id,
        ).limit(1)) is not None

    def update_operation(self, user_id: int, operation_id: int, updates: dict):
        logged_fields = sorted(updates.keys() - {"fx_settlement"})
        if "kind" in updates and updates["kind"] is not None:
            self._validate_kind(updates["kind"])

        item = self.repo.get_by_id(user_id=user_id, operation_id=operation_id, lock=True)
        if not item:
            raise LookupError("Operation not found")
        if (
            updates.get("kind") is not None
            and updates["kind"] != "income"
            and self.repo.has_work_payment_link(user_id=user_id, operation_id=operation_id)
        ):
            raise ValueError("Сначала отвяжите операцию от выплаты, затем измените её тип")
        before_activity = ActivityService.snapshot(item, self.ACTIVITY_FIELDS)

        scan_input = updates.pop("receipt_scan", None)
        prepared_scan = prepare_scan(scan_input, item.receipt_scan_image if scan_input else None)
        receipt_items_input = updates.pop("receipt_items", None) if "receipt_items" in updates else None
        split_version = updates.pop("receipt_split_version", None)
        inline = any(row.get("debt_shares") is not None for row in receipt_items_input or [])
        if split_version and not inline:
            raise ValueError("Для изменения долей нужны позиции чека")
        if updates.pop("fx_settlement", None):
            raise ValueError("Выберите валюту оплаты и курс в обновлённой форме расхода.")
        fx_manual_rate_present = "fx_manual_rate" in updates
        fx_manual_rate = updates.pop("fx_manual_rate", None) if fx_manual_rate_present else None
        fx_refresh_rate = bool(updates.pop("fx_refresh_rate", False))
        normalized_items: list[dict] | None = None
        before_receipt_items: list | None = None
        receipt_changes: dict | None = None
        receipt_total: Decimal | None = None
        if receipt_items_input is not None:
            before_receipt_items = self.repo.list_receipt_items_for_operations(
                user_id=user_id,
                operation_ids=[int(item.id)],
            ).get(int(item.id), [])
            guard_receipt_code_replacement(receipt_items_input, before_receipt_items)
            guard_variant_replacement(receipt_items_input, before_receipt_items)
            preserve_receipt_tags(receipt_items_input, before_receipt_items)
            guard_measurement_replacement(receipt_items_input, before_receipt_items)
            guard_pricing_replacement(receipt_items_input, before_receipt_items)
            normalized_items, receipt_total = self._normalize_receipt_items(receipt_items_input)
            current_category_id = updates.get("category_id", getattr(item, "category_id", None))
            updates["category_id"] = self._resolve_effective_operation_category_id(
                category_id=current_category_id,
                receipt_items=normalized_items,
            )

        # A note-only edit must retain the original payment breakdown. A change
        # to the breakdown alone must also recalculate the operation and FX value.
        covered = False
        payment_changed = "receipt_adjustments" in updates
        receipt_changed = normalized_items is not None or "amount" in updates or "kind" in updates
        if payment_changed or (item.receipt_adjustments and receipt_changed):
            if normalized_items is None:
                saved_rows = self.repo.list_receipt_items_for_operations(
                    user_id=user_id, operation_ids=[operation_id],
                ).get(operation_id, [])
                receipt_total = sum((row.line_total for row in saved_rows), Decimal(0)) if saved_rows else None
            values = updates.get("receipt_adjustments", item.receipt_adjustments if normalized_items != [] else None)
            adjustments, payable = self._receipt_payment(updates.get("kind", item.kind), receipt_total, values)
            updates["receipt_adjustments"] = adjustments
            if adjustments or (item.receipt_adjustments and receipt_total is not None):
                if item.receipt_currency and item.receipt_currency != item.currency:
                    raise ValueError("Сначала приведите валюту оплаты и чека к одной валюте.")
                if updates.get("amount") is not None and self._money(updates["amount"]) != payable:
                    raise ValueError("Сверьте сумму за свои с итогом после скидок и сертификата.")
                updates["amount"] = payable
                covered = bool(adjustments and payable == 0)

        if "amount" in updates:
            if updates["amount"] is None and item.receipt_currency and item.receipt_currency != item.currency:
                raise ValueError("Укажите оплаченную сумму в валюте карты.")
            if updates["amount"] is None:
                if receipt_items_input is None:
                    raise ValueError("amount must not be null")
                updates["amount"] = self._resolve_operation_amount(amount=None, receipt_total=receipt_total)
            else:
                updates["amount"] = self._resolve_operation_amount(
                    amount=updates["amount"], receipt_total=None, covered=covered,
                )

        policy = FxRatePolicyService(self.db)
        base_currency = self._get_user_base_currency(user_id)
        current_currency = self._normalize_currency(getattr(item, "currency", base_currency), default=base_currency)
        normalized_currency = self._normalize_currency(
            updates.get("currency", current_currency),
            default=base_currency,
        )
        currency_changed = normalized_currency != current_currency
        current_source = policy.normalize_source(getattr(item, "fx_rate_source", None))
        requested_source = (
            policy.normalize_source(updates.get("fx_rate_source"))
            if "fx_rate_source" in updates
            else current_source
        )
        current_bank_code = policy.normalize_bank_code(getattr(item, "fx_bank_code", None))
        requested_bank_code = (
            policy.normalize_bank_code(updates.get("fx_bank_code"))
            if "fx_bank_code" in updates
            else current_bank_code
        )
        current_bank_channel = str(getattr(item, "fx_bank_channel", None) or "").strip().lower() or None
        requested_bank_channel = (
            policy.normalize_bank_channel(bank_code=requested_bank_code, value=updates.get("fx_bank_channel"))
            if "fx_bank_channel" in updates or requested_bank_code != current_bank_code
            else current_bank_channel
        )
        current_rate_kind = policy.normalize_rate_kind(getattr(item, "fx_rate_kind", None))
        requested_rate_kind = (
            policy.normalize_rate_kind(updates.get("fx_rate_kind"))
            if "fx_rate_kind" in updates
            else current_rate_kind
        )
        current_payment_mode = policy.normalize_payment_mode(getattr(item, "fx_payment_mode", None))
        requested_payment_mode = (
            policy.normalize_payment_mode(updates.get("fx_payment_mode"))
            if "fx_payment_mode" in updates
            else current_payment_mode
        )
        policy_changed = any(
            (
                requested_source != current_source,
                requested_bank_code != current_bank_code,
                requested_bank_channel != current_bank_channel,
                requested_rate_kind != current_rate_kind,
            )
        )
        current_rate = self._rate(getattr(item, "fx_rate", Decimal("1")))
        current_scale = max(1, int(getattr(item, "fx_rate_scale", 1) or 1))
        manual_rate_changed = False
        if fx_manual_rate_present and fx_manual_rate is not None:
            requested_manual_unit = self._rate(Decimal(fx_manual_rate) / Decimal(max(1, display_scale(normalized_currency))))
            manual_rate_changed = requested_manual_unit != current_rate
        explicit_unit_rate = updates.get("fx_rate") if "fx_rate" in updates else None
        explicit_unit_rate_changed = (
            explicit_unit_rate is not None and self._rate(explicit_unit_rate) != current_rate
        )
        should_resolve_rate = (
            normalized_currency != base_currency
            and (currency_changed or policy_changed or manual_rate_changed or explicit_unit_rate_changed or fx_refresh_rate)
        )
        if normalized_currency == base_currency:
            normalized_fx_rate = self._rate(Decimal("1"))
            updates.update(
                {
                    "fx_rate_source": None,
                    "fx_bank_code": None,
                    "fx_bank_name": None,
                    "fx_bank_channel": None,
                    "fx_rate_kind": None,
                    "fx_rate_scale": 1,
                    "fx_rate_date": None,
                    "fx_quoted_at": None,
                    "fx_fetched_at": None,
                    "fx_rate_stale": False,
                    "fx_payment_mode": "valuation",
                }
            )
            requested_payment_mode = "valuation"
        elif should_resolve_rate:
            effective_source = requested_source
            if effective_source is None:
                if explicit_unit_rate is None and fx_manual_rate is None:
                    raise ValueError("fx_rate_source is required when changing operation currency")
                effective_source = "manual"
            if explicit_unit_rate_changed and effective_source != "manual":
                raise ValueError("fx_rate cannot override a bank or NBRB policy; choose manual source")
            resolution = policy.resolve(
                user_id=user_id,
                currency=normalized_currency,
                base_currency=base_currency,
                source=effective_source,
                bank_code=requested_bank_code,
                bank_channel=requested_bank_channel,
                rate_kind=requested_rate_kind,
                manual_rate=fx_manual_rate,
                legacy_unit_rate=(explicit_unit_rate if explicit_unit_rate is not None else current_rate),
                as_of=updates.get("operation_date", item.operation_date),
            )
            normalized_fx_rate = resolution.rate
            updates.update(resolution.operation_snapshot(payment_mode=requested_payment_mode))
        else:
            # Historical operation snapshots are deliberately frozen.  Amount
            # changes and broad unchanged form payloads use the saved rate.
            normalized_fx_rate = current_rate
            updates["fx_rate_source"] = requested_source
            updates["fx_bank_code"] = requested_bank_code
            updates["fx_bank_channel"] = requested_bank_channel
            updates["fx_rate_kind"] = requested_rate_kind
            updates["fx_rate_scale"] = current_scale
            updates["fx_payment_mode"] = requested_payment_mode
            updates["fx_rate"] = current_rate
        needs_currency_recalc = "amount" in updates or any(
            key in logged_fields
            for key in (
                "currency",
                "fx_rate",
                "fx_rate_source",
                "fx_bank_code",
                "fx_bank_channel",
                "fx_rate_kind",
                "fx_manual_rate",
                "fx_refresh_rate",
            )
        )
        if needs_currency_recalc:
            current_original_amount = updates.get(
                "amount",
                self._money(getattr(item, "original_amount", item.amount)),
            )
            updates["original_amount"] = self._money(current_original_amount)
            updates["currency"] = normalized_currency
            updates["base_currency"] = base_currency
            updates["fx_rate"] = normalized_fx_rate
            updates["amount"] = self._money(Decimal(current_original_amount) * Decimal(normalized_fx_rate))

        if normalized_items == []:
            updates["receipt_currency"] = None
        if self._has_receipt_shares(operation_id):
            changed = any(key in updates and updates[key] != getattr(item, key)
                          for key in ("kind", "operation_date", "currency", "original_amount", "receipt_currency"))
            if normalized_items is not None and not inline:
                old = [(row.name, row.quantity, row.line_total) for row in before_receipt_items]
                new = [(row["name"], row["quantity"], row["line_total"]) for row in normalized_items]
                changed = changed or old != new
            if changed:
                raise ValueError("Чек уже разделён. Нельзя менять его дату, состав, сумму и валюту при связанных долгах")
        item = self.repo.update(item, updates)

        if normalized_items is not None:
            storage_items: list[dict] = []
            if normalized_items:
                storage_items = self.item_templates.resolve_templates_and_prices(
                    user_id=user_id,
                    operation_id=item.id,
                    operation_date=item.operation_date,
                    category_id=item.category_id,
                    normalized_items=normalized_items,
                )
            self.repo.replace_receipt_items(user_id=user_id, operation_id=item.id, items=storage_items)
            if inline:
                ReceiptSplitService(self.db, user_id).save_inline(
                    item.id, receipt_items_input, version=split_version, old_rows=before_receipt_items,
                )
            receipt_changes = ActivityService.summarize_receipt_changes(before_receipt_items, storage_items)
            if receipt_total is not None and "amount" not in updates:
                # Keep operation amount as source of truth; discrepancy is reported in output.
                _ = receipt_total

        if item.kind == "income":
            self.repo.reattach_work_payment_links(user_id=user_id, operation_id=int(item.id))
        self.repo.sync_work_payment_link_snapshots(user_id=user_id, operation=item)

        after_activity = ActivityService.snapshot(item, self.ACTIVITY_FIELDS)
        activity_event = self.activity.record_updated(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="operation",
            entity_id=int(item.id),
            before=before_activity,
            after=after_activity,
            labels=self.ACTIVITY_LABELS,
            title="Операция изменена",
            metadata={
                "receipt_updated": normalized_items is not None,
                "receipt_changes": receipt_changes,
            },
        )
        if activity_event is None and normalized_items is not None:
            self.activity.record(
                user_id=user_id,
                actor_user_id=user_id,
                entity_type="operation",
                entity_id=int(item.id),
                event_type="updated",
                title="Операция изменена",
                metadata={
                    "receipt_updated": normalized_items is not None,
                    "receipt_changes": receipt_changes,
                    },
            )
        attach_scan(item, prepared_scan)
        self.db.commit()
        self._invalidate_caches(user_id)
        if inline:
            invalidate_debts_cache(user_id)
        self.db.refresh(item)
        log_background_job_event(
            "operation_service",
            "operation_updated",
            user_id=user_id,
            operation_id=item.id,
            kind=item.kind,
            category_id=item.category_id,
            currency=item.currency,
            fields_changed=",".join(logged_fields),
            receipt_updated=normalized_items is not None,
        )
        return self._serialize_operation(user_id=user_id, operation=item)

    def delete_operation(self, user_id: int, operation_id: int) -> None:
        item = self.repo.get_by_id(user_id=user_id, operation_id=operation_id, lock=True)
        if not item:
            raise LookupError("Operation not found")
        if self._has_receipt_shares(operation_id):
            raise ValueError("Чек разделён. Сначала проверьте и удалите связанные долги, если хотите отменить покупку")

        self.repo.sync_work_payment_link_snapshots(user_id=user_id, operation=item)

        receipt_items = self.repo.list_receipt_items_for_operations(
            user_id=user_id,
            operation_ids=[operation_id],
        ).get(operation_id, [])
        restore_snapshot = self._build_operation_restore_snapshot(
            item=item,
            receipt_items=receipt_items,
            item_price_ids=self.repo.list_item_price_ids_for_operation(operation_id=operation_id),
        )

        if item.kind == "income":
            payout = self.db.scalar(select(WorkPayout).where(
                WorkPayout.user_id == user_id, WorkPayout.operation_id == item.id,
            ).with_for_update())
            if payout:
                restore_snapshot["work_payout_id"] = payout.id
                payout.operation_id = None
                self.db.flush()

        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="operation",
            entity_id=int(item.id),
            event_type="deleted",
            title="Операция удалена",
            metadata={
                **ActivityService.snapshot(item, self.ACTIVITY_FIELDS),
                "_restore_snapshot": restore_snapshot,
            },
        )
        self.repo.delete(item)
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_item_templates_cache(user_id)
        invalidate_operations_cache(user_id)
        log_background_job_event(
            "operation_service",
            "operation_deleted",
            user_id=user_id,
            operation_id=operation_id,
            kind=item.kind,
            category_id=item.category_id,
            currency=getattr(item, "currency", "BYN"),
        )

    @staticmethod
    def _build_operation_restore_snapshot(
        *,
        item,
        receipt_items: list,
        item_price_ids: list[int],
    ) -> dict:
        def iso(value):
            return value.isoformat() if value is not None else None

        operation = {
            "id": int(item.id),
            "kind": item.kind,
            "amount": str(item.amount),
            "original_amount": str(item.original_amount),
            "currency": item.currency,
            "receipt_currency": item.receipt_currency,
            "receipt_adjustments": item.receipt_adjustments,
            "base_currency": item.base_currency,
            "fx_rate": str(item.fx_rate),
            "fx_rate_source": getattr(item, "fx_rate_source", None),
            "fx_bank_code": getattr(item, "fx_bank_code", None),
            "fx_bank_name": getattr(item, "fx_bank_name", None),
            "fx_bank_channel": getattr(item, "fx_bank_channel", None),
            "fx_rate_kind": getattr(item, "fx_rate_kind", None),
            "fx_rate_scale": int(getattr(item, "fx_rate_scale", 1) or 1),
            "fx_rate_date": iso(getattr(item, "fx_rate_date", None)),
            "fx_quoted_at": iso(getattr(item, "fx_quoted_at", None)),
            "fx_fetched_at": iso(getattr(item, "fx_fetched_at", None)),
            "fx_rate_stale": bool(getattr(item, "fx_rate_stale", False)),
            "fx_payment_mode": getattr(item, "fx_payment_mode", "valuation") or "valuation",
            "operation_date": iso(item.operation_date),
            "category_id": item.category_id,
            "tags": item.tags,
            "note": item.note,
            "created_at": iso(item.created_at),
        }
        receipts = [
            {
                "id": int(row.id),
                "template_id": row.template_id,
                "category_id": row.category_id,
                "shop_name": row.shop_name,
                "name": row.name,
                **measurement_snapshot(row, json_safe=True),
                **receipt_code_snapshot(row),
                **variant_snapshot(row),
                "tags": row.tags,
                **pricing_snapshot(row, json_safe=True),
                "quantity": str(row.quantity),
                "unit_price": str(row.unit_price),
                "is_discounted": bool(row.is_discounted),
                "regular_unit_price": str(row.regular_unit_price) if row.regular_unit_price is not None else None,
                "discount_type": row.discount_type,
                "line_total": str(row.line_total),
                "note": row.note,
                "created_at": iso(row.created_at),
            }
            for row in receipt_items
        ]
        return {
            "version": 2,
            "operation": operation,
            "receipt_items": receipts,
            "item_price_ids": item_price_ids,
        }

    def restore_deleted_operation(self, *, user_id: int, operation_id: int) -> dict:
        if self.repo.get_by_id(user_id=user_id, operation_id=operation_id) is not None:
            raise ValueError("Operation already exists")
        event = self.activity.get_restore_event(
            user_id=user_id,
            entity_type="operation",
            entity_id=operation_id,
        )
        snapshot = dict((event.metadata_json or {})["_restore_snapshot"])
        snapshot_version = snapshot.get("version")
        if snapshot_version not in {1, 2} or not isinstance(snapshot.get("operation"), dict):
            raise ValueError("Unsupported operation restore snapshot")
        operation_data = dict(snapshot["operation"])
        if int(operation_data.get("id") or 0) != operation_id:
            raise ValueError("Operation restore snapshot does not match the requested operation")
        trade_data = snapshot.get("fx_settlement")
        operation_data["fx_payment_mode"] = "valuation"
        if snapshot_version == 1:
            operation_data["fx_rate_scale"] = display_scale(operation_data.get("currency") or "BYN")
        if isinstance(trade_data, dict):
            operation_data.update(payment_valuation(operation_data, trade_data, has_receipt=bool(snapshot.get("receipt_items"))))

        category_ids = {
            int(category_id)
            for category_id in [operation_data.get("category_id")]
            + [row.get("category_id") for row in snapshot.get("receipt_items") or []]
            if int(category_id or 0) > 0
        }
        if category_ids:
            available_category_ids = set(
                self.db.scalars(
                    select(Category.id).where(
                        Category.id.in_(category_ids),
                        (Category.user_id == user_id) | (Category.is_system.is_(True)),
                    )
                )
            )
            if category_ids != {int(item_id) for item_id in available_category_ids}:
                raise ValueError("A category used by the deleted operation no longer exists")
        template_ids = {
            int(row["template_id"])
            for row in snapshot.get("receipt_items") or []
            if int(row.get("template_id") or 0) > 0
        }
        if template_ids:
            available_template_ids = set(
                self.db.scalars(
                    select(OperationItemTemplate.id).where(
                        OperationItemTemplate.user_id == user_id,
                        OperationItemTemplate.id.in_(template_ids),
                    )
                )
            )
            if template_ids != {int(item_id) for item_id in available_template_ids}:
                raise ValueError("A receipt template used by the deleted operation no longer exists")

        payout = None
        if snapshot.get("work_payout_id"):
            payout = self.db.scalar(select(WorkPayout).where(
                WorkPayout.user_id == user_id, WorkPayout.id == snapshot["work_payout_id"],
            ).with_for_update())
            if payout and payout.operation_id:
                raise ValueError("Выплата уже записана заново. Восстановление создаст дубликат.")
        item = self.repo.restore(user_id=user_id, snapshot=operation_data)
        if payout:
            payout.operation_id = operation_id
        self.repo.reattach_work_payment_links(user_id=user_id, operation_id=operation_id)
        self.repo.sync_work_payment_link_snapshots(user_id=user_id, operation=item)
        restored_receipts = self.repo.restore_receipt_items(
            user_id=user_id,
            operation_id=operation_id,
            items=list(snapshot.get("receipt_items") or []),
        )
        self.repo.restore_item_price_links(
            operation_id=operation_id,
            price_ids=[int(item_id) for item_id in snapshot.get("item_price_ids") or []],
        )
        self.activity.mark_restored(event, entity_id=operation_id)
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="operation",
            entity_id=operation_id,
            event_type="restored",
            title="Операция восстановлена",
            metadata={
                "receipt_items": len(restored_receipts),
            },
        )
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_item_templates_cache(user_id)
        invalidate_operations_cache(user_id)
        self.db.refresh(item)
        log_background_job_event(
            "operation_service",
            "operation_restored",
            user_id=user_id,
            operation_id=operation_id,
            receipt_items=len(restored_receipts),
        )
        return self._serialize_operation(user_id=user_id, operation=item, receipt_items=restored_receipts)

    def list_item_templates(
        self,
        *,
        user_id: int,
        page: int,
        page_size: int,
        q: str | None,
        brand_id: int | None = None,
    ) -> tuple[list[dict], int]:
        return self.item_templates.list_item_templates(
            user_id=user_id,
            page=page,
            page_size=page_size,
            q=q,
            brand_id=brand_id,
        )

    def list_item_template_prices(
        self,
        *,
        user_id: int,
        template_id: int,
        limit: int = 200,
    ) -> list[dict]:
        return self.item_templates.list_item_template_prices(
            user_id=user_id,
            template_id=template_id,
            limit=limit,
        )

    def delete_item_template_price(
        self,
        *,
        user_id: int,
        template_id: int,
        price_id: int,
    ) -> dict:
        return self.item_templates.delete_item_template_price(
            user_id=user_id,
            template_id=template_id,
            price_id=price_id,
        )

    def create_item_template(
        self,
        *,
        user_id: int,
        shop_name: str | None,
        source_id: int | None,
        name: str,
        last_category_id: int | None,
        brand_id: int | None,
        latest_unit_price: Decimal | None,
        latest_price_date: date | None = None,
        product_id: int | None = None,
    ) -> dict:
        return self.item_templates.create_item_template(
            user_id=user_id,
            shop_name=shop_name,
            source_id=source_id,
            name=name,
            last_category_id=last_category_id,
            brand_id=brand_id,
            latest_unit_price=latest_unit_price,
            latest_price_date=latest_price_date,
            product_id=product_id,
        )

    def update_item_template(
        self,
        *,
        user_id: int,
        template_id: int,
        updates: dict,
    ) -> dict:
        return self.item_templates.update_item_template(
            user_id=user_id,
            template_id=template_id,
            updates=updates,
        )

    def bulk_update_item_template_brand(
        self,
        *,
        user_id: int,
        template_ids: list[int],
        brand_id: int | None,
    ) -> int:
        return self.item_templates.bulk_update_item_template_brand(
            user_id=user_id,
            template_ids=template_ids,
            brand_id=brand_id,
        )

    def delete_item_template(self, *, user_id: int, template_id: int) -> None:
        self.item_templates.delete_item_template(user_id=user_id, template_id=template_id)

    def delete_all_item_templates(self, *, user_id: int) -> int:
        return self.item_templates.delete_all_item_templates(user_id=user_id)

    def _serialize_operations(self, *, user_id: int, items: list) -> list[dict]:
        """Load receipt metadata once per result set, including mixed money-flow pages."""
        operation_ids = [int(item.id) for item in items]
        receipt_by_operation = self.repo.list_receipt_items_for_operations(
            user_id=user_id,
            operation_ids=operation_ids,
        )
        brand_meta_map = self._get_brand_meta_map(
            user_id=user_id,
            template_ids=[
                row.template_id
                for rows in receipt_by_operation.values()
                for row in rows
            ],
        )
        category_meta_map = self._get_category_meta_map(
            [item.category_id for item in items]
            + [row.category_id for rows in receipt_by_operation.values() for row in rows]
        )
        return [
            self._serialize_operation(
                user_id=user_id,
                operation=item,
                receipt_items=receipt_by_operation.get(int(item.id), []),
                brand_meta_map=brand_meta_map,
                category_meta_map=category_meta_map,
            )
            for item in items
        ]

    def _serialize_operation(
        self,
        *,
        user_id: int,
        operation,
        receipt_items: list | None = None,
        brand_meta_map: dict[int, dict] | None = None,
        category_meta_map: dict[int, dict] | None = None,
    ) -> dict:
        loaded_items = receipt_items
        if loaded_items is None:
            loaded = self.repo.list_receipt_items_for_operations(
                user_id=user_id,
                operation_ids=[int(operation.id)],
            )
            loaded_items = loaded.get(int(operation.id), [])
        if category_meta_map is None:
            category_meta_map = self._get_category_meta_map(
                [row.category_id for row in loaded_items or []] + [operation.category_id]
            )
        if brand_meta_map is None:
            brand_meta_map = self._get_brand_meta_map(
                user_id=user_id,
                template_ids=[row.template_id for row in loaded_items or []],
            )
        receipt_payload = []
        receipt_total = Decimal("0")
        for row in loaded_items or []:
            line_total = self._money(row.line_total)
            receipt_total += line_total
            category_meta = category_meta_map.get(int(row.category_id or 0), {})
            brand_meta = brand_meta_map.get(int(row.template_id or 0), {})
            receipt_payload.append(
                {
                    "id": int(row.id),
                    "template_id": row.template_id,
                    "product_id": brand_meta.get("product_id"),
                    "product_name": brand_meta.get("product_name"),
                    "product_image_id": brand_meta.get("product_image_id"),
                    "brand_id": brand_meta.get("brand_id"),
                    "brand_name": brand_meta.get("brand_name"),
                    "brand_accent_color": brand_meta.get("brand_accent_color"),
                    "brand_is_archived": bool(brand_meta.get("brand_is_archived", False)),
                    "item_image_id": brand_meta.get("item_image_id"),
                    "brand_image_id": brand_meta.get("brand_image_id"),
                    "source_id": brand_meta.get("source_id"),
                    "source_name": brand_meta.get("source_name") or row.shop_name,
                    "source_image_id": brand_meta.get("source_image_id"),
                    "category_id": row.category_id,
                    "category_name": category_meta.get("name"),
                    "category_icon": category_meta.get("icon"),
                    "category_accent_color": category_meta.get("accent_color"),
                    "shop_name": row.shop_name,
                    "name": row.name,
                    **measurement_snapshot(row),
                    **receipt_code_snapshot(row),
                    **variant_snapshot(row),
                    "tags": row.tags,
                    **pricing_snapshot(row),
                    "quantity": self._qty(row.quantity),
                    "unit_price": row.unit_price if getattr(row, "discount_mode", None) else self._money(row.unit_price),
                    "is_discounted": bool(getattr(row, "is_discounted", False)),
                    "regular_unit_price": (
                        self._money(row.regular_unit_price)
                        if getattr(row, "regular_unit_price", None) is not None
                        else None
                    ),
                    "discount_type": getattr(row, "discount_type", None),
                    "line_total": line_total,
                    "note": row.note,
                }
            )
        amount = self._money(operation.amount)
        original_amount = self._money(getattr(operation, "original_amount", operation.amount))
        currency = str(getattr(operation, "currency", "BYN") or "BYN").upper()
        base_currency = str(getattr(operation, "base_currency", "BYN") or "BYN").upper()
        fx_rate = self._rate(getattr(operation, "fx_rate", Decimal("1.000000")))
        fx_rate_scale = max(1, int(getattr(operation, "fx_rate_scale", 1) or 1))
        receipt_total_value = self._money(receipt_total) if receipt_payload else None
        receipt_amount = amount if operation.receipt_currency == base_currency else original_amount
        adjustments = getattr(operation, "receipt_adjustments", None)
        reductions = sum(Decimal(v) for v in (adjustments or {}).values())
        discrepancy = self._money(receipt_amount + reductions - receipt_total) if receipt_payload else None
        effective_operation_category_id = self._resolve_effective_operation_category_id(
            category_id=getattr(operation, "category_id", None),
            receipt_items=receipt_payload,
        )
        operation_category_meta = category_meta_map.get(int(effective_operation_category_id or 0), {})
        split = {}
        if receipt_items is None and loaded_items and operation.kind == "expense":
            split = ReceiptSplitService(self.db, user_id).editor(operation.id, loaded_items, receipt_payload)
        return {
            **split,
            "id": int(operation.id),
            "kind": operation.kind,
            "amount": amount,
            "original_amount": original_amount,
            "currency": currency,
            "base_currency": base_currency,
            "fx_rate": fx_rate,
            "fx_rate_source": getattr(operation, "fx_rate_source", None),
            "fx_bank_code": getattr(operation, "fx_bank_code", None),
            "fx_bank_name": getattr(operation, "fx_bank_name", None),
            "fx_bank_channel": getattr(operation, "fx_bank_channel", None),
            "fx_rate_kind": getattr(operation, "fx_rate_kind", None),
            "fx_rate_scale": fx_rate_scale,
            "fx_rate_display": self._rate(fx_rate * Decimal(fx_rate_scale)),
            "fx_rate_date": getattr(operation, "fx_rate_date", None),
            "fx_quoted_at": getattr(operation, "fx_quoted_at", None),
            "fx_fetched_at": getattr(operation, "fx_fetched_at", None),
            "fx_rate_stale": bool(getattr(operation, "fx_rate_stale", False)),
            "fx_payment_mode": getattr(operation, "fx_payment_mode", "valuation") or "valuation",
            "operation_date": operation.operation_date,
            "category_id": effective_operation_category_id,
            "category_name": operation_category_meta.get("name"),
            "category_icon": operation_category_meta.get("icon"),
            "category_accent_color": operation_category_meta.get("accent_color"),
            "tags": operation.tags,
            "note": operation.note,
            "has_receipt_scan": bool(getattr(operation, "has_receipt_scan", False)),
            "receipt_items": receipt_payload,
            "receipt_total": receipt_total_value,
            "receipt_adjustments": adjustments,
            "receipt_discrepancy": discrepancy,
            "receipt_currency": operation.receipt_currency,
        }

    def _normalize_currency(self, value: str | None, default: str = "BYN") -> str:
        code = str(value or default).strip().upper()
        if not _CURRENCY_RE.match(code):
            raise ValueError("Currency must be a 3-letter ISO code")
        return code

    def _rate(self, value: Decimal | None) -> Decimal:
        return Decimal(value or 0).quantize(RATE_Q)

    def _get_user_base_currency(self, user_id: int) -> str:
        prefs = self.preferences.get_or_create(user_id)
        ui_prefs = prefs.data.get("ui") if isinstance(prefs.data.get("ui"), dict) else {}
        return self._normalize_currency(ui_prefs.get("currency") or "BYN")

    def _resolve_currency_amounts(
        self,
        *,
        user_id: int,
        original_amount: Decimal,
        currency: str | None,
        fx_rate: Decimal | None,
        base_currency: str,
    ) -> tuple[str, Decimal, Decimal]:
        _ = user_id
        normalized_currency = self._normalize_currency(currency or base_currency, default=base_currency)
        normalized_original_amount = self._money(original_amount)
        if normalized_currency == base_currency:
            normalized_fx_rate = self._rate(Decimal("1"))
            return normalized_currency, normalized_fx_rate, normalized_original_amount
        normalized_fx_rate = self._rate(fx_rate)
        if normalized_fx_rate <= 0:
            raise ValueError("fx_rate must be positive for non-base currency operations")
        base_amount = self._money(Decimal(normalized_original_amount) * Decimal(normalized_fx_rate))
        return normalized_currency, normalized_fx_rate, base_amount

    def _get_category_meta_map(self, category_ids: list[int | None]) -> dict[int, dict]:
        normalized_ids = sorted({int(category_id) for category_id in category_ids if int(category_id or 0) > 0})
        if not normalized_ids:
            return {}
        stmt = (
            select(Category, CategoryGroup)
            .outerjoin(CategoryGroup, CategoryGroup.id == Category.group_id)
            .where(Category.id.in_(normalized_ids))
        )
        result: dict[int, dict] = {}
        for category, group in self.db.execute(stmt).all():
            result[int(category.id)] = {
                "name": category.name,
                "icon": category.icon or (group.icon if group else None),
                "accent_color": group.accent_color if group else None,
            }
        return result

    def _get_brand_meta_map(
        self,
        *,
        user_id: int,
        template_ids: list[int | None],
    ) -> dict[int, dict]:
        return self.item_templates.brand_repo.brand_meta_for_templates(
            user_id=user_id,
            template_ids=[int(template_id) for template_id in template_ids if template_id is not None],
        )

    def _normalize_receipt_items(self, receipt_items: list[dict]) -> tuple[list[dict], Decimal | None]:
        normalized: list[dict] = []
        receipt_total = Decimal("0")
        for item in receipt_items:
            if item.get("code_transfers") and not item.get("receipt_codes"):
                raise ValueError("Для переноса укажите код из чека")
            shop_name_raw = " ".join(str(item.get("shop_name") or "").split())
            shop_name = shop_name_raw or None
            name = " ".join(str(item.get("name") or "").split())
            if not name:
                raise ValueError("receipt item name must not be empty")
            quantity = self._qty(item.get("quantity") or Decimal("0"))
            if quantity <= 0:
                raise ValueError("receipt item quantity must be greater than 0")
            unit_price = (Decimal(str(item.get("unit_price") or "0")) if item.get("discount_mode")
                          else self._money(item.get("unit_price") or Decimal("0")))
            if not unit_price.is_finite() or unit_price <= 0:
                raise ValueError("receipt item unit_price must be greater than 0")
            is_discounted = bool(item.get("is_discounted"))
            regular_unit_price = None
            if item.get("regular_unit_price") not in (None, ""):
                regular_unit_price = self._money(item.get("regular_unit_price") or Decimal("0"))
                if regular_unit_price <= 0:
                    raise ValueError("receipt item regular_unit_price must be greater than 0")
            discount_type = str(item.get("discount_type") or "").strip() or None
            if discount_type not in (None, "promo", "coupon", "loyalty_points"):
                raise ValueError("receipt item discount_type is invalid")
            pricing = calculate_line_pricing(item, quantity=quantity, unit_price=unit_price,
                                             regular_unit_price=regular_unit_price, is_discounted=is_discounted)
            line_total = pricing["line_total"]
            note = item.get("note")
            normalized.append(
                {
                    "category_id": item.get("category_id"),
                    "category_touched": bool(item.get("category_touched")),
                    "catalog_name_touched": bool(item.get("catalog_name_touched")),
                    "catalog_measurement_touched": bool(item.get("catalog_measurement_touched")),
                    "catalog_edit_variant_id": item.get("catalog_edit_variant_id"),
                    "shop_name": shop_name,
                    "name": name,
                    "catalog_codes": item.get("catalog_codes") or [],
                    "code_transfers": item.get("code_transfers") or [],
                    "site_selection": item.get("site_selection"),
                    **normalize_measurement(item),
                    **({"tags": item["tags"]} if "tags" in item else {}),
                    "receipt_codes": item.get("receipt_codes") if "receipt_codes" in item else item.get("catalog_codes") or [],
                    **variant_snapshot(item),
                    **({"variant_id": int(item["variant_id"])} if item.get("variant_id") is not None else {}),
                    "quantity": quantity,
                    **pricing,
                    "is_discounted": is_discounted,
                    "regular_unit_price": regular_unit_price if is_discounted else None,
                    "discount_type": discount_type if is_discounted else None,
                    "line_total": line_total,
                    "note": note,
                    **(
                        {"template_id": int(item["template_id"])}
                        if item.get("template_id") is not None
                        else {}
                    ),
                    **({"product_id": int(item["product_id"])} if item.get("product_id") is not None else {}),
                    **({"source_id": int(item["source_id"])} if item.get("source_id") is not None else {}),
                    **({"brand_id": item.get("brand_id")} if "brand_id" in item else {}),
                }
            )
            receipt_total += line_total
        if not normalized:
            return normalized, None
        return normalized, self._money(receipt_total)

    @staticmethod
    def _receipt_payment(
        kind: str, receipt_total: Decimal | None, values: dict | None,
    ) -> tuple[dict[str, str] | None, Decimal | None]:
        # Keep fixed amounts in the receipt currency. Never change the catalog
        # price or synthesize a negative receipt line for a payment instrument.
        amounts = {key: Decimal(value) for key, value in (values or {}).items() if Decimal(value)}
        if not amounts:
            return None, receipt_total
        if kind != "expense" or receipt_total is None:
            raise ValueError("Скидки и сертификат доступны для расхода с позициями.")
        if any(key not in {"promo", "coupon", "loyalty_points", "certificate"}
               or value < 0 or value != value.quantize(MONEY_Q) for key, value in amounts.items()):
            raise ValueError("Проверьте суммы скидок и сертификата.")
        payable = receipt_total - sum(amounts.values())
        if payable < 0 or (not payable and not amounts.get("certificate")):
            raise ValueError("Скидки должны быть меньше суммы товаров, сертификат не может превышать остаток.")
        return {key: format(value, ".2f") for key, value in amounts.items()}, payable

    def _resolve_operation_amount(
        self, *, amount: Decimal | None, receipt_total: Decimal | None, covered: bool = False,
    ) -> Decimal:
        if covered and (amount is None or amount == 0):
            return Decimal("0.00")
        if amount is None and receipt_total is None:
            raise ValueError("amount is required when receipt_items are empty")
        if amount is None and receipt_total is not None:
            resolved_amount = self._money(receipt_total)
            if resolved_amount <= 0:
                raise ValueError("amount must be greater than 0")
            return resolved_amount
        if amount is None:
            raise ValueError("amount is required")
        resolved_amount = self._money(amount)
        if resolved_amount <= 0:
            raise ValueError("amount must be greater than 0")
        return resolved_amount

    @staticmethod
    def _validate_kind(kind: str) -> None:
        if kind not in {"income", "expense"}:
            raise ValueError("kind must be either 'income' or 'expense'")

    @staticmethod
    def _money(value) -> Decimal:
        return Decimal(value).quantize(MONEY_Q, rounding=ROUND_HALF_UP)

    @staticmethod
    def _qty(value) -> Decimal:
        return Decimal(value).quantize(QTY_Q, rounding=ROUND_HALF_UP)

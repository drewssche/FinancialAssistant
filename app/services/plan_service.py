import calendar
from datetime import date, datetime, timezone, tzinfo
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.receipt_pricing import PRICING_INPUT_FIELDS, guard_pricing_replacement, pricing_snapshot
from app.core.tags import preserve_receipt_tags
from app.core.receipt_variant import guard_receipt_code_replacement, receipt_code_snapshot, guard_variant_replacement, variant_snapshot
from app.core.measurement import MEASUREMENT_FIELDS, guard_measurement_replacement, measurement_snapshot
from app.core.cache import (
    build_plans_cache_key,
    get_json,
    get_namespace_ttl_seconds,
    invalidate_plans_cache,
    set_json,
)
from app.core.logging import log_background_job_event
from app.core.user_timezone import local_date, timezone_from_preferences
from app.db.models import WorkDayOverride, WorkProfile
from app.repositories.currency_repo import CurrencyRepository
from app.repositories.plan_repo import PlanRepository
from app.services.card_timeline import CardTimeline
from app.services.activity_service import ActivityService
from app.services.bank_currency_rate_registry import BANK_RATE_PROVIDERS, display_scale
from app.services.fx_rate_policy_service import FxRatePolicyService, FxRateResolution
from app.services.operation_service import OperationService
from app.services.plan_reminder_service import PlanReminderService
from app.services.plan_resumption import next_resumption_date
from app.services.work_calendar import PAYROLL_CALENDAR_OVERRIDE_STATUSES, next_linked_payment_date
from app.services.work_service import WorkService


class PlanService:
    ACTIVITY_FIELDS = [
        "tags",
        "kind",
        "original_amount",
        "currency",
        "fx_rate_source",
        "fx_bank_code",
        "fx_bank_channel",
        "fx_rate_kind",
        "fx_manual_rate",
        "fx_payment_mode",
        "scheduled_date",
        "category_id",
        "note",
        "status",
        "recurrence_enabled",
        "recurrence_frequency",
        "recurrence_interval",
        "recurrence_weekdays",
        "recurrence_workdays_only",
        "recurrence_month_end",
        "recurrence_end_date",
    ]
    ACTIVITY_LABELS = {
        "tags": "Теги",
        "kind": "Тип",
        "original_amount": "Сумма",
        "currency": "Валюта",
        "fx_rate_source": "Источник курса",
        "fx_bank_code": "Банк",
        "fx_bank_channel": "Канал курса",
        "fx_rate_kind": "Курс банка",
        "fx_manual_rate": "Ручной курс",
        "fx_payment_mode": "Способ оплаты",
        "scheduled_date": "Дата",
        "category_id": "Категория",
        "note": "Комментарий",
        "status": "Статус",
        "recurrence_enabled": "Повторение",
        "recurrence_frequency": "Частота",
        "recurrence_interval": "Интервал",
        "recurrence_weekdays": "Дни недели",
        "recurrence_workdays_only": "Только будни",
        "recurrence_month_end": "Последний день месяца",
        "recurrence_end_date": "Дата окончания",
    }

    def __init__(self, db: Session):
        self.db = db
        self.repo = PlanRepository(db)
        self.currency_repo = CurrencyRepository(db)
        self.operation_service = OperationService(db)
        self.reminder_service = PlanReminderService(db)
        self.activity = ActivityService(db)

    def _user_timezone(self, user_id: int) -> tzinfo:
        preference = self.repo.get_user_preferences(user_id=user_id)
        return timezone_from_preferences(preference.data if preference else None)

    def _user_today(self, user_id: int) -> date:
        return local_date(datetime.now(timezone.utc), self._user_timezone(user_id))

    def list_plans(self, *, user_id: int, q: str | None = None, kind: str | None = None) -> tuple[list[dict], int]:
        today = self._user_today(user_id)
        cache_key = build_plans_cache_key(user_id=user_id, view="list", q=q, kind=kind)
        cached = get_json(cache_key)
        if cached and cached.get("as_of") == today.isoformat():
            items = cached.get("items")
            total = cached.get("total")
            if isinstance(items, list) and isinstance(total, int):
                return items, total
        rows = self.repo.list_for_user(user_id=user_id, q=q, kind=kind)
        plan_ids = [int(row.PlanOperation.id) for row in rows]
        receipt_by_plan = self.repo.list_receipt_items_for_plans(user_id=user_id, plan_ids=plan_ids)
        reminder_jobs = self.repo.list_next_pending_jobs_for_plans(user_id=user_id, plan_ids=plan_ids)
        metadata = self._receipt_metadata(user_id, receipt_by_plan)
        rates = {}
        items = [
            self._serialize_plan_row(
                row=row,
                today=today,
                receipt_items=receipt_by_plan.get(int(row.PlanOperation.id), []),
                reminder_job=reminder_jobs.get(int(row.PlanOperation.id)),
                rates=rates,
                **metadata,
            )
            for row in rows
        ]
        set_json(
            cache_key, {"items": items, "total": len(items), "as_of": today.isoformat()},
            ttl_seconds=get_namespace_ttl_seconds("plans"),
        )
        return items, len(items)

    def _receipt_metadata(self, user_id, receipts):
        rows = [item for items in receipts.values() for item in items]
        return {
            "brand_meta_map": self.operation_service._get_brand_meta_map(
                user_id=user_id, template_ids=[item.template_id for item in rows],
            ),
            "category_meta_map": self.operation_service._get_category_meta_map([item.category_id for item in rows]),
        }

    def forecast(self, *, user_id: int, days: int = 30, today: date | None = None, include_details: bool = False) -> dict:
        """Project occurrences without advancing plans or creating operations."""
        start = today or self._user_today(user_id)
        end = date.fromordinal(start.toordinal() + days - 1)
        incoming, outgoing = Decimal("0"), Decimal("0")
        count = overdue = unpriced = 0
        profile = self.db.scalar(select(WorkProfile).where(WorkProfile.user_id == user_id))
        payroll_ids = {profile.advance_plan_id, profile.salary_plan_id} if profile else set()
        rows = [
            row for row in self.repo.list_for_user(user_id=user_id)
            if row.PlanOperation.status == "active" and row.PlanOperation.scheduled_date <= end
        ]
        receipts = self.repo.list_receipt_items_for_plans(
            user_id=user_id, plan_ids=[int(row.PlanOperation.id) for row in rows],
        ) if include_details else {}
        metadata = self._receipt_metadata(user_id, receipts) if include_details else {}
        rates = {}
        occurrences, overdue_items = [], []
        for row in rows:
            item = row.PlanOperation
            overdue += int(item.scheduled_date < start)
            if not include_details and item.scheduled_date < start and not item.recurrence_enabled:
                continue
            if include_details:
                payload = self._serialize_plan_row(
                    row=row, today=start, receipt_items=receipts.get(int(item.id), []), rates=rates, **metadata,
                )
                amount = payload["current_base_amount"]
                current_rate = payload["current_rate"]
                if item.scheduled_date < start:
                    overdue_items.append(payload)
            else:
                _, current_rate, amount = self._current_plan_amounts(item, rates)
            missing_rate = current_rate is None
            cursor = item.scheduled_date
            for _ in range(10000):
                if cursor > end or (item.recurrence_end_date and cursor > item.recurrence_end_date):
                    break
                if cursor >= start:
                    if include_details:
                        occurrences.append({**payload, "scheduled_date": cursor})
                    count += 1
                    unpriced += int(missing_rate)
                    if item.kind == "income":
                        incoming += amount
                    else:
                        outgoing += amount
                if not item.recurrence_enabled:
                    break
                projected = SimpleNamespace(id=item.id, user_id=user_id, scheduled_date=cursor)
                payroll_date = self._advance_linked_payroll_date(projected) if item.id in payroll_ids else None
                next_date = payroll_date or self._advance_recurrence(
                    scheduled_date=cursor, frequency=item.recurrence_frequency,
                    interval=max(1, item.recurrence_interval or 1),
                    weekdays=self._parse_weekdays(item.recurrence_weekdays),
                    workdays_only=item.recurrence_workdays_only, month_end=item.recurrence_month_end)
                if next_date <= cursor:
                    raise ValueError("Recurrence must advance")
                cursor = next_date
            else:
                raise ValueError("Plan recurrence exceeds forecast range")
        result = dict(date_from=start, date_to=end, income_total=incoming, expense_total=outgoing,
                      occurrences_count=count, overdue_count=overdue, unpriced_count=unpriced)
        if include_details:
            result.update(occurrences=sorted(occurrences, key=lambda item: item["scheduled_date"]),
                          overdue_items=sorted(overdue_items, key=lambda item: item["scheduled_date"]))
        return result

    def get_plan(self, *, user_id: int, plan_id: int) -> dict:
        row = self.repo.get_by_id(user_id=user_id, plan_id=plan_id)
        if not row:
            raise LookupError("Plan not found")
        receipt_by_plan = self.repo.list_receipt_items_for_plans(user_id=user_id, plan_ids=[plan_id])
        reminder_job = self.repo.list_next_pending_jobs_for_plans(user_id=user_id, plan_ids=[plan_id]).get(plan_id)
        return self._serialize_plan_row(
            row=row, today=self._user_today(user_id), receipt_items=receipt_by_plan.get(plan_id, []), reminder_job=reminder_job,
        )

    def list_history(self, *, user_id: int, q: str | None = None, kind: str | None = None) -> tuple[list[dict], int]:
        cache_key = build_plans_cache_key(user_id=user_id, view="history", q=q, kind=kind)
        cached = get_json(cache_key)
        if cached:
            items = cached.get("items")
            total = cached.get("total")
            if isinstance(items, list) and isinstance(total, int):
                return items, total
        rows = self.repo.list_history_for_user(user_id=user_id, q=q, kind=kind)
        items = [self._serialize_event_row(row) for row in rows]
        set_json(cache_key, {"items": items, "total": len(items)}, ttl_seconds=get_namespace_ttl_seconds("plans"))
        return items, len(items)

    def create_plan(
        self,
        *,
        user_id: int,
        kind: str,
        amount: Decimal | None,
        currency: str = "BYN",
        fx_rate_source: str = "nbrb",
        fx_bank_code: str | None = None,
        fx_bank_channel: str | None = None,
        fx_rate_kind: str | None = None,
        fx_manual_rate: Decimal | None = None,
        fx_payment_mode: str = "valuation",
        scheduled_date: date,
        category_id: int | None,
        note: str | None,
        tags: list[str] | None = None,
        receipt_items: list[dict] | None = None,
        recurrence_enabled: bool = False,
        recurrence_frequency: str | None = None,
        recurrence_interval: int = 1,
        recurrence_weekdays: list[int] | None = None,
        recurrence_workdays_only: bool = False,
        recurrence_month_end: bool = False,
        recurrence_end_date: date | None = None,
    ) -> dict:
        self.operation_service._validate_kind(kind)
        normalized_items, receipt_total = self.operation_service._normalize_receipt_items(receipt_items or [])
        resolved_amount = self.operation_service._resolve_operation_amount(amount=amount, receipt_total=receipt_total)
        base_currency = self.operation_service._get_user_base_currency(user_id)
        normalized_currency = self.operation_service._normalize_currency(currency or base_currency, default=base_currency)
        fx_policy = self._normalize_plan_fx_policy(
            currency=normalized_currency,
            base_currency=base_currency,
            fx_rate_source=fx_rate_source,
            fx_bank_code=fx_bank_code,
            fx_bank_channel=fx_bank_channel,
            fx_rate_kind=fx_rate_kind,
            fx_manual_rate=fx_manual_rate,
            fx_payment_mode=fx_payment_mode,
        )
        recurrence_frequency, recurrence_interval, recurrence_weekdays, recurrence_workdays_only, recurrence_month_end, recurrence_end_date = self._validate_recurrence(
            recurrence_enabled=recurrence_enabled,
            recurrence_frequency=recurrence_frequency,
            recurrence_interval=recurrence_interval,
            recurrence_weekdays=recurrence_weekdays,
            recurrence_workdays_only=recurrence_workdays_only,
            recurrence_month_end=recurrence_month_end,
            scheduled_date=scheduled_date,
            recurrence_end_date=recurrence_end_date,
        )
        item = self.repo.create(
            user_id=user_id,
            kind=kind,
            amount=resolved_amount,
            original_amount=resolved_amount,
            currency=normalized_currency,
            base_currency=base_currency,
            **fx_policy,
            scheduled_date=scheduled_date,
            category_id=category_id,
            note=note,
            tags=tags,
            recurrence_enabled=recurrence_enabled,
            recurrence_frequency=recurrence_frequency,
            recurrence_interval=recurrence_interval,
            recurrence_weekdays=recurrence_weekdays,
            recurrence_workdays_only=recurrence_workdays_only,
            recurrence_month_end=recurrence_month_end,
            recurrence_end_date=recurrence_end_date,
        )
        if normalized_items:
            resolved_items = self.operation_service.item_templates.sync_templates_from_receipt_items(
                user_id=user_id,
                category_id=category_id,
                normalized_items=normalized_items,
                recorded_at=scheduled_date,
            )
            self.repo.replace_receipt_items(user_id=user_id, plan_id=item.id, items=resolved_items)
            log_background_job_event(
                "plan_service",
                "plan_item_templates_synced",
                user_id=user_id,
                plan_id=int(item.id),
                receipt_items_count=len(normalized_items),
            )
        self.reminder_service.sync_plan_job(item)
        self.activity.record_created(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="plan",
            entity_id=int(item.id),
            title="План создан",
            metadata={
                **ActivityService.snapshot(item, self.ACTIVITY_FIELDS),
                "has_receipt": bool(normalized_items),
            },
        )
        log_background_job_event(
            "plan_service",
            "plan_reminder_sync_requested",
            action="create",
            user_id=user_id,
            plan_id=int(item.id),
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        self.db.commit()
        invalidate_plans_cache(user_id)
        if normalized_items:
            self.operation_service._invalidate_caches(user_id)
        log_background_job_event(
            "plan_service",
            "plan_created",
            user_id=user_id,
            plan_id=int(item.id),
            kind=item.kind,
            status=item.status,
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        return self.get_plan(user_id=user_id, plan_id=int(item.id))

    def update_plan(self, *, user_id: int, plan_id: int, updates: dict) -> dict:
        updates = dict(updates)
        resume = updates.pop("resume", False)
        row = self.repo.get_by_id_for_update(user_id=user_id, plan_id=plan_id)
        if not row:
            raise LookupError("Plan not found")
        item = row.PlanOperation
        if resume or "recurrence_enabled" in updates:
            CardTimeline(self.db, user_id).keep_one_off_origin(item)
        before_activity = ActivityService.snapshot(item, self.ACTIVITY_FIELDS)
        if "kind" in updates and updates["kind"] is not None:
            self.operation_service._validate_kind(updates["kind"])
        base_currency = self.operation_service._get_user_base_currency(user_id)
        receipt_items_input = updates.pop("receipt_items", None) if "receipt_items" in updates else None
        normalized_items = None
        receipt_total = None
        if receipt_items_input is not None:
            if any(not all(key in row for key in ("tags", "receipt_codes", "variant_snapshot", *MEASUREMENT_FIELDS, *PRICING_INPUT_FIELDS)) for row in receipt_items_input):
                existing = self.repo.list_receipt_items_for_plans(
                    user_id=user_id, plan_ids=[plan_id],
                ).get(plan_id, [])
                guard_receipt_code_replacement(receipt_items_input, existing)
                guard_variant_replacement(receipt_items_input, existing)
                preserve_receipt_tags(receipt_items_input, existing)
                guard_measurement_replacement(receipt_items_input, existing)
                guard_pricing_replacement(receipt_items_input, existing)
            normalized_items, receipt_total = self.operation_service._normalize_receipt_items(receipt_items_input)
        if "amount" in updates:
            if updates["amount"] is None:
                if receipt_items_input is None:
                    raise ValueError("amount must not be null")
                updates["amount"] = self.operation_service._resolve_operation_amount(amount=None, receipt_total=receipt_total)
            else:
                updates["amount"] = self.operation_service._money(updates["amount"])
        if "currency" in updates and updates["currency"] is not None:
            updates["currency"] = self.operation_service._normalize_currency(updates["currency"], default=base_currency)
        updates["base_currency"] = base_currency
        if "amount" in updates:
            updates["original_amount"] = updates["amount"]
        next_currency = self.operation_service._normalize_currency(
            updates.get("currency", item.currency),
            default=base_currency,
        )
        updates.update(
            self._normalize_plan_fx_policy(
                currency=next_currency,
                base_currency=base_currency,
                fx_rate_source=(
                    updates["fx_rate_source"]
                    if "fx_rate_source" in updates
                    else getattr(item, "fx_rate_source", "nbrb")
                ),
                fx_bank_code=(
                    updates["fx_bank_code"]
                    if "fx_bank_code" in updates
                    else getattr(item, "fx_bank_code", None)
                ),
                fx_bank_channel=(
                    updates["fx_bank_channel"]
                    if "fx_bank_channel" in updates
                    else getattr(item, "fx_bank_channel", None)
                ),
                fx_rate_kind=(
                    updates["fx_rate_kind"]
                    if "fx_rate_kind" in updates
                    else getattr(item, "fx_rate_kind", None)
                ),
                fx_manual_rate=(
                    updates["fx_manual_rate"]
                    if "fx_manual_rate" in updates
                    else getattr(item, "fx_manual_rate", None)
                ),
                fx_payment_mode=(
                    updates["fx_payment_mode"]
                    if "fx_payment_mode" in updates
                    else getattr(item, "fx_payment_mode", "valuation")
                ),
            )
        )
        self._normalize_recurrence_update(item, updates, resume=resume)
        self.repo.update(item, updates)
        if normalized_items is not None:
            if normalized_items:
                next_category_id = updates.get("category_id", item.category_id)
                resolved_items = self.operation_service.item_templates.sync_templates_from_receipt_items(
                    user_id=user_id,
                    category_id=next_category_id,
                    normalized_items=normalized_items,
                    recorded_at=updates.get("scheduled_date", item.scheduled_date),
                )
                self.repo.replace_receipt_items(user_id=user_id, plan_id=item.id, items=resolved_items)
                log_background_job_event(
                    "plan_service",
                    "plan_item_templates_synced",
                    user_id=user_id,
                    plan_id=int(item.id),
                    receipt_items_count=len(normalized_items),
                )
            else:
                self.repo.replace_receipt_items(user_id=user_id, plan_id=item.id, items=[])
        self.reminder_service.sync_plan_job(item)
        activity_event = self.activity.record_updated(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="plan",
            entity_id=int(item.id),
            before=before_activity,
            after=ActivityService.snapshot(item, self.ACTIVITY_FIELDS),
            labels=self.ACTIVITY_LABELS,
            title="План возобновлён" if resume else "План изменен",
            metadata={"receipt_updated": normalized_items is not None},
        )
        if activity_event is None and normalized_items is not None:
            self.activity.record(
                user_id=user_id,
                actor_user_id=user_id,
                entity_type="plan",
                entity_id=int(item.id),
                event_type="updated",
                title="План возобновлён" if resume else "План изменен",
                metadata={"receipt_updated": True},
            )
        log_background_job_event(
            "plan_service",
            "plan_reminder_sync_requested",
            action="update",
            user_id=user_id,
            plan_id=int(item.id),
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        self.db.commit()
        invalidate_plans_cache(user_id)
        if normalized_items is not None:
            self.operation_service._invalidate_caches(user_id)
        log_background_job_event(
            "plan_service",
            "plan_updated",
            user_id=user_id,
            plan_id=int(item.id),
            kind=item.kind,
            status=item.status,
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        return self.get_plan(user_id=user_id, plan_id=plan_id)

    def preview_resumption(self, *, user_id: int, plan_id: int, updates: dict) -> dict:
        row = self.repo.get_by_id(user_id=user_id, plan_id=plan_id)
        if not row:
            raise LookupError("Plan not found")
        updates = {**updates, "recurrence_enabled": True}
        self._normalize_recurrence_update(row.PlanOperation, updates, resume=True)
        return {"scheduled_date": updates["scheduled_date"]}

    def _normalize_recurrence_update(self, item, updates: dict, *, resume: bool = False) -> None:
        next_scheduled_date = updates.get("scheduled_date") or item.scheduled_date
        next_recurrence_enabled = updates.get("recurrence_enabled", item.recurrence_enabled)
        next_recurrence_frequency = updates["recurrence_frequency"] if "recurrence_frequency" in updates else item.recurrence_frequency
        next_recurrence_interval = updates.get("recurrence_interval", item.recurrence_interval)
        next_recurrence_weekdays = updates["recurrence_weekdays"] if "recurrence_weekdays" in updates else self._parse_weekdays(item.recurrence_weekdays)
        next_recurrence_workdays_only = updates.get("recurrence_workdays_only", bool(item.recurrence_workdays_only))
        next_recurrence_month_end = updates.get("recurrence_month_end", bool(item.recurrence_month_end))
        next_recurrence_end_date = updates["recurrence_end_date"] if "recurrence_end_date" in updates else item.recurrence_end_date
        (
            updates["recurrence_frequency"],
            updates["recurrence_interval"],
            updates["recurrence_weekdays"],
            updates["recurrence_workdays_only"],
            updates["recurrence_month_end"],
            updates["recurrence_end_date"],
        ) = self._validate_recurrence(
            recurrence_enabled=next_recurrence_enabled,
            recurrence_frequency=next_recurrence_frequency,
            recurrence_interval=next_recurrence_interval,
            recurrence_weekdays=next_recurrence_weekdays,
            recurrence_workdays_only=next_recurrence_workdays_only,
            recurrence_month_end=next_recurrence_month_end,
            scheduled_date=next_scheduled_date,
            recurrence_end_date=None if resume else next_recurrence_end_date,
        )
        updates["recurrence_enabled"] = bool(next_recurrence_enabled)
        if resume:
            if not next_recurrence_enabled:
                raise ValueError("Для возобновления включите повторение плана.")

            linked_payroll = self.db.scalar(
                select(WorkProfile.id).where(
                    WorkProfile.user_id == item.user_id,
                    or_(WorkProfile.advance_plan_id == item.id, WorkProfile.salary_plan_id == item.id),
                )
            ) if not updates.get("scheduled_date") else None

            def advance(scheduled_date):
                payroll_item = SimpleNamespace(id=item.id, user_id=item.user_id, scheduled_date=scheduled_date)
                payroll_date = self._advance_linked_payroll_date(payroll_item) if linked_payroll else None
                return payroll_date or self._advance_recurrence(
                    scheduled_date=scheduled_date,
                    frequency=updates["recurrence_frequency"],
                    interval=updates["recurrence_interval"],
                    weekdays=self._parse_weekdays(updates["recurrence_weekdays"]),
                    workdays_only=updates["recurrence_workdays_only"],
                    month_end=updates["recurrence_month_end"],
                )

            updates["scheduled_date"] = next_resumption_date(
                plan=item, requested_date=updates.get("scheduled_date"),
                end_date=next_recurrence_end_date, today=date.today(), advance=advance,
                month_end=updates["recurrence_month_end"],
            )
            updates["recurrence_end_date"] = next_recurrence_end_date
            updates["status"] = "active"

    def delete_plan(self, *, user_id: int, plan_id: int) -> None:
        row = self.repo.get_by_id_for_update(user_id=user_id, plan_id=plan_id)
        if not row:
            raise LookupError("Plan not found")
        CardTimeline(self.db, user_id).keep_one_off_origin(row.PlanOperation)
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="plan",
            entity_id=int(row.PlanOperation.id),
            event_type="deleted",
            title="План удален",
            metadata=ActivityService.snapshot(row.PlanOperation, self.ACTIVITY_FIELDS),
        )
        self.repo.cancel_pending_reminder_jobs(
            user_id=user_id,
            plan_id=plan_id,
            canceled_at=datetime.now(timezone.utc),
        )
        self.repo.delete(row.PlanOperation)
        self.db.commit()
        invalidate_plans_cache(user_id)
        log_background_job_event(
            "plan_service",
            "plan_deleted",
            user_id=user_id,
            plan_id=plan_id,
        )

    def confirm_plan(self, *, user_id: int, plan_id: int) -> dict:
        try:
            return self._confirm_plan_transaction(user_id=user_id, plan_id=plan_id)
        except Exception:
            self.db.rollback()
            raise

    def _confirm_plan_transaction(self, *, user_id: int, plan_id: int) -> dict:
        confirmed_at = datetime.now(timezone.utc)
        row = self.repo.get_by_id_for_update(user_id=user_id, plan_id=plan_id)
        if not row:
            raise LookupError("Plan not found")
        item = row.PlanOperation
        category_name = row.Category.name if row.Category else self.repo.get_category_name(category_id=item.category_id)
        if item.status in {"confirmed", "skipped"}:
            raise ValueError("Plan is already completed")
        user_timezone = self._user_timezone(user_id)
        effective_date = local_date(confirmed_at, user_timezone)
        if (
            item.recurrence_enabled
            and item.last_confirmed_at is not None
            and local_date(item.last_confirmed_at, user_timezone) >= effective_date
        ):
            raise ValueError("This recurring plan occurrence is already confirmed today")
        receipt_map = self.repo.list_receipt_items_for_plans(user_id=user_id, plan_ids=[plan_id])
        receipt_items = receipt_map.get(plan_id, [])
        original_amount = self._get_plan_original_amount(item)
        resolution = self._resolve_plan_current_resolution(item=item, as_of=effective_date)
        if resolution is None:  # pragma: no cover - strict resolver either returns or raises
            raise ValueError("Unable to resolve plan FX rate")
        payment_mode = FxRatePolicyService(self.db).normalize_payment_mode(
            getattr(item, "fx_payment_mode", "valuation")
        )
        operation = self.operation_service.create_operation(
            user_id=user_id,
            kind=item.kind,
            amount=original_amount,
            currency=getattr(item, "currency", "BYN"),
            fx_rate=resolution.rate,
            fx_rate_source=resolution.source,
            fx_bank_code=resolution.bank_code,
            fx_bank_channel=resolution.bank_channel,
            fx_rate_kind=resolution.rate_kind,
            fx_payment_mode=payment_mode,
            fx_policy_snapshot=resolution.operation_snapshot(payment_mode=payment_mode),
            operation_date=effective_date,
            category_id=item.category_id,
            note=item.note,
            tags=item.tags,
            receipt_items=[
                {
                    "template_id": row_item.template_id,
                    "category_id": row_item.category_id,
                    "shop_name": row_item.shop_name,
                    "name": row_item.name,
                    **measurement_snapshot(row_item),
                    **receipt_code_snapshot(row_item),
                    **variant_snapshot(row_item),
                    "tags": row_item.tags,
                    **pricing_snapshot(row_item),
                    "quantity": row_item.quantity,
                    "unit_price": row_item.unit_price,
                    "is_discounted": bool(getattr(row_item, "is_discounted", False)),
                    "regular_unit_price": getattr(row_item, "regular_unit_price", None),
                    "discount_type": getattr(row_item, "discount_type", None),
                    "note": row_item.note,
                }
                for row_item in receipt_items
            ],
            commit=False,
        )
        item.confirmed_operation_id = int(operation["id"])
        item.confirm_count = int(item.confirm_count or 0) + 1
        item.last_confirmed_at = confirmed_at
        item.last_skipped_at = None
        self.repo.create_event(
            user_id=user_id,
            plan_id=int(item.id),
            operation_id=int(operation["id"]),
            event_type="confirmed",
            kind=item.kind,
            amount=operation["amount"],
            original_amount=operation["original_amount"],
            currency=operation["currency"],
            base_currency=operation["base_currency"],
            fx_rate=operation["fx_rate"],
            fx_rate_source=operation.get("fx_rate_source"),
            fx_bank_code=operation.get("fx_bank_code"),
            fx_bank_name=operation.get("fx_bank_name"),
            fx_bank_channel=operation.get("fx_bank_channel"),
            fx_rate_kind=operation.get("fx_rate_kind"),
            fx_rate_scale=operation.get("fx_rate_scale"),
            fx_rate_date=operation.get("fx_rate_date"),
            fx_quoted_at=operation.get("fx_quoted_at"),
            fx_fetched_at=operation.get("fx_fetched_at"),
            fx_rate_stale=operation.get("fx_rate_stale"),
            fx_payment_mode=operation.get("fx_payment_mode"),
            effective_date=effective_date,
            note=item.note,
            tags=item.tags,
            category_name=category_name,
        )
        WorkService(self.db).link_confirmed_plan_payment(
            user_id=user_id,
            plan=item,
            operation_id=int(operation["id"]),
        )
        changes = self._finish_occurrence(item, "confirmed")
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="plan",
            entity_id=int(item.id),
            event_type="confirmed",
            title="План подтвержден",
            changes=changes,
            metadata={
                "operation_id": int(operation["id"]),
                "_one_off": not item.recurrence_enabled,
                "currency": operation["currency"],
                "amount": str(operation["original_amount"]),
                "effective_date": effective_date.isoformat(),
                "category_name": category_name,
            },
        )
        self.reminder_service.sync_plan_job(item)
        log_background_job_event(
            "plan_service",
            "plan_reminder_sync_requested",
            action="confirm",
            user_id=user_id,
            plan_id=int(item.id),
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        self.db.commit()
        invalidate_plans_cache(user_id)
        self.operation_service._invalidate_caches(user_id)
        log_background_job_event(
            "plan_service",
            "plan_completed",
            user_id=user_id,
            plan_id=int(item.id),
            event_type="confirmed",
            status=item.status,
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        return {
            "plan": self.get_plan(user_id=user_id, plan_id=plan_id),
            "operation": operation,
        }

    def _finish_occurrence(self, item, outcome):
        fields = ["scheduled_date", "status"]
        before = ActivityService.snapshot(item, fields)
        if item.recurrence_enabled:
            next_date = self._advance_linked_payroll_date(item) or self._advance_recurrence(
                scheduled_date=item.scheduled_date,
                frequency=item.recurrence_frequency,
                interval=item.recurrence_interval,
                weekdays=self._parse_weekdays(item.recurrence_weekdays),
                workdays_only=bool(item.recurrence_workdays_only),
                month_end=bool(item.recurrence_month_end),
            )
            if item.recurrence_end_date and next_date > item.recurrence_end_date:
                item.status = outcome
            else:
                item.scheduled_date = next_date
                item.status = "active"
        else:
            item.status = outcome
        return ActivityService.build_changes(before, ActivityService.snapshot(item, fields), self.ACTIVITY_LABELS)

    def skip_plan(self, *, user_id: int, plan_id: int) -> dict:
        row = self.repo.get_by_id_for_update(user_id=user_id, plan_id=plan_id)
        if not row:
            raise LookupError("Plan not found")
        item = row.PlanOperation
        category_name = row.Category.name if row.Category else self.repo.get_category_name(category_id=item.category_id)
        effective_date = item.scheduled_date
        if item.status in {"confirmed", "skipped"}:
            raise ValueError("Plan is already completed")
        item.skip_count = int(item.skip_count or 0) + 1
        item.last_skipped_at = datetime.now(timezone.utc)
        skipped_resolution = self._resolve_plan_current_resolution(item=item, strict=False)
        skipped_original_amount = self._get_plan_original_amount(item)
        skipped_base_amount = (
            self.operation_service._money(skipped_original_amount * skipped_resolution.rate)
            if skipped_resolution
            else (
                skipped_original_amount
                if str(item.currency).upper() == str(item.base_currency).upper()
                else Decimal("0.00")
            )
        )
        self.repo.create_event(
            user_id=user_id,
            plan_id=int(item.id),
            operation_id=None,
            event_type="skipped",
            kind=item.kind,
            amount=skipped_base_amount,
            original_amount=skipped_original_amount,
            currency=str(getattr(item, "currency", "BYN") or "BYN").upper(),
            base_currency=str(getattr(item, "base_currency", "BYN") or "BYN").upper(),
            fx_rate=skipped_resolution.rate if skipped_resolution else None,
            fx_rate_source=getattr(item, "fx_rate_source", "nbrb"),
            fx_bank_code=getattr(item, "fx_bank_code", None),
            fx_bank_name=(
                skipped_resolution.bank_name
                if skipped_resolution
                else BANK_RATE_PROVIDERS.get(getattr(item, "fx_bank_code", None) or "", {}).get("name")
            ),
            fx_bank_channel=getattr(item, "fx_bank_channel", None),
            fx_rate_kind=getattr(item, "fx_rate_kind", None),
            fx_rate_scale=skipped_resolution.scale if skipped_resolution else display_scale(item.currency),
            fx_rate_date=skipped_resolution.rate_date if skipped_resolution else None,
            fx_quoted_at=skipped_resolution.quoted_at if skipped_resolution else None,
            fx_fetched_at=skipped_resolution.fetched_at if skipped_resolution else None,
            fx_rate_stale=skipped_resolution.stale if skipped_resolution else None,
            fx_payment_mode=getattr(item, "fx_payment_mode", "valuation"),
            effective_date=effective_date,
            note=item.note,
            tags=item.tags,
            category_name=category_name,
        )
        changes = self._finish_occurrence(item, "skipped")
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="plan",
            entity_id=int(item.id),
            event_type="skipped",
            title="План пропущен",
            changes=changes,
            metadata={
                "amount": str(skipped_original_amount),
                "currency": item.currency,
                "effective_date": effective_date.isoformat(),
                "category_name": category_name,
            },
        )
        self.reminder_service.sync_plan_job(item)
        log_background_job_event(
            "plan_service",
            "plan_reminder_sync_requested",
            action="skip",
            user_id=user_id,
            plan_id=int(item.id),
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        self.db.commit()
        invalidate_plans_cache(user_id)
        log_background_job_event(
            "plan_service",
            "plan_completed",
            user_id=user_id,
            plan_id=int(item.id),
            event_type="skipped",
            status=item.status,
            recurrence_enabled=bool(item.recurrence_enabled),
        )
        return self.get_plan(user_id=user_id, plan_id=plan_id)

    def _serialize_plan_row(
        self,
        *,
        row,
        today: date,
        receipt_items: list,
        reminder_job=None,
        brand_meta_map: dict[int, dict] | None = None,
        category_meta_map: dict[int, dict] | None = None,
        rates: dict | None = None,
    ) -> dict:
        item = row.PlanOperation
        category = row.Category
        group = row[2]
        if category_meta_map is None:
            category_meta_map = self.operation_service._get_category_meta_map([receipt_item.category_id for receipt_item in receipt_items or []])
        if brand_meta_map is None:
            brand_meta_map = self.operation_service._get_brand_meta_map(
                user_id=int(item.user_id),
                template_ids=[receipt_item.template_id for receipt_item in receipt_items or []],
            )
        receipt_payload = []
        receipt_total = Decimal("0")
        for receipt_item in receipt_items or []:
            line_total = self.operation_service._money(receipt_item.line_total)
            receipt_total += line_total
            category_meta = category_meta_map.get(int(receipt_item.category_id or 0), {})
            brand_meta = brand_meta_map.get(int(receipt_item.template_id or 0), {})
            receipt_payload.append(
                {
                    "id": int(receipt_item.id),
                    "template_id": receipt_item.template_id,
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
                    "source_name": brand_meta.get("source_name") or receipt_item.shop_name,
                    "source_image_id": brand_meta.get("source_image_id"),
                    "category_id": receipt_item.category_id,
                    "category_name": category_meta.get("name"),
                    "category_icon": category_meta.get("icon"),
                    "category_accent_color": category_meta.get("accent_color"),
                    "shop_name": receipt_item.shop_name,
                    "name": receipt_item.name,
                    **measurement_snapshot(receipt_item),
                    **receipt_code_snapshot(receipt_item),
                    **variant_snapshot(receipt_item),
                    "tags": receipt_item.tags,
                    **pricing_snapshot(receipt_item),
                    "quantity": self.operation_service._qty(receipt_item.quantity),
                    "unit_price": receipt_item.unit_price if getattr(receipt_item, "discount_mode", None) else self.operation_service._money(receipt_item.unit_price),
                    "is_discounted": bool(getattr(receipt_item, "is_discounted", False)),
                    "regular_unit_price": (
                        self.operation_service._money(receipt_item.regular_unit_price)
                        if getattr(receipt_item, "regular_unit_price", None) is not None
                        else None
                    ),
                    "discount_type": getattr(receipt_item, "discount_type", None),
                    "line_total": line_total,
                    "note": receipt_item.note,
                }
            )
        currency = str(getattr(item, "currency", "BYN") or "BYN").upper()
        base_currency = str(getattr(item, "base_currency", "BYN") or "BYN").upper()
        original_amount = self._get_plan_original_amount(item)
        resolution, current_rate, current_base_amount = self._current_plan_amounts(item, rates)
        return {
            "id": int(item.id),
            "kind": item.kind,
            "amount": self.operation_service._money(item.amount),
            "original_amount": original_amount,
            "currency": currency,
            "base_currency": base_currency,
            "fx_rate_source": getattr(item, "fx_rate_source", "nbrb") or "nbrb",
            "fx_bank_code": getattr(item, "fx_bank_code", None),
            "fx_bank_name": (
                resolution.bank_name
                if resolution
                else (
                    BANK_RATE_PROVIDERS.get(getattr(item, "fx_bank_code", None) or "", {}).get("name")
                    if getattr(item, "fx_bank_code", None)
                    else None
                )
            ),
            "fx_bank_channel": getattr(item, "fx_bank_channel", None),
            "fx_rate_kind": getattr(item, "fx_rate_kind", None),
            "fx_manual_rate": (
                self.operation_service._rate(item.fx_manual_rate)
                if getattr(item, "fx_manual_rate", None) is not None
                else None
            ),
            "fx_payment_mode": getattr(item, "fx_payment_mode", "valuation") or "valuation",
            "current_rate": current_rate,
            "current_rate_scale": resolution.scale if resolution else display_scale(currency),
            "current_rate_display": resolution.display_rate if resolution else None,
            "current_rate_date": resolution.rate_date if resolution else None,
            "current_rate_quoted_at": resolution.quoted_at if resolution else None,
            "current_rate_fetched_at": resolution.fetched_at if resolution else None,
            "current_rate_stale": bool(resolution.stale) if resolution else False,
            "current_base_amount": current_base_amount,
            "scheduled_date": item.scheduled_date,
            "due_date": item.scheduled_date,
            "category_id": item.category_id,
            "category_name": category.name if category else None,
            "category_icon": (category.icon if category and category.icon else (group.icon if group else None)),
            "category_accent_color": group.accent_color if group else None,
            "tags": item.tags,
            "note": item.note,
            "receipt_items": receipt_payload,
            "receipt_total": self.operation_service._money(receipt_total) if receipt_payload else None,
            "recurrence_enabled": bool(item.recurrence_enabled),
            "recurrence_frequency": item.recurrence_frequency,
            "recurrence_interval": int(item.recurrence_interval or 1),
            "recurrence_weekdays": self._parse_weekdays(item.recurrence_weekdays),
            "recurrence_workdays_only": bool(item.recurrence_workdays_only),
            "recurrence_month_end": bool(item.recurrence_month_end),
            "recurrence_end_date": item.recurrence_end_date,
            "recurrence_label": self._recurrence_label(
                enabled=bool(item.recurrence_enabled),
                frequency=item.recurrence_frequency,
                interval=int(item.recurrence_interval or 1),
                weekdays=self._parse_weekdays(item.recurrence_weekdays),
                workdays_only=bool(item.recurrence_workdays_only),
                month_end=bool(item.recurrence_month_end),
            ),
            "status": self._display_status(item, today),
            "progress_anchor_at": self._progress_anchor_at(item),
            "next_reminder_at": reminder_job.scheduled_for if reminder_job else None,
            "confirmed_operation_id": item.confirmed_operation_id,
            "confirm_count": int(item.confirm_count or 0),
            "skip_count": int(item.skip_count or 0),
            "last_confirmed_at": item.last_confirmed_at,
            "last_skipped_at": item.last_skipped_at,
            "created_at": item.created_at,
        }

    def _current_plan_amounts(self, item, rates: dict | None):
        # A single list/forecast uses one quotation per distinct user and FX policy.
        currency = str(getattr(item, "currency", "BYN") or "BYN").upper()
        base = str(getattr(item, "base_currency", "BYN") or "BYN").upper()
        key = (item.user_id, currency, base, item.fx_rate_source, item.fx_bank_code,
               item.fx_bank_channel, item.fx_rate_kind, item.fx_manual_rate)
        if rates is not None and key in rates:
            resolution = rates[key]
        else:
            resolution = self._resolve_plan_current_resolution(item=item, strict=False)
            if rates is not None:
                rates[key] = resolution
        rate = resolution.rate if resolution else (Decimal("1.000000") if currency == base else None)
        amount = self._resolve_live_plan_base_amount(
            amount=self._get_plan_original_amount(item), currency=currency, base_currency=base, current_rate=rate,
        )
        return resolution, rate, amount

    def _get_plan_original_amount(self, item) -> Decimal:
        original_amount = self.operation_service._money(getattr(item, "original_amount", None) or 0)
        base_amount = self.operation_service._money(getattr(item, "amount", None) or 0)
        if original_amount <= 0 and base_amount > 0:
            return base_amount
        return original_amount

    def _normalize_plan_fx_policy(
        self,
        *,
        currency: str,
        base_currency: str,
        fx_rate_source: str | None,
        fx_bank_code: str | None,
        fx_bank_channel: str | None,
        fx_rate_kind: str | None,
        fx_manual_rate: Decimal | None,
        fx_payment_mode: str | None,
    ) -> dict:
        policy = FxRatePolicyService(self.db)
        source = policy.normalize_source(fx_rate_source, default="nbrb")
        if source is None:  # defensive; default above always resolves it
            source = "nbrb"
        payment_mode = policy.normalize_payment_mode(fx_payment_mode)
        if currency == base_currency:
            return {
                "fx_rate_source": "nbrb",
                "fx_bank_code": None,
                "fx_bank_channel": None,
                "fx_rate_kind": None,
                "fx_manual_rate": None,
                "fx_payment_mode": "valuation",
            }
        if source == "bank":
            bank_code = policy.normalize_bank_code(fx_bank_code)
            if bank_code is None:
                raise ValueError("fx_bank_code is required for bank rate source")
            channel = policy.normalize_bank_channel(bank_code=bank_code, value=fx_bank_channel)
            rate_kind = policy.normalize_rate_kind(fx_rate_kind)
            if rate_kind is None:
                raise ValueError("fx_rate_kind is required for bank rate source")
            return {
                "fx_rate_source": source,
                "fx_bank_code": bank_code,
                "fx_bank_channel": channel,
                "fx_rate_kind": rate_kind,
                "fx_manual_rate": None,
                "fx_payment_mode": payment_mode,
            }
        if source == "manual":
            manual_rate = self.operation_service._rate(fx_manual_rate)
            if manual_rate <= 0:
                raise ValueError("fx_manual_rate is required for manual rate source")
            return {
                "fx_rate_source": source,
                "fx_bank_code": None,
                "fx_bank_channel": None,
                "fx_rate_kind": None,
                "fx_manual_rate": manual_rate,
                "fx_payment_mode": payment_mode,
            }
        return {
            "fx_rate_source": "nbrb",
            "fx_bank_code": None,
            "fx_bank_channel": None,
            "fx_rate_kind": None,
            "fx_manual_rate": None,
            "fx_payment_mode": payment_mode,
        }

    def _resolve_live_plan_base_amount(
        self,
        *,
        amount: Decimal,
        currency: str,
        base_currency: str,
        current_rate: Decimal | None,
    ) -> Decimal:
        if currency == base_currency:
            return self.operation_service._money(amount)
        if current_rate is None or Decimal(current_rate) <= 0:
            return self.operation_service._money(0)
        return self.operation_service._money(Decimal(amount) * Decimal(current_rate))

    def _resolve_plan_current_resolution(
        self,
        *,
        item,
        strict: bool = True,
        as_of: date | None = None,
    ) -> FxRateResolution | None:
        currency = str(getattr(item, "currency", "BYN") or "BYN").upper()
        base_currency = str(getattr(item, "base_currency", "BYN") or "BYN").upper()
        try:
            return FxRatePolicyService(self.db).resolve(
                user_id=int(item.user_id),
                currency=currency,
                base_currency=base_currency,
                source=getattr(item, "fx_rate_source", "nbrb") or "nbrb",
                bank_code=getattr(item, "fx_bank_code", None),
                bank_channel=getattr(item, "fx_bank_channel", None),
                rate_kind=getattr(item, "fx_rate_kind", None),
                manual_rate=getattr(item, "fx_manual_rate", None),
                as_of=as_of,
            )
        except ValueError:
            if strict:
                raise
            return None

    def _resolve_plan_current_rate(self, *, item) -> Decimal | None:
        resolution = self._resolve_plan_current_resolution(item=item, strict=True)
        return resolution.rate if resolution else None

    def _display_status(self, item, today: date) -> str:
        if item.status in {"confirmed", "skipped"}:
            return item.status
        if item.scheduled_date < today:
            return "overdue"
        if item.scheduled_date == today:
            return "due"
        return "upcoming"

    def _serialize_event_row(self, item) -> dict:
        fx_rate = (
            self.operation_service._rate(item.fx_rate)
            if getattr(item, "fx_rate", None) is not None
            else None
        )
        fx_rate_scale = int(item.fx_rate_scale) if getattr(item, "fx_rate_scale", None) else None
        return {
            "id": int(item.id),
            "plan_id": int(item.plan_id),
            "operation_id": int(item.operation_id) if item.operation_id else None,
            "event_type": item.event_type,
            "kind": item.kind,
            "amount": self.operation_service._money(item.amount),
            "original_amount": (
                self.operation_service._money(item.original_amount)
                if getattr(item, "original_amount", None) is not None
                else None
            ),
            "currency": getattr(item, "currency", None),
            "base_currency": getattr(item, "base_currency", None),
            "fx_rate": fx_rate,
            "fx_rate_source": getattr(item, "fx_rate_source", None),
            "fx_bank_code": getattr(item, "fx_bank_code", None),
            "fx_bank_name": getattr(item, "fx_bank_name", None),
            "fx_bank_channel": getattr(item, "fx_bank_channel", None),
            "fx_rate_kind": getattr(item, "fx_rate_kind", None),
            "fx_rate_scale": fx_rate_scale,
            "fx_rate_display": (
                self.operation_service._rate(fx_rate * Decimal(fx_rate_scale))
                if fx_rate is not None and fx_rate_scale is not None
                else None
            ),
            "fx_rate_date": getattr(item, "fx_rate_date", None),
            "fx_quoted_at": getattr(item, "fx_quoted_at", None),
            "fx_fetched_at": getattr(item, "fx_fetched_at", None),
            "fx_rate_stale": getattr(item, "fx_rate_stale", None),
            "fx_payment_mode": getattr(item, "fx_payment_mode", None),
            "effective_date": item.effective_date,
            "tags": item.tags,
            "note": item.note,
            "category_name": item.category_name,
            "created_at": item.created_at,
        }

    @staticmethod
    def _progress_anchor_at(item) -> datetime | None:
        if bool(item.recurrence_enabled):
            anchors = [value for value in (item.last_confirmed_at, item.last_skipped_at, item.created_at) if value]
            return max(anchors) if anchors else None
        return item.created_at

    def _validate_recurrence(
        self,
        *,
        recurrence_enabled: bool,
        recurrence_frequency: str | None,
        recurrence_interval: int,
        recurrence_weekdays: list[int] | None,
        recurrence_workdays_only: bool,
        recurrence_month_end: bool,
        scheduled_date: date,
        recurrence_end_date: date | None,
    ) -> tuple[str | None, int, str | None, bool, bool, date | None]:
        if not recurrence_enabled:
            return None, 1, None, False, False, None
        if recurrence_frequency not in {"daily", "weekly", "monthly", "yearly"}:
            raise ValueError("recurrence_frequency must be one of daily, weekly, monthly, yearly")
        if recurrence_interval < 1:
            raise ValueError("recurrence_interval must be greater than 0")
        if recurrence_end_date and recurrence_end_date < scheduled_date:
            raise ValueError("recurrence_end_date must be greater than or equal to scheduled_date")
        normalized_weekdays = None
        if recurrence_frequency == "weekly":
            normalized_weekdays = self._normalize_weekdays(recurrence_weekdays, scheduled_date=scheduled_date)
        normalized_workdays_only = bool(recurrence_workdays_only) if recurrence_frequency == "daily" else False
        normalized_month_end = bool(recurrence_month_end) if recurrence_frequency == "monthly" else False
        return recurrence_frequency, int(recurrence_interval), normalized_weekdays, normalized_workdays_only, normalized_month_end, recurrence_end_date

    def _recurrence_label(
        self,
        *,
        enabled: bool,
        frequency: str | None,
        interval: int,
        weekdays: list[int] | None = None,
        workdays_only: bool = False,
        month_end: bool = False,
    ) -> str:
        if not enabled:
            return "Разовый"
        labels = {
            "daily": "Ежедневно",
            "weekly": "Еженедельно",
            "monthly": "Ежемесячно",
            "yearly": "Ежегодно",
        }
        base = labels.get(frequency or "", "Регулярно")
        if frequency == "daily" and workdays_only:
            base = "По будням"
        if frequency == "weekly" and weekdays:
            base = f"{base}: {', '.join(ActivityService.WEEKDAY_LABELS[idx] for idx in weekdays if 0 <= idx <= 6)}"
        if frequency == "monthly" and month_end:
            base = f"{base}: в последний день месяца"
        if interval <= 1:
            return base
        return f"{base}, шаг {interval}"

    def _advance_recurrence(
        self,
        *,
        scheduled_date: date,
        frequency: str | None,
        interval: int,
        weekdays: list[int] | None = None,
        workdays_only: bool = False,
        month_end: bool = False,
    ) -> date:
        if frequency == "daily":
            if workdays_only:
                return self._advance_daily_workdays_only(scheduled_date=scheduled_date, interval=interval)
            return date.fromordinal(scheduled_date.toordinal() + interval)
        if frequency == "weekly":
            if weekdays:
                return self._advance_weekly_by_weekdays(scheduled_date=scheduled_date, interval=interval, weekdays=weekdays)
            return date.fromordinal(scheduled_date.toordinal() + 7 * interval)
        if frequency == "monthly":
            month_index = (scheduled_date.month - 1) + interval
            year = scheduled_date.year + (month_index // 12)
            month = (month_index % 12) + 1
            last_day = calendar.monthrange(year, month)[1]
            target_day = last_day if month_end else min(scheduled_date.day, last_day)
            return date(year, month, target_day)
        if frequency == "yearly":
            year = scheduled_date.year + interval
            last_day = calendar.monthrange(year, scheduled_date.month)[1]
            return date(year, scheduled_date.month, min(scheduled_date.day, last_day))
        raise ValueError("Unsupported recurrence_frequency")

    def _advance_daily_workdays_only(self, *, scheduled_date: date, interval: int) -> date:
        remaining = max(1, int(interval))
        current = scheduled_date
        while remaining > 0:
            current = date.fromordinal(current.toordinal() + 1)
            if current.weekday() >= 5:
                continue
            remaining -= 1
        return current

    def _advance_linked_payroll_date(self, item) -> date | None:
        profile = self.db.scalar(
            select(WorkProfile).where(
                WorkProfile.user_id == item.user_id,
                or_(WorkProfile.advance_plan_id == item.id, WorkProfile.salary_plan_id == item.id),
            )
        )
        if not profile:
            return None
        nominal_day = (
            int(profile.advance_nominal_day)
            if profile.advance_plan_id == item.id
            else int(profile.salary_nominal_day)
        )
        window_from = date.fromordinal(item.scheduled_date.toordinal() - 10)
        window_to = date.fromordinal(item.scheduled_date.toordinal() + 70)
        overrides = self.db.scalars(
            select(WorkDayOverride).where(
                WorkDayOverride.user_id == item.user_id,
                WorkDayOverride.work_date >= window_from,
                WorkDayOverride.work_date <= window_to,
            )
        )
        statuses = {
            row.work_date: row.status
            for row in overrides
            if row.status in PAYROLL_CALENDAR_OVERRIDE_STATUSES
        }
        return next_linked_payment_date(
            item.scheduled_date,
            nominal_day,
            workweek_mask=profile.workweek_mask,
            country_code=profile.country_code,
            override_statuses=statuses,
        )

    def _normalize_weekdays(self, weekdays: list[int] | None, *, scheduled_date: date) -> str:
        raw_values = weekdays if isinstance(weekdays, list) else []
        if not raw_values:
            raw_values = [scheduled_date.weekday()]
        normalized = sorted({int(value) for value in raw_values})
        if any(value < 0 or value > 6 for value in normalized):
            raise ValueError("recurrence_weekdays must contain values from 0 to 6")
        return ",".join(str(value) for value in normalized)

    def _parse_weekdays(self, value: str | None) -> list[int]:
        if not value:
            return []
        result = []
        for chunk in str(value).split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            result.append(int(chunk))
        return sorted(set(result))

    def _advance_weekly_by_weekdays(self, *, scheduled_date: date, interval: int, weekdays: list[int]) -> date:
        normalized = sorted(set(int(value) for value in weekdays))
        current_weekday = scheduled_date.weekday()
        for weekday in normalized:
            if weekday > current_weekday:
                return date.fromordinal(scheduled_date.toordinal() + (weekday - current_weekday))
        start_of_week = date.fromordinal(scheduled_date.toordinal() - current_weekday)
        next_cycle_start = date.fromordinal(start_of_week.toordinal() + (7 * interval))
        return date.fromordinal(next_cycle_start.toordinal() + normalized[0])

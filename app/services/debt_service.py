from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.cache import (
    build_debts_cache_key,
    get_json,
    get_namespace_ttl_seconds,
    invalidate_dashboard_analytics_cache,
    invalidate_dashboard_summary_cache,
    invalidate_debts_cache,
    set_json,
)
from app.core.search import matches_search, search_rank
from app.repositories.debt_repo import DebtRepository
from app.repositories.user_repo import UserRepository
from app.repositories.currency_repo import CurrencyRepository
from app.services.activity_service import ActivityService
from app.services.debt_settlement import apply_payment, merge_open_debts, settlement_quote
from app.services.debt_reminder_service import DebtReminderService
from app.services.operation_service import OperationService


class DebtService:
    ACTIVITY_FIELDS = ["counterparty_id", "direction", "principal", "currency", "start_date", "due_date", "note", "closure_reason"]
    ACTIVITY_LABELS = {
        "counterparty_id": "Контрагент",
        "direction": "Тип",
        "principal": "Сумма",
        "currency": "Валюта",
        "start_date": "Дата начала",
        "due_date": "Срок",
        "note": "Комментарий",
        "closure_reason": "Причина закрытия",
    }

    def __init__(self, db: Session):
        self.db = db
        self.repo = DebtRepository(db)
        self.user_repo = UserRepository(db)
        self.currency_repo = CurrencyRepository(db)
        self.operation_service = OperationService(db)
        self.debt_reminder_service = DebtReminderService(db)
        self.activity = ActivityService(db)

    @staticmethod
    def _normalize_counterparty_name(value: str) -> tuple[str, str]:
        raw = " ".join((value or "").strip().split())
        if not raw:
            raise ValueError("counterparty must not be empty")
        return raw, raw.casefold()

    @staticmethod
    def _validate_direction(direction: str) -> None:
        if direction not in {"lend", "borrow"}:
            raise ValueError("direction must be either 'lend' or 'borrow'")

    @staticmethod
    def _validate_positive_amount(value: Decimal, field_name: str) -> None:
        if value is None or value <= 0:
            raise ValueError(f"{field_name} must be greater than 0")

    @staticmethod
    def _matches_search_token(text: str, token: str) -> bool:
        return matches_search(text, token)

    @staticmethod
    def _debt_search_terms(debt: dict) -> list[str]:
        direction = str(debt.get("direction") or "")
        note = str(debt.get("note") or "")
        return [
            direction,
            note,
            "долг" if direction else "",
            "lend" if direction == "lend" else "",
            "borrow" if direction == "borrow" else "",
            "дал" if direction == "lend" else "",
            "взял" if direction == "borrow" else "",
        ]

    def _debt_matches_query(self, debt: dict, query_token: str) -> bool:
        return any(matches_search(term, query_token) for term in self._debt_search_terms(debt) if term)

    @staticmethod
    def _serialize_repayment(repayment) -> dict:
        extra = Decimal(getattr(repayment, "extra_amount", 0) or 0)
        return {
            "settlement": getattr(repayment, "settlement", None),
            "id": int(repayment.id),
            "debt_id": int(repayment.debt_id),
            "amount": Decimal(repayment.amount),
            "extra_amount": extra,
            "cash_amount": Decimal(repayment.amount) + extra,
            "repayment_date": repayment.repayment_date,
            "note": repayment.note,
            "created_at": repayment.created_at,
        }

    @staticmethod
    def _serialize_forgiveness(forgiveness) -> dict:
        return {
            "id": int(forgiveness.id),
            "debt_id": int(forgiveness.debt_id),
            "amount": Decimal(forgiveness.amount),
            "forgiven_date": forgiveness.forgiven_date,
            "note": forgiveness.note,
            "created_at": forgiveness.created_at,
        }

    @staticmethod
    def _serialize_issuance(issuance) -> dict:
        return {
            "receipt_operation_id": getattr(issuance, "receipt_operation_id", None),
            "receipt_parts": getattr(issuance, "receipt_parts", None),
            "id": int(issuance.id),
            "debt_id": int(issuance.debt_id),
            "amount": Decimal(issuance.amount),
            "issuance_date": issuance.issuance_date,
            "note": issuance.note,
            "created_at": issuance.created_at,
        }

    def create_debt(
        self,
        user_id: int,
        counterparty: str,
        direction: str,
        principal: Decimal,
        start_date: date,
        currency: str = "BYN",
        due_date: date | None = None,
        note: str | None = None,
        *,
        receipt_operation_id: int | None = None,
        receipt_parts: list[dict] | None = None,
        commit: bool = True,
    ):
        self._validate_direction(direction)
        self._validate_positive_amount(principal, "principal")
        if due_date and due_date < start_date:
            raise ValueError("due_date must be greater than or equal to start_date")
        base_currency = self.operation_service._get_user_base_currency(user_id)
        normalized_currency = self.operation_service._normalize_currency(currency or base_currency, default=base_currency)

        normalized_name, name_ci = self._normalize_counterparty_name(counterparty)
        cp = self.repo.get_counterparty_by_name_ci(user_id=user_id, name_ci=name_ci)
        if not cp:
            cp = self.repo.create_counterparty(user_id=user_id, name=normalized_name, name_ci=name_ci)
        # A receipt share has its own settlement history, even for an existing contact.
        merge_target = None if receipt_operation_id else self.repo.find_active_merge_candidate(
            user_id=user_id,
            counterparty_id=cp.id,
            direction=direction,
            currency=normalized_currency,
            base_currency=base_currency,
        )
        if merge_target:
            before_activity = ActivityService.snapshot(merge_target, self.ACTIVITY_FIELDS)
            updates = {
                "principal": Decimal(merge_target.principal) + Decimal(principal),
                "original_principal": Decimal(getattr(merge_target, "original_principal", merge_target.principal)) + Decimal(principal),
            }
            if start_date and start_date < merge_target.start_date:
                updates["start_date"] = start_date
            # Keep existing due date by default; if it is empty, use new one.
            if not merge_target.due_date and due_date:
                updates["due_date"] = due_date
            if note and not merge_target.note:
                updates["note"] = note
            debt = self.repo.update_debt(merge_target, updates)
            self.activity.record_updated(
                user_id=user_id,
                actor_user_id=user_id,
                entity_type="debt",
                entity_id=int(debt.id),
                before=before_activity,
                after=ActivityService.snapshot(debt, self.ACTIVITY_FIELDS),
                labels=self.ACTIVITY_LABELS,
                title="Долг увеличен",
            )
        else:
            debt = self.repo.create_debt(
                user_id=user_id,
                counterparty_id=cp.id,
                direction=direction,
                principal=principal,
                original_principal=principal,
                currency=normalized_currency,
                base_currency=base_currency,
                start_date=start_date,
                due_date=due_date,
                note=note,
            )
            self.activity.record_created(
                user_id=user_id,
                actor_user_id=user_id,
                entity_type="debt",
                entity_id=int(debt.id),
                title="Долг создан",
                metadata={
                    **ActivityService.snapshot(debt, self.ACTIVITY_FIELDS),
                    "counterparty": cp.name,
                },
            )
        issuance = self.repo.create_issuance(
            debt_id=debt.id,
            amount=principal,
            issuance_date=start_date,
            note=note,
        )
        issuance.receipt_operation_id = receipt_operation_id
        issuance.receipt_parts = receipt_parts
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="debt",
            entity_id=int(debt.id),
            event_type="issued",
            title=f"Доля чека №{receipt_operation_id}" if receipt_operation_id else "Сумма долга выдана",
            metadata={"amount": str(principal), "currency": debt.currency, "date": start_date.isoformat(), "note": note},
        )
        if not commit:
            self.db.flush()
            return debt, cp
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_debts_cache(user_id)
        self.db.refresh(debt)
        self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=int(debt.id))
        return debt, cp

    def _current_totals(self, *, debt_id: int) -> tuple[Decimal, Decimal, Decimal]:
        repaid = self.repo.repayment_total_for_debt(debt_id=debt_id)
        forgiven = self.repo.forgiveness_total_for_debt(debt_id=debt_id)
        return repaid, forgiven, repaid + forgiven

    def _movement_out(self, debt, movement, movement_kind: str) -> dict:
        counterparty = self.repo.get_counterparty_by_id(debt.user_id, debt.counterparty_id)
        is_inflow = (debt.direction == "lend") == (movement_kind == "repayment")
        titles = {
            ("lend", "issuance"): "Я дал в долг",
            ("borrow", "issuance"): "Я взял в долг",
            ("lend", "repayment"): "Мне вернули долг",
            ("borrow", "repayment"): "Я вернул долг",
        }
        settlement = getattr(movement, "settlement", None)
        limit = None
        extra = getattr(movement, "extra_amount", Decimal("0"))
        if movement_kind == "repayment":
            limit = Decimal(debt.principal) - self._current_totals(debt_id=debt.id)[2] + movement.amount
        return {
            "id": movement.id,
            "debt_id": debt.id,
            "movement_kind": movement_kind,
            "settlement": settlement,
            "amount": Decimal(settlement["amount"]) if settlement else movement.amount + extra,
            "extra_amount": Decimal(settlement["extra"]) if settlement else extra,
            "repayment_limit": None if settlement else limit,
            "event_date": getattr(movement, f"{movement_kind}_date"),
            "note": movement.note,
            "currency": settlement["currency"] if settlement else debt.currency,
            "title": titles[(debt.direction, movement_kind)],
            "counterparty": counterparty.name,
            "flow_direction": "inflow" if is_inflow else "outflow",
        }

    def get_movement(self, *, user_id: int, debt_id: int, movement_kind: str, movement_id: int) -> dict:
        debt, movement = self.repo.get_movement_for_user(
            user_id=user_id, debt_id=debt_id, movement_kind=movement_kind, movement_id=movement_id,
        )
        if debt is None or movement is None:
            raise LookupError("Движение долга не найдено")
        return self._movement_out(debt, movement, movement_kind)

    def update_movement(
        self, *, user_id: int, debt_id: int, movement_kind: str, movement_id: int,
        amount: Decimal, event_date: date, note: str | None,
    ) -> dict:
        self._validate_positive_amount(amount, "amount")
        debt, movement = self.repo.get_movement_for_user(
            user_id=user_id, debt_id=debt_id, movement_kind=movement_kind, movement_id=movement_id, lock=True,
        )
        if debt is None or movement is None:
            raise LookupError("Движение долга не найдено")
        date_field = f"{movement_kind}_date"
        activity_fields = ["amount", date_field, "note"]
        if movement_kind == "repayment":
            activity_fields.append("extra_amount")
        elif movement.receipt_operation_id:
            raise ValueError("Доля чека учитывается в исходной операции")
        before = ActivityService.snapshot(movement, activity_fields)
        _, _, settled = self._current_totals(debt_id=debt_id)
        principal = Decimal(debt.principal)
        if movement_kind == "repayment":
            if movement.settlement:
                if amount != Decimal(movement.settlement["amount"]):
                    raise ValueError("Сумма погашения зафиксирована по курсу платежа")
                amount = movement.cash_amount
            # Preserve how a payment was applied when only the note or date changes.
            limit = principal - settled + movement.amount
            extra_amount = movement.extra_amount if movement.cash_amount == amount else max(Decimal("0"), amount - limit)
            amount -= extra_amount
        delta = Decimal(amount) - Decimal(movement.amount)
        new_start = debt.start_date
        if movement_kind == "repayment":
            if settled + delta > principal:
                raise ValueError("Сумма превышает остаток долга с учётом остальных погашений и прощений")
            settled += delta
        else:
            principal += delta
            if principal <= 0 or principal < settled:
                raise ValueError("Сумма долга не может быть меньше уже погашенной и прощённой суммы")
            if event_date != movement.issuance_date:
                issuances = self.repo.list_issuances_for_debts([debt_id])
                dates = [event_date if item.id == movement.id else item.issuance_date for item in issuances]
                new_start = min(dates)
            if debt.due_date and new_start > debt.due_date:
                raise ValueError("Дата выдачи не может быть позже срока возврата долга")

        # Validate before changing either the movement or the debt totals.
        movement.amount = amount
        if movement_kind == "repayment":
            movement.extra_amount = extra_amount
        setattr(movement, f"{movement_kind}_date", event_date)
        movement.note = note
        if movement_kind == "issuance":
            debt.principal = principal
            debt.original_principal = Decimal(debt.original_principal) + delta
            debt.start_date = new_start
        if principal > settled:
            debt.closure_reason = None
        self.activity.record_updated(
            user_id=user_id, actor_user_id=user_id, entity_type="debt", entity_id=debt_id,
            before=before, after=ActivityService.snapshot(movement, activity_fields),
            labels={"amount": "Сумма", "extra_amount": "Сверх долга", date_field: "Дата операции", "note": "Комментарий"},
            metadata={"movement_kind": movement_kind, "movement_id": movement_id},
            title="Погашение долга изменено" if movement_kind == "repayment" else "Выдача долга изменена",
        )
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_debts_cache(user_id)
        self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=debt_id)
        return self._movement_out(debt, movement, movement_kind)

    def add_issuance(
        self,
        user_id: int,
        debt_id: int,
        amount: Decimal,
        issuance_date: date,
        note: str | None = None,
    ):
        self._validate_positive_amount(amount, "amount")
        debt = self.repo.get_debt_by_id_for_user(user_id=user_id, debt_id=debt_id, lock=True)
        if not debt:
            raise LookupError("Debt not found")
        before_activity = ActivityService.snapshot(debt, self.ACTIVITY_FIELDS)
        updated_principal = Decimal(debt.principal) + Decimal(amount)
        updated_original = Decimal(getattr(debt, "original_principal", debt.principal)) + Decimal(amount)
        updates = {
            "principal": updated_principal,
            "original_principal": updated_original,
            "closure_reason": None,
        }
        if issuance_date and debt.start_date and issuance_date < debt.start_date:
            updates["start_date"] = issuance_date
        debt = self.repo.update_debt(debt, updates)
        issuance = self.repo.create_issuance(
            debt_id=debt_id,
            amount=amount,
            issuance_date=issuance_date,
            note=note,
        )
        self.activity.record_updated(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="debt",
            entity_id=int(debt.id),
            before=before_activity,
            after=ActivityService.snapshot(debt, self.ACTIVITY_FIELDS),
            labels=self.ACTIVITY_LABELS,
            title="Долг увеличен",
        )
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="debt",
            entity_id=int(debt.id),
            event_type="issued",
            title="Сумма долга добавлена",
            metadata={"amount": str(amount), "currency": debt.currency, "date": issuance_date.isoformat(), "note": note},
        )
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_debts_cache(user_id)
        self.db.refresh(issuance)
        self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=int(debt.id))
        return issuance

    def repayment_rate(self, user_id: int, debt_id: int):
        debt = self.repo.get_debt_by_id_for_user(user_id=user_id, debt_id=debt_id)
        if not debt:
            raise LookupError("Долг не найден")
        rate = settlement_quote(self.db, debt) if debt.currency != debt.base_currency else Decimal(1)
        return {"rate": str(rate) if rate else None, "currency": debt.currency, "base_currency": debt.base_currency}

    def merge_debts(self, user_id: int, debt_id: int, other_ids: list[int], *, note=None, commit=True):
        debt = merge_open_debts(self, user_id, debt_id, other_ids, note=note)
        if commit:
            self.db.commit()
            self.operation_service._invalidate_caches(user_id)
            invalidate_debts_cache(user_id)
            self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=debt_id)
        return debt

    def add_repayment(
        self,
        user_id: int,
        debt_id: int,
        amount: Decimal,
        repayment_date: date,
        note: str | None = None,
        *,
        expected_outstanding: Decimal | None = None,
        payment_currency: str | None = None,
        payment_rate: Decimal | None = None,
        forgive_rest: bool = False,
        commit: bool = True,
    ):
        self._validate_positive_amount(amount, "amount")
        debt = self.repo.get_debt_by_id_for_user(user_id=user_id, debt_id=debt_id, lock=True)
        if not debt:
            raise LookupError("Debt not found")
        _, _, settled_total = self._current_totals(debt_id=debt_id)
        principal = Decimal(debt.principal)
        outstanding = principal - settled_total
        if outstanding <= 0:
            raise ValueError("Debt is already closed")
        if expected_outstanding is not None and expected_outstanding != outstanding:
            raise ValueError("Остаток изменился. Откройте долг заново")

        if (forgive_rest or payment_currency or payment_rate) and expected_outstanding is None:
            raise ValueError("Проверьте остаток перед погашением")
        currency = payment_currency or debt.currency
        applied_amount, extra, settlement = apply_payment(debt, outstanding, amount, currency, payment_rate)
        remaining = outstanding - applied_amount
        if forgive_rest and remaining <= 0:
            raise ValueError("Нет остатка для прощения")
        repayment = self.repo.create_repayment(
            debt_id=debt_id,
            amount=applied_amount,
            extra_amount=extra,
            repayment_date=repayment_date,
            note=note,
        )
        repayment.settlement = settlement
        extra_cash = Decimal(settlement["extra"]) if settlement else extra
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="debt",
            entity_id=int(debt.id),
            event_type="repaid",
            title=f"Погашение · сверх долга {extra_cash:.2f} {currency}".replace(".", ",") if extra_cash else "Погашение долга",
            metadata={"amount": str(amount), "currency": currency, "credited": str(applied_amount),
                      "debt_currency": debt.currency, "settlement": settlement,
                      "date": repayment_date.isoformat(), "note": note, "extra_amount": str(extra_cash)},
        )

        if applied_amount == outstanding:
            debt.closure_reason = None
        if forgive_rest:
            self.db.flush()
            reason = "Остаток после погашения"
            if settlement:
                delta = Decimal(settlement["balance_before"]) - amount
                reason += f" · {delta:.2f} {currency}".replace(".", ",")
            self.add_forgiveness(user_id, debt_id, remaining, repayment_date, note=reason, commit=False)
        if not commit:
            self.db.flush()
            return repayment
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_debts_cache(user_id)
        self.db.refresh(repayment)
        self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=int(debt.id))
        return repayment

    def add_forgiveness(
        self,
        user_id: int,
        debt_id: int,
        amount: Decimal,
        forgiven_date: date,
        note: str | None = None,
        *, commit: bool = True,
    ):
        self._validate_positive_amount(amount, "amount")
        debt = self.repo.get_debt_by_id_for_user(user_id=user_id, debt_id=debt_id, lock=True)
        if not debt:
            raise LookupError("Debt not found")
        repaid, forgiven, settled_total = self._current_totals(debt_id=debt_id)
        principal = Decimal(debt.principal)
        outstanding = principal - settled_total
        if outstanding <= 0:
            raise ValueError("Debt is already closed")
        applied_amount = amount if amount <= outstanding else outstanding
        forgiveness = self.repo.create_forgiveness(
            debt_id=debt_id,
            amount=applied_amount,
            forgiven_date=forgiven_date,
            note=note,
        )
        remaining_after = principal - (repaid + forgiven + applied_amount)
        debt.closure_reason = "forgiven" if remaining_after <= 0 else None
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="debt",
            entity_id=int(debt.id),
            event_type="forgiven",
            title="Долг прощен",
            metadata={"amount": str(applied_amount), "currency": debt.currency, "date": forgiven_date.isoformat(), "note": note},
        )
        if not commit:
            self.db.flush()
            return forgiveness
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_debts_cache(user_id)
        self.db.refresh(forgiveness)
        self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=int(debt.id))
        return forgiveness

    def get_debt_with_repayments(self, user_id: int, debt_id: int) -> dict:
        debt = self.repo.get_debt_by_id_for_user(user_id=user_id, debt_id=debt_id)
        if not debt:
            raise LookupError("Debt not found")
        repayments = self.repo.list_repayments_for_debts([debt.id])
        forgivenesses = self.repo.list_forgivenesses_for_debts([debt.id])
        issuances = self.repo.list_issuances_for_debts([debt.id])
        latest_rate_map = self.currency_repo.get_latest_rate_map(user_id=user_id)
        return self._serialize_debt_item(
            debt=debt,
            repayments=repayments,
            forgivenesses=forgivenesses,
            issuances=issuances,
            latest_rate_map=latest_rate_map,
        )

    def update_debt(self, user_id: int, debt_id: int, updates: dict):
        debt = self.repo.get_debt_by_id_for_user(user_id=user_id, debt_id=debt_id, lock=True)
        if not debt:
            raise LookupError("Debt not found")
        before_activity = ActivityService.snapshot(debt, self.ACTIVITY_FIELDS)

        if "counterparty" in updates:
            normalized_name, name_ci = self._normalize_counterparty_name(updates["counterparty"] or "")
            cp = self.repo.get_counterparty_by_name_ci(user_id=user_id, name_ci=name_ci)
            if not cp:
                cp = self.repo.create_counterparty(user_id=user_id, name=normalized_name, name_ci=name_ci)
            updates["counterparty_id"] = cp.id
            updates.pop("counterparty", None)

        direction = updates.get("direction", debt.direction)
        self._validate_direction(direction)
        if any(key in updates and updates[key] != getattr(debt, key)
               for key in ("currency", "principal", "direction", "start_date")):
            if any(row.receipt_operation_id for row in self.repo.list_issuances_for_debts([debt_id])):
                raise ValueError("Сумма, дата, тип и валюта доли привязаны к чеку")

        principal = updates.get("principal", debt.principal)
        self._validate_positive_amount(Decimal(principal), "principal")
        base_currency = self.operation_service._get_user_base_currency(user_id)
        if "currency" in updates and updates["currency"] is not None:
            updates["currency"] = self.operation_service._normalize_currency(updates["currency"], default=base_currency)
        updates["base_currency"] = base_currency
        repaid = self.repo.repayment_total_for_debt(debt_id=debt_id)
        forgiven = self.repo.forgiveness_total_for_debt(debt_id=debt_id)
        if Decimal(principal) < repaid:
            raise ValueError("principal must be greater than or equal to repaid total")
        if Decimal(principal) < (repaid + forgiven):
            raise ValueError("principal must be greater than or equal to settled total")
        if "currency" in updates and updates["currency"] != str(getattr(debt, "currency", "BYN") or "BYN").upper() and repaid > 0:
            raise ValueError("Нельзя менять валюту долга после погашений")
        if "currency" in updates and updates["currency"] != str(getattr(debt, "currency", "BYN") or "BYN").upper() and forgiven > 0:
            raise ValueError("Нельзя менять валюту долга после прощения")
        if "principal" in updates:
            updates["original_principal"] = updates["principal"]
            updates["closure_reason"] = None if Decimal(principal) > (repaid + forgiven) else getattr(debt, "closure_reason", None)

        start_date = updates.get("start_date", debt.start_date)
        due_date = updates.get("due_date", debt.due_date)
        if due_date and start_date and due_date < start_date:
            raise ValueError("due_date must be greater than or equal to start_date")

        allowed = {"counterparty_id", "direction", "principal", "original_principal", "currency", "base_currency", "closure_reason", "start_date", "due_date", "note"}
        payload = {key: value for key, value in updates.items() if key in allowed}
        if payload:
            debt = self.repo.update_debt(debt, payload)
            self.activity.record_updated(
                user_id=user_id,
                actor_user_id=user_id,
                entity_type="debt",
                entity_id=int(debt.id),
                before=before_activity,
                after=ActivityService.snapshot(debt, self.ACTIVITY_FIELDS),
                labels=self.ACTIVITY_LABELS,
                title="Долг изменен",
            )
            self.db.commit()
            invalidate_dashboard_summary_cache(user_id)
            invalidate_dashboard_analytics_cache(user_id)
            invalidate_debts_cache(user_id)
            self.db.refresh(debt)
            self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=int(debt.id))
        return debt

    def delete_debt(self, user_id: int, debt_id: int, *, commit: bool = True) -> None:
        debt = self.repo.get_debt_by_id_for_user(user_id=user_id, debt_id=debt_id, lock=True)
        if not debt:
            raise LookupError("Debt not found")
        self.activity.record(
            user_id=user_id,
            actor_user_id=user_id,
            entity_type="debt",
            entity_id=int(debt.id),
            event_type="deleted",
            title="Долг удален",
            metadata=ActivityService.snapshot(debt, self.ACTIVITY_FIELDS),
        )
        self.repo.delete_debt(debt)
        if not commit:
            return
        self.db.commit()
        invalidate_dashboard_summary_cache(user_id)
        invalidate_dashboard_analytics_cache(user_id)
        invalidate_debts_cache(user_id)
        self.debt_reminder_service.sync_debt_job(user_id=user_id, debt_id=debt_id)

    def list_cards(self, user_id: int, include_closed: bool = False, q: str | None = None) -> list[dict]:
        query_token = " ".join((q or "").strip().split()).casefold()
        cache_key = build_debts_cache_key(
            user_id=user_id,
            view="cards",
            include_closed=include_closed,
            q=query_token or None,
        )
        cached = get_json(cache_key)
        if cached is not None:
            return cached["items"]
        counterparties = self.repo.list_counterparties(user_id=user_id)
        if not counterparties:
            return []

        counterparty_ids = [item.id for item in counterparties]
        debts = self.repo.list_debts_for_counterparties(user_id=user_id, counterparty_ids=counterparty_ids)
        debt_ids = [item.id for item in debts]
        repayments = self.repo.list_repayments_for_debts(debt_ids=debt_ids)
        forgivenesses = self.repo.list_forgivenesses_for_debts(debt_ids=debt_ids)
        issuances = self.repo.list_issuances_for_debts(debt_ids=debt_ids)

        repayments_by_debt: dict[int, list] = defaultdict(list)
        for rep in repayments:
            repayments_by_debt[rep.debt_id].append(rep)
        issuances_by_debt: dict[int, list] = defaultdict(list)
        for issuance in issuances:
            issuances_by_debt[issuance.debt_id].append(issuance)
        forgivenesses_by_debt: dict[int, list] = defaultdict(list)
        for forgiveness in forgivenesses:
            forgivenesses_by_debt[forgiveness.debt_id].append(forgiveness)

        debts_by_counterparty: dict[int, list] = defaultdict(list)
        for debt in debts:
            debts_by_counterparty[debt.counterparty_id].append(debt)

        cards: list[dict] = []
        latest_rate_map = self.currency_repo.get_latest_rate_map(user_id=user_id)
        base_currency = self.operation_service._get_user_base_currency(user_id)
        for cp in counterparties:
            card_debts = debts_by_counterparty.get(cp.id, [])
            debt_items: list[dict] = []
            principal_total = Decimal("0")
            principal_lend_total = Decimal("0")
            principal_borrow_total = Decimal("0")
            repaid_total = Decimal("0")
            outstanding_total = Decimal("0")
            nearest_due_date = None

            for debt in card_debts:
                debt_repayments = repayments_by_debt.get(debt.id, [])
                debt_forgivenesses = forgivenesses_by_debt.get(debt.id, [])
                debt_issuances = issuances_by_debt.get(debt.id, [])
                serialized_repayments = [self._serialize_repayment(item) for item in debt_repayments]
                serialized_forgivenesses = [self._serialize_forgiveness(item) for item in debt_forgivenesses]
                debt_repaid = sum((Decimal(item["amount"]) for item in serialized_repayments), Decimal("0"))
                debt_forgiven = sum((Decimal(item["amount"]) for item in serialized_forgivenesses), Decimal("0"))
                debt_outstanding = Decimal(debt.principal) - debt_repaid - debt_forgiven
                debt_item = self._serialize_debt_item(
                    debt=debt,
                    repayments=debt_repayments,
                    forgivenesses=debt_forgivenesses,
                    issuances=debt_issuances,
                    latest_rate_map=latest_rate_map,
                )
                cp_match = bool(query_token and self._matches_search_token(cp.name, query_token))
                debt_match = bool(query_token and self._debt_matches_query(debt_item, query_token))
                if query_token and not (cp_match or debt_match):
                    continue

                principal_total += Decimal(debt_item["current_base_principal"])
                if debt.direction == "lend":
                    principal_lend_total += Decimal(debt_item["current_base_principal"])
                else:
                    principal_borrow_total += Decimal(debt_item["current_base_principal"])
                repaid_total += Decimal(debt_item["current_base_repaid_total"])
                outstanding_total += Decimal(debt_item["current_base_outstanding_total"])
                if debt_outstanding > 0 and debt.due_date:
                    if nearest_due_date is None or debt.due_date < nearest_due_date:
                        nearest_due_date = debt.due_date
                debt_items.append(debt_item)

            if not debt_items:
                continue

            status = "active" if outstanding_total > 0 else "closed"
            if not include_closed and status == "closed":
                continue

            cards.append(
                {
                    "counterparty_id": cp.id,
                    "counterparty": cp.name,
                    "principal_total": principal_total,
                    "principal_lend_total": principal_lend_total,
                    "principal_borrow_total": principal_borrow_total,
                    "repaid_total": repaid_total,
                    "outstanding_total": outstanding_total,
                    "base_currency": base_currency,
                    "status": status,
                    "nearest_due_date": nearest_due_date,
                    "debts": debt_items,
                }
            )

        cards.sort(
            key=lambda item: (
                min([search_rank(item["counterparty"], query_token)] + [
                    search_rank(term, query_token) for debt in item["debts"] for term in self._debt_search_terms(debt)
                ]) if query_token else 0,
                0 if item["status"] == "active" else 1,
                item["nearest_due_date"] is None,
                item["nearest_due_date"] or date.max,
                item["counterparty"].casefold(),
            )
        )
        set_json(
            cache_key,
            {"items": cards},
            ttl_seconds=get_namespace_ttl_seconds("debts"),
        )
        return cards

    def summary_active_totals_current_base(self, *, user_id: int) -> tuple[Decimal, Decimal, int]:
        cards = self.list_cards(user_id=user_id, include_closed=False, q=None)
        lend_total = Decimal("0")
        borrow_total = Decimal("0")
        active_cards = 0
        for card in cards:
            card_has_active = False
            for debt in card.get("debts", []):
                outstanding = Decimal(debt.get("current_base_outstanding_total") or 0)
                if outstanding <= 0:
                    continue
                card_has_active = True
                if debt.get("direction") == "lend":
                    lend_total += outstanding
                else:
                    borrow_total += outstanding
            if card_has_active:
                active_cards += 1
        return lend_total, borrow_total, active_cards

    def list_dashboard_preview_cards(self, *, user_id: int, limit_cards: int = 6) -> list[dict]:
        cards = self.list_cards(user_id=user_id, include_closed=False, q=None)
        return cards[:limit_cards]

    def _resolve_live_base_amount(
        self,
        *,
        amount: Decimal,
        currency: str,
        base_currency: str,
        current_rate,
    ) -> Decimal:
        if currency == base_currency:
            return self.operation_service._money(amount)
        if current_rate is None:
            return self.operation_service._money(0)
        return self.operation_service._money(Decimal(amount) * Decimal(current_rate))

    def _serialize_debt_item(self, *, debt, repayments: list, forgivenesses: list, issuances: list, latest_rate_map: dict) -> dict:
        currency = str(getattr(debt, "currency", "BYN") or "BYN").upper()
        base_currency = str(getattr(debt, "base_currency", "BYN") or "BYN").upper()
        original_principal = self.operation_service._money(getattr(debt, "original_principal", debt.principal))
        repaid_total = sum((Decimal(item.amount) for item in repayments), Decimal("0"))
        forgiven_total = sum((Decimal(item.amount) for item in forgivenesses), Decimal("0"))
        outstanding_total = Decimal(original_principal) - repaid_total - forgiven_total
        rate_row = latest_rate_map.get(currency) if currency != base_currency else None
        current_rate = Decimal(rate_row.rate) if rate_row is not None else None

        def to_base(value):
            return self._resolve_live_base_amount(
                amount=value, currency=currency, base_currency=base_currency, current_rate=current_rate,
            )

        # Converted repayments are actual cash. Do not revalue them at today's rate.
        converted = [row for row in repayments if getattr(row, "settlement", None)]
        native = repaid_total - sum(row.amount for row in converted)
        base_repaid = to_base(native) + sum(
            Decimal(row.settlement["amount"]) - Decimal(row.settlement["extra"]) for row in converted
        )
        return {
            "id": debt.id,
            "counterparty_id": debt.counterparty_id,
            "direction": debt.direction,
            "principal": original_principal,
            "original_principal": original_principal,
            "currency": currency,
            "base_currency": base_currency,
            "closure_reason": getattr(debt, "closure_reason", None),
            "current_rate": current_rate,
            "current_rate_date": rate_row.rate_date if rate_row is not None else None,
            "current_base_principal": self._resolve_live_base_amount(
                amount=original_principal,
                currency=currency,
                base_currency=base_currency,
                current_rate=current_rate,
            ),
            "repaid_total": self.operation_service._money(repaid_total),
            "current_base_repaid_total": base_repaid,
            "forgiven_total": self.operation_service._money(forgiven_total),
            "current_base_forgiven_total": self._resolve_live_base_amount(
                amount=self.operation_service._money(forgiven_total),
                currency=currency,
                base_currency=base_currency,
                current_rate=current_rate,
            ),
            "outstanding_total": self.operation_service._money(outstanding_total),
            "current_base_outstanding_total": self._resolve_live_base_amount(
                amount=self.operation_service._money(outstanding_total),
                currency=currency,
                base_currency=base_currency,
                current_rate=current_rate,
            ),
            "start_date": debt.start_date,
            "due_date": debt.due_date,
            "note": debt.note,
            "created_at": debt.created_at,
            "repayments": [
                {
                    **self._serialize_repayment(item),
                    "currency": currency,
                    "base_currency": base_currency,
                    "current_base_amount": (Decimal(item.settlement["amount"]) if getattr(item, "settlement", None)
                                            else to_base(item.cash_amount)),
                }
                for item in repayments
            ],
            "forgivenesses": [
                {
                    **self._serialize_forgiveness(item),
                    "currency": currency,
                    "base_currency": base_currency,
                    "current_base_amount": self._resolve_live_base_amount(
                        amount=Decimal(item.amount),
                        currency=currency,
                        base_currency=base_currency,
                        current_rate=current_rate,
                    ),
                }
                for item in forgivenesses
            ],
            "issuances": [
                {
                    **self._serialize_issuance(item),
                    "currency": currency,
                    "base_currency": base_currency,
                    "current_base_amount": self._resolve_live_base_amount(
                        amount=Decimal(item.amount),
                        currency=currency,
                        base_currency=base_currency,
                        current_rate=current_rate,
                    ),
                }
                for item in issuances
            ],
        }

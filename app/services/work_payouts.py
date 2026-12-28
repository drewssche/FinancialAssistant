from datetime import date
from decimal import Decimal

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.db.models import Category, Operation, User, WorkPayout
from app.repositories.work_repo import WorkRepository
from app.schemas.work import WorkPayoutPlan
from app.services.category_service import CategoryService
from app.services.operation_service import OperationService
from app.services.plan_service import PlanService


def payout_title(row: WorkPayout) -> str:
    if row.kind == "bonus":
        half = "I" if row.period.endswith("-07") else "II"
        return f"Премия по КПИ · {half} полугодие {row.period[:4]}"
    if row.vacation_start:
        return f"Отпускные · {row.vacation_start:%d.%m.%Y} – {row.vacation_end:%d.%m.%Y}"
    return "Отпускные"


class WorkPayoutService:
    """Unpriced expectations are visible separately from the numeric forecast."""

    def __init__(self, db: Session, user_id: int):
        self.db = db
        self.user_id = user_id
        self.repo = WorkRepository(db)
        self.operations = OperationService(db)

    def list(self) -> dict:
        rows = self.db.execute(
            select(WorkPayout, Operation.id, Operation.operation_date, Operation.original_amount, Operation.currency)
            .outerjoin(Operation, and_(Operation.id == WorkPayout.operation_id, Operation.user_id == self.user_id))
            .where(WorkPayout.user_id == self.user_id).order_by(WorkPayout.id.desc())
        )
        return {
            "currency": self.operations._get_user_base_currency(self.user_id),
            "items": [
                dict(id=p.id, title=payout_title(p), kind=p.kind, period=p.period, vacation_start=p.vacation_start,
                     vacation_end=p.vacation_end, scheduled_date=p.scheduled_date, operation_id=op_id,
                     received_date=received, amount=amount, currency=currency)
                for p, op_id, received, amount, currency in rows
            ],
        }

    def _lock(self, payout_id: int) -> WorkPayout:
        row = self.db.scalar(select(WorkPayout).where(
            WorkPayout.user_id == self.user_id, WorkPayout.id == payout_id,
        ).with_for_update())
        if not row:
            raise LookupError("План выплаты не найден")
        return row

    def _find_period(self, period: str) -> WorkPayout | None:
        return self.db.scalar(select(WorkPayout).where(
            WorkPayout.user_id == self.user_id, WorkPayout.period == period,
        ))

    def save(self, data: WorkPayoutPlan, payout_id: int | None = None) -> WorkPayout:
        # Serialize creation (including two simultaneous submissions of an undated plan).
        self.db.scalar(select(User.id).where(User.id == self.user_id).with_for_update())
        if payout_id is not None:
            row = self._lock(payout_id)
            if row.operation_id or row.kind != data.kind or row.period != data.period:
                raise ValueError("Изменить можно только даты ожидаемой выплаты")
        else:
            if data.period and self._find_period(data.period):
                raise ValueError("Премия за это полугодие уже добавлена")
            row = WorkPayout(user_id=self.user_id, kind=data.kind, period=data.period)
        if data.kind == "vacation":
            other = select(WorkPayout.id).where(
                WorkPayout.user_id == self.user_id, WorkPayout.kind == "vacation",
                WorkPayout.vacation_start == data.vacation_start, WorkPayout.id != row.id,
            )
            if not data.vacation_start:
                other = other.where(WorkPayout.operation_id.is_(None))
            if self.db.scalar(other):
                raise ValueError("Такие отпускные уже есть. Уточните даты в существующем плане.")
        row.vacation_start, row.vacation_end = data.vacation_start, data.vacation_end
        row.scheduled_date = data.scheduled_date
        self.db.add(row)
        self.db.flush()
        return row

    def cancel(self, payout_id: int):
        row = self._lock(payout_id)
        if row.operation_id:
            raise ValueError("Выплата уже получена")
        self.db.delete(row)

    def _income_category(self, name: str) -> Category | None:
        categories = self.db.scalars(select(Category).where(
            Category.kind == "income",
            (Category.user_id == self.user_id) | (Category.user_id.is_(None) & Category.is_system.is_(True)),
        ).order_by(Category.user_id.is_(None), Category.id))
        return next((c for c in categories if c.name.strip().casefold() == name.casefold()), None)

    def _payroll_category(self) -> Category | None:
        profile = self.repo.get_profile(user_id=self.user_id)
        if profile:
            for plan_id in (profile.salary_plan_id, profile.advance_plan_id):
                plan = self.repo.get_plan(user_id=self.user_id, plan_id=plan_id) if plan_id else None
                if plan and plan.kind == "income" and plan.category_id:
                    category = self.db.get(Category, plan.category_id)
                    if category and category.kind == "income" and (category.user_id == self.user_id or category.is_system):
                        return category
        return self._income_category("Зарплата")

    def _category_id(self, kind: str) -> int:
        if kind == "bonus":
            bonus = self._income_category("Премия")
            if bonus:
                return bonus.id
            # The user is locked by confirm. Commit the category and income together.
            payroll = self._payroll_category()
            return CategoryService(self.db).create_category(
                user_id=self.user_id, name="Премия", kind="income", icon="🏆",
                group_id=payroll.group_id if payroll and payroll.user_id == self.user_id else None,
                commit=False,
            ).id
        payroll = self._payroll_category()
        if not payroll:
            raise ValueError("Сначала укажите план зарплаты в настройках табеля")
        return payroll.id

    def confirm(self, payout_id: int, *, amount: Decimal, received_date: date) -> int:
        self.db.scalar(select(User.id).where(User.id == self.user_id).with_for_update())
        row = self._lock(payout_id)
        if row.operation_id:
            actual = self.db.get(Operation, row.operation_id)
            if actual and actual.original_amount == amount and actual.operation_date == received_date:
                return row.operation_id
            raise ValueError("Выплата уже записана. Измените её через журнал.")
        if received_date > PlanService(self.db)._user_today(self.user_id):
            raise ValueError("Дата получения не может быть в будущем")
        operation = self.operations.create_operation(
            user_id=self.user_id, kind="income", amount=amount, category_id=self._category_id(row.kind),
            operation_date=received_date, note=payout_title(row), commit=False,
        )
        row.operation_id = operation["id"]
        if row.kind == "bonus":
            year, month = map(int, row.period.split("-"))
            following = f"{year}-12" if month == 7 else f"{year+1}-07"
            if not self._find_period(following):
                self.db.add(WorkPayout(user_id=self.user_id, kind="bonus", period=following))
        self.db.flush()
        return row.operation_id

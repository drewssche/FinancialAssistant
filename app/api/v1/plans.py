from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.db.session import get_db
from app.schemas.plan import (
    PlanConfirmOut, PlanCreate, PlanEventListOut, PlanListOut, PlanOut,
    PlanResumePreview, PlanResumePreviewOut, PlanUpdate,
)
from app.services.card_timeline import CardTimeline
from app.services.receipt_code_service import ReceiptCodeConflict
from app.services.plan_service import PlanService

router = APIRouter(prefix="/plans", tags=["plans"])


def _dump_receipt_item(item) -> dict:
    data = item.model_dump()
    fields_set = getattr(item, "model_fields_set", set())
    for optional_link in ("tags", "receipt_codes", "variant_id", "variant_snapshot", "template_id", "product_id", "brand_id", "source_id", "sale_unit", "package_quantity", "package_unit", "discount_mode", "discount_value"):
        if optional_link not in fields_set:
            data.pop(optional_link, None)
    return data


@router.get("", response_model=PlanListOut)
def list_plans(
    q: str | None = Query(default=None, max_length=100),
    kind: str | None = Query(default=None, pattern="^(income|expense)$"),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = PlanService(db)
    try:
        items, total = service.list_plans(user_id=user_id, q=q, kind=kind)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    CardTimeline(db, user_id).add_counts("plan", items)
    return PlanListOut(items=items, total=total)


@router.get("/history", response_model=PlanEventListOut)
def list_plan_history(
    q: str | None = Query(default=None, max_length=100),
    kind: str | None = Query(default=None, pattern="^(income|expense)$"),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = PlanService(db)
    try:
        items, total = service.list_history(user_id=user_id, q=q, kind=kind)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PlanEventListOut(items=items, total=total)


@router.post("", response_model=PlanOut, status_code=status.HTTP_201_CREATED)
def create_plan(
    payload: PlanCreate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = PlanService(db)
    try:
        return service.create_plan(
            user_id=user_id,
            kind=payload.kind,
            amount=payload.amount,
            currency=payload.currency,
            fx_rate_source=payload.fx_rate_source,
            fx_bank_code=payload.fx_bank_code,
            fx_bank_channel=payload.fx_bank_channel,
            fx_rate_kind=payload.fx_rate_kind,
            fx_manual_rate=payload.fx_manual_rate,
            fx_payment_mode=payload.fx_payment_mode,
            scheduled_date=payload.scheduled_date,
            category_id=payload.category_id,
            note=payload.note,
            tags=payload.tags,
            receipt_items=[_dump_receipt_item(item) for item in payload.receipt_items],
            recurrence_enabled=payload.recurrence_enabled,
            recurrence_frequency=payload.recurrence_frequency,
            recurrence_interval=payload.recurrence_interval,
            recurrence_weekdays=payload.recurrence_weekdays,
            recurrence_workdays_only=payload.recurrence_workdays_only,
            recurrence_month_end=payload.recurrence_month_end,
            recurrence_end_date=payload.recurrence_end_date,
        )
    except ReceiptCodeConflict as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/forecast")
def plan_forecast(days: int = Query(default=30, ge=1, le=366),
                  user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    try:
        return PlanService(db).forecast(user_id=user_id, days=days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{plan_id}", response_model=PlanOut)
def get_plan(
    plan_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = PlanService(db)
    try:
        return service.get_plan(user_id=user_id, plan_id=plan_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.patch("/{plan_id}", response_model=PlanOut)
def update_plan(
    plan_id: int,
    payload: PlanUpdate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No fields provided for update")
    if "receipt_items" in payload.model_fields_set and payload.receipt_items is not None:
        updates["receipt_items"] = [_dump_receipt_item(item) for item in payload.receipt_items]
    service = PlanService(db)
    try:
        return service.update_plan(user_id=user_id, plan_id=plan_id, updates=updates)
    except ReceiptCodeConflict as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{plan_id}/resume-preview", response_model=PlanResumePreviewOut)
def preview_plan_resumption(
    plan_id: int,
    payload: PlanResumePreview,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    try:
        return PlanService(db).preview_resumption(user_id=user_id, plan_id=plan_id, updates=payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{plan_id}/confirm", response_model=PlanConfirmOut)
def confirm_plan(
    plan_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = PlanService(db)
    try:
        return service.confirm_plan(user_id=user_id, plan_id=plan_id)
    except ReceiptCodeConflict as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{plan_id}/skip", response_model=PlanOut)
def skip_plan(
    plan_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = PlanService(db)
    try:
        return service.skip_plan(user_id=user_id, plan_id=plan_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/{plan_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_plan(
    plan_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = PlanService(db)
    try:
        service.delete_plan(user_id=user_id, plan_id=plan_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)

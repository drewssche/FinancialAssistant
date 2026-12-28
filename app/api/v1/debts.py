from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.db.session import get_db
from app.schemas.debt import (
    DebtCardOut,
    DebtCreate,
    DebtForgivenessCreate,
    DebtForgivenessOut,
    DebtIssuanceCreate,
    DebtIssuanceOut,
    DebtMerge,
    DebtMovementOut,
    DebtMovementUpdate,
    DebtOut,
    DebtRepaymentCreate,
    DebtRepaymentOut,
    DebtUpdate,
)
from app.services.card_timeline import CardTimeline
from app.services.debt_service import DebtService
from app.services.receipt_split import ReceiptSplitService

router = APIRouter(prefix="/debts", tags=["debts"])


@router.get("/{debt_id}/movements/{movement_kind}/{movement_id}", response_model=DebtMovementOut)
def get_debt_movement(
    debt_id: int, movement_kind: Literal["issuance", "repayment"], movement_id: int,
    user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db),
):
    try:
        return DebtService(db).get_movement(
            user_id=user_id, debt_id=debt_id, movement_kind=movement_kind, movement_id=movement_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.patch("/{debt_id}/movements/{movement_kind}/{movement_id}", response_model=DebtMovementOut)
def update_debt_movement(
    debt_id: int, movement_kind: Literal["issuance", "repayment"], movement_id: int, payload: DebtMovementUpdate,
    user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db),
):
    try:
        return DebtService(db).update_movement(
            user_id=user_id, debt_id=debt_id, movement_kind=movement_kind, movement_id=movement_id,
            **payload.model_dump(),
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/contacts", response_model=list[str])
def receipt_contacts(user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return ReceiptSplitService(db, user_id).contacts()


@router.get("/cards", response_model=list[DebtCardOut])
def list_debt_cards(
    include_closed: bool = Query(default=False),
    q: str | None = Query(default=None, max_length=100),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = DebtService(db)
    try:
        cards = service.list_cards(user_id=user_id, include_closed=include_closed, q=q)
        CardTimeline(db, user_id).add_counts("debt", [debt for card in cards for debt in card["debts"]])
        return cards
    except ProgrammingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Debt schema is not ready. Run database migrations (alembic upgrade head).",
        ) from exc


@router.post("", response_model=DebtOut, status_code=status.HTTP_201_CREATED)
def create_debt(
    payload: DebtCreate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = DebtService(db)
    try:
        debt, _counterparty = service.create_debt(
            user_id=user_id,
            counterparty=payload.counterparty,
            direction=payload.direction,
            principal=payload.principal,
            currency=payload.currency,
            start_date=payload.start_date,
            due_date=payload.due_date,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    item = service.get_debt_with_repayments(user_id=user_id, debt_id=debt.id)
    return DebtOut(**item)


@router.get("/{debt_id}/repayment-rate")
def repayment_rate(debt_id: int, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    try:
        return DebtService(db).repayment_rate(user_id, debt_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{debt_id}/merge", response_model=DebtOut)
def merge_debts(debt_id: int, payload: DebtMerge, user_id: int = Depends(get_current_user_id),
                db: Session = Depends(get_db)):
    service = DebtService(db)
    try:
        service.merge_debts(user_id, debt_id, payload.other_ids)
        return service.get_debt_with_repayments(user_id, debt_id)
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise HTTPException(404 if isinstance(exc, LookupError) else 400, str(exc)) from exc


@router.post("/{debt_id}/repayments", response_model=DebtRepaymentOut, status_code=status.HTTP_201_CREATED)
def create_repayment(
    debt_id: int,
    payload: DebtRepaymentCreate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = DebtService(db)
    try:
        repayment = service.add_repayment(
            user_id=user_id,
            debt_id=debt_id,
            **payload.model_dump(),
        )
        debt = service.get_debt_with_repayments(user_id, debt_id)
        return next(row for row in debt["repayments"] if row["id"] == repayment.id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{debt_id}/issuances", response_model=DebtIssuanceOut, status_code=status.HTTP_201_CREATED)
def create_issuance(
    debt_id: int,
    payload: DebtIssuanceCreate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = DebtService(db)
    try:
        issuance = service.add_issuance(
            user_id=user_id,
            debt_id=debt_id,
            amount=payload.amount,
            issuance_date=payload.issuance_date,
            note=payload.note,
        )
        return issuance
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{debt_id}/forgivenesses", response_model=DebtForgivenessOut, status_code=status.HTTP_201_CREATED)
def create_forgiveness(
    debt_id: int,
    payload: DebtForgivenessCreate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = DebtService(db)
    try:
        forgiveness = service.add_forgiveness(
            user_id=user_id,
            debt_id=debt_id,
            amount=payload.amount,
            forgiven_date=payload.forgiven_date,
            note=payload.note,
        )
        return forgiveness
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.patch("/{debt_id}", response_model=DebtOut)
def update_debt(
    debt_id: int,
    payload: DebtUpdate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = DebtService(db)
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No fields provided for update")
    try:
        debt = service.update_debt(user_id=user_id, debt_id=debt_id, updates=updates)
        item = service.get_debt_with_repayments(user_id=user_id, debt_id=debt.id)
        return DebtOut(**item)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/{debt_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_debt(
    debt_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = DebtService(db)
    try:
        service.delete_debt(user_id=user_id, debt_id=debt_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)

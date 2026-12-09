from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.db.session import get_db
from app.schemas.activity import (
    ActivityEventListOut,
    CardKind,
    CardTimelineOut,
    TimelineNoteCreate,
    TimelineNoteEdit,
)
from app.services.card_timeline import CardTimeline, TimelineConflict
from app.services.activity_service import ActivityService

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get("", response_model=ActivityEventListOut)
def list_activity(
    entity_type: str | None = Query(default=None, max_length=40),
    entity_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    service = ActivityService(db)
    if entity_type and entity_id:
        items, total = service.list_for_entity(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            page=page,
            page_size=page_size,
        )
    else:
        items, total = service.list_recent(user_id=user_id, page=page, page_size=page_size)
    return ActivityEventListOut(items=items, total=total)


def timeline_service(user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return CardTimeline(db, user_id)


@router.get("/{kind}/{card_id}/timeline", response_model=CardTimelineOut)
def card_timeline(
    kind: CardKind,
    card_id: int,
    before: int | None = Query(None, gt=0),
    limit: int = Query(40, ge=1, le=100),
    service: CardTimeline = Depends(timeline_service),
):
    try:
        return service.timeline(kind, card_id, before, limit)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{kind}/{card_id}/notes", status_code=201)
def add_card_note(
    kind: CardKind, card_id: int, body: TimelineNoteCreate, service: CardTimeline = Depends(timeline_service)
):
    try:
        return {"id": service.add_note(kind, card_id, body)}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TimelineConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.patch("/{kind}/{card_id}/notes/{note_id}")
def edit_card_note(
    kind: CardKind,
    card_id: int,
    note_id: int,
    body: TimelineNoteEdit,
    service: CardTimeline = Depends(timeline_service),
):
    try:
        return {"id": service.edit_note(kind, card_id, note_id, body)}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TimelineConflict as exc:
        raise HTTPException(409, str(exc)) from exc

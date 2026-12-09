from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints


class ActivityChangeOut(BaseModel):
    field: str
    label: str
    old: Any | None = None
    new: Any | None = None
    old_display: str | None = None
    new_display: str | None = None


class ActivityEventOut(BaseModel):
    id: int
    user_id: int
    actor_user_id: int | None = None
    entity_type: str
    entity_id: int
    event_type: str
    title: str
    changes: list[ActivityChangeOut] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    metadata_display: list[str] = Field(default_factory=list)
    entity_label: str = ""
    entity_summary: str = ""
    entity_exists: bool = False
    available_actions: list[str] = Field(default_factory=list)
    source: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ActivityEventListOut(BaseModel):
    items: list[ActivityEventOut]
    total: int


CardKind = Literal["operation", "debt", "plan"]
NoteText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class TimelineNoteCreate(BaseModel):
    text: NoteText
    request_id: UUID


class TimelineNoteEdit(BaseModel):
    text: NoteText
    revision: int = Field(ge=0)


class NoteVersion(BaseModel):
    text: str
    at: datetime


class TimelineEntry(BaseModel):
    id: int
    entity_type: CardKind
    event_type: str
    title: str
    created_at: datetime
    text: str | None = None
    inherited: bool = False
    versions: list[NoteVersion] = Field(default_factory=list)
    edited_at: datetime | None = None
    changes: list[ActivityChangeOut] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    metadata_display: list[str] = Field(default_factory=list)


class CardTimelineOut(BaseModel):
    summary: str
    items: list[TimelineEntry]
    next_before: int | None
    note_count: int

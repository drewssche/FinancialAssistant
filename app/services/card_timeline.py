"""Card notes and financial changes share the existing per-user activity journal."""

from datetime import datetime, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.db.models import ActivityEvent, Debt, Operation, PlanOperation
from app.services.activity_service import ActivityService


CARDS = {"operation": Operation, "debt": Debt, "plan": PlanOperation}
NOTE = "note_added"


class TimelineConflict(ValueError):
    pass


class CardTimeline:
    def __init__(self, db: Session, user_id: int):
        self.db = db
        self.user_id = user_id
        self.activity = ActivityService(db)

    def card(self, kind, card_id, *, lock=False):
        model = CARDS[kind]
        query = select(model).where(model.user_id == self.user_id, model.id == card_id)
        card = self.db.scalar(query.with_for_update() if lock else query)
        if card is None:
            raise LookupError("Карточка не найдена")
        return card

    def events(self, kind, card_id):
        return and_(
            ActivityEvent.user_id == self.user_id,
            ActivityEvent.entity_type == kind,
            ActivityEvent.entity_id == card_id,
        )

    def plan_confirmations(self, operation_ids):
        # Older web and bot versions recorded the operation ID before they recorded recurrence.
        event = ActivityEvent
        op_id = event.metadata_json["operation_id"].as_integer()
        single = event.metadata_json["_one_off"].as_boolean()
        return (
            select(
                op_id.label("operation_id"),
                event.entity_id.label("plan_id"),
                event.id.label("cutoff"),
                event.created_at.label("confirmed_at"),
            )
            .outerjoin(
                PlanOperation,
                and_(PlanOperation.id == event.entity_id, PlanOperation.user_id == event.user_id),
            )
            .where(
                event.user_id == self.user_id,
                event.entity_type == "plan",
                event.event_type == "confirmed",
                op_id.in_(operation_ids),
                or_(
                    single.is_(True),
                    and_(
                        single.is_(None),
                        PlanOperation.recurrence_enabled.is_(False),
                        PlanOperation.confirmed_operation_id == op_id,
                    ),
                ),
            )
        )

    def keep_one_off_origin(self, plan):
        if plan.recurrence_enabled or not plan.confirmed_operation_id:
            return
        event = self.db.scalar(
            select(ActivityEvent)
            .where(
                self.events("plan", plan.id),
                ActivityEvent.event_type == "confirmed",
                ActivityEvent.metadata_json["operation_id"].as_integer() == plan.confirmed_operation_id,
            )
            .order_by(ActivityEvent.id.desc())
            .limit(1)
            .with_for_update()
        )
        if event and "_one_off" not in (event.metadata_json or {}):
            event.metadata_json = {**event.metadata_json, "_one_off": True}

    def add_counts(self, kind, rows, key="id"):
        ids = {row[key] for row in rows if row.get(key)}
        if not ids:
            return
        event = ActivityEvent
        counts = dict(
            self.db.execute(
                select(event.entity_id, func.count(event.id))
                .where(
                    event.user_id == self.user_id,
                    event.entity_type == kind,
                    event.event_type == NOTE,
                    event.entity_id.in_(ids),
                )
                .group_by(event.entity_id)
            ).all()
        )
        if kind == "operation":
            links = self.plan_confirmations(ids).subquery()
            for op_id, count in self.db.execute(
                select(links.c.operation_id, func.count(event.id))
                .select_from(links)
                .join(
                    event,
                    and_(
                        self.events("plan", links.c.plan_id),
                        event.event_type == NOTE,
                        event.id <= links.c.cutoff,
                    ),
                )
                .group_by(links.c.operation_id)
            ):
                counts[op_id] = counts.get(op_id, 0) + count
        for row in rows:
            row["timeline_note_count"] = counts.get(row.get(key), 0)

    def add_note(self, kind, card_id, body):
        self.card(kind, card_id, lock=True)
        request_id = str(body.request_id)
        existing = self.db.scalar(
            select(ActivityEvent).where(
                self.events(kind, card_id),
                ActivityEvent.event_type == NOTE,
                ActivityEvent.metadata_json["_request_id"].as_string() == request_id,
            )
        )
        if existing:
            data = existing.metadata_json
            original = data["_versions"][0]["text"] if data.get("_versions") else data["text"]
            if original != body.text:
                raise TimelineConflict("Этот запрос уже сохранил другую заметку")
            return existing.id
        note = self.activity.record(
            user_id=self.user_id,
            actor_user_id=self.user_id,
            entity_type=kind,
            entity_id=card_id,
            event_type=NOTE,
            title="Добавлена заметка",
            metadata={"text": body.text, "_request_id": request_id},
        )
        note_id = note.id
        self.db.commit()
        return note_id

    def edit_note(self, kind, card_id, note_id, body):
        self.card(kind, card_id, lock=True)
        note = self.db.scalar(
            select(ActivityEvent)
            .where(self.events(kind, card_id), ActivityEvent.event_type == NOTE, ActivityEvent.id == note_id)
            .with_for_update()
        )
        if note is None:
            raise LookupError("Заметка не найдена")
        data = note.metadata_json
        versions = data.get("_versions", [])
        if data["text"] == body.text and body.revision in (len(versions), len(versions) - 1):
            return note.id
        if body.revision != len(versions):
            raise TimelineConflict("Заметка уже изменена. Откройте последнюю версию перед правкой.")
        note.metadata_json = {
            **data,
            "text": body.text,
            "_edited_at": datetime.now(timezone.utc).isoformat(),
            "_versions": [
                *versions,
                {"text": data["text"], "at": data.get("_edited_at") or note.created_at.isoformat()},
            ],
        }
        self.db.commit()
        return note_id

    def original_comment(self, kind, card_id, card):
        # Historical operations did not always record the creation-time comment.
        updates = self.db.execute(
            select(ActivityEvent.changes_json, ActivityEvent.metadata_json)
            .where(self.events(kind, card_id), ActivityEvent.event_type == "updated")
            .order_by(ActivityEvent.id)
        )
        for changes, metadata in updates:
            if (metadata or {}).get("movement_kind"):
                continue
            for change in changes or []:
                if change.get("field") == "note":
                    return change.get("old")
        return card.note if card is not None else None

    @staticmethod
    def note_at_confirmation(data, cutoff):
        text = data["text"]
        versions = list(data.get("_versions", []))
        edited_at = data.get("_edited_at")
        if cutoff is not None:
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
            while versions:
                last_edit = datetime.fromisoformat(edited_at)
                if last_edit.tzinfo is None:
                    last_edit = last_edit.replace(tzinfo=timezone.utc)
                if last_edit <= cutoff:
                    break
                previous = versions.pop()
                text, edited_at = previous["text"], previous["at"]
        return text, versions, edited_at if versions else None

    def timeline(self, kind, card_id, before, limit):
        card = self.card(kind, card_id)
        scope = self.events(kind, card_id)
        link = self.db.execute(self.plan_confirmations([card_id])).first() if kind == "operation" else None
        if link:
            scope = or_(scope, and_(self.events("plan", link.plan_id), ActivityEvent.id <= link.cutoff))
        event = ActivityEvent
        query = select(event).where(scope)
        if before:
            cursor = self.db.scalar(query.where(event.id == before))
            if cursor is None:
                raise LookupError("Запись ленты не найдена")
            # Compare timestamps in the database, including legacy rows stored at whole-second precision.
            boundary = select(event.created_at).where(event.id == before).correlate(None).scalar_subquery()
            query = query.where(
                or_(event.created_at < boundary, and_(event.created_at == boundary, event.id < before))
            )
        batch = list(
            self.db.scalars(query.order_by(event.created_at.desc(), event.id.desc()).limit(limit + 1))
        )
        rows = batch[:limit]
        next_before = rows[-1].id if len(batch) > limit else None
        items = []
        for row in reversed(rows):
            data = row.metadata_json or {}
            item = self.activity._serialize(row)
            inherited = row.entity_type != kind
            entry_text, versions, edited_at = None, [], None
            if row.event_type == NOTE:
                entry_text, versions, edited_at = self.note_at_confirmation(
                    data, link.confirmed_at if inherited else None
                )
                item["metadata"].pop("text", None)
            elif row.event_type == "created":
                entry_text = (
                    data.get("note")
                    if "note" in data
                    else self.original_comment(
                        row.entity_type, row.entity_id, card if row.entity_type == kind else None
                    )
                )
            elif row.event_type == "issued" and items and items[-1]["event_type"] == "created":
                # Creating a debt also issues its principal with the same opening comment.
                if data.get("note") == items[-1]["text"]:
                    item["metadata"].pop("note", None)
            items.append(
                {
                    **item,
                    "text": entry_text,
                    "versions": versions,
                    "edited_at": edited_at,
                    "inherited": inherited,
                }
            )
        # Imports can predate the audit journal. Keep their first comment available, even after more notes arrive.
        if not next_before and not self.db.scalar(
            select(event.id).where(self.events(kind, card_id), event.event_type == "created").limit(1)
        ):
            original = self.original_comment(kind, card_id, card)
            if original:
                items.insert(
                    0,
                    {
                        "id": 0,
                        "entity_type": kind,
                        "event_type": "created",
                        "title": "Комментарий",
                        "text": original,
                        "created_at": card.created_at,
                    },
                )
        note_count = self.db.scalar(select(func.count(event.id)).where(scope, event.event_type == NOTE))
        return {
            "summary": self.activity.card_summary(card),
            "items": items,
            "next_before": next_before,
            "note_count": note_count,
        }

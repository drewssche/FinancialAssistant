from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.api.deps import get_current_user_id
from app.db.models import ActivityEvent
from app.db.session import get_db
from app.main import app
from tests.api.test_catalog_product_linkage_api import client


def create_card(client, kind, **overrides):
    payloads = {
        "operation": ("operations", {"kind": "expense", "amount": "25", "operation_date": "2026-12-09"}),
        "plan": ("plans", {"kind": "expense", "amount": "25", "scheduled_date": "2026-12-09"}),
        "debt": (
            "debts",
            {
                "direction": "lend",
                "principal": "25",
                "counterparty": "Брат",
                "start_date": "2026-12-09",
                "due_date": "2026-12-12",
            },
        ),
    }
    resource, body = payloads[kind]
    if kind in ("operation", "plan"):
        category = client.post("/api/v1/categories", json={"kind": "expense", "name": str(uuid4())}).json()
        body["category_id"] = category["id"]
    response = client.post("/api/v1/" + resource, json={**body, "note": "Первый комментарий", **overrides})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def note(client, path, text):
    response = client.post(path + "/notes", json={"text": text, "request_id": str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.parametrize(
    "kind,resource,field,value",
    [
        ("operation", "operations", "original_amount", "30"),
        ("debt", "debts", "due_date", "2026-12-18"),
        ("plan", "plans", "scheduled_date", "2026-12-20"),
    ],
)
def test_notes_share_the_card_history_and_keep_revisions(client, kind, resource, field, value):
    cid = create_card(client, kind)
    path = f"/api/v1/activity/{kind}/{cid}"
    request = {"request_id": str(uuid4()), "text": "Договорились на пятницу"}
    first = client.post(path + "/notes", json=request)
    assert first.status_code == 201, first.text
    nid = first.json()["id"]
    assert client.post(path + "/notes", json=request).json()["id"] == nid
    assert client.post(path + "/notes", json={**request, "text": "Другой текст"}).status_code == 409
    edit = {"text": "Договорились на субботу", "revision": 0}
    assert client.patch(f"{path}/notes/{nid}", json=edit).status_code == 200
    assert client.patch(f"{path}/notes/{nid}", json=edit).status_code == 200
    assert client.patch(f"{path}/notes/{nid}", json={**edit, "text": "Устаревшая правка"}).status_code == 409
    assert client.post(path + "/notes", json=request).json()["id"] == nid
    result = client.patch(
        f"/api/v1/{resource}/{cid}", json={("amount" if field == "original_amount" else field): value}
    )
    assert result.status_code == 200, result.text
    if kind == "debt":
        assert (
            client.post(
                f"/api/v1/debts/{cid}/repayments", json={"repayment_date": "2026-12-10", "amount": "5"}
            ).status_code
            == 201
        )
    timeline = client.get(path + "/timeline").json()
    assert timeline["note_count"] == 1
    items = timeline["items"]
    assert items[0]["text"] == "Первый комментарий"
    (added,) = [entry for entry in items if entry["event_type"] == "note_added"]
    assert (
        added["text"] == edit["text"]
        and added["versions"][0]["text"] == request["text"]
        and added["edited_at"]
    )
    assert any(ch["field"] == field and ch["old"] != ch["new"] for entry in items for ch in entry["changes"])
    if kind == "debt":
        (payment,) = [entry for entry in items if entry["event_type"] == "repaid"]
        assert float(payment["metadata"]["amount"]) == 5 and payment["metadata"]["currency"] == "BYN"
    listing = client.get(f"/api/v1/{resource}" + ("/cards" if kind == "debt" else "")).json()
    records = listing[0]["debts"] if kind == "debt" else listing["items"]
    assert records[0]["timeline_note_count"] == 1
    ids = []
    before = None
    while True:
        page = client.get(
            path + "/timeline", params={"limit": 2, **({"before": before} if before else {})}
        ).json()
        new_ids = [row["id"] for row in page["items"]]
        assert not set(new_ids).intersection(ids)
        ids = new_ids + ids
        before = page["next_before"]
        if not before:
            break
    assert ids == [row["id"] for row in items]
    app.dependency_overrides[get_current_user_id] = lambda: 2
    assert client.get(path + "/timeline").status_code == 404
    assert client.post(path + "/notes", json=request).status_code == 404
    assert client.patch(f"{path}/notes/{nid}", json=edit).status_code == 404


@pytest.mark.parametrize("recurring", [False, True])
def test_plan_origin_and_notes_on_confirmation(client, recurring):
    pid = create_card(
        client, "plan", recurrence_enabled=recurring, recurrence_frequency="monthly" if recurring else None
    )
    pp = f"/api/v1/activity/plan/{pid}"
    nid = note(client, pp, "Уточнили заказ")
    response = client.post(f"/api/v1/plans/{pid}/confirm")
    assert response.status_code == 200, response.text
    op_id = response.json()["operation"]["id"]
    op = f"/api/v1/activity/operation/{op_id}"
    note(client, pp, "Следующее обсуждение")
    note(client, op, "Оплачено")
    result = client.get(op + "/timeline").json()
    assert [e["text"] for e in result["items"] if e["event_type"] == "note_added"] == (
        ["Оплачено"] if recurring else ["Уточнили заказ", "Оплачено"]
    )
    assert result["note_count"] == (1 if recurring else 2)
    client.patch(
        f"{pp}/notes/{nid}", json={"revision": 0, "text": "Обновление после подтверждения"}
    ).raise_for_status()
    result = client.get(op + "/timeline").json()
    assert "Обновление после подтверждения" not in str(result["items"])
    assert "Обновление после подтверждения" in str(client.get(pp + "/timeline").json()["items"])
    if not recurring:
        inherited = next(entry for entry in result["items"] if entry["id"] == nid)
        assert inherited["inherited"] and inherited["text"] == "Уточнили заказ" and not inherited["edited_at"]
    row = next(
        i
        for i in client.get("/api/v1/operations/money-flow").json()["items"]
        if i["source_kind"] == "operation"
    )
    assert row["timeline_note_count"] == result["note_count"]
    assert (
        client.patch(f"{op}/notes/{nid}", json={"revision": 0, "text": "Другая покупка"}).status_code == 404
    )
    assert client.delete(f"/api/v1/plans/{pid}").status_code in (200, 204)
    assert client.get(op + "/timeline").json()["note_count"] == result["note_count"]


def test_plan_schedule_and_currency_in_its_timeline(client):
    pid = create_card(
        client,
        "plan",
        recurrence_enabled=True,
        recurrence_frequency="weekly",
        recurrence_weekdays=[2],
        currency="USD",
        fx_rate_source="manual",
        fx_manual_rate="3",
    )
    path = f"/api/v1/plans/{pid}"
    timeline_path = f"/api/v1/activity/plan/{pid}/timeline"
    client.patch(path, json={"recurrence_weekdays": [2, 4]}).raise_for_status()
    client.post(path + "/skip").raise_for_status()
    client.post(path + "/confirm").raise_for_status()
    events = client.get(timeline_path).json()["items"]
    (weekdays,) = [ch for item in events for ch in item["changes"] if ch["field"] == "recurrence_weekdays"]
    assert (weekdays["old_display"], weekdays["new_display"]) == ("Ср", "Ср, Пт")
    for kind in ("skipped", "confirmed"):
        (event,) = [item for item in events if item["event_type"] == kind]
        assert event["metadata"]["currency"] == "USD" and float(event["metadata"]["amount"]) == 25
        assert any(ch["field"] == "scheduled_date" and ch["new"] > ch["old"] for ch in event["changes"])


def test_imported_comment_recorded_before_history_existed(client):
    cid = create_card(client, "operation")
    dep = app.dependency_overrides[get_db]()
    db = next(dep)
    try:
        db.execute(
            delete(ActivityEvent).where(
                ActivityEvent.entity_type == "operation", ActivityEvent.entity_id == cid
            )
        )
        db.commit()
    finally:
        dep.close()
    client.patch(f"/api/v1/operations/{cid}", json={"note": "Исправленный комментарий"}).raise_for_status()
    path = f"/api/v1/activity/operation/{cid}"
    note(client, path, "Дополнение")
    items = client.get(path + "/timeline").json()["items"]
    assert items[0]["id"] == 0 and items[0]["text"] == "Первый комментарий"
    assert any(c["new"] == "Исправленный комментарий" for e in items for c in e["changes"])

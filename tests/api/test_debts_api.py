import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user_id
from app.core.cache import reset_cache_for_tests
from app.db.base import Base
from app.db.models import DebtIssuance, User
from app.db.session import get_db
from app.main import app


def _override_current_user_id() -> int:
    return 1


@pytest.fixture
def client():
    reset_cache_for_tests()
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    testing_session = sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user_id] = _override_current_user_id

    db = testing_session()
    db.add(User(id=1, display_name="Tester", status="active"))
    db.commit()
    db.close()

    test_client = TestClient(app)
    yield test_client

    reset_cache_for_tests()
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def test_debts_create_and_list_cards(client: TestClient):
    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Иван",
            "direction": "lend",
            "principal": "500.00",
            "start_date": "2026-03-05",
            "due_date": "2026-03-30",
            "note": "На ремонт",
        },
    )
    assert created.status_code == 201

    cards = client.get("/api/v1/debts/cards")
    assert cards.status_code == 200
    payload = cards.json()
    assert len(payload) == 1
    assert payload[0]["counterparty"] == "Иван"
    assert payload[0]["status"] == "active"
    assert payload[0]["outstanding_total"] == "500.00"
    assert payload[0]["debts"][0]["repayments"] == []


def test_edit_closed_debt_repayment_updates_one_movement_and_cashflow(client: TestClient):
    debt = client.post("/api/v1/debts", json={
        "counterparty": "Дима", "direction": "lend", "principal": "50.00",
        "start_date": "2026-09-03", "note": "Комментарий долга",
    }).json()
    first = client.post(f"/api/v1/debts/{debt['id']}/repayments", json={
        "amount": "28.00", "repayment_date": "2026-09-04", "note": "Первый платёж",
    }).json()
    second = client.post(f"/api/v1/debts/{debt['id']}/repayments", json={
        "amount": "22.00", "repayment_date": "2026-09-05",
    }).json()
    assert client.get("/api/v1/debts/cards").json() == []
    client.get("/api/v1/operations/money-flow")  # warm cashflow caches
    url = f"/api/v1/debts/{debt['id']}/movements/repayment/{second['id']}"
    detail = client.get(url)
    assert detail.status_code == 200
    assert detail.json()["counterparty"] == "Дима"
    assert detail.json()["amount"] == "22.00"
    edited = client.patch(url, json={"amount": "20.00", "event_date": "2026-09-06", "note": "Уточнено"})
    assert edited.status_code == 200
    card = client.get("/api/v1/debts/cards").json()[0]
    assert card["status"] == "active"
    assert card["outstanding_total"] == "2.00"
    repayments = {item["id"]: item for item in card["debts"][0]["repayments"]}
    assert len(repayments) == 2
    assert repayments[first["id"]]["amount"] == "28.00"
    assert repayments[second["id"]]["repayment_date"] == "2026-09-06"
    flows = client.get("/api/v1/operations/money-flow").json()["items"]
    row = next(item for item in flows if item["id"] == f"debt-repayment:{second['id']}")
    assert row["amount"] == "20.00"
    assert row["note"] == "Уточнено"
    assert client.get("/api/v1/operations").json()["total"] == 0
    # Clearing the movement note must not bring back the parent debt note.
    assert client.patch(url, json={"amount": "22.00", "event_date": "2026-09-05", "note": None}).status_code == 200
    row = next(item for item in client.get("/api/v1/operations/money-flow").json()["items"]
               if item["id"] == f"debt-repayment:{second['id']}")
    assert row["note"] is None
    assert client.get("/api/v1/debts/cards").json() == []


def test_edit_debt_issuance_adjusts_principal_without_creating_another_issuance(client: TestClient):
    debt = client.post("/api/v1/debts", json={
        "counterparty": "Иван", "direction": "borrow", "principal": "50.00",
        "currency": "EUR", "start_date": "2026-09-03",
    }).json()
    issuance = debt["issuances"][0]
    url = f"/api/v1/debts/{debt['id']}/movements/issuance/{issuance['id']}"
    assert client.get(url).json()["currency"] == "EUR"
    edited = client.patch(url, json={"amount": "55.00", "event_date": "2026-09-02", "note": "Уточнение"})
    assert edited.status_code == 200
    # No EUR/BYN rate is seeded in this test; inspect the native-currency values.
    updated = client.get("/api/v1/debts/cards?include_closed=true").json()[0]["debts"][0]
    assert updated["principal"] == "55.00"
    assert updated["original_principal"] == "55.00"
    assert updated["start_date"] == "2026-09-02"
    assert len(updated["issuances"]) == 1
    assert updated["issuances"][0]["id"] == issuance["id"]
    assert updated["issuances"][0]["amount"] == "55.00"


def test_edit_debt_movement_extra_payment_and_wrong_owner(client: TestClient):
    debt = client.post("/api/v1/debts", json={
        "counterparty": "Олег", "direction": "lend", "principal": "50.00", "start_date": "2026-09-01",
    }).json()
    repayment = client.post(f"/api/v1/debts/{debt['id']}/repayments", json={
        "amount": "40.00", "repayment_date": "2026-09-05",
    }).json()
    url = f"/api/v1/debts/{debt['id']}/movements/repayment/{repayment['id']}"
    assert client.patch(url, json={"amount": "51.00", "event_date": "2026-09-05"}).json()["extra_amount"] == "1.00"
    assert client.patch(url, json={"amount": "40.00", "event_date": "2026-09-05"}).status_code == 200
    issuance_url = f"/api/v1/debts/{debt['id']}/movements/issuance/{debt['issuances'][0]['id']}"
    assert client.patch(issuance_url, json={"amount": "39.00", "event_date": "2026-09-01"}).status_code == 400
    assert client.get(url).json()["amount"] == "40.00"
    assert client.get(issuance_url).json()["amount"] == "50.00"
    for invalid in ("0", "-1", "0.001", "NaN", "Infinity"):
        assert client.patch(url, json={"amount": invalid, "event_date": "2026-09-05"}).status_code == 422
    assert client.get(f"/api/v1/debts/{debt['id'] + 100}/movements/repayment/{repayment['id']}").status_code == 404
    app.dependency_overrides[get_current_user_id] = lambda: 2
    try:
        assert client.get(url).status_code == 404
        assert client.patch(url, json={"amount": "1.00", "event_date": "2026-09-05"}).status_code == 404
    finally:
        app.dependency_overrides[get_current_user_id] = _override_current_user_id


def test_debts_repayment_and_close_card(client: TestClient):
    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Мария",
            "direction": "borrow",
            "principal": "300.00",
            "start_date": "2026-02-10",
        },
    )
    assert created.status_code == 201
    debt_id = created.json()["id"]

    repaid = client.post(
        f"/api/v1/debts/{debt_id}/repayments",
        json={"amount": "300.00", "repayment_date": "2026-03-01"},
    )
    assert repaid.status_code == 201

    active_cards = client.get("/api/v1/debts/cards")
    assert active_cards.status_code == 200
    assert active_cards.json() == []

    all_cards = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert all_cards.status_code == 200
    payload = all_cards.json()
    assert len(payload) == 1
    assert payload[0]["status"] == "closed"
    assert payload[0]["outstanding_total"] == "0.00"


def test_active_card_keeps_closed_children_available_for_counterparty_history(client: TestClient):
    closed_debt = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Анна",
            "direction": "lend",
            "principal": "100.00",
            "start_date": "2026-03-01",
        },
    )
    assert closed_debt.status_code == 201
    closed_debt_id = closed_debt.json()["id"]
    repayment = client.post(
        f"/api/v1/debts/{closed_debt_id}/repayments",
        json={"amount": "100.00", "repayment_date": "2026-03-02"},
    )
    assert repayment.status_code == 201

    active_debt = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Анна",
            "direction": "lend",
            "principal": "50.00",
            "start_date": "2026-03-03",
        },
    )
    assert active_debt.status_code == 201
    active_debt_id = active_debt.json()["id"]

    cards = client.get("/api/v1/debts/cards")
    assert cards.status_code == 200
    payload = cards.json()
    assert len(payload) == 1
    assert payload[0]["status"] == "active"
    debts_by_id = {item["id"]: item for item in payload[0]["debts"]}
    assert set(debts_by_id) == {closed_debt_id, active_debt_id}
    assert debts_by_id[closed_debt_id]["outstanding_total"] == "0.00"
    assert debts_by_id[active_debt_id]["outstanding_total"] == "50.00"


def test_debts_add_issuance_increases_existing_debt(client: TestClient):
    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Мария",
            "direction": "borrow",
            "principal": "300.00",
            "start_date": "2026-02-10",
        },
    )
    assert created.status_code == 201
    debt_id = created.json()["id"]

    added = client.post(
        f"/api/v1/debts/{debt_id}/issuances",
        json={"amount": "125.50", "issuance_date": "2026-02-20", "note": "Долг вырос"},
    )
    assert added.status_code == 201
    assert added.json()["amount"] == "125.50"
    assert added.json()["issuance_date"] == "2026-02-20"

    cards = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert cards.status_code == 200
    payload = cards.json()
    debt = payload[0]["debts"][0]
    assert debt["principal"] == "425.50"
    assert debt["outstanding_total"] == "425.50"
    assert [item["amount"] for item in debt["issuances"]] == ["125.50", "300.00"]
    assert debt["issuances"][0]["note"] == "Долг вырос"


def test_debts_forgiveness_closes_debt_with_forgiven_reason(client: TestClient):
    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Ольга",
            "direction": "lend",
            "principal": "250.00",
            "start_date": "2026-03-10",
        },
    )
    assert created.status_code == 201
    debt_id = created.json()["id"]

    forgiven = client.post(
        f"/api/v1/debts/{debt_id}/forgivenesses",
        json={"amount": "250.00", "forgiven_date": "2026-03-20", "note": "Списал без возврата"},
    )
    assert forgiven.status_code == 201
    assert forgiven.json()["amount"] == "250.00"

    active_cards = client.get("/api/v1/debts/cards")
    assert active_cards.status_code == 200
    assert active_cards.json() == []

    all_cards = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert all_cards.status_code == 200
    payload = all_cards.json()
    assert payload[0]["status"] == "closed"
    debt = payload[0]["debts"][0]
    assert debt["closure_reason"] == "forgiven"
    assert debt["outstanding_total"] == "0.00"
    assert debt["forgiven_total"] == "250.00"
    assert len(debt["forgivenesses"]) == 1
    assert debt["forgivenesses"][0]["note"] == "Списал без возврата"


@pytest.mark.parametrize("direction,flow", [("lend", "inflow"), ("borrow", "outflow")])
def test_extra_cash_is_in_the_payment_and_not_a_new_loan(client: TestClient, direction, flow):
    debt = client.post("/api/v1/debts", json={
        "counterparty": "Ира", "direction": direction, "principal": "15.79", "start_date": "2026-12-12",
    }).json()
    path = f"/api/v1/debts/{debt['id']}/repayments"
    assert client.post(path, json={"amount": "3", "repayment_date": "2026-12-13"}).status_code == 201
    body = {"amount": "13", "repayment_date": "2026-12-14"}
    assert client.post(path, json={**body, "expected_outstanding": "15.79"}).status_code == 400
    assert client.post(path, json={**body, "amount": "13.001"}).status_code == 422
    payment = client.post(path, json=body).json()
    assert (payment["amount"], payment["extra_amount"], payment["cash_amount"]) == ("12.79", "0.21", "13.00")
    assert client.post(path, json=body).status_code == 400
    assert not client.get("/api/v1/debts/cards").json()
    card, = client.get("/api/v1/debts/cards?include_closed=true").json()
    entry, = card["debts"]
    assert (entry["repaid_total"], entry["outstanding_total"]) == ("15.79", "0.00")
    movement, = client.get("/api/v1/operations/money-flow?date_from=2026-12-14").json()["items"]
    assert (movement["flow_direction"], movement["amount"], movement["extra_amount"]) == (flow, "13.00", "0.21")
    url = f"/api/v1/debts/{debt['id']}/movements/repayment/{payment['id']}"
    item = client.get(url).json()
    assert (item["amount"], item["repayment_limit"]) == ("13.00", "12.79")
    edit = {"amount": "13.10", "event_date": "2026-12-15", "note": "Без сдачи"}
    assert client.patch(url, json=edit).json()["amount"] == "13.10"
    assert client.patch(url, json={"amount": "12", "event_date": "2026-12-15"}).json()["extra_amount"] == "0.00"
    assert client.get("/api/v1/debts/cards").json()[0]["outstanding_total"] == "0.79"


def test_even_large_overpayment_does_not_create_reverse_debt(client: TestClient):
    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Петр",
            "direction": "lend",
            "principal": "100.00",
            "start_date": "2026-01-01",
        },
    )
    assert created.status_code == 201
    debt_id = created.json()["id"]

    response = client.post(
        f"/api/v1/debts/{debt_id}/repayments",
        json={"amount": "120.00", "repayment_date": "2026-01-15"},
    )
    assert response.status_code == 201
    assert response.json()["amount"] == "100.00"

    cards = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert cards.status_code == 200
    payload = cards.json()
    assert len(payload) == 1
    debts = payload[0]["debts"]
    assert len(debts) == 1 and debts[0]["direction"] == "lend"
    assert debts[0]["repayments"][0]["extra_amount"] == "20.00"


def test_debts_update_and_delete(client: TestClient):
    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Сергей",
            "direction": "lend",
            "principal": "450.00",
            "start_date": "2026-02-01",
            "due_date": "2026-04-01",
            "note": "Черновик",
        },
    )
    assert created.status_code == 201
    debt_id = created.json()["id"]

    updated = client.patch(
        f"/api/v1/debts/{debt_id}",
        json={
            "counterparty": "Сергей П.",
            "principal": "500.00",
            "note": "Обновлено",
        },
    )
    assert updated.status_code == 200
    payload = updated.json()
    assert payload["principal"] == "500.00"
    assert payload["note"] == "Обновлено"

    deleted = client.delete(f"/api/v1/debts/{debt_id}")
    assert deleted.status_code == 204

    cards = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert cards.status_code == 200
    assert all(debt["id"] != debt_id for card in cards.json() for debt in card["debts"])


def test_debts_merge_same_counterparty_direction_into_active_debt(client: TestClient):
    first = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Надя",
            "direction": "lend",
            "principal": "100.00",
            "start_date": "2026-03-05",
        },
    )
    assert first.status_code == 201
    debt_id = first.json()["id"]

    second = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "надя",
            "direction": "lend",
            "principal": "250.00",
            "start_date": "2026-03-06",
        },
    )
    assert second.status_code == 201
    assert second.json()["id"] == debt_id
    assert second.json()["principal"] == "350.00"
    assert len(second.json()["issuances"]) == 2
    issuance_amounts = sorted([item["amount"] for item in second.json()["issuances"]])
    assert issuance_amounts == ["100.00", "250.00"]

    cards = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert cards.status_code == 200
    payload = cards.json()
    assert len(payload) == 1
    assert len(payload[0]["debts"]) == 1
    assert payload[0]["debts"][0]["principal"] == "350.00"


def test_debts_cards_search_by_counterparty_note_and_direction(client: TestClient):
    client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Олег",
            "direction": "lend",
            "principal": "200.00",
            "start_date": "2026-03-01",
            "note": "На ремонт кухни",
        },
    )
    client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Марина",
            "direction": "borrow",
            "principal": "150.00",
            "start_date": "2026-03-02",
            "note": "Возврат за аренду",
        },
    )

    by_name = client.get("/api/v1/debts/cards", params={"q": "олег", "include_closed": True})
    assert by_name.status_code == 200
    assert [item["counterparty"] for item in by_name.json()] == ["Олег"]

    by_note = client.get("/api/v1/debts/cards", params={"q": "ремонт", "include_closed": True})
    assert by_note.status_code == 200
    assert [item["counterparty"] for item in by_note.json()] == ["Олег"]

    by_direction = client.get("/api/v1/debts/cards", params={"q": "взял", "include_closed": True})
    assert by_direction.status_code == 200
    assert [item["counterparty"] for item in by_direction.json()] == ["Марина"]


def test_debts_cards_cache_is_invalidated_after_mutations(client: TestClient):
    initial = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert initial.status_code == 200
    assert initial.json() == []

    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Олег",
            "direction": "lend",
            "principal": "200.00",
            "start_date": "2026-03-01",
            "note": "На ремонт кухни",
        },
    )
    assert created.status_code == 201
    debt_id = created.json()["id"]

    after_create = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert after_create.status_code == 200
    assert len(after_create.json()) == 1
    assert after_create.json()[0]["outstanding_total"] == "200.00"

    updated = client.patch(
        f"/api/v1/debts/{debt_id}",
        json={
            "principal": "250.00",
            "note": "Обновлено",
        },
    )
    assert updated.status_code == 200

    after_update = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert after_update.status_code == 200
    assert after_update.json()[0]["outstanding_total"] == "250.00"
    assert after_update.json()[0]["debts"][0]["note"] == "Обновлено"

    repaid = client.post(
        f"/api/v1/debts/{debt_id}/repayments",
        json={"amount": "250.00", "repayment_date": "2026-03-05"},
    )
    assert repaid.status_code == 201

    after_repayment = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert after_repayment.status_code == 200
    assert after_repayment.json()[0]["status"] == "closed"
    assert after_repayment.json()[0]["outstanding_total"] == "0.00"

    deleted = client.delete(f"/api/v1/debts/{debt_id}")
    assert deleted.status_code == 204

    after_delete = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert after_delete.status_code == 200
    assert after_delete.json() == []


def test_debts_support_original_currency_and_live_base_equivalent(client: TestClient):
    rate = client.put(
        "/api/v1/currency/rates/current",
        json={
            "currency": "USD",
            "rate": "3.20",
            "rate_date": "2026-03-28",
            "source": "manual",
        },
    )
    assert rate.status_code == 200

    created = client.post(
        "/api/v1/debts",
        json={
            "counterparty": "Денис",
            "direction": "lend",
            "principal": "100.00",
            "currency": "USD",
            "start_date": "2026-03-05",
            "note": "В долларах",
        },
    )
    assert created.status_code == 201
    payload = created.json()
    assert payload["currency"] == "USD"
    assert payload["base_currency"] == "BYN"
    assert payload["principal"] == "100.00"
    assert payload["current_rate"] == "3.200000"
    assert payload["current_base_principal"] == "320.00"
    assert payload["current_base_outstanding_total"] == "320.00"

    cards = client.get("/api/v1/debts/cards", params={"include_closed": True})
    assert cards.status_code == 200
    debt = cards.json()[0]["debts"][0]
    assert debt["currency"] == "USD"
    assert debt["current_base_outstanding_total"] == "320.00"


def test_shared_purchase_only_moves_cash_at_shop_and_on_actual_returns(client):
    receipt = client.post("/api/v1/operations", json={
        "kind": "expense", "operation_date": "2026-12-14",
        "receipt_items": [{"name": name, "quantity": qty, "unit_price": price, "shop_name": "Маркет"}
                          for name, qty, price in [("Кола", 2, "2.35"), ("Колбаски", 2, "6.46"), ("Хлеб", 1, "3.98")]],
    }).json()
    op = f"/api/v1/operations/{receipt['id']}"
    url = op + "/shares"
    cola, meat, bread = [{"item_id": item["id"], "quantity": 1} for item in receipt["receipt_items"]]
    first = {"counterparty": "Ира", "amount": "12.79", "parts": [cola, meat, bread]}
    second = {"counterparty": "Саша", "amount": "2.35", "parts": [cola]}
    payload = {"currency": "BYN", "operation_date": "2026-12-14", "shares": [first, second]}
    app.dependency_overrides[get_current_user_id] = lambda: 2
    try:
        assert client.get(url).status_code == client.post(url, json=payload).status_code == 404
    finally:
        app.dependency_overrides[get_current_user_id] = _override_current_user_id
    for wrong in [
        {**second, "counterparty": " ира "}, {**second, "amount": "4.70"},
        {**second, "parts": [bread]}, {**second, "parts": [cola, cola]},
    ]:
        assert client.post(url, json={**payload, "shares": [first, wrong]}).status_code == 400
    assert client.get("/api/v1/debts/cards").json() == []
    result = client.post(url, json=payload)
    assert result.status_code == 201, result.text
    assert str(result.json()["personal"]) == "6.46"
    assert _breakdown(client)["personal_expense_total"] == "6.46"
    assert client.post(url, json=payload).status_code == 409
    assert client.patch(op, json={"note": "Общая покупка"}).status_code == 200
    for change in [{"amount": "30"}, {"operation_date": "2026-12-15"}, {"receipt_items": []}]:
        assert client.patch(op, json=change).status_code == 400
    assert client.delete(op).status_code == 409
    summary = "/api/v1/operations/money-flow/summary"
    assert client.get(summary).json()["expense_total"] == "21.60"
    assert client.get("/api/v1/operations/money-flow?source=debt").json()["total"] == 0
    assert len(client.get("/api/v1/debts/cards").json()) == 2
    for share, paid in zip(client.get(url).json()["shares"], ["13.00", "2.35"], strict=True):
        debt = f"/api/v1/debts/{share['debt_id']}"
        assert client.patch(debt, json={"direction": "borrow"}).status_code == 400
        assert client.post(debt + "/repayments", json={"amount": paid, "repayment_date": "2026-12-15"}).status_code == 201
    assert client.get("/api/v1/debts/cards").json() == []
    assert client.get(summary + "?date_to=2026-12-14").json()["income_total"] == "0.00"
    assert client.get(summary).json() == {"expense_total": "21.60", "income_total": "15.35", "balance": "-6.25", "total": 3}
    from datetime import date
    from app.services.dashboard_analytics_timeline import DashboardAnalyticsTimelineService
    from app.repositories.operation_repo import OperationRepository
    from contextlib import contextmanager
    with contextmanager(app.dependency_overrides[get_db])() as db:
        _, totals = DashboardAnalyticsTimelineService(db, OperationRepository(db))._build_cashflow_overlay(
            user_id=1, date_from=date(2026, 12, 14), date_to=date(2026, 12, 15),
        )
        assert totals["debt_events_count"] == 2 and str(totals["debt_cashflow_total"]) == "15.35"


def test_shared_discount_rounds_after_quantity_and_preserves_real_loans(client):
    receipt = client.post("/api/v1/operations", json={
        "kind": "expense", "operation_date": "2026-12-14",
        "receipt_items": [{"name": "Товар", "quantity": "3", "unit_price": "3.33", "regular_unit_price": "4.00",
                           "is_discounted": True, "discount_mode": "amount", "discount_value": "2.00"}],
    }).json()
    url = f"/api/v1/operations/{receipt['id']}/shares"
    unit = {"item_id": receipt["receipt_items"][0]["id"], "quantity": 1}
    body = {"currency": "BYN", "operation_date": "2026-12-14",
            "shares": [{"counterparty": name, "amount": amount, "parts": [unit]}
                       for name, amount in [("Ира", "3.33"), ("Саша", "3.34")]]}
    created = client.post(url, json=body)
    assert created.status_code == 201, created.text
    assert str(created.json()["personal"]) == "3.33"
    loan = client.post("/api/v1/debts", json={"counterparty": "Ира", "principal": 10,
                                             "direction": "lend", "start_date": "2026-12-14"})
    assert loan.json()["id"] != created.json()["shares"][0]["debt_id"]
    assert client.get("/api/v1/operations/money-flow/summary").json()["expense_total"] == "20.00"


def _owed(name, qty, amount):
    return {"counterparty": name, "quantity": qty, "amount": amount}


def _shared_receipt():
    return {
        "kind": "expense", "operation_date": "2026-12-14",
        "receipt_items": [
            {"name": "Кола", "shop_name": "Маркет", "quantity": 2, "unit_price": "2.35",
             "debt_shares": [_owed("Ира", 1, "2.35"), _owed("Саша", 1, "2.35")]},
            {"name": "Колбаски", "shop_name": "Маркет", "quantity": 2, "unit_price": "6.46",
             "debt_shares": [_owed(" ира ", 1, "6.46")]},
            {"name": "Хлеб", "shop_name": "Маркет", "quantity": 1, "unit_price": "3.98",
             "debt_shares": [_owed("Ира", 1, "3.98")]},
        ],
    }


@pytest.mark.parametrize("scan", [True, False])
def test_inline_shares_atomic_and_retryable(client, scan):
    payload = _shared_receipt()
    if scan:
        payload["receipt_scan"] = {"review": {"rows": []}}
    headers = {"Idempotency-Key": "4be0fbff-73c0-4497-a9d7-40ee1107d3ff"}
    res = client.post("/api/v1/operations", json=payload, headers=headers)
    assert res.status_code == 201, res.text
    saved = res.json()
    again = client.post("/api/v1/operations", json=payload, headers=headers)
    assert again.status_code == 201 and again.json()["id"] == saved["id"]
    op = f"/api/v1/operations/{saved['id']}"
    assert [p["counterparty"] for p in saved["receipt_items"][0]["debt_shares"]] == ["Ира", "Саша"]
    assert saved["receipt_split_version"] == client.get(op).json()["receipt_split_version"]
    assert client.get("/api/v1/debts/contacts").json() == ["Ира", "Саша"]
    data = client.get(op + "/shares").json()
    assert [s["amount"] for s in data["shares"]] == [12.79, 2.35]
    assert data["personal"] == 6.46
    assert client.get("/api/v1/operations/money-flow/summary").json()["expense_total"] == "21.60"
    assert client.get("/api/v1/operations/money-flow").json()["total"] == 1
    app.dependency_overrides[get_current_user_id] = lambda: 2
    try:
        assert client.get("/api/v1/debts/contacts").json() == []
        assert client.get(op).status_code == 404
    finally:
        app.dependency_overrides[get_current_user_id] = _override_current_user_id


def test_invalid_inline_shares_roll_back_whole_receipt(client):
    payload = _shared_receipt()
    for wrong in [[_owed("Ира", 3, "7.05")], [_owed("Саша", 1, 10)],
                  [_owed("Ира", 1, "2.35"), _owed(" ира", 1, "2.35")]]:
        payload["receipt_items"][0]["debt_shares"] = wrong
        assert client.post("/api/v1/operations", json=payload).status_code == 400
    for fields in [{"kind": "income"}, {"amount": "22.00"}]:
        assert client.post("/api/v1/operations", json={**_shared_receipt(), **fields}).status_code == 400
    assert client.get("/api/v1/debts/cards").json() == []
    assert client.get("/api/v1/operations/money-flow").json()["total"] == 0


def test_edit_shares_and_protect_closed_amounts(client):
    rows = _shared_receipt()["receipt_items"]
    original = [{k: v for k, v in item.items() if k != "debt_shares"} for item in rows]
    receipt = client.post("/api/v1/operations", json={**_shared_receipt(), "receipt_items": original}).json()
    op = f"/api/v1/operations/{receipt['id']}"
    edited = client.patch(op, json={"receipt_items": rows})
    assert edited.status_code == 200, edited.text
    version = edited.json()["receipt_split_version"]
    shares = client.get(op + "/shares").json()["shares"]
    assert client.patch(op, json={"receipt_items": rows}).status_code == 409
    paid = f"/api/v1/debts/{shares[0]['debt_id']}"
    assert client.post(paid + "/repayments", json={"amount": "13", "repayment_date": "2026-12-15"}).status_code == 201
    assert client.get(op).json()["receipt_items"][0]["debt_shares"][0]["locked"]
    rows[0]["debt_shares"].pop()
    changed = client.patch(op, json={"receipt_items": rows, "receipt_split_version": version})
    assert changed.status_code == 200, changed.text
    assert client.patch(op, json={"receipt_items": rows, "receipt_split_version": version}).status_code == 409
    assert len(client.get(op + "/shares").json()["shares"]) == 1
    current = changed.json()["receipt_split_version"]
    rows[1]["debt_shares"] = []
    rejected = client.patch(op, json={"note": "Не сохранять", "receipt_items": rows, "receipt_split_version": current})
    assert rejected.status_code == 400
    assert client.get(op).json()["note"] != "Не сохранять"
    assert client.get(op + "/shares").json()["shares"][0]["debt_id"] == shares[0]["debt_id"]
    assert client.get("/api/v1/operations/money-flow/summary").json()["balance"] == "-8.60"


def test_same_named_lines_discount_rounding_weight_and_reassignment(client):
    row = {"name": "Сыр", "shop_name": "Магазин", "quantity": "0.300", "unit_price": "33.33",
           "sale_unit": "kg", "package_unit": None, "package_quantity": None,
           "is_discounted": True, "discount_type": "promo", "regular_unit_price": "40",
           "discount_mode": "amount", "discount_value": "2.00"}
    rows = [row, {**row, "debt_shares": [_owed("Маша", "0.1", "3.33"), _owed("Саша", "0.1", "3.34")]}]
    for item, name in zip(rows, ("Сыр", "Молочные продукты"), strict=True):
        item["category_id"] = client.post(
            "/api/v1/categories", json={"name": name, "kind": "expense"},
        ).json()["id"]
    saved = client.post("/api/v1/operations", json={**_shared_receipt(), "receipt_items": rows})
    assert saved.status_code == 201, saved.text
    receipt = saved.json()
    op = f"/api/v1/operations/{receipt['id']}"
    first = client.get(op + "/shares").json()["shares"][0]["debt_id"]
    assert {item["category_name"]: item["total_amount"] for item in _breakdown(client)["category_breakdown"]} == {
        "Сыр": "10.00", "Молочные продукты": "3.33",
    }
    rows[1]["debt_shares"] = [_owed("Маша", "0.200", "6.67")]
    updated = client.patch(op, json={"receipt_split_version": receipt["receipt_split_version"], "receipt_items": rows})
    assert updated.status_code == 200, updated.text
    data = client.get(op).json()
    assert not data["receipt_items"][0]["debt_shares"]
    assert data["receipt_items"][1]["debt_shares"][0]["amount"] == "6.67"
    share, = client.get(op + "/shares").json()["shares"]
    assert share["debt_id"] == first
    assert share["amount"] == 6.67
    assert client.get("/api/v1/debts/cards").json()[0]["debts"][0]["principal"] == "6.67"
    rows[1]["debt_shares"] = []
    assert client.patch(op, json={"receipt_split_version": data["receipt_split_version"], "receipt_items": rows}).status_code == 200
    assert client.get("/api/v1/debts/cards").json() == []
    assert client.get(op + "/shares").json()["personal"] == 20
    assert _breakdown(client)["personal_expense_total"] == "20.00"


def test_reassign_legacy_shares_and_keep_one_debt_per_person(client):
    payload = _shared_receipt()
    saved = client.post("/api/v1/operations", json=payload).json()
    op = f"/api/v1/operations/{saved['id']}"
    # Previous versions of the split dialog only stored the line name, quantity, unit and total.
    sessions = app.dependency_overrides[get_db]()
    try:
        db = next(sessions)
        for issuance in db.query(DebtIssuance).all():
            issuance.receipt_parts = [{key: part[key] for key in ("name", "quantity", "unit", "amount")}
                                      for part in issuance.receipt_parts]
        db.commit()
    finally:
        sessions.close()
    item = client.get(op).json()
    assert len(item["receipt_items"][0]["debt_shares"]) == 2
    assert _breakdown(client)["personal_expense_total"] == "6.46"
    rows = payload["receipt_items"]
    rows[0]["debt_shares"][1]["counterparty"] = "Маша"
    updated = client.patch(op, json={"receipt_items": rows, "receipt_split_version": item["receipt_split_version"]})
    assert updated.status_code == 200, updated.text
    result = client.get(op + "/shares").json()
    assert [(s["counterparty"], s["amount"]) for s in result["shares"]] == [("Ира", 12.79), ("Маша", 2.35)]
    assert result["personal"] == 6.46
    assert len(client.get("/api/v1/debts/cards").json()) == 2
    assert client.get("/api/v1/operations/money-flow").json()["total"] == 1


def _breakdown(client, *, day="2026-12-14", level="category", kind="expense"):
    response = client.get("/api/v1/dashboard/analytics/highlights", params={
        "period": "day", "date_to": day, "category_breakdown_level": level, "category_kind": kind,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_shared_categories_count_only_personal_items_even_after_rounded_repayment(client):
    payload = _shared_receipt()
    group = client.post("/api/v1/categories/groups", json={"name": "Еда", "kind": "expense"}).json()
    for row, name in zip(payload["receipt_items"], ["Напитки", "Мясные изделия", "Хлеб"], strict=True):
        category = client.post("/api/v1/categories", json={
            "name": name, "kind": "expense", "group_id": group["id"],
        }).json()
        row["category_id"] = category["id"]
    created = client.post("/api/v1/operations", json=payload)
    assert created.status_code == 201, created.text
    op = f"/api/v1/operations/{created.json()['id']}"

    def check_categories():
        data = _breakdown(client)
        category, = data["category_breakdown"]
        assert category["category_name"] == "Мясные изделия"
        assert category["total_amount"] == data["personal_expense_total"] == "6.46"
        assert category["operations_count"] == 1 and category["share_pct"] == 100
        assert data["top_categories"] == [category]
        assert data["cashflow_expense_total"] == data["expense_total"] == "21.60"
        return data

    assert float(check_categories()["cashflow_income_total"]) == 0
    for share, paid in zip(client.get(op + "/shares").json()["shares"], ["13.00", "2.35"], strict=True):
        result = client.post(f"/api/v1/debts/{share['debt_id']}/repayments", json={
            "amount": paid, "repayment_date": payload["operation_date"],
        })
        assert result.status_code == 201, result.text
    settled = check_categories()
    assert settled["cashflow_income_total"] == "15.35" and settled["cashflow_total"] == "-6.25"
    assert _breakdown(client, kind="income")["category_breakdown"] == []
    for level in ("category", "group", "brand"):
        data = _breakdown(client, level=level, kind="all")
        entry, = data["category_breakdown"]
        assert entry["total_amount"] == "6.46"
        if level == "group":
            assert entry["group_name"] == "Еда"
        if level == "brand":
            assert data["receipt_amount_total"] == "6.46"
    assert client.get(op).json()["amount"] == "21.60"
    next_day = client.post("/api/v1/operations", json={
        "operation_date": "2026-12-15", "kind": "expense", "amount": "8.00",
        "category_id": payload["receipt_items"][1]["category_id"],
    })
    assert next_day.status_code == 201, next_day.text
    current, = _breakdown(client, day="2026-12-15")["category_breakdown"]
    assert current["change_amount"] == "1.54"


def test_fully_shared_receipt_and_edit_are_reflected_in_cached_categories(client):
    payload = _shared_receipt()
    rows = payload["receipt_items"]
    rows[1]["debt_shares"] = [_owed("Ира", 2, "12.92")]
    saved = client.post("/api/v1/operations", json=payload).json()
    for level in ("category", "brand"):
        data = _breakdown(client, level=level)
        assert data["category_breakdown"] == data["top_categories"] == []
        assert float(data["personal_expense_total"]) == 0
        assert data["cashflow_expense_total"] == "21.60"
    result = client.patch(f"/api/v1/operations/{saved['id']}", json={
        "receipt_items": _shared_receipt()["receipt_items"], "receipt_split_version": saved["receipt_split_version"],
    })
    assert result.status_code == 200, result.text
    assert _breakdown(client)["category_breakdown"][0]["total_amount"] == "6.46"


def test_shared_categories_convert_only_personal_lines_at_stored_rate(client):
    payload = _shared_receipt()
    # Two identical half-cent remainders must round just once for the whole personal share.
    payload.update(currency="EUR", fx_rate="3.500000", receipt_items=[
        {"name": name, "unit_price": "1.01", "quantity": 2, "debt_shares": [_owed("Ира", 1, "1.01")]}
        for name in ("Чай", "Кофе")
    ])
    saved = client.post("/api/v1/operations", json=payload)
    assert saved.status_code == 201, saved.text
    data = _breakdown(client)
    assert data["cashflow_expense_total"] == "14.14"
    category, = data["category_breakdown"]
    assert data["personal_expense_total"] == category["total_amount"] == "7.07"
    assert _breakdown(client, level="brand")["receipt_amount_total"] == "7.07"


def test_shared_unclassified_expense_stays_separate_from_income(client):
    assert client.post("/api/v1/operations", json=_shared_receipt()).status_code == 201
    assert client.post("/api/v1/operations", json={
        "kind": "income", "amount": "25", "operation_date": "2026-12-14",
    }).status_code == 201
    for level in ("category", "group"):
        data = _breakdown(client, level=level, kind="all")
        assert {item["category_kind"]: item["total_amount"] for item in data["category_breakdown"]} == {
            "income": "25.00", "expense": "6.46",
        }
        assert data["personal_expense_total"] == "6.46"


def test_ambiguous_old_split_keeps_personal_amount_without_guessing_category(client):
    rows = []
    for category in ("Снеки", "Подарки"):
        category_id = client.post("/api/v1/categories", json={"kind": "expense", "name": category}).json()["id"]
        rows.append({"name": "Набор", "unit_price": "5.00", "quantity": 1, "category_id": category_id})
    rows[0]["debt_shares"] = [_owed("Ира", 1, "5.00")]
    rows[0]["tags"] = ["позиция"]
    saved = client.post("/api/v1/operations", json={**_shared_receipt(), "receipt_items": rows, "tags": ["чек"]})
    assert saved.status_code == 201, saved.text
    sessions = app.dependency_overrides[get_db]()
    try:
        db = next(sessions)
        issuance = db.query(DebtIssuance).one()
        issuance.receipt_parts = [{"name": "Набор", "unit": None, "amount": "5.00", "quantity": "1.000"}]
        db.commit()
    finally:
        sessions.close()
    category, = _breakdown(client)["category_breakdown"]
    assert category["category_id"] is None
    assert category["total_amount"] == "5.00"
    summary = "/api/v1/operations/purpose-tags/summary"
    assert client.get(summary, params={"tag": "чек"}).json()["balances"]["BYN"]["personal_expense"] == 5
    partial = client.get(summary, params={"tag": "позиция"}).json()
    assert partial["balances"]["BYN"]["personal_expense"] is None
    assert partial["paid"]["entries"][0]["personal_amount"] is None


def test_receipt_paid_by_counterparty_has_personal_categories_and_only_repayment_moves_cash(client):
    from contextlib import contextmanager
    from app.core.cache import invalidate_debts_cache

    day, next_day = "2026-08-10", "2026-08-11"
    categories = [client.post("/api/v1/categories", json={"name": name, "kind": "expense"}).json()["id"]
                  for name in ("Хлеб", "Овощи")]
    rows = [
        {"name": name, "shop_name": "Лавка", "category_id": cat, "quantity": 1, "unit_price": amount}
        for name, cat, amount in zip(("Батон", "Морковь"), categories, ("2.01", "4.00"), strict=True)
    ]
    receipt = client.post("/api/v1/operations", json={
        "operation_date": day, "kind": "expense", "receipt_items": rows, "tags": ["вместе"],
    })
    assert receipt.status_code == 201, receipt.text
    oid = receipt.json()["id"]
    op = f"/api/v1/operations/{oid}"
    loan = client.post("/api/v1/debts", json={
        "start_date": day, "counterparty": "Саша", "direction": "borrow", "principal": "5.00",
    })
    assert loan.status_code == 201, loan.text
    did = loan.json()["id"]
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.query(DebtIssuance).filter_by(debt_id=did).one().receipt_operation_id = oid
        db.commit()
    invalidate_debts_cache(1)
    item = client.get(op).json()
    assert item["amount"] == "6.01" and item["receipt_split_readonly"]
    assert item["receipt_payer"] == {"name": "Саша", "debt_id": did, "amount": "5.00"}
    split = client.get(op + "/shares").json()
    assert split["personal"] == 5 and split["payer"]["name"] == "Саша" and split["shares"] == []
    summary = client.get("/api/v1/operations/purpose-tags/summary", params={"tag": "вместе"}).json()
    assert summary["paid"]["entries"][0]["paid_by_other"] is True
    assert summary["balances"]["BYN"]["expense"] == 0
    assert summary["balances"]["BYN"]["personal_expense"] == 5
    data = _breakdown(client, day=day)
    assert float(data["cashflow_expense_total"]) == float(data["cashflow_income_total"]) == 0
    assert data["personal_expense_total"] == "5.00"
    assert {r["category_name"]: r["total_amount"] for r in data["category_breakdown"]} == {
        "Хлеб": "1.67", "Овощи": "3.33",
    }
    flow = "/api/v1/operations/money-flow"
    for params in ({}, {"q": "Лавка"}, {"source": "operation"}, {"category_id": categories[0]}):
        row, = client.get(flow, params=params).json()["items"]
        assert row["flow_direction"] == "noncash" and row["amount"] == "0.00"
        assert row["receipt_total"] == "6.01"
        assert client.get(flow + "/summary", params=params).json()["expense_total"] == "0.00"
        filtered = {**params, "direction": "outflow"}
        assert client.get(flow, params=filtered).json()["total"] == 0
        assert client.get(flow + "/summary", params=filtered).json()["total"] == 0
    assert client.patch(op, json={"amount": "7.00"}).status_code == 400
    assert client.patch(op, json={"note": "Покупка вместе"}).status_code == 200
    assert client.delete(op).status_code == 409
    rep = client.post(f"/api/v1/debts/{did}/repayments", json={"amount": "5.00", "repayment_date": next_day})
    assert rep.status_code == 201, rep.text
    assert _breakdown(client, day=next_day)["cashflow_expense_total"] == "5.00"
    assert _breakdown(client, day=day)["personal_expense_total"] == "5.00"
    assert client.get(flow + "/summary").json()["expense_total"] == "5.00"
    only, = client.get(flow, params={"direction": "outflow"}).json()["items"]
    assert only["event_date"] == next_day and only["source_kind"] == "debt"

    # An ordinary borrowing has a NULL receipt link. Keep ordinary purchases in cash flow.
    client.post("/api/v1/debts", json={"start_date": day, "counterparty": "Юля", "direction": "borrow", "principal": "10"})
    regular = client.post("/api/v1/operations", json={
        "operation_date": day, "kind": "expense", "amount": "1.00", "category_id": categories[0],
    })
    assert regular.status_code == 201
    assert client.get(flow + "/summary").json() == {
        "income_total": "10.00", "expense_total": "6.00", "balance": "4.00", "total": 4,
    }
    assert client.get(flow, params={"direction": "outflow"}).json()["total"] == 2


def test_merge_two_receipts_and_take_one_base_currency_payment(client):
    receipts = []
    ids = []
    for day, amount in (("2026-12-25", "689.95"), ("2026-12-26", "557.45")):
        res = client.post("/api/v1/operations", json={
            "kind": "expense", "currency": "RUB", "fx_rate": "0.036641", "operation_date": day,
            "receipt_items": [{"name": "Набор", "quantity": 2, "unit_price": amount, "shop_name": "Кафе",
                               "debt_shares": [_owed("Саша", 1, amount)]}],
        })
        assert res.status_code == 201, res.text
        shares = f"/api/v1/operations/{res.json()['id']}/shares"
        receipts.append((shares, client.get(shares).json()["personal"]))
        ids.append(client.get(shares).json()["shares"][0]["debt_id"])
    assert ids[0] != ids[1]
    path = f"/api/v1/debts/{ids[0]}"
    merge = {"other_ids": ids[1:]}
    assert client.post(path + "/merge", json={"other_ids": ids}).status_code == 400
    app.dependency_overrides[get_current_user_id] = lambda: 2
    try:
        assert client.post(path + "/merge", json=merge).status_code == 404
        assert client.get(path + "/repayment-rate").status_code == 404
    finally:
        app.dependency_overrides[get_current_user_id] = _override_current_user_id
    combined = client.post(path + "/merge", json=merge)
    assert combined.status_code == 200 and combined.json()["outstanding_total"] == "1247.40", combined.text
    assert len(combined.json()["issuances"]) == 2
    assert client.post(path + "/merge", json=merge).status_code == 404
    for shares, personal in receipts:
        info = client.get(shares).json()
        assert info["personal"] == personal and info["shares"][0]["debt_id"] == ids[0]
    quote = client.get(path + "/repayment-rate").json()
    assert quote["rate"] == "0.03664100"
    payment = dict(amount="45.00", expected_outstanding="1247.40", repayment_date="2026-12-28",
                   payment_currency="BYN", payment_rate=quote["rate"], forgive_rest=True)
    for invalid in [dict(expected_outstanding="999"), dict(payment_currency="USD"), dict(payment_rate=None)]:
        assert client.post(path + "/repayments", json={**payment, **invalid}).status_code == 400
    response = client.post(path + "/repayments", json=payment)
    assert response.status_code == 201, response.text
    assert response.json()["amount"] == "1228.13"
    assert client.post(path + "/repayments", json=payment).status_code == 400
    card, = client.get("/api/v1/debts/cards?include_closed=true").json()
    debt, = card["debts"]
    assert debt["outstanding_total"] == "0.00" and debt["current_base_repaid_total"] == "45.00"
    assert debt["forgiven_total"] == "19.27" and "0,71 BYN" in debt["forgivenesses"][0]["note"]
    assert debt["repayments"][0]["settlement"]["currency"] == "BYN"
    url = "/api/v1/operations/money-flow"
    cash, = client.get(url + "?currency_scope=base").json()["items"]
    assert cash["original_amount"] == cash["amount"] == "45.00" and cash["currency"] == "BYN"
    assert client.get(url + "?currency_scope=foreign").json()["total"] == 2
    assert client.get(url + "/summary?source=debt").json()["income_total"] == "45.00"
    assert _breakdown(client, day="2026-12-28")["cashflow_income_total"] == "45.00"
    movement = path + "/movements/repayment/" + str(response.json()["id"])
    assert client.get(movement).json()["amount"] == "45.00"
    edit = {"amount": "45.00", "event_date": "2026-12-28", "note": "Округлено"}
    assert client.patch(movement, json=edit).status_code == 200
    assert client.patch(movement, json={**edit, "amount": 46}).status_code == 400


@pytest.mark.parametrize("cash,left,extra", [("45.00", "19.27", "0.00"), ("45.71", "0.00", "0.00"),
                                             ("46.00", "0.00", "0.29")])
def test_payment_in_base_currency_never_assumes_waiver_or_reverse_debt(client, cash, left, extra):
    debt = client.post("/api/v1/debts", json={"counterparty": "Друг", "direction": "borrow",
        "currency": "RUB", "principal": "1247.40", "start_date": "2026-12-26"}).json()
    payload = dict(amount=cash, expected_outstanding="1247.40", repayment_date="2026-12-28",
                   payment_currency="BYN", payment_rate="0.036641")
    response = client.post(f"/api/v1/debts/{debt['id']}/repayments", json=payload)
    assert response.status_code == 201, response.text
    debt, = client.get("/api/v1/debts/cards?include_closed=true").json()[0]["debts"]
    assert debt["outstanding_total"] == left and debt["forgivenesses"] == []
    if left != "0.00":
        preview, = client.get("/api/v1/dashboard/debts/preview").json()
        assert preview["repaid_total"] == cash
    row, = client.get("/api/v1/operations/money-flow?currency_scope=base").json()["items"]
    assert row["flow_direction"] == "outflow" and row["extra_amount"] == extra and row["amount"] == cash

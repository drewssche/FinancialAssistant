from decimal import Decimal

from app.api.deps import get_current_user_id
from app.main import app
from tests.api import test_catalog_product_linkage_api as catalog_fixtures
from tests.api.test_product_price_history_api import buy, setup_product

client = catalog_fixtures.client


def history(client, **kwargs):
    query = {"kind": "expense", "as_of": "2026-10-09", **kwargs}
    return client.post("/api/v1/operations/entry-history", json=query)


def test_history_only_returns_prior_entries_in_the_same_category(client):
    category = client.post("/api/v1/categories", json={"name": "Подписки", "kind": "expense"}).json()["id"]
    for day in (1, 2, 3, 4, 9, 9, 9, 10):
        resp = client.post("/api/v1/operations", json={
            "category_id": category, "operation_date": f"2026-10-{day:02}", "amount": "23",
            "kind": "expense", "currency": "USD", "fx_rate": "3.10", "note": "Курс и комиссия",
        })
        assert resp.status_code == 201, resp.text
    op_id = resp.json()["id"] - 2
    response = history(client, category_id=category, exclude_operation_id=op_id)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    rows = response.json()
    assert [r["operation_id"] for r in rows] == list(range(op_id - 1, op_id - 5, -1))
    assert rows[0]["currency"] == "USD" and Decimal(rows[0]["amount"]) == 23
    assert rows[0]["base_currency"] == "BYN" and Decimal(rows[0]["base_amount"]) == Decimal("71.30")
    assert rows[0]["note"] == "Курс и комиссия"
    assert history(client, category_id=category, kind="income").json() == []
    assert history(client).status_code == 422
    assert history(client, category_id=category, template_id=33).status_code == 422
    app.dependency_overrides[get_current_user_id] = lambda: 2
    assert history(client, category_id=category).json() == []


def test_lookups_for_seller_and_scanner_are_exact_and_use_paid_price(client):
    product, source = setup_product(client)
    op = buy(client, product, source, 10, 1, row={
        "sale_unit": "kg", "quantity": "0.242", "regular_unit_price": "10",
        "is_discounted": True, "discount_mode": "final", "discount_value": "2.29",
    })
    query = {"template_id": op["receipt_items"][0]["template_id"], "sale_unit": "kg", "shop_name": " магазин "}
    response = history(client, **query)
    assert response.status_code == 200, response.text
    row, = response.json()
    assert row["shop_name"] == "Магазин"
    assert Decimal(row["quantity"]) == Decimal("0.242") and Decimal(row["amount"]) == Decimal("2.29")
    assert Decimal(row["discount"]) == Decimal("0.13")
    for diff in [dict(shop_name="Другой"), dict(variant_id=27), dict(sale_unit="piece"), dict(as_of="2026-09-30")]:
        assert history(client, **(query | diff)).json() == []
    app.dependency_overrides[get_current_user_id] = lambda: 2
    assert history(client, **query).json() == []
    app.dependency_overrides[get_current_user_id] = lambda: 1
    assert client.delete(f"/api/v1/operations/{op['id']}").status_code == 204
    assert history(client, **query).json() == []


def test_category_history_never_reuses_totals_or_notes_of_mixed_receipts(client):
    ids = [client.post("/api/v1/categories", json={"name": n, "kind": "expense"}).json()["id"]
           for n in ("Кофе", "Перекус")]
    resp = client.post("/api/v1/operations", json={
        "operation_date": "2026-10-03", "kind": "expense", "note": "Общая запись",
        "receipt_items": [
            {"name": "Латте", "unit_price": 4, "category_id": ids[0]},
            {"name": "Бутерброд", "unit_price": 7, "category_id": ids[1]},
        ],
    })
    assert resp.status_code == 201, resp.text
    row, = history(client, category_id=ids[0]).json()
    assert row["name"] == "Латте" and Decimal(row["amount"]) == 4
    assert row["base_amount"] is None and row["note"] is None


def test_income_and_ggsel_topups_are_reusable_without_changing_notes_or_tags(client):
    for kind in ("income", "expense"):
        category = client.post("/api/v1/categories", json={"name": kind, "kind": kind}).json()["id"]
        original = client.post("/api/v1/operations", json={
            "category_id": category, "operation_date": "2026-10-05", "amount": "12.50",
            "kind": kind, "currency": "BYN", "note": "Комментарий", "tags": ["мой-тег"],
        }).json()
        if kind == "expense":
            edited = client.patch(f"/api/v1/operations/{original['id']}", json={"receipt_items": [{
                "shop_name": "GGsel", "name": "Пополнение Steam", "category_id": category,
                "quantity": 1, "unit_price": "12.50", "sale_unit": "piece",
            }]})
            assert edited.status_code == 200, edited.text
            result = edited.json()
            for field in ("id", "operation_date", "amount", "currency", "tags", "category_id", "note"):
                assert result[field] == original[field]
            line, = result["receipt_items"]
            assert line["source_name"] == "GGsel"
            by_item = history(client, template_id=line["template_id"], shop_name="GGsel", sale_unit="piece").json()
            assert by_item == history(client, category_id=category).json()
        row, = history(client, category_id=category, kind=kind).json()
        assert row["operation_id"] == original["id"] and row["note"] == "Комментарий"
        assert Decimal(row["amount"]) == Decimal("12.50")

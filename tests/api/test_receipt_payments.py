from decimal import Decimal
from uuid import uuid4

import pytest

from tests.api import test_catalog_product_linkage_api as catalog_fixtures
from tests.api.test_receipt_scan_storage_api import scan

client = catalog_fixtures.client
OPS = "/api/v1/operations"


def expense(**fields):
    return {
        "kind": "expense", "operation_date": "2026-10-12", "currency": "BYN",
        "receipt_items": [
            {"name": "Кофе", "unit_price": "3.39", "shop_name": "Green", "tags": ["кофе", "чек"]},
            {"name": "Товары", "unit_price": "35.00", "shop_name": "Green", "tags": ["чек"]},
        ],
        "receipt_adjustments": {"certificate": "8.57"}, **fields,
    }


def test_certificate_payment_scan_replay_journal_and_analytics(client):
    key = {"Idempotency-Key": str(uuid4())}
    data = expense(amount="29.82", receipt_scan=scan())
    response = client.post(OPS, json=data, headers=key)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["receipt_total"] == "38.39" and saved["receipt_discrepancy"] == "0.00"
    assert saved["receipt_items"][0]["unit_price"] == "3.39"
    assert saved["amount"] == saved["original_amount"] == "29.82"
    assert client.post(OPS, json=data, headers=key).json() == saved
    assert client.post(OPS, json={**data, "receipt_adjustments": {"certificate": 9}}, headers=key).status_code == 409
    for url in [OPS, OPS + "/money-flow"]:
        journal = client.get(url).json()
        assert journal["total"] == 1
        assert journal["items"][0]["receipt_adjustments"] == {"certificate": "8.57"}
        assert journal["items"][0]["amount"] == "29.82"
    for tag, expected in [("кофе", "2.63"), ("чек", "29.82")]:
        summary = client.get(OPS + "/purpose-tags/summary", params={"tag": tag}).json()
        assert Decimal(str(summary["paid"]["totals"]["BYN"])) == Decimal(expected)
    analytics = client.get("/api/v1/dashboard/analytics/highlights?month=2026-10").json()
    assert Decimal(analytics["expense_total"]) == Decimal("29.82")
    assert sum(Decimal(row["total_amount"]) for row in analytics["category_breakdown"]) == Decimal("29.82")
    assert Decimal(analytics["discount_savings_total"]) == 0
    assert not analytics["discount_savings_by_type"]


def test_combined_payment_edit_restore_and_clear(client):
    data = expense(receipt_adjustments={"certificate": "8.57", "coupon": "2", "loyalty_points": ".12"})
    data["receipt_items"][0].update(regular_unit_price="3.60", is_discounted=True, discount_type="promo")
    response = client.post(OPS, json=data)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["amount"] == "27.70"
    analytics = client.get("/api/v1/dashboard/analytics/highlights?month=2026-10").json()
    assert Decimal(analytics["discount_savings_total"]) == Decimal("2.33")
    assert {r["discount_type"] for r in analytics["discount_savings_by_type"]} == {"promo", "coupon", "loyalty_points"}
    url = f"{OPS}/{saved['id']}"
    assert client.patch(url, json={"note": "Уточнение"}).json()["receipt_adjustments"] == saved["receipt_adjustments"]
    assert client.delete(url).is_success
    restored = client.post(url + "/restore").json()
    assert restored["receipt_adjustments"] == saved["receipt_adjustments"]
    assert client.patch(url, json={"amount": "38.39"}).status_code == 400
    assert client.patch(url, json={"receipt_adjustments": {"certificate": "10"}}).json()["amount"] == "28.39"
    edited = client.patch(url, json={"receipt_items": [{"name": "Сыр", "unit_price": 25}]}).json()
    assert edited["amount"] == "15.00" and edited["receipt_discrepancy"] == "0.00"
    cleared = client.patch(url, json={"receipt_adjustments": None}).json()
    assert not cleared["receipt_adjustments"] and cleared["amount"] == "25.00"


@pytest.mark.parametrize("changes", [
    {"receipt_adjustments": {"certificate": "38.40"}}, {"receipt_adjustments": {"promo": "38.39"}},
    {"receipt_adjustments": {"certificate": "0.005"}}, {"receipt_adjustments": {"coupon": "-1"}},
    {"receipt_adjustments": {"other": "1"}}, {"kind": "income"}, {"receipt_items": [], "amount": "10"},
    {"amount": "38.39"}, {"receipt_adjustments": {"certificate": 35, "promo": 4}},
])
def test_reject_invalid_receipt_payment(client, changes):
    assert client.post(OPS, json=expense(**changes)).status_code in (400, 422)
    assert client.get(OPS).json()["total"] == 0


def test_fully_paid_by_certificate_is_not_a_cash_expense(client):
    result = client.post(OPS, json=expense(amount=0, receipt_adjustments={"certificate": "38.39"}))
    assert result.status_code == 201 and Decimal(result.json()["amount"]) == 0
    report = client.get("/api/v1/dashboard/analytics/highlights?month=2026-10").json()
    assert not any(Decimal(r["total_amount"]) for r in report["category_breakdown"])
    assert not Decimal(report["expense_total"])
    assert client.post(OPS, json=expense(amount=0, receipt_adjustments=None)).status_code == 400


def test_shares_follow_paid_line_amounts_after_receipt_adjustments(client):
    body = expense()
    body["receipt_items"][0]["debt_shares"] = [{"counterparty": "Друг", "quantity": 1, "amount": "2.63"}]
    result = client.post(OPS, json=body)
    assert result.status_code == 201, result.text
    url = f"{OPS}/{result.json()['id']}"
    split = client.get(url + "/shares").json()
    assert [i["total"] for i in split["items"]] == [2.63, 27.19]
    assert split["total"] == 29.82 and split["personal"] == 27.19
    tags = client.get(OPS + "/purpose-tags/summary", params={"tag": "чек"}).json()
    assert tags["paid"]["personal_totals"]["BYN"] == 27.19
    analytics = client.get("/api/v1/dashboard/analytics/highlights?month=2026-10").json()
    assert Decimal(analytics["expense_total"]) == Decimal("29.82")
    assert sum(Decimal(r["total_amount"]) for r in analytics["category_breakdown"]) == Decimal("27.19")
    assert client.patch(url, json={"receipt_adjustments": {"certificate": "5"}}).status_code == 400


def test_tagged_line_equal_to_payment_is_not_the_whole_shared_receipt(client):
    body = expense(receipt_adjustments={"certificate": "10.00"})
    for line in body["receipt_items"]:
        line["unit_price"] = "10.00"
    body["receipt_items"][0]["debt_shares"] = [{"counterparty": "Друг", "quantity": 1, "amount": "5.00"}]
    assert client.post(OPS, json=body).status_code == 201
    coffee = client.get(OPS + "/purpose-tags/summary", params={"tag": "кофе"}).json()["paid"]
    assert coffee["totals"]["BYN"] == 5 and coffee["personal_totals"]["BYN"] == 0


def test_foreign_receipt_reductions_are_applied_before_conversion(client):
    response = client.post(OPS, json=expense(currency="EUR", fx_rate="3.25"))
    assert response.status_code == 201, response.text
    item = response.json()
    assert item["original_amount"] == "29.82" and item["amount"] == "96.92"
    edited = client.patch(f"{OPS}/{item['id']}", json={"receipt_adjustments": {"certificate": "8.39"}}).json()
    assert edited["original_amount"] == "30.00" and edited["amount"] == "97.50"
    assert edited["receipt_discrepancy"] == "0.00"

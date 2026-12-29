import re

import pytest
from playwright.sync_api import expect

from tests.api import test_catalog_product_linkage_api as catalog_fixtures
from tests.e2e import test_receipt_picker_store_scope_e2e as fixtures
from tests.e2e.test_receipt_picker_store_scope_e2e import _ensure_categories_loaded, _login
from tests.e2e.test_receipt_scan_e2e import stub, upload

expense_ledger = catalog_fixtures.client
page_with_receipt_api_mock = fixtures.page_with_receipt_api_mock
static_server_url = fixtures.static_server_url

GREEN = """ООО ГРИНРОЗНИЦА
№ ДОК. 123
Кофе
3.39 x1.000 3.39
Продукты
35.00 x1.000 35.00
ИТОГО 38.39
ИТОГО К ОПЛАТЕ 38.39
БАНК.КАРТА 29.82
Подарочный сертифика 8.57
12.10.2026 18:24:04"""
OPS = "/api/v1/operations"


def editor(page, url, width, ledger):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def save(route):
        req = route.request
        if req.method not in ("POST", "PATCH"):
            return route.fallback()
        headers = {"Idempotency-Key": req.headers["idempotency-key"]} if "idempotency-key" in req.headers else {}
        path = OPS if req.method == "POST" else OPS + "/" + req.url.rsplit("/", 1)[-1]
        reply = ledger.request(req.method, path, headers=headers, json=req.post_data_json)
        if not reply.is_success:
            errors.append(reply.json().get("detail"))
        route.fulfill(status=reply.status_code, json=reply.json())

    def refresh(route):
        path = route.request.url.split("/api/v1/", 1)[1]
        reply = ledger.get("/api/v1/" + path)
        route.fulfill(status=reply.status_code, json=reply.json())

    page.route(re.compile(r"/api/v1/(plans|dashboard/analytics/highlights|operations/(money-flow|summary))([/?].*)?$"), refresh)
    page.route("**" + OPS, save)
    page.route(re.compile(OPS + r"/\d+$"), save)
    page.set_viewport_size({"width": width, "height": 930})
    page.goto(url + "/static/index.html")
    _login(page)
    _ensure_categories_loaded(page)
    return errors


def no_overflow(page, selector):
    assert page.locator(selector).evaluate("n => n.scrollWidth <= n.clientWidth + 1")
    for control in page.locator(selector + " .bill-editor :is(button,input):visible").all():
        box = control.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"] + 1


@pytest.mark.e2e
@pytest.mark.parametrize("width,standalone", [(320, True), (1440, False)])
def test_certificate_scan_and_edit(static_server_url, page_with_receipt_api_mock, expense_ledger, width, standalone):
    page = page_with_receipt_api_mock
    errors = editor(page, static_server_url, width, expense_ledger)
    if standalone:
        page.click("#scanReceiptCta")
    else:
        page.click("#addOperationCta")
        page.click("#createOperationModeSwitch [data-operation-mode=receipt]")
        page.click("#openReceiptScan")
    stub(page, GREEN)
    upload(page)
    page.click("#scanRun")
    expect(page.locator("#scanTotal")).to_have_value("38.39")
    expect(page.locator("#scanReview .bill-recap")).to_contain_text("За свои 29,82 BYN")
    expect(page.locator("#scanDiscountReview")).to_be_hidden()
    page.click("#scanReview .bill-badge")
    panel = page.locator("#scanPaymentPanel")
    no_overflow(page, "#receiptScanDialog")
    panel.locator("input").fill("40")
    page.check("#scanConfirmed")
    expect(page.locator("#scanTransfer")).to_be_disabled()
    panel.locator("input").fill("8,57")
    expect(page.locator("#scanConfirmed")).not_to_be_checked()
    panel.locator(".bill-done").click()
    page.check("#scanConfirmed")
    expect(page.locator("#scanTransfer")).to_contain_text("29,82" if standalone else "Перенести в черновик")
    page.click("#scanTransfer")
    expect(page.locator("#receiptScanDialog")).to_be_hidden()
    if not standalone:
        expect(page.locator("#createModal .bill-recap")).to_contain_text("29,82")
        expect(page.locator("#opAmount")).to_have_value("29.82")
        page.click("#submitCreateOperationBtn")
        expect(page.locator("#createModal")).to_be_hidden()
    assert not errors
    result = expense_ledger.get(OPS).json()
    assert result["total"] == 1
    saved = result["items"][0]
    assert saved["amount"] == "29.82" and saved["receipt_total"] == "38.39"
    assert saved["receipt_discrepancy"] == "0.00" and saved["has_receipt_scan"]
    assert saved["receipt_adjustments"] == {"certificate": "8.57"}
    page.evaluate("item => App.getRuntimeModule('operation-modal').openEditModal(item)", saved)
    expect(page.locator("#editModal .bill-recap")).to_contain_text("8,57")
    page.click("#editModal .bill-badge")
    no_overflow(page, "#editModal .modal-card")
    page.fill("#editPaymentPanel input", "10")
    with page.expect_response(lambda r: r.request.method == "PATCH") as response:
        page.click("#submitEditOperationBtn")
    assert response.value.ok
    expect(page.locator(".toast").filter(has_text="Операция обновлена")).to_be_visible()
    updated = expense_ledger.get(OPS + "/" + str(saved["id"])).json()
    assert updated["amount"] == "28.39" and updated["receipt_adjustments"] == {"certificate": "10.00"}
    assert not errors


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 1440])
def test_manual_payment_and_reset(static_server_url, page_with_receipt_api_mock, expense_ledger, width):
    page = page_with_receipt_api_mock
    errors = editor(page, static_server_url, width, expense_ledger)
    page.click("#addOperationCta")
    page.click("#createOperationModeSwitch [data-operation-mode=receipt]")
    row = page.locator("#receiptItemsList .receipt-item-row").first
    row.locator('[data-receipt-field="name"]').fill("Тестовая покупка")
    page.click("#createTitle")
    row.locator('[data-receipt-field="quantity"]').fill("1")
    row.locator('[data-receipt-field="unit_price"]').fill("39.39")
    page.click("#createModal .bill-toggle")
    panel = page.locator("#createPaymentPanel")
    panel.locator('[data-payment-kind="coupon"]').click()
    panel.locator("input").fill("1")
    panel.locator('[data-payment-kind="certificate"]').click()
    panel.locator("input").fill("8,57")
    expect(panel.locator(".bill-breakdown")).to_contain_text("29,82")
    no_overflow(page, "#createModal .modal-card")
    panel.locator(".bill-clear").click()
    expect(panel.locator(".bill-breakdown")).to_contain_text("38,39")
    panel.locator("input").fill("8,57")
    panel.locator(".bill-done").click()
    page.click("#submitCreateOperationBtn")
    expect(page.locator("#createModal")).to_be_hidden()
    saved = expense_ledger.get(OPS).json()["items"][0]
    assert saved["amount"] == "29.82" and saved["receipt_adjustments"] == {"certificate": "8.57", "coupon": "1.00"}
    page.click("#addOperationCta")
    page.click("#createOperationModeSwitch [data-operation-mode=receipt]")
    expect(page.locator("#createModal .bill-editor")).to_be_hidden()
    assert not errors


@pytest.mark.e2e
def test_scanned_certificate_with_shared_product(static_server_url, page_with_receipt_api_mock, expense_ledger, tmp_path):
    from tests.e2e.test_receipt_shares_e2e import _assign

    page = page_with_receipt_api_mock
    errors = editor(page, static_server_url, 390, expense_ledger)
    page.click("#scanReceiptCta")
    stub(page, GREEN)
    upload(page)
    page.click("#scanRun")
    _assign(page, page.locator("#scanRows .line-debt-btn").first, "Друг", "1", tmp_path, "payment-share")
    expect(page.locator("#scanDebtTotal")).to_contain_text("2,63")
    expect(page.locator("#scanDebtTotal")).to_contain_text("27,19")
    page.check("#scanConfirmed")
    page.click("#scanTransfer")
    expect(page.locator("#receiptScanDialog")).to_be_hidden()
    assert not errors
    split = expense_ledger.get(OPS + "/1/shares").json()
    assert split["total"] == 29.82 and split["personal"] == 27.19


@pytest.mark.e2e
def test_manual_certificate_on_scan_combines_with_discounts(static_server_url, page_with_receipt_api_mock, expense_ledger):
    page = page_with_receipt_api_mock
    errors = editor(page, static_server_url, 390, expense_ledger)
    page.click("#scanReceiptCta")
    stub(page, GREEN.replace("Подарочный сертифика 8.57", "ИТОГО СКИДКА −2.00")
         .replace("35.00 x1.000 35.00", "37.00 x1.000 37.00\nСкидка -1.25"))
    upload(page)
    page.click("#scanRun")
    page.click("#scanReview .bill-toggle")
    panel = page.locator("#scanPaymentPanel")
    panel.locator('[data-payment-kind="loyalty_points"]').click()
    panel.locator("input").fill("0,75")
    panel.locator('[data-payment-kind="certificate"]').click()
    panel.locator("input").fill("8.57")
    expect(page.locator("#scanDiscountStatus")).to_contain_text("Скидка совпадает")
    expect(page.locator("#scanTransfer")).to_contain_text("29,82")
    page.check("#scanConfirmed")
    page.click("#scanTransfer")
    expect(page.locator("#receiptScanDialog")).to_be_hidden()
    assert not errors
    saved = expense_ledger.get(OPS).json()["items"][0]
    assert saved["amount"] == "29.82" and saved["receipt_discrepancy"] == "0.00"
    assert saved["receipt_adjustments"] == {"loyalty_points": "0.75", "certificate": "8.57"}

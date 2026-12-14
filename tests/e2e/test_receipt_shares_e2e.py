from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect
from tests.e2e import test_receipt_scan_e2e as scan

static_server_url = scan.static_server_url
expense_ledger = scan.expense_ledger
page_with_receipt_api_mock = scan.page_with_receipt_api_mock


@pytest.mark.e2e
@pytest.mark.parametrize("width", [360, 1280])
def test_split_scan_and_reopen_saved_shares(static_server_url, page_with_receipt_api_mock, expense_ledger, width, tmp_path):
    page = page_with_receipt_api_mock
    page.set_viewport_size({"width": width, "height": 820})
    errors, created = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def api(route):
        req = route.request
        path = urlsplit(req.url).path
        if req.method == "GET" and path.endswith("/shares"):
            response = expense_ledger.get(path)
        elif req.method == "POST":
            headers = {key: value for key, value in req.headers.items() if key == "idempotency-key"}
            response = expense_ledger.post(path, json=req.post_data_json, headers=headers)
            if path.endswith("/operations") and response.is_success:
                created.append(response.json())
        else:
            return route.fallback()
        route.fulfill(status=response.status_code, json=response.json())

    page.route("**/api/v1/operations", api)
    page.route("**/api/v1/operations/*/shares", api)
    page.goto(static_server_url + "/static/index.html")
    scan._login(page)
    scan._ensure_categories_loaded(page)
    page.click("#scanReceiptCta")
    scan.stub(page, scan.TEXT)
    scan.upload(page)
    page.click("#scanRun")
    page.check("#scanConfirmed")
    page.check("#scanSplit")
    page.click("#scanTransfer")
    dialog = page.locator("#receiptShares")
    expect(dialog).to_be_visible()
    person = dialog.locator("form input")
    person.fill("Ира")
    person.press("Enter")
    dialog.locator("[data-line='0'] button").click()
    qty = dialog.locator("[data-line='0'] input")
    qty.fill("0,5")
    expect(dialog.locator("footer strong")).to_contain_text("6,12")
    dialog.locator("[data-line='0'] [data-step='1000']").click()
    expect(dialog.locator("footer strong")).to_contain_text("3,37")
    qty.fill("1")
    expect(dialog.locator("footer strong")).to_contain_text("4,75")
    person.fill("Саша")
    dialog.locator("form button").click()
    dialog.locator("[data-line='1'] button").click()
    expect(dialog.locator("footer strong")).to_contain_text("2,75")
    assert dialog.evaluate("e=>e.scrollWidth<=e.clientWidth && e.querySelector('main').scrollWidth<=e.clientWidth")
    assert dialog.evaluate("e=>e.querySelector('footer button').getBoundingClientRect().bottom<=e.getBoundingClientRect().bottom")
    dialog.screenshot(path=tmp_path / f"shares-{width}.png")
    dialog.locator("footer button").dblclick()
    expect(dialog.locator("h3")).to_have_text("Доли чека")
    assert len(expense_ledger.get("/api/v1/debts/cards").json()) == 2
    assert expense_ledger.get("/api/v1/operations/money-flow/summary").json()["expense_total"] == "7.50"
    dialog.locator("header button").click()
    assert len(created) == 1
    page.evaluate("""data => window.App.getRuntimeModule('operations').openOperationReceiptModal(data, {operationId:data.id})""", created[0])
    page.click("#showReceiptShares")
    expect(dialog.locator("h3")).to_have_text("Доли чека")
    expect(dialog.locator("main")).to_contain_text("2,75")
    expect(dialog.locator("footer button")).not_to_be_visible()
    assert not errors

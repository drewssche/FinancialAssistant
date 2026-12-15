from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect
from tests.e2e import test_receipt_scan_e2e as scan

static_server_url = scan.static_server_url
expense_ledger = scan.expense_ledger
page_with_receipt_api_mock = scan.page_with_receipt_api_mock


@pytest.mark.e2e
@pytest.mark.parametrize("width", [360, 1280])
def test_scan_saves_without_prompt_then_split_from_journal(
    static_server_url, page_with_receipt_api_mock, expense_ledger, width, tmp_path
):
    page = page_with_receipt_api_mock
    page.set_viewport_size({"width": width, "height": 820})
    operations, errors = _ledger_routes(page, expense_ledger)
    page.goto(static_server_url + "/static/index.html")
    scan._login(page)
    scan._ensure_categories_loaded(page)
    page.click("#scanReceiptCta")
    scan.stub(page, scan.TEXT)
    scan.upload(page)
    page.click("#scanRun")
    expect(page.locator("#scanRows .line-debt-btn").first).to_have_text("В долг")
    expect(page.locator("#scanReview .scan-confirm")).to_have_count(1)
    page.check("#scanConfirmed")
    page.locator("#receiptScanDialog").evaluate("el => el.scrollTop = el.scrollHeight")
    assert page.locator("#scanReview").evaluate("""form => {
        const confirm = form.querySelector('.scan-confirm').getBoundingClientRect();
        const footer = form.querySelector('footer').getBoundingClientRect();
        return footer.top - confirm.bottom >= 8;
    }""")
    page.locator("#receiptScanDialog").screenshot(path=tmp_path / f"review-{width}.png", animations="disabled")
    page.click("#scanTransfer")
    dialog = page.locator("#receiptShares")
    expect(page.locator("#receiptScanDialog")).to_be_hidden()
    expect(page.locator("#toastArea")).to_contain_text("Расход записан")
    expect(dialog).to_have_count(0)
    assert len(operations) == 1 and operations[0].status_code == 201
    assert expense_ledger.get("/api/v1/debts/cards?include_closed=true").json() == []
    if page.locator("#mobileNavToggleBtn").is_visible():
        page.click("#mobileNavToggleBtn")
    page.click('button[data-section="operations"]')
    receipt_id = operations[0].json()["id"]
    page.locator(f"#operationsBody button[data-receipt-view-id='{receipt_id}']").first.click()
    expect(page.locator("#showReceiptShares")).to_have_text("Разделить чек")
    page.click("#showReceiptShares")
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
    assert dialog.evaluate(
        "e=>e.querySelector('footer button').getBoundingClientRect().bottom<=e.getBoundingClientRect().bottom"
    )
    dialog.screenshot(path=tmp_path / f"shares-{width}.png")
    dialog.locator("footer button").dblclick()
    expect(dialog.locator("h3")).to_have_text("Доли чека")
    assert len(expense_ledger.get("/api/v1/debts/cards").json()) == 2
    assert expense_ledger.get("/api/v1/operations/money-flow/summary").json()["expense_total"] == "7.50"
    dialog.locator("header button").click()
    assert len(operations) == 1 and operations[0].status_code == 201
    expect(page.locator("#toastArea")).not_to_contain_text("Не удалось")
    page.locator("#operationReceiptModal .modal-card").screenshot(
        path=tmp_path / f"preview-{width}.png", animations="disabled"
    )
    page.click("#showReceiptShares")
    expect(dialog.locator("h3")).to_have_text("Доли чека")
    expect(dialog.locator("main")).to_contain_text("2,75")
    expect(dialog.locator("footer button")).not_to_be_visible()
    assert not errors


def _ledger_routes(page, ledger):
    operations = []
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def api(route):
        req = route.request
        path = urlsplit(req.url).path
        if req.method == "GET" and path != "/api/v1/operations":
            response = ledger.get(path)
        elif req.method in ("POST", "PATCH"):
            headers = {k: v for k, v in req.headers.items() if k == "idempotency-key"}
            response = ledger.request(req.method, path, json=req.post_data_json, headers=headers)
            if not path.endswith("/shares"):
                operations.append(response)
        else:
            return route.fallback()
        route.fulfill(status=response.status_code, json=response.json())

    page.route("**/api/v1/operations", api)
    page.route("**/api/v1/operations/1", api)
    page.route("**/api/v1/operations/*/shares", api)
    page.route("**/api/v1/operations/money-flow**", api)
    page.route("**/api/v1/debts/contacts", api)
    page.route("**/api/v1/plans", lambda route: route.fulfill(json={"items": []}))
    page.route("**/api/v1/plans/history", lambda route: route.fulfill(json={"items": []}))
    page.route(
        "**/api/v1/plans/forecast?*",
        lambda route: route.fulfill(
            json={
                "income_total": "0",
                "expense_total": "0",
                "occurrences_count": 0,
                "overdue_count": 0,
            }
        ),
    )
    page.route(
        "**/api/v1/dashboard/analytics/highlights**",
        lambda route: route.fulfill(
            json={
                "income_total": "0",
                "expense_total": "0",
                "operations_count": 0,
                "category_breakdown": [],
                "top_categories": [],
                "top_positions": [],
                "frequent_positions": [],
                "price_increases": [],
            }
        ),
    )
    return operations, errors


def _assign(page, button, name, qty, tmp_path, label):
    button.click()
    dialog = page.locator("#receiptLineDebts")
    expect(dialog).to_be_visible()
    dialog.get_by_placeholder("Имя").last.fill(name)
    dialog.locator("[inputmode=decimal]").last.fill(qty)
    expect(dialog.locator("button[type=submit]")).to_be_enabled()
    assert dialog.evaluate(
        'd=>[d,d.querySelector("section"),...d.querySelectorAll(".ld-person")].every(e=>e.scrollWidth<=e.clientWidth+1)'
    )
    dialog.screenshot(path=tmp_path / f"{label}.png", animations="disabled")
    dialog.locator("button[type=submit]").click()
    expect(button).to_contain_text(name)


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 1280])
def test_inline_scan_and_transfer_to_draft(
    static_server_url, page_with_receipt_api_mock, expense_ledger, width, tmp_path
):
    page = page_with_receipt_api_mock
    operations, errors = _ledger_routes(page, expense_ledger)
    page.set_default_timeout(8000)
    direct = width == 320
    if direct:
        page.set_viewport_size({"width": width, "height": 740})
        page.goto(static_server_url + "/static/index.html")
        scan._login(page)
        scan._ensure_categories_loaded(page)
        page.click("#scanReceiptCta")
    else:
        scan.start(page, static_server_url, width)
    scan.stub(page)
    scan.upload(page)
    page.click("#scanRun")
    first = page.locator(".scan-row").first
    btn = first.locator(".line-debt-btn")
    expect(btn).to_have_text("В долг")
    page.locator("#scanRows").evaluate("el => el.scrollIntoView({block:'center'})")
    page.locator("#scanRows").screenshot(path=tmp_path / f"scan-start-{width}.png", animations="disabled")
    was_open = first.evaluate("r=>r.open")
    _assign(page, btn, "Лена", "1", tmp_path, f"scan-picker-{width}")
    assert first.evaluate("r=>r.open") == was_open
    expect(btn).to_contain_text("2,75")
    expect(page.locator("#scanReview .scan-confirm")).to_have_count(1)
    page.locator(".scan-row").nth(1).locator("summary").click()
    page.locator(".scan-row").nth(1).locator('[data-scan-field="name"]').focus()
    second_btn = page.locator(".scan-row").nth(1).locator(".line-debt-btn")
    _assign(page, second_btn, "Лена", "1", tmp_path, f"scan-second-{width}")
    expect(page.locator("#scanDebtTotal")).to_contain_text("4,75")
    page.locator(".scan-row").nth(1).locator("summary").click()
    page.locator("#scanConfirmed").check()
    page.locator("#scanRows").screenshot(path=tmp_path / f"scan-lines-{width}.png", animations="disabled")
    page.click("#scanTransfer")
    if not direct:
        expect(page.locator("#receiptItemsList .line-debt-btn").first).to_contain_text("Лена")
        expect(page.locator("#createModal .line-debt-summary")).to_contain_text("4,75")
        page.click("#submitCreateOperationBtn")
    expect(page.locator("#receiptScanDialog")).to_be_hidden()
    expect(page.locator("#receiptShares")).to_have_count(0)
    assert len(operations) == 1 and operations[0].status_code == 201, [r.text[:500] for r in operations]
    receipt = operations[0].json()
    url = f"/api/v1/operations/{receipt['id']}"
    (share,) = expense_ledger.get(url + "/shares").json()["shares"]
    assert share["amount"] == 4.75 and len(share["parts"]) == 2
    attachment = expense_ledger.get(url + "/receipt-scan")
    assert attachment.status_code == 200 and "debt_shares" not in attachment.text
    page.route("**" + url + "/receipt-scan", lambda route: route.fulfill(json=attachment.json()))
    page.evaluate(
        "op=>window.App.getRuntimeModule('operation-modal').openEditModal(op)", expense_ledger.get(url).json()
    )
    page.click("#openSavedReceiptScan")
    expect(page.locator("#scanDebtTotal")).to_contain_text("4,75")
    expect(page.locator("#scanRows .line-debt-btn").first).to_contain_text("Лена")
    assert not errors


@pytest.mark.e2e
def test_repeat_item_keeps_shop_but_not_borrower(static_server_url, page_with_receipt_api_mock, tmp_path):
    page = page_with_receipt_api_mock
    page.set_default_timeout(6000)
    page.goto(static_server_url + "/static/index.html")
    scan._login(page)
    scan._ensure_categories_loaded(page)
    page.click("#addOperationCta")
    page.click("#createOperationModeSwitch [data-operation-mode=receipt]")
    rows = page.locator("#receiptItemsList .receipt-item-row")
    scan.receipt_fixtures._expand_receipt_row(rows.first)
    rows.first.locator('[data-receipt-field="shop_name"]').fill("Соседи")
    rows.first.locator('[data-receipt-field="name"]').fill("Лимонад")
    rows.first.locator('[data-receipt-create-name="Лимонад"]').click()
    rows.first.locator('[data-receipt-field="unit_price"]').fill("2.35")
    _assign(page, rows.first.locator(".line-debt-btn"), "Ира", "1", tmp_path, "single")
    second = rows.nth(1)
    second.locator('[data-receipt-field="name"]').click()
    second.locator('.receipt-name-picker .chip-btn:has-text("Лимонад")').click()
    expect(second.locator('.line-debt-btn')).to_have_text("В долг")
    expect(rows.first.locator('.line-debt-btn')).to_contain_text("Ира")
    expect(second.locator('[data-receipt-field="shop_name"]')).to_have_value("Соседи")


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 360, 1024, 1280])
def test_manual_multi_person_and_edit(static_server_url, page_with_receipt_api_mock, expense_ledger, width, tmp_path):
    page = page_with_receipt_api_mock
    operations, errors = _ledger_routes(page, expense_ledger)
    page.set_default_timeout(8000)
    page.set_viewport_size({"width": width, "height": 840})
    page.goto(static_server_url + "/static/index.html")
    scan._login(page)
    scan._ensure_categories_loaded(page)
    page.click("#addOperationCta")
    page.click("#createOperationModeSwitch [data-operation-mode=receipt]")
    row = page.locator("#receiptItemsList .receipt-item-row").first
    expect(row.locator(".line-debt-btn")).to_be_hidden()
    row.locator('[data-receipt-field="name"]').fill("Колбаски Фелино мини")
    page.click("#createTitle")
    row.locator('[data-receipt-field="quantity"]').fill("3")
    row.locator('[data-receipt-field="unit_price"]').fill("6.46")
    btn = row.locator(".line-debt-btn")
    _assign(page, btn, "Оксана", "1", tmp_path, f"manual-picker-{width}")
    btn.click()
    dialog = page.locator("#receiptLineDebts")
    dialog.locator("[data-more]").click()
    dialog.get_by_placeholder("Имя").last.fill("оксана")
    save = dialog.locator("button[type=submit]")
    expect(save).to_be_disabled()
    dialog.get_by_placeholder("Имя").last.fill("Саид")
    dialog.locator("[inputmode=decimal]").last.fill("3")
    expect(save).to_be_disabled()
    dialog.locator("[inputmode=decimal]").last.fill("1")
    dialog.screenshot(path=tmp_path / f"multi-{width}.png", animations="disabled")
    save.click()
    expect(btn).to_contain_text("Саид")
    row.locator('[data-receipt-field="unit_price"]').fill("6.50")
    expect(btn).to_contain_text("6,50")
    expect(page.locator("#createModal .line-debt-summary")).to_contain_text("13,00")
    assert row.evaluate("r=>r.scrollWidth<=r.clientWidth+1")
    assert row.evaluate("""r => {
        const box = sel => r.querySelector(sel).getBoundingClientRect();
        const price = box('[data-receipt-field="unit_price"]'), qty = box('[data-receipt-field="quantity"]');
        const button = box('.line-debt-btn'), remove = box('.receipt-remove-btn');
        return qty.left - price.right >= 8 && Math.abs(qty.top - price.top) < 5 &&
          button.top - Math.max(price.bottom, qty.bottom, remove.bottom) >= 7 &&
          r.getBoundingClientRect().right - button.right >= 9;
    }""")
    row.screenshot(path=tmp_path / f"row-{width}.png", animations="disabled")
    page.click("#submitCreateOperationBtn")
    expect(page.locator("#createModal")).to_be_hidden()
    assert operations[0].status_code == 201, operations[0].text
    expect(page.locator("#toastArea")).to_contain_text("Операция добавлена")
    page.locator("#toastArea .toast-close").last.click()
    item = operations[0].json()
    page.evaluate("op=>window.App.getRuntimeModule('operation-modal').openEditModal(op)", item)
    binding = page.locator("#editReceiptItemsList .line-debt-btn").first
    expect(binding).to_contain_text("Оксана")
    binding.click()
    dialog.locator("input[inputmode=decimal]").first.fill("0,5")
    save.click()
    expect(binding).to_contain_text("3,25")
    expect(page.locator("#toastArea")).not_to_contain_text("Ошибка")
    page.locator("#editModal .modal-card").screenshot(path=tmp_path / f"edit-{width}.png", animations="disabled")
    with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/operations/1")):
        page.click("#submitEditOperationBtn")
    assert len(operations) == 2 and operations[1].status_code == 200, [r.text[:300] for r in operations]
    data = expense_ledger.get("/api/v1/operations/1/shares").json()
    assert data["personal"] == 9.75
    assert len(data["shares"]) == 2
    assert expense_ledger.get("/api/v1/operations/money-flow").json()["total"] == 1
    assert not errors


@pytest.mark.e2e
def test_existing_receipt_assign_then_cancel_and_confirm_removal(
    static_server_url, page_with_receipt_api_mock, expense_ledger, tmp_path
):
    page = page_with_receipt_api_mock
    operations, errors = _ledger_routes(page, expense_ledger)
    page.set_default_timeout(8000)
    saved = expense_ledger.post(
        "/api/v1/operations",
        json={
            "kind": "expense",
            "operation_date": "2026-12-14",
            "receipt_items": [
                {
                    "name": "Сыр",
                    "quantity": "0.4",
                    "unit_price": "19.65",
                    "sale_unit": "kg",
                    "package_quantity": None,
                    "package_unit": None,
                }
            ],
        },
    )
    assert saved.status_code == 201, saved.text
    page.set_viewport_size({"width": 390, "height": 800})
    page.goto(static_server_url + "/static/index.html")
    scan._login(page)
    scan._ensure_categories_loaded(page)
    page.evaluate("op=>window.App.getRuntimeModule('operation-modal').openEditModal(op)", saved.json())
    button = page.locator("#editReceiptItemsList .line-debt-btn").first
    _assign(page, button, "Лена", "0,2", tmp_path, "weight-390")
    expect(button).to_contain_text("3,93")
    with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/operations/1")):
        page.click("#submitEditOperationBtn")
    assert operations[0].status_code == 200, operations[0].text
    page.wait_for_function("()=>!!window.App.state.editSplitVersion")
    button.click()
    dialog = page.locator("#receiptLineDebts")
    dialog.get_by_role("button", name="Убрать участника").click()
    dialog.get_by_role("button", name="Оставить себе").click()
    page.click("#submitEditOperationBtn")
    expect(page.locator("#confirmText")).to_contain_text("Лена")
    page.click("#confirmCancelBtn")
    assert len(operations) == 1
    assert expense_ledger.get("/api/v1/operations/1/shares").json()["personal"] == 3.93
    page.click("#submitEditOperationBtn")
    with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/operations/1")):
        page.click("#confirmDeleteBtn")
    assert operations[1].status_code == 200, operations[1].text
    assert expense_ledger.get("/api/v1/operations/1/shares").json()["personal"] == 7.86
    assert expense_ledger.get("/api/v1/debts/cards").json() == []
    assert not errors


@pytest.mark.e2e
@pytest.mark.parametrize("width", [360, 1280])
def test_receipt_paid_for_me_is_visible_without_a_second_debit(
    static_server_url, page_with_receipt_api_mock, expense_ledger, width, tmp_path
):
    from contextlib import contextmanager
    from app.db.models import DebtIssuance
    from app.db.session import get_db
    from app.main import app

    page = page_with_receipt_api_mock
    _, errors = _ledger_routes(page, expense_ledger)
    page.set_viewport_size({"width": width, "height": 820})
    page.set_default_timeout(8000)
    saved = expense_ledger.post("/api/v1/operations", json={
        "kind": "expense", "operation_date": "2026-08-10",
        "receipt_items": [{"name": "Лимонад", "quantity": 2, "unit_price": "3.75", "shop_name": "Лавка"}],
    }).json()
    loan = expense_ledger.post("/api/v1/debts", json={
        "start_date": "2026-08-10", "direction": "borrow", "counterparty": "Женя", "principal": "3.75",
    }).json()
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.query(DebtIssuance).filter_by(debt_id=loan["id"]).one().receipt_operation_id = saved["id"]
        db.commit()
    flow, = expense_ledger.get("/api/v1/operations/money-flow?source=operation").json()["items"]
    detail = expense_ledger.get(f"/api/v1/operations/{saved['id']}").json()
    page.goto(static_server_url + "/static/index.html")
    scan._login(page)
    scan._ensure_categories_loaded(page)
    text = page.evaluate("row => window.App.core.createMoneyFlowRow(row).textContent", flow)
    assert "За меня" in text and "7,50" in text and "Ушло" not in text
    page.evaluate("""row => window.App.getRuntimeModule('operations').openOperationReceiptModal(
        {...row, operation_date: row.event_date}, { operationId: row.source_id })""", flow)
    expect(page.locator("#operationReceiptMeta")).to_contain_text("7,50")
    page.click("#showReceiptShares")
    dialog = page.locator("#receiptShares")
    expect(dialog.locator("main")).to_contain_text("3,75")
    expect(dialog.locator("main")).to_contain_text("Женя")
    expect(dialog.locator("footer button")).not_to_be_visible()
    assert dialog.evaluate("e=>e.scrollWidth<=e.clientWidth && e.querySelector('main').scrollWidth<=e.clientWidth")
    dialog.screenshot(path=tmp_path / f"payer-{width}.png")
    dialog.locator("header button").click()
    page.keyboard.press("Escape")
    page.evaluate("op=>window.App.getRuntimeModule('operation-modal').openEditModal(op)", detail)
    expect(page.locator(".line-debt-summary:visible")).to_contain_text("Женя")
    expect(page.locator("#editReceiptItemsList .line-debt-btn:visible")).to_have_count(0)
    assert not errors

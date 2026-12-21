"""Previous purchases should inform entry without mutating a draft or OCR data."""
import pytest
from playwright.sync_api import expect

from tests.e2e import test_receipt_picker_store_scope_e2e as picker_fixtures
from tests.e2e.test_operation_editor_ux_e2e import open_editor
from tests.e2e.test_receipt_scan_catalog_e2e import PIZZA, seed_catalog, open_scan_row, start, stub, upload

pytestmark = pytest.mark.e2e
static_server_url = picker_fixtures.static_server_url
page_with_receipt_api_mock = picker_fixtures.page_with_receipt_api_mock


def references(page):
    requests = []
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def lookup(route):
        query = route.request.post_data_json
        requests.append(query)
        if query.get("category_id") == 102:
            return route.fulfill(json=[])
        row = dict(operation_date="2026-10-01", currency="USD", base_currency="BYN",
                   amount="23.00", base_amount="71.30", note="Комиссия <b>1 USD</b>")
        if query.get("template_id"):
            row.update(currency="BYN", amount="4.80", quantity="2", base_amount="4.80",
                       sale_unit=query.get("sale_unit") or "piece", shop_name=query["shop_name"], discount="0.40")
        route.fulfill(json=[row, dict(row, operation_date="2026-09-01", note="Вторая запись")])

    page.route("**/api/v1/operations/entry-history", lookup)
    return requests, errors


@pytest.mark.parametrize("width", [320, 1440])
def test_previous_expense_explicit_actions_undo_and_context(static_server_url, page_with_receipt_api_mock, width):
    p = page_with_receipt_api_mock
    requests, errors = references(p)
    open_editor(p, static_server_url, width)
    p.fill("#opAmount", "7")
    date = p.input_value("#opDate")
    p.click("#opCategorySearch")
    p.locator('#opCategoryAll [data-category-id="101"]').click()
    host = p.locator("#createModal .operation-basic-fields .entry-history")
    expect(host).to_be_visible()
    assert requests[-1]["category_id"] == 101
    expect(host).to_contain_text("23,00 USD")
    expect(p.locator("#opCurrency")).to_have_value("BYN")
    host.locator('[data-past="toggle"]').click()
    expect(host).to_contain_text("71,30 BYN")
    expect(host).to_contain_text("Комиссия <b>1 USD</b>")
    expect(host.locator(".entry-history-info b")).to_have_count(0)
    assert p.locator("#createModal .modal-card").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    p.screenshot(path=f"/tmp/fa-history-category-{width}.png")
    host.locator('[data-past="take"]').click()
    expect(p.locator("#opCurrency")).to_have_value("USD")
    assert float(p.input_value("#opAmount").replace(",", ".")) == 23
    host.locator('[data-past="undo"]').click()
    expect(p.locator("#opCurrency")).to_have_value("BYN")
    assert float(p.input_value("#opAmount").replace(",", ".")) == 7
    p.evaluate("() => { document.querySelector('#opNote').value='Свой текст'; document.querySelector('#opTags').value='мой'; }")
    host.locator('[data-past="toggle"]').click()
    host.locator('[data-past="row:1"]').click()
    host.locator('[data-past="note"]').click()
    expect(p.locator("#opNote")).to_have_value("Свой текст · Вторая запись")
    host.locator('[data-past="undo"]').click()
    expect(p.locator("#opNote")).to_have_value("Свой текст")
    expect(p.locator("#opTags")).to_have_value("мой")
    expect(p.locator("#opDate")).to_have_value(date)
    p.fill("#opCategorySearch", "Транс")
    p.locator('#opCategoryAll [data-category-id="102"]').click()
    expect(host).to_be_hidden()
    assert not errors


@pytest.mark.parametrize("width", [320, 1440])
def test_receipt_source_stack_and_item_reference(static_server_url, page_with_receipt_api_mock, width):
    p = page_with_receipt_api_mock
    requests, errors = references(p)
    open_editor(p, static_server_url, width)
    p.locator('#createOperationModeSwitch [data-operation-mode="receipt"]').click()
    store = p.locator('#createModal [data-receipt-store]')
    store.fill("GGsel")
    store.blur()
    expect(p.locator('#receiptItemsList [data-receipt-field="name"]').first).to_have_attribute(
        "placeholder", "Пополнение Steam · продавец")
    p.evaluate("""() => {
      const m=window.App.getRuntimeModule('operation-modal');
      window.App.state.createReceiptItems=[m.createReceiptDraft({name:'Пополнение Steam',product_id:401,
        template_id:501,shop_name:'GGsel',sale_unit:'piece',quantity:1,unit_price:10})];
      m.renderReceiptItems('create');m.renderReceiptSummary('create');
    }""")
    expect(p.locator("#createModal .op-source-heading .op-mark-steam")).to_be_visible()
    host = p.locator("#receiptItemsList .receipt-item-row").first.locator(".entry-history")
    expect(host).to_be_visible()
    assert requests[-1]["template_id"] == 501
    assert requests[-1]["shop_name"] == "GGsel"
    expect(host).to_contain_text("2,40 BYN/шт.")
    host.locator('[data-past="toggle"]').click()
    expect(host.locator('[data-past="take"]')).to_have_count(0)
    p.screenshot(path=f"/tmp/fa-history-receipt-{width}.png")
    assert p.locator("#createModal .modal-card").evaluate("n=>n.scrollWidth<=n.clientWidth+1")
    def journal(route):
        path = route.request.url.split("?")[0]
        if path.endswith("/summary"):
            return route.fulfill(json={"total": 1, "income_total": "0", "expense_total": "40", "balance": "-40"})
        if path.endswith("/bounds"):
            return route.fulfill(json={"first_date": "2026-10-01", "last_date": "2026-10-01"})
        items = [{"shop_name": shop, "name": "Товар"} for shop in ("Green", " green ", "GGsel", "Ozon", "Маяк")]
        op = dict(id="operation:7", source_kind="operation", source_id=7, event_date="2026-10-01",
                  flow_direction="outflow", category_name="Покупки", amount=40, currency="BYN", receipt_items=items)
        route.fulfill(json={"total": 1, "page": 1, "page_size": 100, "items": [op]})

    p.route("**/api/v1/operations/money-flow**", journal)
    p.click("#closeCreateModalBtn")
    p.evaluate('document.querySelector(\'button[data-section="operations"]\').click()')
    p.wait_for_selector("#operationsSection:not(.hidden)")
    event = p.locator('#operationsBody [data-money-flow-row-id="operation:7"]')
    marks = event.locator('[data-label="Источник"] .op-source-marks')
    expect(marks).to_have_attribute("aria-label", "Green · GGsel · Ozon · Маяк")
    expect(marks.locator(".op-source-mark")).to_have_count(4)
    expect(marks.locator(".op-mark-more")).to_have_text("+1")
    expect(marks).to_be_visible()
    event.screenshot(path=f"/tmp/fa-history-journal-{width}.png")
    assert not errors


@pytest.mark.parametrize("width", [390, 1440])
def test_scan_references_are_lazy_and_read_only(static_server_url, page_with_receipt_api_mock, width):
    p = page_with_receipt_api_mock
    start(p, static_server_url, width)
    seed_catalog(p)
    stub(p, PIZZA)
    requests, errors = references(p)
    upload(p)
    p.click("#scanRun")
    row = p.locator(".scan-row").first
    open_scan_row(row)
    row.locator("[data-scan-field=name]").focus()
    row.locator(".receipt-template-suggestion").first.click()
    host = row.locator(".entry-history")
    expect(host).to_be_visible()
    assert requests[-1]["template_id"] == 701 and requests[-1]["shop_name"] == "Соседи"
    host.locator('[data-past="toggle"]').click()
    expect(host).to_contain_text("Скидка на позицию")
    expect(host.locator(".entry-history-actions")).to_have_count(0)
    expect(row.locator("[data-scan-field=price]")).to_have_value("4.99")
    expect(row.locator("[data-scan-field=total]")).to_have_value("4.99")
    assert p.locator("#receiptScanDialog").evaluate("n=>n.scrollWidth<=n.clientWidth+1")
    p.screenshot(path=f"/tmp/fa-history-scan-{width}.png")
    assert not errors


@pytest.mark.parametrize("width", [320, 1440])
def test_edit_history_excludes_current_and_source_image_has_priority(static_server_url, page_with_receipt_api_mock, width):
    p = page_with_receipt_api_mock
    requests, errors = references(p)
    open_editor(p, static_server_url, width)
    p.click("#closeCreateModalBtn")
    p.route("**/api/v1/operations/media/88/thumb", lambda route: route.fulfill(
        content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"></svg>'))
    p.evaluate("""async () => {
        await window.App.getRuntimeModule('operation-modal').openEditModal({
            id:123, kind:'expense', amount:'23.79', original_amount:'23.79', currency:'BYN',
            operation_date:'2026-12-19', category_id:101, receipt_items:[
                {name:'Продукты',shop_name:'Green',source_image_id:88,quantity:'1',unit_price:'23.79',
                 line_total:'23.79',sale_unit:'piece',category_id:101,template_id:501,product_id:401}
            ]
        });
    }""")
    expect(p.locator('#editModal .op-source-heading .op-source-mark.is-loaded')).to_be_visible()
    expect(p.locator('#editModal .receipt-item-row .entry-history').first).to_be_visible()
    assert requests[-1]['exclude_operation_id'] == 123
    assert requests[-1]['as_of'] == "2026-12-19"
    assert p.locator('#editModal .modal-card').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    assert not errors

import pytest
from playwright.sync_api import expect

from tests.e2e import test_catalog_product_layout_e2e as catalog
from tests.e2e import test_operation_editor_ux_e2e as editor
from tests.e2e.test_receipt_picker_store_scope_e2e import _expand_receipt_row

static_server_url = editor.static_server_url
page_with_receipt_api_mock = editor.page_with_receipt_api_mock
catalog_page = catalog.catalog_page
pytestmark = pytest.mark.e2e
URL = "**/api/v1/operations/purpose-tags"
TAGS = ["дом", "др-2026", "кофемашина", "нг-2027", "подарок девушке"]


@pytest.mark.parametrize(("width", "page_with_receipt_api_mock"), [
    (360, {"is_mobile": True, "has_touch": True}), (1280, {}),
], indirect=["page_with_receipt_api_mock"])
def test_choose_and_filter_without_losing_tags(static_server_url, page_with_receipt_api_mock, width, tmp_path):
    page = page_with_receipt_api_mock
    requests, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def tags(route):
        requests.append(route.request.url)
        route.fulfill(json={"items": TAGS + ["оченьдлинныйтег" * 3]})

    page.route(URL, tags)
    editor.open_editor(page, static_server_url, width)
    page.locator("#createModal .operation-note-details summary").click()
    field = page.locator("#opTags")
    popup = page.get_by_role("listbox", name="Существующие теги")
    assert not requests
    field.click()
    expect(popup).to_be_visible()
    expect(popup.get_by_role("option")).to_have_count(6)
    expect(field).to_have_attribute("aria-expanded", "true")
    page.screenshot(path=tmp_path / f"picker-{width}.png", animations="disabled")
    assert popup.evaluate("""p => {
        const f = document.querySelector('#opTags').getBoundingClientRect(), r = p.getBoundingClientRect();
        return r.x >= 0 && r.right <= innerWidth+1 && r.y >= 0 && r.bottom <= innerHeight+1
          && (r.bottom <= f.y || r.y >= f.bottom) && p.scrollWidth <= p.clientWidth+1;
    }""")
    tag = popup.get_by_role("option", name="#нг-2027")
    tag.tap() if width == 360 else tag.click()
    expect(field).to_have_value("нг-2027")
    expect(popup).to_be_hidden()
    field.click()
    expect(popup).to_be_visible()
    expect(tag).to_have_count(0)
    popup.get_by_role("option", name="#дом").click()
    expect(field).to_have_value("нг-2027, дом")
    field.fill("нг-2027, дом, #КОФ")
    expect(popup.get_by_role("option")).to_have_text(["#кофемашина"])
    field.press("ArrowDown")
    expect(popup.locator('[aria-selected=true]')).to_have_text("#кофемашина")
    field.press("Enter")
    expect(field).to_have_value("нг-2027, дом, кофемашина")
    field.fill("дом, , нг-2027")
    field.evaluate("el => el.setSelectionRange(5, 5)")
    page.keyboard.insert_text("коф")
    popup.get_by_role("option", name="#кофемашина").click()
    expect(field).to_have_value("дом, кофемашина, нг-2027")
    field.click()
    field.press("Escape")
    expect(popup).to_be_hidden()
    expect(page.locator("#createModal")).to_be_visible()
    field.fill("свой новый тег")
    expect(popup).to_be_hidden()
    field.press("Tab")
    expect(field).to_have_value("свой новый тег")
    assert len(requests) == 1
    assert not errors


def test_edit_append_and_catalog_tags(catalog_page):
    page = catalog_page
    page.route(URL, lambda r: r.fulfill(json={"items": TAGS}))
    page.evaluate("window.App.getRuntimeModule('operation-modal').openEditModal({id:73, kind:'expense',"
                  "currency:'BYN', amount:'5', operation_date:'2026-12-18', tags:['дом']})")
    field = page.locator("#editTags")
    field.click()
    expect(page.get_by_role("option", name="#дом", exact=True)).to_have_count(0)
    page.get_by_role("option", name="#нг-2027").click()
    expect(field).to_have_value("дом, нг-2027")
    field.click()
    page.locator("#closeEditModalBtn").click()
    expect(page.locator("#purchaseTagOptions")).to_have_count(0)
    page.evaluate("window.App.getRuntimeModule('catalog-products').openEditor(401)")
    page.locator("#catalogProductTagDetails:not([open]) summary").click()
    page.locator("#catalogProductTags").click()
    page.get_by_role("option", name="#кофемашина").click()
    expect(page.locator("#catalogProductTags")).to_have_value("кофемашина")


def test_receipt_row_choice_keeps_other_fields_and_manual_entry_on_error(static_server_url, page_with_receipt_api_mock):
    page = page_with_receipt_api_mock
    page.route(URL, lambda r: r.fulfill(json={"items": TAGS}))
    editor.open_editor(page, static_server_url, 1280)
    page.click("#createOperationModeSwitch [data-operation-mode=receipt]")
    row = page.locator(".receipt-item-row").first
    row.locator("[data-receipt-field=name]").fill("Магнит")
    row.locator("[data-receipt-create-name]").click()
    _expand_receipt_row(row)
    field = row.locator("[data-receipt-field=tags_input]")
    field.click()
    page.get_by_role("option", name="#подарок девушке").click()
    row.locator("[data-receipt-field=unit_price]").fill("118.20")
    read = "window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()"
    assert page.evaluate(read)[0]["tags"] == ["подарок девушке"]
    expect(page.locator("#opTags")).to_have_value("")
    page.evaluate("document.dispatchEvent(new CustomEvent('app:activity-changed'))")
    page.route(URL, lambda r: r.fulfill(status=503, json={"detail":"Ошибка"}))
    with page.expect_response("**/purpose-tags"):
        field.click()
    field.fill("подарок девушке, свой тег")
    expect(page.locator("#purchaseTagOptions")).to_be_hidden()
    assert page.evaluate(read)[0]["tags"] == ["подарок девушке", "свой тег"]

import base64
from io import BytesIO

import pytest
from PIL import Image
from playwright.sync_api import expect

from tests.e2e import test_receipt_picker_store_scope_e2e as fixtures
from tests.e2e.test_receipt_scan_e2e import open_scan_row, start, stub, upload
from tests.e2e.test_receipt_site_codes_e2e import TEXT

pytestmark = pytest.mark.e2e
static_server_url = fixtures.static_server_url
page_with_receipt_api_mock = fixtures.page_with_receipt_api_mock
CODE = '4811040140757'


def preview(code=CODE):
    return {'state': 'found', 'items': [{
        'name': 'Пельмени Бульварские', 'brand': 'Бульварские', 'size_label': '430 г',
        'url': 'https://world.openfoodfacts.org/product/' + code, 'source': 'Open Food Facts',
        'reference_only': True, 'barcode_preview': True, 'image_token': 'thumbnail',
        'matched_by': 'barcode', 'matched_code': code.zfill(14), 'site_selection': None}]}


def scan(page, url, handler, width=390, text=TEXT):
    page.route('**/catalog-products/lookup-codes', lambda r: r.fulfill(json={'items': [], 'auto_match': False}))
    page.route('**/catalog-products/lookup-site-codes', handler)
    start(page, url, width)
    stub(page, text)
    upload(page)
    page.click('#scanRun')
    row = page.locator('.scan-row').first
    expect(row).to_be_visible()
    return row


@pytest.mark.parametrize('width,state', [(320, 'unsupported'), (390, 'not_found'), (1440, 'unavailable')])
def test_closed_row_waits_then_shows_a_photo_without_altering_the_receipt(
        static_server_url, page_with_receipt_api_mock, tmp_path, width, state):
    p = page_with_receipt_api_mock
    calls = []

    def site(route):
        data = route.request.post_data_json
        calls.append(data)
        route.fulfill(json=preview() if data.get('barcode_preview') else {'items': [], 'state': state})

    photo = BytesIO()
    Image.new('RGB', (80, 80), 'lightblue').save(photo, 'JPEG')
    image = 'data:image/jpeg;base64,' + base64.b64encode(photo.getvalue()).decode()
    p.route('**/catalog-products/receipt-thumbnail', lambda r: r.fulfill(json={'image': image}))
    row = scan(p, static_server_url, site, width)
    p.wait_for_function("!!document.querySelector('.scan-codes-host')?.resumeBarcodePreview")
    assert len(calls) == 1
    open_scan_row(row)
    card = row.locator('.receipt-product-preview')
    expect(card.locator('img')).to_have_attribute('src', image)
    expect(card).to_contain_text('Open Food Facts')
    expect(card.get_by_role('link', name='Open Food Facts')).to_have_attribute('href', 'https://world.openfoodfacts.org/product/' + CODE)
    expect(card).to_contain_text('Бульварские · 430 г')
    expect(card).to_contain_text('Штрихкод совпадает')
    expect(card.locator('.receipt-preview-price')).to_have_count(0)
    expect(card.get_by_role('button', name='Связать с магазином')).to_have_count(0)
    expect(card.get_by_role('button', name='Обновить цену')).to_have_count(0)
    expect(row.locator('[data-scan-field=name]')).to_have_value('ООО «Либретик» Пельмени 430г')
    expect(row.locator('[data-scan-field=price]')).to_have_value('5.99')
    expect(p.locator('#scanShop')).to_have_value('Соседи')
    assert calls[1] == {'barcode_preview': True, 'codes': [{'kind': 'barcode', 'code': CODE}], 'shop_name': 'Соседи'}
    assert card.evaluate('el=>el.scrollWidth<=el.clientWidth+1')
    assert p.locator('#receiptScanDialog').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
    card.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
    card.screenshot(path=tmp_path / f'card-{width}.png')
    row.locator('summary').click()
    open_scan_row(row)
    expect(card).to_be_visible()
    assert len(calls) == 2
    p.locator('#scanConfirmed').check()
    p.click('#scanTransfer')
    payload = p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]")
    assert not payload['site_selection'] and float(payload['unit_price']) == 5.99
    expect(p.locator('#opAmount')).to_have_value('5.99')


def test_no_exact_match_then_stale_reference_cannot_replace_updated_product(static_server_url, page_with_receipt_api_mock):
    p = page_with_receipt_api_mock
    pending = []

    def site(route):
        data = route.request.post_data_json
        code = data['codes'][0]['code']
        if code == CODE and data.get('barcode_preview'):
            pending.append(route)
        elif code == '3017620422003':
            route.fulfill(json={'items': [{'name': 'Карточка магазина', 'site_selection': 'store-token'}]})
        else:
            route.fulfill(json={'items': [], 'state': 'not_found'})

    row = open_scan_row(scan(p, static_server_url, site, text=TEXT.replace(CODE, '4815996001223')))
    expect(row).to_contain_text('По штрихкоду товар не найден')
    expect(row.get_by_role('link', name='Поиск в интернете')).to_be_visible()
    field = row.get_by_role('textbox', name='Код товара', exact=True)
    field.fill(CODE)
    with p.expect_request(lambda r: r.url.endswith('/lookup-site-codes') and r.post_data_json.get('barcode_preview')):
        field.press('Enter')
    expect(row).to_contain_text('Ищу товар по штрихкоду')
    field.fill('3017620422003')
    expect(row).to_contain_text('Карточка магазина')
    pending[0].fulfill(json=preview())
    p.wait_for_load_state('networkidle')
    expect(row.locator('.receipt-product-preview')).to_contain_text('Карточка магазина')
    expect(row).not_to_contain_text('Open Food Facts')


def test_no_external_reference_for_retailer_code_even_after_a_miss(static_server_url, page_with_receipt_api_mock):
    p = page_with_receipt_api_mock
    calls = []

    def site(route):
        calls.append(route.request.post_data_json)
        route.fulfill(json={'items': [], 'state': 'not_found'})

    row = open_scan_row(scan(p, static_server_url, site, text=TEXT.replace(CODE, '2229644')))
    expect(row).to_contain_text('На сайте точных совпадений по коду не найдено')
    expect(row.get_by_role('button', name='Другие магазины')).to_have_count(0)
    assert len(calls) == 1 and calls[0]['codes'][0]['kind'] == 'retailer'


def test_approved_catalog_photo_after_store_miss_skips_public_search(static_server_url, page_with_receipt_api_mock):
    from tests.e2e.test_receipt_codes_e2e import CODE as barcode, FOUND, TEXT as milk, respond
    p = page_with_receipt_api_mock
    calls = []

    def site(route):
        calls.append(route.request.post_data_json)
        route.fulfill(json={'items': [], 'state': 'unsupported'})

    photo = BytesIO()
    Image.new('RGB', (60, 60), 'green').save(photo, 'WEBP')
    p.route('**/operations/media/912/thumb', lambda r: r.fulfill(body=photo.getvalue(), content_type='image/webp'))
    p.route('**/catalog-products/lookup-site-codes', site)
    start(p, static_server_url, 390)
    respond(p, [dict(FOUND, product_image_id=912, matched_entries=[{'kind': 'barcode', 'code': barcode}])])
    stub(p, milk)
    upload(p)
    p.click('#scanRun')
    row = open_scan_row(p.locator('.scan-row').first)
    card = row.locator('.receipt-product-preview')
    expect(card).to_contain_text('Ваш каталог')
    expect(card).to_contain_text('900 мл')
    card.scroll_into_view_if_needed()
    expect(card.locator('.catalog-media-thumb.is-loaded img')).to_be_visible()
    expect(card.get_by_role('button', name='Использовать название')).to_have_count(0)
    expect(row.locator('[data-scan-field=total]')).to_have_value('6.00')
    assert not any(call.get('barcode_preview') for call in calls)
    row.get_by_role('textbox', name='Код товара', exact=True).fill('')
    expect(card).to_have_count(0)

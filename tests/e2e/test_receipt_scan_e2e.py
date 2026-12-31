import ast
import base64
import json
from datetime import datetime
from pathlib import Path

import pytest
from playwright.sync_api import expect
from tests.api import test_catalog_product_linkage_api as catalog_fixtures
from tests.e2e import test_receipt_picker_store_scope_e2e as receipt_fixtures
from tests.e2e.test_modal_date_layout_e2e import DATE_METRICS
from tests.e2e.test_receipt_picker_store_scope_e2e import _login, _ensure_categories_loaded

static_server_url = receipt_fixtures.static_server_url
expense_ledger = catalog_fixtures.client
page_with_receipt_api_mock = receipt_fixtures.page_with_receipt_api_mock

TEXT='''ООО Тестовый магазин
№ ДОК 123
Молоко 1 л
4006381333931 3.00 x2.000 6.00
Скидка -0.50
Хлеб
4811040140757 2.00 x1.000 2.00
ИТОГО К ОПЛАТЕ 7.50
12.10.2026 18:24:04'''

def start(page,url,width=1440):
    page.set_viewport_size({'width':width,'height':1000})
    page.goto(url+'/static/index.html');_login(page);_ensure_categories_loaded(page)
    page.click('#addOperationCta');page.click('#createOperationModeSwitch [data-operation-mode=receipt]');page.click('#openReceiptScan')
    expect(page.locator('#receiptScanDialog')).to_be_visible()

def open_scan_row(row):
    if not row.evaluate('el => el.open'):
        row.locator('summary').click()
    return row


def is_receipt_lookup(request):
    # These POST endpoints retrieve product previews without saving the receipt.
    return request.method == "POST" and request.url.endswith((
        "/catalog-products/lookup-codes", "/catalog-products/lookup-site-codes", "/catalog-products/receipt-thumbnail",
    ))


def image(page, height=1600):
    value=page.evaluate('''height => {const c=document.createElement('canvas');c.width=1200;c.height=height;const x=c.getContext('2d');x.fillStyle='white';x.fillRect(0,0,1200,height);x.fillStyle='black';x.font='36px Arial';const lines=['ООО ТЕСТОВЫЙ МАГАЗИН','№ ДОК 123','МОЛОКО','3.00 x2.000 6.00','ХЛЕБ','2.00 x1.000 2.00','ИТОГО К ОПЛАТЕ 8.00','12.10.2026 18:24:04'];lines.forEach((s,i)=>x.fillText(s,80,120+i*90));return c.toDataURL('image/png').split(',')[1];}''',height)
    return {'name':'receipt.png','mimeType':'image/png','buffer':base64.b64decode(value)}

def upload(page):
    page.locator('#scanFile').set_input_files(image(page))
    expect(page.locator('#scanRun')).to_be_enabled()

def stub(page,text=TEXT):
    page.evaluate('''text=>{window.App.receiptScanEngine.recognize=()=>({cancel(){},promise:Promise.resolve({text,blocks:[]})});}''',text)

@pytest.mark.e2e
@pytest.mark.parametrize(("width", "page_with_receipt_api_mock"), [
    (320, {"is_mobile": True, "has_touch": True}), (1440, {}),
], indirect=["page_with_receipt_api_mock"])
def test_receipt_review_scroll_shortcuts(static_server_url, page_with_receipt_api_mock, width):
    page = page_with_receipt_api_mock
    start(page, static_server_url, width)
    stub(page)
    upload(page)
    nav = page.get_by_role("group", name="Прокрутка чека")
    expect(nav).to_be_hidden()
    page.click("#scanRun")
    expect(page.locator("#scanReview")).to_be_visible()
    page.set_viewport_size({"width": width, "height": 2400})
    expect(nav).to_be_hidden()

    page.set_viewport_size({"width": width, "height": 700})
    page.fill("#scanTotal", "7.51")
    for _ in range(9):
        page.click("#scanAddRow")
    expect(page.locator("#scanRows > .scan-row")).to_have_count(11)
    up = nav.get_by_role("button", name="К началу чека")
    down = nav.get_by_role("button", name="К концу чека")
    activate = (lambda button: button.tap()) if width == 320 else (lambda button: button.click())
    dialog = page.locator("#receiptScanDialog")
    outside_scroll = page.evaluate("window.scrollY")
    activate(up)
    expect(up).to_be_disabled()
    expect(page.locator("#scanDate")).to_be_in_viewport()
    assert dialog.evaluate("d => d.scrollTop") == 0
    footer_y = down.bounding_box()["y"]
    dialog.evaluate("d => d.scrollTop = (d.scrollHeight - d.clientHeight) / 2")
    expect(up).to_be_enabled()
    expect(down).to_be_enabled()
    assert abs(down.bounding_box()["y"] - footer_y) < 2
    activate(down)
    expect(down).to_be_disabled()
    assert dialog.evaluate("d => Math.abs(d.scrollHeight - d.clientHeight - d.scrollTop)") <= 1
    expect(page.locator("#scanConfirmed")).to_be_in_viewport()
    expect(page.locator("#scanConfirmed")).not_to_be_checked()
    expect(page.locator("#scanTransfer")).to_be_in_viewport()
    expect(page.locator("#scanTotal")).to_have_value("7.51")
    assert page.evaluate("window.scrollY") == outside_scroll

@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 1440])
def test_long_receipt_zoom_and_pan(static_server_url, page_with_receipt_api_mock, width):
    page = page_with_receipt_api_mock
    start(page, static_server_url, width)
    stub(page)
    page.locator('#scanFile').set_input_files(image(page, height=5600))
    expect(page.locator('#scanRun')).to_be_enabled()
    expect(page.locator('#scanZoomIn')).to_be_hidden()
    page.click('#scanRun')
    page.fill('#scanTotal', '7.51')
    if width == 320:
        page.get_by_role('button', name='Посмотреть чек').click()
    else:
        open_scan_row(page.locator('.scan-row').first)
    frame = page.locator('#scanImageFrame')
    photo = page.locator('#scanCanvas')
    level = page.locator('#scanZoomLevel')
    fit = page.get_by_role('button', name='Показать чек целиком')
    expect(level).to_be_visible()
    expect(level).to_have_text('100%')
    get_pixels = 'c => c.toDataURL("image/webp", 0.9)'
    original = photo.evaluate(get_pixels)
    frame.scroll_into_view_if_needed()
    bounds = frame.bounding_box()
    x = bounds['x'] + bounds['width'] / 2
    y = bounds['y'] + bounds['height'] / 3
    if width == 1440:
        before = photo.bounding_box()
        x = round(before['x'] + before['width'] * .75)
        y = round(y)
        anchor_x = (x - before['x']) / before['width']
        anchor_y = (y - before['y']) / before['height']
        page.mouse.move(x, y)
        page.mouse.wheel(0, -350)
        expect(level).to_have_text('201%')
        box = photo.bounding_box()
        assert box['x'] + box['width'] * anchor_x == pytest.approx(x, abs=1)
        assert box['y'] + box['height'] * anchor_y == pytest.approx(y, abs=1)
        # Drag the bottom edge into view, crossing the frame boundary.
        page.mouse.down()
        page.mouse.move(x, 0, steps=6)
        page.mouse.up()
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x, 0, steps=6)
        page.mouse.up()
        box = photo.bounding_box()
        assert box['y'] + box['height'] == pytest.approx(bounds['y'] + bounds['height'], abs=1)
        page.locator('#scanReview').hover(position={'x': 5, 'y': 5})
        scroll = page.locator('#receiptScanDialog').evaluate('d => d.scrollTop')
        page.mouse.wheel(0, 280)
        page.wait_for_function('previous => document.querySelector("#receiptScanDialog").scrollTop > previous', arg=scroll)
        expect(level).to_have_text('201%')
    else:
        page.get_by_role('button', name='Увеличить фото').click()
        expect(level).to_have_text('150%')
        frame.scroll_into_view_if_needed()
        bounds = frame.bounding_box()
        y = bounds['y'] + bounds['height'] / 2
        before = photo.bounding_box()
        touch = page.context.new_cdp_session(page)
        for action, points in [('touchStart', [{'x': x, 'y': y}]), ('touchMove', [{'x': x, 'y': y-75}]), ('touchEnd', [])]:
            touch.send('Input.dispatchTouchEvent', {'type': action, 'touchPoints': points})
        assert photo.bounding_box()['y'] == pytest.approx(before['y'] - 75, abs=1)
    fit.click()
    expect(level).to_have_text('100%')
    expect(fit).to_be_disabled()
    assert photo.evaluate(get_pixels) == original
    expect(page.locator('#scanTotal')).to_have_value('7.51')
    photo.click()
    expect(level).to_have_text('200%')
    if width == 320:
        page.get_by_role('button', name='Вернуться к позициям').click()
    page.click('#scanBack')
    expect(level).to_be_hidden()
    assert photo.evaluate('c => getComputedStyle(c).transform') == 'none'
    page.click('#scanRun')
    expect(level).to_have_text('100%')

@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 800, 1280])
def test_missing_scan_date_shortcuts(static_server_url, page_with_receipt_api_mock, width):
    page = page_with_receipt_api_mock
    page.clock.set_fixed_time(datetime.fromisoformat('2026-11-30T21:05:00+00:00'))
    start(page, static_server_url, width)
    page.evaluate("window.App.state.preferences.data.ui.timezone = 'Europe/Minsk'")
    stub(page, TEXT.rsplit('\n', 1)[0])
    upload(page)
    page.click('#scanRun')
    review = page.locator('#scanReview')
    field = review.get_by_label('Дата покупки', exact=True)
    today = review.get_by_role('button', name='Сегодня')
    expect(field).to_have_value('')
    expect(today).to_have_attribute('title', 'Сегодня')
    today.click()
    expect(field).to_have_value('2026-12-01')
    assert field.evaluate(DATE_METRICS)['fits']
    field.fill('')
    previous = review.get_by_role('button', name='Предыдущий день')
    following = review.get_by_role('button', name='Следующий день')
    previous.click()
    expect(field).to_have_value('2026-11-30')
    following.click()
    expect(field).to_have_value('2026-12-01')
    field.fill('2026-10-15')
    page.locator('#scanConfirmed').check()
    today.focus()
    today.press('Enter')
    expect(field).to_have_value('2026-12-01')
    expect(page.locator('#scanConfirmed')).not_to_be_checked()
    expect(page.locator('#scanTransfer')).to_be_disabled()
    expect(review.get_by_role('button', name='Открыть календарь')).to_be_visible()
    assert page.locator('#receiptScanDialog').evaluate('n => n.scrollWidth <= n.clientWidth + 1')
    page.locator('#scanConfirmed').check()
    page.click('#scanTransfer')
    expect(page.locator('#opDate')).to_have_value('2026-12-01')

@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,390,1024,1100,1440])
def test_scan_review_to_unsaved_operation(static_server_url,page_with_receipt_api_mock,width):
    page=page_with_receipt_api_mock;errors=[];writes=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('request', lambda r: writes.append(r.url) if r.method in ['POST','PUT','PATCH','DELETE']
            and '/api/v1/operations' in r.url and not is_receipt_lookup(r) else None)
    start(page,static_server_url,width);stub(page);upload(page)
    page.screenshot(path=f'/tmp/fa-ocr-crop-{width}.png')
    page.click('#scanRun');expect(page.locator('#scanReview')).to_be_visible()
    expect(page.locator('#scanDiscountReview')).to_have_js_property('open', False)
    expect(page.locator('#scanDiscountLabel')).to_contain_text('0,50 BYN')
    page.click('#scanDiscountLabel')
    expect(page.locator('#scanPrintedDiscount')).to_be_visible()
    page.click('#scanDiscountLabel')
    expect(page.locator('#scanRows .scan-row')).to_have_count(2)
    expect(page.locator('#scanTransfer')).to_be_disabled()
    expect(page.get_by_role('button',name='Перенести в черновик')).to_be_visible()
    expect(page.locator('#scanDate')).to_have_value('2026-10-12')
    rows = page.locator('#scanRows .scan-row')
    expect(rows.locator('summary').first).to_contain_text('2 × 3,00 · скидка 0,50 BYN')
    expect(rows.locator('summary').first).to_contain_text('5,50 BYN')
    expect(page.locator('#scanRows details[open]')).to_have_count(0)
    expect(page.locator('#scanNextIssue')).to_be_hidden()
    assert rows.first.bounding_box()['height'] < 100
    assert rows.first.bounding_box()['y'] < page.viewport_size['height']
    page.screenshot(path=f'/tmp/fa-ocr-review-{width}.png')
    assert page.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    page.locator('#scanConfirmed').check();expect(page.locator('#scanTransfer')).to_be_enabled()
    page.click('#scanTransfer');expect(page.locator('#receiptScanDialog')).not_to_be_visible()
    payload=page.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    assert len(payload)==2 and payload[0]['name']=='Молоко 1 л'
    assert payload[0]['quantity']=='2' and payload[0]['discount_mode']=='amount'
    assert float(payload[0]['discount_value'])==.5 and payload[0]['package_unit'] is None
    assert not payload[0].get('note')
    assert payload[0].get('template_id') is None and payload[0].get('variant_id') is None
    expect(page.locator('#opAmount')).to_have_value('7.50')
    expect(page.locator('#opDate')).to_have_value('2026-10-12')
    # Review survives closing and follows edits made in the operation.
    page.click('#openReceiptScan')
    expect(page.locator('#scanReview')).to_be_visible()
    expect(page.locator('#scanTotal')).to_have_value('7.50')
    page.locator('#scanConfirmed').check();page.click('#scanTransfer')
    expect(page.locator('#scanReplaceOperation')).to_be_visible()
    page.click('#scanReplaceNo');page.click('#scanClose')
    assert page.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()") == payload
    assert writes==[] and errors==[]

@pytest.mark.e2e
@pytest.mark.parametrize('engine,width',[('local',320),('rapid',1440)])
def test_retry_empty_scan_reuses_photo_and_preserves_metadata(static_server_url,page_with_receipt_api_mock,engine,width):
    page=page_with_receipt_api_mock
    requests=[]
    page.route('**/api/v1/receipt-ocr/status',lambda r:r.fulfill(json={'available':True}))
    def remote(route):
        requests.append(route.request.post_data_buffer)
        route.fulfill(json={'text':TEXT if len(requests)>1 else 'ООО Магазин'})
    page.route('**/api/v1/receipt-ocr/recognize',remote)
    start(page,static_server_url,width)
    page.locator(f'[data-choice-for="scanEngine"] [data-choice="{engine}"]').click()
    page.evaluate("""text=>{
      window.scanWidths=[];
      window.App.receiptScanEngine.recognize=canvas=>{
        scanWidths.push(canvas.width);
        return {cancel(){},promise:Promise.resolve({text:scanWidths.length===1?'ООО Магазин':text})};
      };
    }""",TEXT)
    upload(page);page.click('#scanRun')
    retry=page.get_by_role('button',name='Распознать ещё раз')
    expect(retry).to_be_visible()
    assert page.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    page.fill('#scanShop','Мой магазин')
    page.fill('#scanDate','2026-11-13')
    page.locator('[data-choice-for="scanCurrency"] [data-choice="EUR"]').click()
    retry.click()
    expect(page.locator('#scanRows .scan-row')).to_have_count(2)
    expect(retry).to_be_hidden()
    expect(page.locator('#scanDate')).to_have_value('2026-11-13')
    expect(page.locator('#scanShop')).to_have_value('Мой магазин')
    expect(page.locator('#scanTotal')).to_have_value('7.50')
    expect(page.locator('#scanCurrency')).to_have_value('EUR')
    expect(page.locator('#scanTransfer')).to_be_disabled()
    if engine=='rapid':
        assert len(requests)==2 and requests[0]!=requests[1]
    else:
        widths=page.evaluate('window.scanWidths')
        assert len(widths)==2 and widths[0]>widths[1] and not requests


@pytest.mark.e2e
def test_failed_and_cancelled_empty_scan_retry_keeps_draft(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock
    start(page,static_server_url,390);stub(page,'ООО Магазин');upload(page);page.click('#scanRun')
    page.fill('#scanTotal','10.90')
    page.click('#scanRetry')
    expect(page.locator('#scanRetryStatus')).to_contain_text('снова не найдены')
    page.evaluate("""window.App.receiptScanEngine.recognize=()=>({cancel(){},promise:Promise.reject(new Error('Ошибка OCR'))})""")
    page.click('#scanRetry');expect(page.locator('#scanRetryStatus')).to_contain_text('Ошибка OCR')
    page.evaluate("""window.App.receiptScanEngine.recognize=()=>({cancel(){},promise:new Promise(r=>window.lateRetry=r)})""")
    page.click('#scanRetry')
    page.wait_for_function("typeof window.lateRetry==='function'")
    expect(page.locator('#scanAddRow')).to_be_disabled()
    page.click('#scanRetryCancel');page.evaluate('text=>window.lateRetry({text})',TEXT)
    expect(page.locator('#scanRows .scan-row')).to_have_count(0)
    expect(page.locator('#scanTotal')).to_have_value('10.90')
    expect(page.locator('#scanText')).to_have_value('ООО Магазин')
    expect(page.locator('#scanRetry')).to_be_enabled()
    page.click('#scanAddRow')
    expect(page.locator('#scanEmptyRows')).to_be_hidden()
    expect(page.locator('#scanRows .scan-row')).to_have_count(1)


@pytest.mark.e2e
def test_scan_arithmetic_correction_text_and_cancel(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;start(page,static_server_url,390);stub(page,TEXT.replace('7.50','7.00'));upload(page);page.click('#scanRun')
    page.locator('#scanConfirmed').check();expect(page.locator('#scanTransfer')).to_be_disabled()
    page.fill('#scanTotal','7.50');expect(page.locator('#scanConfirmed')).not_to_be_checked()
    page.click('#scanShowText');expect(page.locator('#scanTextDialog')).to_be_visible()
    page.locator('#scanText').press('Escape');expect(page.locator('#scanTextDialog')).not_to_be_visible()
    expect(page.locator('#receiptScanDialog')).to_be_visible()
    page.click('#scanClose');expect(page.locator('#createModal')).to_be_visible()
    assert not page.evaluate("window.App.state.createReceiptItems.some(x=>x.name)")

@pytest.mark.e2e
def test_scan_late_result_and_failure_retry(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;start(page,static_server_url);upload(page)
    page.evaluate("window.App.receiptScanEngine.recognize=()=>({cancel(){window.cancelled=true;},promise:new Promise(r=>window.lateScan=r)});")
    page.click('#scanRun');expect(page.locator('#scanCancel')).to_be_visible();page.click('#scanCancel')
    page.evaluate('text=>window.lateScan({text})',TEXT)
    expect(page.locator('#scanReview')).not_to_be_visible()
    assert page.evaluate('window.cancelled')
    page.evaluate("window.App.receiptScanEngine.recognize=()=>({cancel(){},promise:Promise.reject(new Error('Тестовая ошибка'))});")
    page.click('#scanRun');expect(page.locator('#scanStatus')).to_contain_text('Тестовая ошибка')
    expect(page.locator('#scanRun')).to_be_enabled();stub(page);page.click('#scanRun');expect(page.locator('#scanReview')).to_be_visible()

@pytest.mark.e2e
def test_real_local_ocr_engine(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;external=[];errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('request',lambda r:external.append(r.url) if any(s in r.url for s in ['jsdelivr','projectnaptha','unpkg']) else None)
    # Exercise the production CSP, including the isolated same-origin OCR document.
    csp=next(n.value for n in ast.walk(ast.parse(Path('app/main.py').read_text())) if isinstance(n,ast.Constant) and isinstance(n.value,str) and n.value.startswith("default-src 'self';"))
    def policy(route):
        response=route.fetch();route.fulfill(response=response,headers={**response.headers,'Content-Security-Policy':csp})
    page.route('**/static/*.html*',policy)
    start(page,static_server_url);upload(page)
    page.click('#scanRun');expect(page.locator('#scanReview')).to_be_visible(timeout=90000)
    expect(page.locator('#scanText')).to_have_value(__import__('re').compile('ИТОГО'))
    expect(page.locator('#scanRows .scan-row')).to_have_count(2)
    expect(page.locator('#scanDate')).to_have_value('2026-10-12')
    Path('/tmp/fa-ocr-real-result.json').write_text(json.dumps({'text':page.locator('#scanText').input_value(),'status':page.locator('#scanStatus').inner_text()},ensure_ascii=False))
    page.screenshot(path='/tmp/fa-ocr-real.png')
    assert external==[] and errors==[]


@pytest.mark.e2e
def test_engine_cancel_initialization_releases_frame(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;start(page,static_server_url);upload(page)
    result=page.evaluate("""async()=>{
      let task;task=window.App.receiptScanEngine.recognize(document.querySelector('#scanCanvas'),()=>task.cancel());
      try{await task.promise;return 'unexpected success';}catch(e){return e.message;}
    }""")
    assert result=='Распознавание отменено'
    expect(page.locator('iframe[title="Локальное распознавание"]')).to_have_count(0)

@pytest.mark.e2e
def test_crop_geometry_and_invalid_file(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;start(page,static_server_url,320)
    page.locator('#scanFile').set_input_files({'name':'x.svg','mimeType':'image/svg+xml','buffer':b'<svg></svg>'})
    expect(page.locator('#scanStatus')).to_contain_text('Выберите JPG')
    upload(page)
    page.locator('[data-corner="0"]').press('ArrowRight')
    assert '0.5%' in page.locator('[data-corner="0"]').get_attribute('style')
    page.click('#scanRotate')
    assert page.locator('#scanCanvas').evaluate('c=>c.width>c.height')
    result=page.evaluate("""()=>{try{window.App.receiptScanImage.prepare(document.querySelector('#scanCanvas'),[[0,0],[1,1],[1,0],[0,1]]);return false;}catch{return true;}}""")
    assert result

@pytest.mark.e2e
def test_unreadable_row_keeps_its_discount_and_requires_correction(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;start(page,static_server_url,390)
    stub(page,'ООО Тест\n№ ДОК\nМолоко\n3.00 x1.000 3.00\nХлеб\n1.99 х!.000 1.99\nСкидка -0.60\nИТОГО К ОПЛАТЕ 4.39\n14.10.2026 10:20:30')
    upload(page);page.click('#scanRun')
    rows=page.locator('#scanRows .scan-row');expect(rows).to_have_count(2)
    expect(rows.nth(0).locator('[data-scan-field=discount]')).to_have_value('0.00')
    expect(rows.nth(1).locator('[data-scan-field=price]')).to_have_value('')
    expect(rows.nth(1).locator('[data-scan-field=price]')).to_have_attribute('placeholder','Не распознано')
    expect(rows.nth(1).locator('[data-scan-field=discount]')).to_have_value('0.60')
    page.locator('#scanConfirmed').check();expect(page.locator('#scanTransfer')).to_be_disabled()
    rows.nth(1).locator('[data-scan-field=price]').fill('1.99')
    rows.nth(1).locator('[data-scan-field=quantity]').fill('1')
    expect(page.locator('#scanConfirmed')).not_to_be_checked()
    page.locator('#scanConfirmed').check();expect(page.locator('#scanTransfer')).to_be_enabled()
    page.click('#scanTransfer')
    payload=page.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    assert len(payload)==2 and not payload[0]['is_discounted']
    assert float(payload[1]['discount_value'])==.60
    expect(page.locator('#opAmount')).to_have_value('4.39')


@pytest.mark.e2e
def test_real_engine_repeated_rows_across_strip_boundaries(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;start(page,static_server_url)
    value=page.evaluate('''() => {
      const c=document.createElement('canvas');c.width=1000;c.height=2600;
      const x=c.getContext('2d');x.fillStyle='white';x.fillRect(0,0,c.width,c.height);x.fillStyle='black';x.font='32px Arial';
      x.fillText('ООО ТЕСТОВЫЙ МАГАЗИН',60,70);x.fillText('№ ДОК 123',60,120);
      for(let i=0;i<14;i++){x.fillText('СЫРОК',60,200+i*140);x.fillText('1.10 x1.000 1.10',60,250+i*140);}
      x.fillText('ИТОГО К ОПЛАТЕ 15.40',60,2240);x.fillText('15.10.2026 21:23:00',60,2300);
      return c.toDataURL('image/png').split(',')[1];
    }''')
    page.locator('#scanFile').set_input_files({'name':'repeats.png','mimeType':'image/png','buffer':base64.b64decode(value)})
    expect(page.locator('#scanRun')).to_be_enabled();page.click('#scanRun')
    expect(page.locator('#scanReview')).to_be_visible(timeout=90000)
    expect(page.locator('#scanRows .scan-row')).to_have_count(14)
    expect(page.locator('#scanTotal')).to_have_value('15.40')
    expect(page.locator('#scanArithmetic')).to_contain_text('Суммы сходятся')
    names=page.locator('#scanRows [data-scan-field=name]').evaluate_all("ns=>ns.map(n=>n.value)")
    # OCR may spell Cyrillic as Latin lookalikes; this checks seam ownership,
    # not lexical accuracy (measured separately on actual photos).
    assert all(len(name.split())==1 and 4<=len(name)<=12 for name in names), names


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,1440])
def test_scan_numeric_expressions_and_invalid_results(static_server_url,page_with_receipt_api_mock,width):
    page=page_with_receipt_api_mock;start(page,static_server_url,width)
    stub(page,'''ООО Green
№ ДОК 123
Пельмени
7.11 x1.000 7.11
Скидка -0.71
ИТОГО К ОПЛАТЕ 6.40
13.10.2026 18:24:04''');upload(page);page.click('#scanRun')
    row=page.locator('.scan-row').first
    open_scan_row(row)
    paid=row.locator('[data-scan-field=total]')
    paid.fill('7,11−0,71');paid.press('Enter')
    expect(paid).to_have_value('6.40')
    expect(page.locator('#receiptScanDialog')).to_be_visible()
    expect(page.locator('#scanArithmetic')).to_contain_text('Суммы сходятся')
    for value in ['7,11-', '1/0', '-1', 'alert(1)', '10000000']:
        paid.fill(value);paid.press('Enter')
        expect(paid).to_have_value(value)
        expect(paid).to_have_attribute('aria-invalid','true')
        page.locator('#scanConfirmed').check()
        expect(page.locator('#scanTransfer')).to_be_disabled()
    paid.fill('(7,11 - 0,71) × 2 ÷ 2');paid.press('Tab')
    expect(paid).to_have_value('6.40')
    price=row.locator('[data-scan-field=price]');price.fill('14,22/2');price.press('Enter')
    expect(price).to_have_value('7.11')
    quantity=row.locator('[data-scan-field=quantity]');quantity.fill('(0,25+0,25)*2');quantity.press('Enter')
    expect(quantity).to_have_value('1')
    discount=row.locator('[data-scan-field=discount]');discount.fill('0,7+0,01');discount.press('Enter')
    expect(discount).to_have_value('0.71')
    page.locator('#scanTotal').fill('7,11-0,71');page.locator('#scanTotal').press('Tab')
    expect(page.locator('#scanTotal')).to_have_value('6.40')
    page.locator('#scanConfirmed').check();expect(page.locator('#scanTransfer')).to_be_enabled()
    page.screenshot(path=f'/tmp/fa-scan-math-{width}.png')
    page.click('#scanTransfer')
    payload=page.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]")
    assert float(payload['regular_unit_price'])==7.11 and float(payload['discount_value'])==.71
    assert float(payload['quantity'])==1 and float(page.locator('#opAmount').input_value())==6.40


@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 1440])
def test_green_receipt_discount_review(static_server_url, page_with_receipt_api_mock, expense_ledger, width):
    page = page_with_receipt_api_mock
    start(page, static_server_url, width)
    receipt = """ООО ГРИНРОЗНИЦА
№ ДОК 123
Набор продуктов
20.36 x1.000 20.36
Скидка -1.41
Пакет
0.59 x1.000 0.59
Сыр вес
19.63 x0.198 3.89
Скидка -0.27
Лук вес
3.14 x0.334 1.05
Скидка -0.07
Рулет вес
17.29 x0.560 9.68
Скидка -0.68
Орехи вес
25.00 x0.016 0.40
Скидка -0.05
"""
    receipt += 'Сырок\n4006381333931 0.99 x1.000 0.99\nСкидка -0.07\n' * 4
    stub(page, receipt + 'ИТОГО К ОПЛАТЕ 37.17\nИТОГО СКИДКА -2.75\n12.10.2026 12:00:00')
    upload(page)
    page.click('#scanRun')
    expect(page.locator('#scanGrossSum')).to_have_text('39,93 BYN')
    expect(page.locator('#scanDiscountSum')).to_have_text('2,76 BYN')
    expect(page.locator('#scanPaidSum')).to_have_text('37,17 BYN')
    expect(page.locator('#scanDiscountReview')).to_have_js_property('open', True)
    expect(page.locator('#scanDiscountStatus')).to_contain_text('расхождение 0,01 BYN')
    page.check('#scanConfirmed')
    expect(page.locator('#scanTransfer')).to_be_disabled()
    page.get_by_role('button', name='К сверке скидки').click()
    reference = page.locator('#scanPrintedDiscount')
    expect(reference).to_be_focused()
    reference.fill('−2,76')
    reference.press('Enter')
    expect(page.locator('#scanDiscountStatus')).to_contain_text('Скидка совпадает с чеком')
    expect(page.locator('#scanConfirmed')).not_to_be_checked()
    reference.fill('1/0')
    page.check('#scanConfirmed')
    expect(page.locator('#scanTransfer')).to_be_disabled()
    reference.fill('-2,76')
    reference.press('Tab')

    rows = page.locator('#scanRows .scan-row')
    expect(rows.last.locator('summary')).to_contain_text('3,68 BYN')
    portions = [
        ('0,198', '19,63', '3,89', '0,27', '3,62', '18,28'),
        ('0,334', '3,14', '1,05', '0,07', '0,98', '2,93'),
        ('0,56', '17,29', '9,68', '0,68', '9,00', '16,07'),
        ('0,016', '25,00', '0,40', '0,05', '0,35', '21,88'),  # 21.875 per kg rounds up.
    ]
    for index, (weight, price, gross, discount, paid, per_kg) in enumerate(portions, 2):
        row = open_scan_row(rows.nth(index))
        row.locator('[data-scan-unit=kg]').click()
        expect(row.locator('summary')).to_contain_text(f'{weight} кг × {price} BYN/кг = {gross} BYN · скидка за весь вес {discount} BYN')
        expect(row.locator('summary')).to_contain_text(f'после скидки ≈ {per_kg} BYN/кг')
        expect(row.get_by_role('textbox', name='Скидка за весь вес')).to_be_visible()
        expect(row.locator('.scan-row-calculation')).to_have_text(f'{gross} − {discount} = {paid} BYN · после скидки ≈ {per_kg} BYN/кг')

    cheese = rows.nth(2)
    math = cheese.locator('.scan-row-calculation')
    expect(math).to_be_visible()
    assert math.evaluate("e => e.previousElementSibling.classList.contains('scan-row-numbers')")
    discount = cheese.locator('[data-scan-field=discount]')
    qty = cheese.locator('[data-scan-field=quantity]')
    qty.fill('0,298')
    expect(discount).to_have_value('0.27')
    expect(cheese.locator('[data-scan-field=total]')).to_have_value('5.58')
    qty.fill('0,198')
    discount.fill('−0,27')
    discount.press('Enter')
    expect(discount).to_have_value('0.27')
    expect(page.locator('#scanPaidSum')).to_have_text('37,17 BYN')
    assert page.locator('#receiptScanDialog').evaluate('e => e.scrollWidth <= e.clientWidth + 1')
    page.check('#scanConfirmed')
    page.click('#scanTransfer')
    expect(page.locator('#opAmount')).to_have_value('37.17')
    items = page.evaluate("App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    item = items[2]
    assert item['discount_mode'] == 'amount' and float(item['discount_value']) == .27
    assert float(item['regular_unit_price']) == 19.63 and float(item['quantity']) == .198
    page.click('#openReceiptScan')
    # Returning to the same draft keeps the previously opened breakdown.
    expect(page.locator('#scanDiscountReview')).to_have_js_property('open', True)
    expect(page.locator('#scanDiscountLabel')).to_contain_text('2,76 BYN')
    expect(page.locator('#scanPrintedDiscount')).to_be_visible()
    expect(page.locator('#scanDiscountStatus')).to_contain_text('Скидка совпадает с чеком')
    expect(page.locator('#scanPrintedDiscount')).to_have_value('2.76')
    page.click('#scanClose')
    path = '/api/v1/operations'
    response = expense_ledger.post(path, json={
        'kind': 'expense', 'operation_date': '2026-10-12', 'currency': 'BYN',
        'amount': '37.17', 'receipt_items': items,
    })
    assert response.status_code == 201, response.text
    saved = expense_ledger.get(f"{path}/{response.json()['id']}").json()
    assert saved['amount'] == '37.17'
    assert page.evaluate('r => App.core.getReceiptDiscountSummary(r).savings', saved['receipt_items']) == 2.76
    page.evaluate('op => App.actions.openOperationReceiptModal(op)', saved)
    journal = page.locator('#operationReceiptItems .operation-receipt-item')
    for index, (weight, price, gross, discount, paid, per_kg) in enumerate(portions, 2):
        stored = saved['receipt_items'][index]
        assert stored['line_total'] == paid.replace(',', '.')
        assert stored['line_subtotal'] == gross.replace(',', '.')
        details = journal.nth(index).locator('.operation-receipt-meta')
        expect(details).to_contain_text(f'{weight} кг × {price} BYN/кг = {gross} BYN · скидка за весь вес {discount} BYN')
        expect(details).to_contain_text(f'после скидки ≈ {per_kg} BYN/кг')


@pytest.mark.e2e
def test_missing_discount_offered_only_when_both_printed_totals_agree(static_server_url, page_with_receipt_api_mock):
    page = page_with_receipt_api_mock
    start(page, static_server_url)
    stub(page, TEXT.replace('Скидка -0.50', 'Скидка') + '\nИТОГО СКИДКА −0.50')
    upload(page)
    page.click('#scanRun')
    fill = page.locator('#scanFillDiscount')
    expect(fill).to_contain_text('0,50 BYN')
    expect(page.locator('#scanDiscountSum')).to_have_text('—')
    bread = open_scan_row(page.locator('.scan-row').last)
    bread_discount = bread.locator('[data-scan-field=discount]')
    bread_discount.fill('')
    expect(fill).to_be_hidden()
    bread_discount.fill('0')
    page.fill('#scanTotal', '7.51')
    expect(fill).to_be_hidden()
    page.fill('#scanTotal', '7.50')
    fill.click()
    expect(page.locator('.scan-row').first.locator('[data-scan-field=discount]')).to_have_value('0.50')
    expect(page.locator('#scanPaidSum')).to_have_text('7,50 BYN')
    expect(page.locator('#scanDiscountStatus')).to_contain_text('Скидка совпадает с чеком')
    expect(page.locator('#scanConfirmed')).not_to_be_checked()


@pytest.mark.e2e
def test_scan_missing_paid_total_and_manual_paid_recalculate_discount(static_server_url,page_with_receipt_api_mock):
    page=page_with_receipt_api_mock;start(page,static_server_url)
    # Exercise a partially recognized row without fabricating a printed total.
    page.evaluate("""()=>{window.App.receiptScanParser.parse=()=>({
      date:'2026-10-13',shop:'Green',total:640,rows:[
        {name:'Пельмени',price:711,quantity:1,discount:71,total:null,source:'Частично распознано'}
      ]});}""")
    stub(page);upload(page);page.click('#scanRun')
    row=page.locator('.scan-row').first;paid=row.locator('[data-scan-field=total]')
    open_scan_row(row)
    expect(paid).to_have_value('6.40')
    paid.focus();paid.press('Tab')
    row.locator('[data-scan-field=discount]').fill('0,70')
    expect(paid).to_have_value('6.41')
    # Entering paid adjusts the discount; later edits retain that discount amount.
    paid.fill('6,40');row.locator('[data-scan-field=price]').fill('7,12')
    expect(paid).to_have_value('6.41')
    expect(row.locator('[data-scan-field=discount]')).to_have_value('0.71')
    expect(page.locator('#scanArithmetic')).to_contain_text('не совпадает с итогом чека')
    expect(page.locator('#scanTransfer')).to_be_disabled()


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,1440])
def test_scanned_amount_recalculates_on_edits_and_preserves_receipt_header(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width)
    stub(p,"ООО Соседи\n№ ДОК 1\nКуриное филе\n14.59 x0.320 2.29\nИТОГО К ОПЛАТЕ 2.29\n16.10.2026 20:34:51")
    upload(p);p.click('#scanRun');row=p.locator('.scan-row')
    price=row.locator('[data-scan-field=price]');qty=row.locator('[data-scan-field=quantity]')
    discount=row.locator('[data-scan-field=discount]');paid=row.locator('[data-scan-field=total]')
    expect(paid).to_have_value('2.29')  # Do not silently repair OCR on load.
    row.locator('[data-scan-unit=kg]').click();expect(paid).to_have_value('2.29')
    qty.fill('0,32');expect(paid).to_have_value('4.67')
    qty.fill('0,324');expect(paid).to_have_value('4.73')
    discount.fill('0,73');expect(paid).to_have_value('4.00')
    paid.fill('4-0,01');paid.press('Enter');expect(discount).to_have_value('0.74')
    expect(paid).to_have_value('3.99')
    qty.fill('0,32');expect(paid).to_have_value('3.93')
    expect(discount).to_have_value('0.74')  # The amount is for this portion, even when entered manually.
    price.fill('15');expect(paid).to_have_value('4.06')
    paid.fill('4,80');expect(discount).to_have_value('0.00')
    expect(row.locator('.scan-discount-type')).to_be_hidden()
    paid.fill('5');expect(discount).to_have_value('0.00')
    expect(row.locator('.scan-row-error')).to_contain_text('Проверьте цену, количество и скидку')
    p.locator('#scanConfirmed').check();expect(p.locator('#scanTransfer')).to_be_disabled()
    paid.fill('4,80');qty.fill('');expect(paid).to_have_value('')
    expect(p.locator('#scanTransfer')).to_be_disabled()
    qty.fill('0,32');expect(paid).to_have_value('4.80')
    discount.fill('0,13');expect(paid).to_have_value('4.67')
    expect(p.locator('#scanTotal')).to_have_value('2.29')
    p.locator('#scanTotal').fill('4.67');p.locator('#scanConfirmed').check()
    row.screenshot(path=f'/tmp/fa-scan-calculation-{width}.png')
    p.click('#scanTransfer')
    item=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]")
    assert float(item['quantity'])==.32 and float(item['regular_unit_price'])==15
    assert float(item['discount_value'])==.13 and item['sale_unit']=='kg'
    expect(p.locator('#opAmount')).to_have_value('4.67')


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,1440])
def test_scan_errors_stay_with_their_rows_and_reindex_after_delete(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width)
    lines=['ООО Соседи','№ ДОК 123']
    for n in range(1,10):
        lines.extend([f'Йогурт номер {n}',f'3.00 x1.000 {4 if n in (2,9) else 3}.00'])
    lines.extend(['ИТОГО К ОПЛАТЕ 29.00','25.10.2026 12:00:00'])
    stub(p,'\n'.join(lines));upload(p);p.click('#scanRun')
    rows=p.locator('#scanRows .scan-row')
    expect(rows).to_have_count(9)
    expect(p.locator('#scanRows details[open]')).to_have_count(2)
    jump = p.locator('#scanNextIssue')
    expect(jump).to_contain_text('2')
    jump.click()
    expect(rows.nth(1).locator('[data-scan-field=price]')).to_be_focused()
    jump.click()
    expect(rows.nth(8).locator('[data-scan-field=price]')).to_be_focused()
    if width == 320:
        photo = p.get_by_role('button', name='Посмотреть чек')
        before = p.locator('#receiptScanDialog').evaluate('d => d.scrollTop')
        photo.click()
        expect(p.locator('#scanPhotoDialog')).to_be_visible()
        p.click('#scanZoomIn')
        expect(p.locator('#scanZoomLevel')).to_have_text('150%')
        p.keyboard.press('Escape')
        expect(p.locator('#scanPhotoDialog')).to_be_hidden()
        expect(photo).to_be_focused()
        assert p.locator('#receiptScanDialog').evaluate('d => d.scrollTop') == pytest.approx(before, abs=2)
    jump.click()
    expect(rows.nth(1).locator('[data-scan-field=price]')).to_be_focused()
    expect(p.locator('.scan-row-error:visible')).to_have_count(2)
    expect(rows.nth(1).locator('.scan-row-error')).to_contain_text('позиции 2')
    expect(rows.nth(8).locator('.scan-row-error')).to_contain_text('позиции 9')
    expect(p.locator('#scanArithmetic')).to_be_hidden()
    expect(p.locator('#scanTransfer')).to_be_disabled()
    rows.nth(1).locator('.scan-row-error').scroll_into_view_if_needed()
    p.screenshot(path=f'/tmp/fa-scan-row-errors-{width}.png')
    assert p.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    rows.nth(1).locator('[data-scan-field=price]').fill('4')
    expect(rows.nth(1).locator('.scan-row-error')).to_be_hidden()
    expect(rows.nth(1).locator('[data-scan-field=price]')).to_be_focused()
    expect(jump).to_contain_text('1')
    jump.click()
    expect(rows.nth(8).locator('[data-scan-field=price]')).to_be_focused()
    expect(p.locator('.scan-row-error:visible')).to_have_count(1)
    open_scan_row(rows.first)
    p.get_by_role('button',name='Удалить позицию 1',exact=True).click()
    expect(rows).to_have_count(8)
    expect(rows.nth(7).locator('.scan-row-error')).to_contain_text('позиции 8')
    expect(p.locator('#scanArithmetic')).to_contain_text('не совпадает с итогом чека')
    expect(p.locator('#scanArithmetic')).not_to_contain_text('Проверьте цену')
    rows.nth(7).locator('[data-scan-field=price]').fill('4')
    p.fill('#scanTotal','26.00')
    expect(p.locator('.scan-row-error:visible')).to_have_count(0)
    expect(jump).to_be_hidden()
    expect(p.locator('#scanArithmetic')).to_contain_text('Суммы сходятся')
    p.locator('#scanConfirmed').check()
    expect(p.locator('#scanTransfer')).to_be_enabled()


@pytest.mark.e2e
@pytest.mark.parametrize('width,section,currency,lose_response', [
    (320, 'dashboard', 'BYN', False),
    (1440, 'operations', 'EUR', True),
])
def test_review_saves_expense_once(static_server_url, page_with_receipt_api_mock, expense_ledger,
                                   width, section, currency, lose_response):
    page = page_with_receipt_api_mock
    page.set_viewport_size({'width': width, 'height': 850})
    calls, errors = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    path = '/api/v1/operations'
    if currency == 'EUR':
        assert expense_ledger.put('/api/v1/currency/rates/current', json={
            'currency': 'EUR', 'rate': '3.20', 'rate_date': '2026-10-12', 'source': 'nbrb_history_unit',
        }).is_success

    def save(route):
        request = route.request
        if request.method != 'POST':
            return route.fallback()
        key = request.headers['idempotency-key']
        reply = expense_ledger.post(path, headers={'Idempotency-Key': key}, json=request.post_data_json)
        calls.append((key, request.post_data, reply.status_code))
        if lose_response and len(calls) == 1 and reply.is_success:
            return route.abort('timedout')
        route.fulfill(status=reply.status_code, json=reply.json())

    page.route('**' + path, save)
    page.goto(static_server_url + '/static/index.html')
    _login(page)
    _ensure_categories_loaded(page)
    if section == 'operations':
        page.click('button[data-section="operations"]')
    page.click('#scanReceiptCta')
    expect(page.locator('#createModal')).to_be_hidden()
    # A fractional quantity and a line discount both affect the confirmed total.
    stub(page, TEXT.replace('3.00 x2.000', '12.00 x0.500') + '\nИТОГО СКИДКА −0.50')
    upload(page)
    page.click('#scanRun')
    page.locator(f'[data-choice-for="scanCurrency"] [data-choice="{currency}"]').click()
    button = page.get_by_role('button', name='Записать расход · 7,50 ' + currency)
    expect(button).to_be_disabled()
    page.locator('#scanConfirmed').check()
    expect(button).to_be_enabled()
    assert page.locator('#receiptScanDialog').evaluate('n => n.scrollWidth <= n.clientWidth + 1')
    button.evaluate('(b) => { b.click(); b.form.requestSubmit(); }')
    if lose_response:
        expect(page.locator('#scanSubmitRetry')).to_be_visible()
        assert expense_ledger.get(path).json()['total'] == 1 and len(calls) == 1
        # Replay an attempt saved by an older scanner with the obsolete post-save flag.
        page.evaluate("""async () => {
            const storage = window.App.receiptSubmissions;
            const saved = await storage.pending(window.App.state.currentUserId);
            await storage.forget(saved.key);
            await storage.remember({...saved, split: true});
        }""")
        page.reload()
        _login(page)
        expect(page.locator('#scanReceiptCta')).to_have_text('Проверить сохранение')
        expect(page.locator('#scanReceiptCta')).to_have_attribute('title','Проверить, записался ли чек')
        page.click('#scanReceiptCta')
        page.get_by_role('button', name='Повторить сохранение').click()
    expect(page.locator('#receiptScanDialog')).to_be_hidden()
    expect(page.locator('#createModal')).to_be_hidden()
    expect(page.locator('#receiptShares')).to_have_count(0)
    assert len(calls) == (2 if lose_response else 1) and len(set(calls)) == 1
    assert calls[0][2] == 201
    rows = expense_ledger.get(path).json()
    assert rows['total'] == 1
    saved = expense_ledger.get(path + '/' + str(rows['items'][0]['id'])).json()
    assert saved['original_amount'] == '7.50' and saved['currency'] == currency
    assert saved['operation_date'] == '2026-10-12' and saved['has_receipt_scan']
    if currency == 'EUR':
        assert saved['amount'] == '24.00' and saved['fx_rate_source'] == 'nbrb'
    first = saved['receipt_items'][0]
    assert float(first['quantity']) == 0.5 and float(first['discount_value']) == 0.50
    assert float(first['regular_unit_price']) == 12.0
    assert first['line_total'] == '5.50'
    attachment = expense_ledger.get(f"{path}/{saved['id']}/receipt-scan").json()
    assert attachment['image'] and attachment['original_text'] and attachment['review']['total'] == 750
    assert attachment['review']['printed_discount'] == 50
    expect(page.locator('#scanReceiptCta')).to_have_text('Сканировать чек')
    page.click('#scanReceiptCta')
    expect(page.locator('#scanDropzone')).to_be_visible()
    expect(page.locator('#scanSubmitRetry')).to_be_hidden()
    assert not errors


@pytest.mark.e2e
def test_scan_validation_failure_returns_to_editable_review(static_server_url, page_with_receipt_api_mock):
    page = page_with_receipt_api_mock
    requests = []
    def save(route):
        if route.request.method != 'POST':
            return route.fallback()
        requests.append((route.request.headers['idempotency-key'], route.request.post_data_json))
        if len(requests) == 1:
            return route.fulfill(status=400, json={'detail': 'Проверьте магазин'})
        route.fulfill(status=201, json={'id': 1})

    page.route('**/api/v1/operations', save)
    page.goto(static_server_url + '/static/index.html')
    _login(page)
    page.click('#scanReceiptCta')
    stub(page)
    upload(page)
    page.click('#scanRun')
    page.locator('#scanConfirmed').check()
    page.click('#scanTransfer')
    expect(page.locator('#scanConfirmed')).not_to_be_checked()
    expect(page.locator('#scanTransfer')).to_be_disabled()
    expect(page.locator('#scanRows .scan-row')).to_have_count(2)
    page.locator('#scanShop').fill('Исправленный магазин')
    page.locator('#scanConfirmed').check()
    page.click('#scanTransfer')
    expect(page.locator('#receiptScanDialog')).to_be_hidden()
    assert len(requests) == 2
    assert requests[0][0] != requests[1][0]
    assert requests[1][1]['receipt_items'][0]['shop_name'] == 'Исправленный магазин'

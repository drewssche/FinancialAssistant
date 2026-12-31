"""Catalog selection must preserve receipt money and require an explicit identity choice."""
import base64
from urllib.parse import parse_qs, urlparse
import pytest
from playwright.sync_api import expect
from tests.e2e.test_receipt_picker_store_scope_e2e import static_server_url, page_with_receipt_api_mock
from tests.e2e.test_receipt_scan_e2e import is_receipt_lookup, open_scan_row, start, stub, upload, image

PIZZA='''ООО Соседи
№ ДОК 1
ПИЦЦА КУСОК ЧЕРРИ ЧЕДЕР 200Г
4.99 x1.000 4.99
ИТОГО К ОПЛАТЕ 4.99
13.10.2026 22:53:51'''

def seed_catalog(page):
    page.evaluate('''async()=>{
      await window.App.getRuntimeModule('operation-modal').receiptCatalog.load();
      window.App.state.receiptTemplateHints=[];
      window.App.state.receiptProductHints=[
        {id:901,name:'Пицца Черри-чеддер 200г',category_id:101,offers:[
          {id:701,template_id:701,source_id:301,shop_name:'Соседи',name:'Пицца-кусок черри-чеддер 200г',latest_unit_price:99},
          {id:702,template_id:702,source_id:302,shop_name:'Green',name:'Пицца черри чеддер',latest_unit_price:88}]},
        {id:902,name:'Пицца Грибной цыплёнок 200г',category_id:101,offers:[
          {id:703,template_id:703,source_id:301,shop_name:'Соседи',name:'Пицца-кусок грибной цыплёнок 200г',latest_unit_price:77}]}
      ];
    }''')

@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,390,1440])
def test_catalog_suggestion_preserves_money_and_identity_on_transfer(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width);seed_catalog(p);stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row').first
    row.locator('[data-scan-field=name]').focus()
    expect(row.locator('.receipt-template-suggestion').first).to_contain_text('Черри-чеддер')
    assert p.evaluate('window.App.state.createReceiptItems.every(r=>!r.product_id)')
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('[data-scan-field=price]')).to_have_value('4.99')
    expect(row.locator('[data-scan-field=total]')).to_have_value('4.99')
    expect(row.locator('.scan-match')).to_contain_text('Из каталога')
    p.screenshot(path=f'/tmp/fa-scan-catalog-{width}.png')
    assert p.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    payload=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    assert len(payload)==1 and payload[0]['product_id']==901 and payload[0]['template_id']==701
    assert payload[0]['source_id']==301 and payload[0]['category_id']==101
    assert float(payload[0]['unit_price'])==4.99 and payload[0]['package_unit'] is None

@pytest.mark.e2e
@pytest.mark.parametrize("width",[320,390,1440])
def test_manual_row_search_keyboard_and_change_shop_unlinks(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width);seed_catalog(p);stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    p.get_by_role('button',name='Удалить позицию 1',exact=True).click();p.click('#scanAddRow')
    row=p.locator('.scan-row');name=row.locator('[data-scan-field=name]')
    name.click()
    name.press_sequentially('пицца')
    options=row.locator('.receipt-template-suggestion[role=option]')
    expect(options).to_have_count(2)
    expect(options.first).to_be_visible()
    expect(name).to_be_focused()
    assert options.first.evaluate("n=>{const b=n.getBoundingClientRect();return n.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));}")
    p.screenshot(path=f'/tmp/fa-scan-live-search-{width}.png')
    p.locator('#scanShop').click()
    expect(row.locator('.scan-catalog-list')).to_be_hidden()
    name.click()
    expect(options.first).to_be_visible()
    name.fill('нетсовпадений')
    expect(row.locator('.scan-catalog-list [data-receipt-create-name]')).to_contain_text('Создать позицию')
    expect(row.locator('.scan-catalog-list')).to_be_visible()
    name.fill('пицца')
    name.press('ArrowUp')
    expect(row.locator('[data-receipt-create-name][role=option]')).to_have_attribute('aria-selected','true')
    name.fill('uhb,yjq') # грибной, wrong layout
    expect(row.locator('.receipt-template-suggestion[role=option]')).to_have_count(1)
    name.press('ArrowDown');name.press('Enter')
    expect(row.locator('.scan-match')).to_contain_text('Грибной')
    expect(row.locator('[data-scan-field=price]')).to_have_value('')
    row.locator('[data-scan-field=price]').fill('4.99')
    expect(row.locator('[data-scan-field=total]')).to_have_value('4.99')
    p.locator('#scanConfirmed').check();p.fill('#scanShop','Другой магазин')
    expect(p.locator('#scanConfirmed')).not_to_be_checked()
    expect(row.locator('.scan-match')).not_to_contain_text('Из каталога')
    name.fill('черри');row.locator('.receipt-template-suggestion[role=option]').first.click()
    row.get_by_role('button',name='Отвязать товар каталога').click()
    name.fill('Ручное название без каталога')
    name.press('Escape')
    expect(p.locator('#receiptScanDialog')).to_be_visible()
    expect(row.locator('.scan-catalog-list')).to_be_hidden()
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    payload=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    assert payload[0]['name']=='Ручное название без каталога' and not payload[0].get('product_id')
    assert not payload[0].get('template_id')

@pytest.mark.e2e
def test_other_store_and_unknown_price_never_import_catalog_price(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock;start(p,static_server_url);seed_catalog(p);stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    p.fill('#scanShop','Новый магазин')
    row=p.locator('.scan-row').first;row.locator('[data-scan-field=price]').fill('')
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('[data-scan-field=price]')).to_have_value('')
    p.locator('#scanConfirmed').check();expect(p.locator('#scanTransfer')).to_be_disabled()
    row.locator('[data-scan-field=price]').fill('4.99');p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    payload=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    assert payload[0]['product_id']==901 and not payload[0].get('template_id') and not payload[0].get('source_id')


def paste_image(p, buffer):
    return p.evaluate('''encoded=>{
      const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));const data=new DataTransfer();
      data.items.add(new File([bytes],'clipboard.png',{type:'image/png'}));
      const event=new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true});
      document.querySelector('#receiptScanDialog').dispatchEvent(event);return event.defaultPrevented;
    }''',base64.b64encode(buffer).decode())

@pytest.mark.e2e
def test_paste_image_review_replacement_and_text_passthrough(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock;start(p,static_server_url,390);stub(p,PIZZA)
    picture=image(p);assert paste_image(p,picture['buffer'])
    expect(p.locator('#scanRun')).to_be_enabled();p.click('#scanRun')
    expect(p.locator('.scan-row')).to_have_count(1)
    assert p.evaluate('''()=>{const data=new DataTransfer();data.setData('text/plain','Молоко');const event=new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true});document.querySelector('[data-scan-field=name]').dispatchEvent(event);return !event.defaultPrevented;}''')
    assert paste_image(p,picture['buffer']);expect(p.locator('#scanPasteReplace')).to_be_visible()
    p.click('#scanPasteDismiss');expect(p.locator('#scanReview')).to_be_visible()
    assert paste_image(p,picture['buffer']);p.click('#scanPasteAccept')
    expect(p.locator('#scanReview')).to_be_hidden();expect(p.locator('#scanRun')).to_be_enabled()
    p.click('#scanRun');expect(p.locator('.scan-row')).to_have_count(1)

@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,390,1440])
def test_upload_crop_fit_content_and_keyword_empty_state(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width);seed_catalog(p)
    dialog=p.locator('#receiptScanDialog')
    expect(p.locator('#scanDropzone')).to_be_visible()
    expect(p.locator('#scanDropzone')).to_contain_text('Ctrl+V')
    expect(p.locator('#scanRun')).to_be_hidden()
    box=dialog.bounding_box();assert box['width']<=520 and box['height']<450
    p.screenshot(path=f'/tmp/fa-scan-upload-compact-{width}.png')
    with p.expect_file_chooser() as chooser:
        p.locator('#scanDropzone').click()
    chooser.value.set_files(image(p))
    expect(dialog).to_have_attribute('data-stage','crop')
    expect(p.locator('#scanDropzone')).to_be_hidden()
    expect(p.locator('#scanRun')).to_be_enabled()
    assert dialog.bounding_box()['width']<700
    assert dialog.evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    run=p.locator('#scanRun').bounding_box();bar=p.locator('#scanRunBar').bounding_box()
    assert abs(run['x']+run['width']-bar['x']-bar['width'])<2
    assert p.locator('#scanRun svg').count()==1
    p.screenshot(path=f'/tmp/fa-scan-crop-compact-{width}.png')
    stub(p,PIZZA.replace('ПИЦЦА КУСОК ЧЕРРИ ЧЕДЕР 200Г','Абрикосовый джем'))
    p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    p.locator('[data-scan-field=name]').focus()
    expect(p.locator('.scan-catalog-list [data-receipt-create-name]')).to_contain_text('Создать позицию')
    expect(p.locator('[data-scan-field=name]')).to_have_value('Абрикосовый джем')
    expect(p.locator('[data-scan-field=price]')).to_have_value('4.99')
    p.screenshot(path=f'/tmp/fa-scan-no-match-{width}.png')
    # Background whitespace inside the dialog should not discard a review.
    dialog.click(position={'x':4,'y':4})
    expect(dialog).to_be_visible()

@pytest.mark.e2e
def test_drop_image_and_multiple_files_validation(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock;start(p,static_server_url)
    picture=image(p)
    encoded=base64.b64encode(picture['buffer']).decode()
    def drop(count):
        return p.evaluate('''({encoded,count})=>{
          const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));const data=new DataTransfer();
          for(let i=0;i<count;i++)data.items.add(new File([bytes],`receipt${i}.png`,{type:'image/png'}));
          const target=document.querySelector('#scanDropzone');
          target.dispatchEvent(new DragEvent('dragover',{dataTransfer:data,bubbles:true,cancelable:true}));
          target.dispatchEvent(new DragEvent('drop',{dataTransfer:data,bubbles:true,cancelable:true}));
        }''',{'encoded':encoded,'count':count})
    drop(2);expect(p.locator('#scanStatus')).to_contain_text('одно фото')
    expect(p.locator('#scanDropzone')).to_be_visible()
    drop(1);expect(p.locator('#receiptScanDialog')).to_have_attribute('data-stage','crop')
    expect(p.locator('#scanRun')).to_be_enabled()

@pytest.mark.e2e
def test_catalog_failure_is_not_reported_as_no_matches(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock
    p.route('**/api/v1/operations/catalog-products?**',lambda route:route.fulfill(status=503,json={'detail':'Unavailable'}))
    p.route('**/api/v1/operations/item-templates?**',lambda route:route.fulfill(status=503,json={'detail':'Unavailable'}))
    start(p,static_server_url);stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    p.locator('[data-scan-field=name]').focus()
    expect(p.locator('.scan-catalog-list')).to_contain_text('Каталог загружен не полностью')
    expect(p.locator('.scan-match')).not_to_contain_text('нет совпадений')
    expect(p.locator('[data-scan-field=price]')).to_have_value('4.99')

@pytest.mark.e2e
@pytest.mark.parametrize("recovers", [True, False])
def test_scan_retries_only_missing_product_page(static_server_url, page_with_receipt_api_mock, recovers):
    page = page_with_receipt_api_mock
    requests = []

    def product_page(route):
        number = int(parse_qs(urlparse(route.request.url).query)["page"][0])
        requests.append(number)
        if number == 2 and (not recovers or requests.count(2) == 1):
            return route.fulfill(status=503, json={"detail": "Unavailable"})
        item = {"id": 8200 + number, "name": f"Тестовый товар {number}", "offers": []}
        route.fulfill(json={"page": number, "page_size": 1, "total": 3, "items": [item]})

    page.route("**/catalog-products?**", product_page)
    start(page, static_server_url)
    page.wait_for_function("""() => window.App.state.receiptProductHints?.some(p => p.id === 8203)
        && !window.App.getRuntimeModule('operation-modal').receiptCatalog.status().loading""")
    assert requests == ([1, 2, 2, 3] if recovers else [1, 2, 2, 2, 3])
    ids = page.evaluate("window.App.state.receiptProductHints.map(p => p.id)")
    assert 8201 in ids and 8203 in ids and (8202 in ids) == recovers
    assert page.evaluate("window.App.getRuntimeModule('operation-modal').receiptCatalog.status().incomplete") != recovers


WEIGHTED='''ООО ГРИНРОЗНИЦА
№ ДОК 179487
Колбаса Рубленая варено-копченая в/с
2231860229401 18.69 x0.530 9.91
ИТОГО К ОПЛАТЕ 9.91
13.10.2026 15:07:01'''

@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,390,1440])
def test_new_scan_weighted_unit_transfer_and_live_operation_labels(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width)
    p.route('**/lookup-codes',lambda r:r.fulfill(json={'items':[],'auto_match':False,'warnings':[],'unmatched':[]}))
    stub(p,WEIGHTED);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row')
    expect(row.locator('[data-scan-unit=""]')).to_have_attribute('aria-pressed','true')
    row.locator('[data-scan-unit=kg]').click()
    expect(row.locator('[data-scan-field=price]').locator('..')).to_contain_text('Цена за кг')
    expect(row.locator('[data-scan-field=quantity]').locator('..')).to_contain_text('Вес, кг')
    expect(row.locator('[data-scan-field=total]')).to_have_value('9.91')
    p.screenshot(path=f'/tmp/fa-scan-unit-{width}.png',animations='disabled')
    assert p.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    payload=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    assert payload[0]['sale_unit']=='kg' and payload[0]['package_unit'] is None
    assert float(payload[0]['quantity'])==.53 and float(payload[0]['unit_price'])==18.69
    row=p.locator('#receiptItemsList .receipt-item-row').first
    expect(row.locator('[data-receipt-price-label]')).to_have_text('Цена за кг')
    expect(row.locator('.receipt-quantity-cell > span')).to_have_text('Вес, кг')
    # Change the unit without rebuilding the editor; labels must update immediately.
    row.locator('[data-receipt-field=sale_unit]').evaluate("n=>{n.value='g';n.dispatchEvent(new Event('input',{bubbles:true}));}")
    expect(row.locator('[data-receipt-price-label]')).to_have_text('Цена за г')
    expect(row.locator('.receipt-quantity-cell > span')).to_have_text('Вес, г')

@pytest.mark.e2e
def test_scan_catalog_unit_default_manual_override_and_unlink(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock;start(p,static_server_url);seed_catalog(p)
    p.evaluate("Object.assign(window.App.state.receiptProductHints[0],{sale_unit:'piece',package_quantity:200,package_unit:'g'})")
    stub(p,PIZZA);upload(p);p.click('#scanRun');row=p.locator('.scan-row')
    open_scan_row(p.locator('.scan-row').first)
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('[data-scan-unit=piece]')).to_have_attribute('aria-pressed','true')
    row.get_by_role('button',name='Отвязать товар каталога').click()
    expect(row.locator('[data-scan-unit=""]')).to_have_attribute('aria-pressed','true')
    row.locator('[data-scan-unit=kg]').click();row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('[data-scan-unit=kg]')).to_have_attribute('aria-pressed','true')
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    payload=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()")
    assert payload[0]['sale_unit']=='kg' and payload[0]['package_quantity'] is None


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,1440])
def test_scan_category_search_manual_priority_and_transfer(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width);seed_catalog(p);stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row').first
    category=row.locator('[data-scan-category]')
    expect(category).to_have_value('')
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(category).to_have_value('101')
    expect(category.locator('option:checked')).to_have_text('🍔 Еда')
    row.locator('.scan-category input').click()
    picker=p.locator('#'+row.locator('.scan-category input').get_attribute('aria-controls'))
    expect(picker).to_be_visible()
    categories=p.evaluate("window.App.state.categories.filter(c=>c.kind==='expense'&&c.id!==101)")
    chosen=categories[0]
    row.locator('.scan-category input').fill(chosen['name'])
    choice=picker.get_by_role('option',name=chosen['name'],exact=True)
    expect(choice.locator('.category-chip-icon')).to_have_text(chosen['icon'])
    choice.click()
    expect(category.locator('option:checked')).to_have_text(chosen['icon']+' '+chosen['name'])
    expect(category).to_have_value(str(chosen['id']))
    row.get_by_role('button',name='Отвязать товар каталога').click()
    expect(category).to_have_value(str(chosen['id']))
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(category).to_have_value(str(chosen['id']))
    # Explicit unlink keeps category but permits a genuinely new product.
    row.get_by_role('button',name='Отвязать товар каталога').click()
    row.locator('[data-scan-field=name]').fill('Новая пицца')
    row.locator('[data-scan-field=name]').press('Escape')
    expect(category).to_have_value(str(chosen['id']))
    p.screenshot(path=f'/tmp/fa-scan-category-{width}.png')
    assert p.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    item=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]")
    assert item['category_id']==chosen['id'] and item['category_touched'] is True
    assert not item.get('product_id') and float(item['unit_price'])==4.99


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,1440])
def test_explicit_new_scan_product_preserves_fields_and_can_resume_search(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width);seed_catalog(p)
    writes=[]
    p.on('request',lambda r:writes.append(r.url) if r.method in ('PUT','PATCH','DELETE','POST') and not is_receipt_lookup(r) else None)
    p.route('**/lookup-codes',lambda r:r.fulfill(json={'items':[],'auto_match':False,'warnings':[],'unmatched':[]}))
    stub(p,PIZZA.replace('4.99 x1.000','4816058610995 4.99 x1.000'));upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row');name=row.locator('[data-scan-field=name]')
    name.fill('Пицца новая 200г')
    expect(row.locator('.receipt-template-suggestion[role=option]')).to_have_count(2)
    create=row.locator('[data-receipt-create-name]')
    expect(create).to_contain_text('Создать позицию «Пицца новая 200г»')
    expect(create).to_have_class(__import__('re').compile('chip-btn-create'))
    expect(row.locator('.scan-catalog-list')).to_have_class(__import__('re').compile('receipt-name-picker'))
    bounds=row.locator('.scan-catalog-list').bounding_box();parent=row.bounding_box()
    assert bounds['x']>=parent['x'] and bounds['x']+bounds['width']<=parent['x']+parent['width']
    row.screenshot(path=f'/tmp/fa-scan-shared-popover-{width}.png')
    create.click()
    expect(row.locator('.scan-match')).to_contain_text('Новый товар')
    expect(row.locator('.scan-catalog-list')).to_be_hidden()
    expect(row.locator('.scan-suggestion')).to_have_count(0)
    name.press('Tab');name.focus()
    expect(row.locator('.scan-catalog-list')).to_be_hidden()
    expect(row.locator('[data-scan-field=price]')).to_have_value('4.99')
    expect(row.locator('[data-scan-field=quantity]')).to_have_value('1')
    expect(row.locator('[data-scan-field=total]')).to_have_value('4.99')
    expect(row.get_by_role('textbox',name='Код товара',exact=True)).to_have_value('4816058610995')
    assert not writes
    row.get_by_role('button',name='Выбрать из каталога',exact=True).click()
    expect(row.locator('.receipt-template-suggestion[role=option]')).to_have_count(2)
    # Explicit new creation also works from the keyboard.
    name.press('ArrowUp');name.press('Enter')
    expect(row.locator('.scan-match')).to_contain_text('Новый товар')
    row.screenshot(path=f'/tmp/fa-scan-new-product-{width}.png')
    assert row.evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    item=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]")
    assert item['name']=='Пицца новая 200г' and not item.get('product_id') and not item.get('template_id')
    assert item['catalog_codes']==[{'kind':'barcode','code':'4816058610995'}]
    assert float(item['unit_price'])==4.99 and float(item['quantity'])==1


@pytest.mark.e2e
def test_scan_search_includes_products_from_other_stores(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock;start(p,static_server_url);seed_catalog(p)
    p.evaluate("window.App.state.receiptProductHints.push({id:903,name:'Пицца только Green',offers:[{id:704,template_id:704,source_id:302,shop_name:'Green',name:'Пицца только Green',latest_unit_price:99}]})")
    stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row');row.locator('[data-scan-field=name]').fill('Пицца только Green')
    row.locator('.receipt-template-suggestion[role=option]').filter(has_text='Пицца только Green').click()
    expect(row.locator('[data-scan-field=price]')).to_have_value('4.99')
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    item=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]")
    assert item['product_id']==903 and not item.get('template_id') and item['shop_name']=='Соседи'


@pytest.mark.e2e
def test_new_product_choice_survives_pending_barcode_lookup(static_server_url,page_with_receipt_api_mock):
    from tests.e2e.test_receipt_codes_e2e import FOUND, TEXT
    p=page_with_receipt_api_mock;start(p,static_server_url);pending=[]
    p.route('**/lookup-codes',lambda route:pending.append(route))
    stub(p,TEXT);upload(p)
    with p.expect_request(lambda r:r.url.endswith('/lookup-codes')):p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row');name=row.locator('[data-scan-field=name]');original=name.input_value()
    name.focus();row.locator('[data-receipt-create-name]').click()
    pending[0].fulfill(json={'items':[FOUND],'auto_match':True,'warnings':[],'unmatched':[]})
    # Wait until the old response has been handled; it must not undo the explicit choice.
    p.wait_for_timeout(200)
    expect(row.locator('.scan-match')).to_contain_text('Новый товар')
    expect(name).to_have_value(original)
    expect(row.locator('[data-scan-field=total]')).to_have_value('6.00')
    name.fill('Ручное новое название')
    expect(row.locator('[data-receipt-create-name]')).to_be_visible()
    expect(row.locator('.scan-match')).not_to_contain_text('Новый товар')


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,1440])
def test_scan_catalog_reference_and_named_size_leave_receipt_money_intact(static_server_url,page_with_receipt_api_mock,width):
    from tests.e2e.test_receipt_codes_e2e import respond, FOUND, CODE
    p=page_with_receipt_api_mock;start(p,static_server_url,width)
    found={**FOUND,'name':'Укроп 40г','product_name':'Укроп 40г','package_quantity':None,'package_unit':None,
           'variant_snapshot':{'variant_id':41,'name':'Укроп 40г','codes':[CODE]},
           'catalog_price':{'amount':'2.99','currency':'BYN','recorded_at':'2026-10-16'}}
    respond(p,items=[found])
    text=f'ООО ГРИНРОЗНИЦА\nУкроп 40г\n{CODE} 2.29 x1.000 2.29\nИТОГО К ОПЛАТЕ 2.29\n24.10.2026 14:31:41'
    stub(p,text);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row').first
    expect(row.locator('.scan-catalog-reference')).to_contain_text('2,99 BYN')
    expect(row.locator('.scan-catalog-reference')).to_contain_text('16.10.2026')
    expect(row.locator('.scan-catalog-reference')).to_contain_text('из названия')
    expect(row.locator('[data-scan-field=price]')).to_have_value('2.29')
    expect(row.locator('[data-scan-field=total]')).to_have_value('2.29')
    expect(row.locator('[data-scan-field=discount]')).to_have_value('0.00')
    # Existing paid/discount arithmetic stays connected after importing metadata.
    row.locator('[data-scan-field=total]').fill('2.00')
    expect(row.locator('[data-scan-field=discount]')).to_have_value('0.29')
    p.fill('#scanTotal','2.00')
    row.locator('.scan-catalog-reference').scroll_into_view_if_needed()
    p.screenshot(path=f'/tmp/fa-scan-reference-{width}.png')
    assert p.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    p.locator('#scanConfirmed').check();p.click('#scanTransfer')
    item=p.evaluate("window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]")
    assert float(item['package_quantity'])==40 and item['package_unit']=='g'
    assert item['catalog_measurement_touched'] and item['catalog_edit_variant_id']==41
    assert float(item['unit_price'])==2 and float(item['discount_value'])==.29


@pytest.mark.e2e
def test_name_selection_shows_only_selected_stores_catalog_price(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock;start(p,static_server_url);seed_catalog(p)
    p.evaluate("""()=>{const product=window.App.state.receiptProductHints[0];
      product.sale_unit='piece';product.package_quantity=200;product.package_unit='g';
      product.offers[0].catalog_price={amount:'9.99',currency:'BYN',recorded_at:'2026-10-01'};
    }""")
    stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row').first
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('.scan-catalog-reference')).to_contain_text('9,99 BYN')
    expect(row.locator('[data-scan-field=price]')).to_have_value('4.99')
    size=row.get_by_role('spinbutton',name='Размер одной упаковки',exact=True)
    expect(size).to_have_value('200')
    size.fill('180')
    row.get_by_role('button',name='Отвязать товар каталога').click()
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(size).to_have_value('180')
    p.fill('#scanShop','Другой магазин')
    expect(row.locator('.scan-catalog-reference')).to_be_hidden()
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('.scan-catalog-reference')).to_be_hidden()

@pytest.mark.e2e
def test_loaded_catalog_preserves_price_and_size_when_template_hints_overlap(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock
    offer={'id':55,'product_id':51,'product_name':'Капучино (M)','name':'Капучино (M)',
           'shop_name':'Green','source_id':5,'latest_unit_price':'3.39','use_count':1}
    enriched={**offer,'catalog_price':{'amount':'3.39','currency':'BYN','recorded_at':'2026-03-31'},
              'sale_unit':'piece','package_quantity':'300','package_unit':'ml','measurement_source':'offer'}
    p.route('**/item-templates?**',lambda r:r.fulfill(json={'items':[offer],'total':1,'page':1,'page_size':200}))
    p.route('**/catalog-products?**',lambda r:r.fulfill(json={'items':[{'id':51,'name':'Капучино (M)','category_id':103,'offers':[enriched]}],'total':1,'page':1,'page_size':200}))
    p.route('**/lookup-codes',lambda r:r.fulfill(json={'items':[],'auto_match':False}))
    p.route('**/lookup-site-codes',lambda r:r.fulfill(json={'items':[],'state':'not_found'}))
    start(p,static_server_url,390)
    p.evaluate("window.App.getRuntimeModule('operation-modal').receiptCatalog.load()")
    stub(p,'ООО ГРИНРОЗНИЦА\n№ ДОК 123\nКапуч\n4816413213090 3.39\nИТОГО К ОПЛАТЕ 3.39\n25.10.2026 12:00:00')
    upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row').first
    expect(p.locator('#scanShop')).to_have_value('Green')
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('.scan-catalog-reference')).to_contain_text('3,39 BYN')
    expect(row.locator('.scan-catalog-reference')).to_contain_text('Green · 31.03.2026')
    expect(row.get_by_role('spinbutton',name='Размер одной упаковки',exact=True)).to_have_value('300')
    expect(row.locator('[data-scan-field=price]')).to_have_value('')
    expect(row.locator('[data-scan-field=quantity]')).to_have_value('')
    expect(row.locator('[data-scan-field=total]')).to_have_value('3.39')
    row.locator('.scan-catalog-reference').scroll_into_view_if_needed()
    p.screenshot(path='/tmp/fa-scan-catalog-price-fix.png')
    p.fill('#scanShop','Другой магазин')
    row.locator('[data-scan-field=name]').focus();row.locator('.receipt-template-suggestion').first.click()
    expect(row.locator('.scan-catalog-reference')).to_be_hidden()

@pytest.mark.e2e
def test_quantity_rescales_discount_per_unit_and_total(static_server_url,page_with_receipt_api_mock):
    p=page_with_receipt_api_mock;start(p,static_server_url,390)
    stub(p,PIZZA.replace('4.99 x1.000 4.99','1.85 x1.000 1.85\nСкидка -0.36').replace('К ОПЛАТЕ 4.99','К ОПЛАТЕ 1.49'))
    upload(p);p.click('#scanRun');row=p.locator('.scan-row').first
    open_scan_row(p.locator('.scan-row').first)
    expect(row.locator('[data-scan-field=discount]')).to_have_value('0.36')
    qty=row.locator('[data-scan-field=quantity]');qty.fill('2')
    expect(row.locator('[data-scan-field=discount]')).to_have_value('0.72')
    expect(row.locator('[data-scan-field=total]')).to_have_value('2.98')
    expect(row.locator('.scan-row-calculation')).to_contain_text('3,70 − 0,72 = 2,98 BYN')
    qty.fill('');qty.fill('1')
    expect(row.locator('[data-scan-field=discount]')).to_have_value('0.36')
    expect(row.locator('[data-scan-field=total]')).to_have_value('1.49')
    row.locator('[data-scan-field=total]').fill('1.50');qty.fill('2')
    expect(row.locator('[data-scan-field=discount]')).to_have_value('0.70')
    expect(row.locator('[data-scan-field=total]')).to_have_value('3.00')


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,1440])
def test_same_name_products_show_distinct_sources_without_merging(static_server_url,page_with_receipt_api_mock,width):
    p=page_with_receipt_api_mock;start(p,static_server_url,width);seed_catalog(p)
    p.evaluate('''()=>{
      const name='Рулет Столичный из птицы копчено-вареный 1кг';
      window.App.state.receiptProductHints=[
        {id:519,name,offers:[{id:542,source_id:5,shop_name:'Green',name}]},
        {id:568,name,offers:[{id:598,source_id:23,shop_name:'Маяк',name}]},
        {id:900,name:'Рулет Другой',offers:[
          {id:600,source_id:23,shop_name:'Маяк',name},
          {id:601,source_id:23,shop_name:'Маяк',name},
          {id:602,source_id:24,shop_name:'Источник с очень длинным названием для проверки переноса',name}]}];
    }''')
    stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row=p.locator('.scan-row').first
    row.locator('[data-scan-field=name]').fill('Рулет')
    options=row.locator('.receipt-template-suggestion')
    expect(options).to_have_count(3)
    expect(row.locator('[data-receipt-product-id="519"] .receipt-template-suggestion-sources')).to_have_text('Green')
    expect(row.locator('[data-receipt-product-id="568"] .receipt-template-suggestion-sources')).to_have_text('Маяк')
    expect(row.locator('[data-receipt-product-id="900"] .receipt-template-suggestion-sources')).to_have_text('Маяк · Источник с очень длинным названием для проверки переноса')
    assert p.locator('#receiptScanDialog').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    assert row.locator('.scan-catalog-list').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    from pathlib import Path
    target=Path('docs/_local/receipt-source-labels-20261027');target.mkdir(parents=True,exist_ok=True)
    p.screenshot(path=str(target/f'picker-{width}.png'),full_page=True)
    row.locator('[data-receipt-product-id="568"]').click()
    expect(row.locator('.scan-match')).to_contain_text('Из каталога')
    expect(row.locator('[data-scan-field=total]')).to_have_value('4.99')


@pytest.mark.e2e
@pytest.mark.parametrize('width,height',[(320,640),(390,844),(390,400),(1440,1000)])
def test_create_product_footer_stays_visible_while_results_scroll(static_server_url,page_with_receipt_api_mock,width,height):
    p=page_with_receipt_api_mock;start(p,static_server_url,width);seed_catalog(p)
    p.evaluate('''()=>{window.App.state.receiptProductHints=Array.from({length:24},(_,i)=>({
      id:1000+i,name:'Пицца вариант '+i+' с длинным названием и начинкой 200г',offers:[{
        id:2000+i,template_id:2000+i,source_id:301,shop_name:'Соседи',name:'Пицца вариант '+i}]}));}''')
    stub(p,PIZZA);upload(p);p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    p.set_viewport_size({'width':width,'height':height})
    row=p.locator('.scan-row').first;name=row.locator('[data-scan-field=name]')
    query='Пицца новая с очень длинным названием, курицей, грибами и сыром 200г'
    name.fill(query)
    name.evaluate("n=>n.scrollIntoView({block:'start'})")
    picker=row.locator('.scan-catalog-list');options=picker.locator('.receipt-product-options');create=picker.locator('[data-receipt-create-name]')
    expect(picker.locator('.receipt-template-suggestion')).to_have_count(8)
    expect(create).to_be_visible()
    def footer_bounds():
        return create.evaluate('''n=>{const b=n.getBoundingClientRect();return {x:b.x,y:b.y,right:b.right,bottom:b.bottom,
          hit:n.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),width:innerWidth,height:innerHeight};}''')
    before=footer_bounds()
    assert before['hit'] and before['x']>=0 and before['right']<=width and before['bottom']<=height
    assert options.evaluate('n=>n.scrollHeight>n.clientHeight+20')
    assert picker.evaluate('n=>n.scrollHeight<=n.clientHeight+1 && n.scrollWidth<=n.clientWidth+1')
    options.hover();p.mouse.wheel(0,600)
    p.wait_for_function("()=>document.querySelector('.scan-catalog-list:not([hidden]) .receipt-product-options').scrollTop>0")
    after=footer_bounds()
    assert after['hit'] and abs(after['y']-before['y'])<1
    assert options.evaluate('n=>n.getBoundingClientRect().bottom')<=create.bounding_box()['y']
    p.screenshot(path=f'/tmp/fa-create-footer-{width}-{height}.png')
    name.press('ArrowUp')
    expect(create).to_have_attribute('aria-selected','true')
    name.press('Enter')
    expect(picker).to_be_hidden();expect(row.locator('.scan-match')).to_contain_text('Новый товар')
    expect(name).to_have_value(query)
    expect(row.locator('[data-scan-field=total]')).to_have_value('4.99')


@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 1440])
def test_apply_catalog_price_is_explicit_and_preserves_missing_quantity_total(
        static_server_url, page_with_receipt_api_mock, width):
    from tests.e2e.test_receipt_codes_e2e import respond, FOUND, CODE
    p = page_with_receipt_api_mock
    start(p, static_server_url, width)
    respond(p, items=[{**FOUND, 'catalog_price': {
        'amount': '3.39', 'currency': 'BYN', 'recorded_at': '2026-03-31'}}])
    stub(p, f'ООО ГРИНРОЗНИЦА\nКапучино\n{CODE} 2.29 x1.000 2.29\nИТОГО К ОПЛАТЕ 2.29\n24.10.2026 14:31:41')
    upload(p); p.click('#scanRun')
    open_scan_row(p.locator('.scan-row').first)
    row = p.locator('.scan-row').first
    price = row.locator('[data-scan-field=price]')
    quantity = row.locator('[data-scan-field=quantity]')
    paid = row.locator('[data-scan-field=total]')
    discount = row.locator('[data-scan-field=discount]')
    button = row.get_by_role('button', name='Подтянуть цену', exact=True)
    expect(button).to_be_visible()
    expect(price).to_have_value('2.29')
    p.locator('#scanConfirmed').check()
    button.click()
    expect(price).to_have_value('3.39')
    expect(paid).to_have_value('3.39')
    expect(discount).to_have_value('0.00')
    expect(p.locator('#scanConfirmed')).not_to_be_checked()
    quantity.fill('2')
    discount.fill('0.20')
    button.click()
    expect(paid).to_have_value('6.58')
    expect(discount).to_have_value('0.20')
    quantity.fill('')
    paid.fill('3.39')
    price.fill('')
    paid.fill('3.39')
    button.click()
    expect(price).to_have_value('3.39')
    expect(quantity).to_have_value('')
    expect(paid).to_have_value('3.39')
    p.locator('[data-choice-for="scanCurrency"] [data-choice="USD"]').click()
    expect(button).to_be_disabled()
    p.locator('[data-choice-for="scanCurrency"] [data-choice="BYN"]').click()
    expect(button).to_be_enabled()
    button.scroll_into_view_if_needed()
    assert p.locator('#receiptScanDialog').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
    p.screenshot(path=f'/tmp/fa-catalog-price-button-{width}.png')

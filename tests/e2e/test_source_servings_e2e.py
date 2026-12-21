import pytest
from playwright.sync_api import expect

from tests.e2e.test_operation_editor_ux_e2e import open_editor
from tests.e2e.test_product_primary_codes_e2e import setup, card, barcode
from tests.e2e.test_receipt_picker_store_scope_e2e import static_server_url, page_with_receipt_api_mock
from tests.e2e.test_receipt_scan_e2e import open_scan_row, start, stub, upload

CODE = '4816413213090'
PAYLOAD = "window.App.getRuntimeModule('operation-modal').getCreateReceiptPayload()[0]"


@pytest.mark.e2e
@pytest.mark.parametrize('width', [390, 1440])
def test_source_portion_edit_does_not_import_other_barcode(static_server_url, page_with_receipt_api_mock, width):
    p = page_with_receipt_api_mock
    writes = setup(p, static_server_url, width, many=True)
    p.route('**/catalog-products/401/identity', lambda r: r.fulfill(json={
        'variants': [
            dict(id=41, source_id=301, name='Green', sale_unit='piece', package_quantity='250', package_unit='ml', codes=[CODE]),
            dict(id=42, source_id=302, name='Соседи', sale_unit='piece', package_quantity='300', package_unit='ml', codes=[]),
        ], 'offers': [dict(template_id=501, variant_id=41), dict(template_id=502, variant_id=42)]}))
    p.evaluate("window.App.getRuntimeModule('catalog-product-codes').reload()")
    p.locator('[data-product-tab=offers]').click()
    field = card(p, 502).get_by_role('spinbutton', name='Объём порции')
    expect(field).to_have_value('300')
    field.fill('250')
    field.press('Tab')
    expect(barcode(p, 502)).to_have_value('')
    expect(barcode(p)).to_have_value(CODE)
    assert card(p, 502).evaluate('el => el.scrollWidth <= el.clientWidth+1')
    p.locator('#submitCatalogProductBtn').click()
    expect(p.locator('#catalogProductModal')).to_be_hidden()
    edits = writes[-1]['codes']
    assert edits['barcodes'] == []
    assert edits['offer_sizes'] == [dict(template_id=502, use_product_size=False, variant_id=42,
                                        sale_unit='piece', package_quantity='250', package_unit='ml')]


@pytest.mark.e2e
@pytest.mark.parametrize('width', [390, 1440])
def test_manual_source_change_and_size_edit(static_server_url, page_with_receipt_api_mock, width):
    p = page_with_receipt_api_mock
    open_editor(p, static_server_url, width)
    p.locator('#createOperationModeSwitch [data-operation-mode=receipt]').click()
    p.evaluate("""async () => {
      await window.App.getRuntimeModule('operation-modal').receiptCatalog.load();
      const state=window.App.state;
      state.itemSources=[{id:301,name:'Green'},{id:302,name:'Кофе Саунд'}];
      state.receiptTemplateHints=[];
      const common={name:'Капучино (S)', sale_unit:'piece',measurement_source:'offer',source_serving:true};
      state.receiptProductHints=[{id:901,name:common.name,category_id:101,sale_unit:'piece',
        barcode_variants:[{id:41,source_id:301,codes:['4816413213090']}], offers:[
          {...common,id:701,source_id:301,shop_name:'Green',variant_id:41,barcodes:['4816413213090']},
          {...common,id:702,source_id:302,shop_name:'Кофе Саунд',variant_id:42,package_quantity:'260',package_unit:'ml'}]}];
    }""")
    store = p.locator('[data-receipt-store=create]')
    store.fill('Кофе Саунд')
    store.press('Tab')
    line = p.locator('#receiptItemsList .receipt-item-row').first
    name = line.locator('[data-receipt-field=name]')
    name.fill(CODE)
    expect(line.locator('[data-code-variant="41"]')).to_have_count(0)
    name.fill('Капучино')
    suggestion = line.locator('[data-receipt-product-id="901"]').first
    expect(suggestion).to_contain_text('260 мл')
    suggestion.click()
    line.locator('[data-receipt-field=unit_price]').fill('4.70')
    assert p.evaluate(PAYLOAD)['variant_id'] == 42
    store.fill('Green')
    store.press('Tab')
    p.wait_for_function('() => window.App.state.createReceiptItems[0].variant_id===41')
    current = p.evaluate(PAYLOAD)
    assert current['package_quantity'] is None and current['package_unit'] is None
    assert current['template_id'] == 701 and float(current['unit_price']) == 4.70
    line.locator('[data-receipt-details-toggle]').click()
    line.get_by_role('spinbutton', name='Объём порции').fill('275')
    line.locator('.measurement-size [data-unit=ml]').click()
    changed = p.evaluate(PAYLOAD)
    assert changed['catalog_measurement_touched'] and changed['catalog_edit_variant_id']==41
    assert changed['variant_id'] is None and float(changed['package_quantity'])==275


@pytest.mark.e2e
@pytest.mark.parametrize('change_shop', [True, False])
def test_scan_edit_uses_own_serving_and_printed_price(static_server_url, page_with_receipt_api_mock, change_shop):
    p = page_with_receipt_api_mock
    start(p, static_server_url, 390)
    p.route('**/catalog-products/lookup-codes',lambda r:r.fulfill(json={'auto_match':True,'items':[{
        'product_id':901, 'template_id':701, 'source_id':301, 'source_serving':True,
        'name':'Капучино (М)', 'product_name':'Капучино (М)', 'category_id':101, 'variant_id':41,
        'sale_unit':'piece', 'package_quantity':'260.000', 'package_unit':'ml',
        'matched_by':['barcode'], 'matched_codes':[CODE],
        'variant_snapshot':{'variant_id':41, 'name':'Green', 'codes':[CODE]}
    }]}))
    stub(p, f'''ООО ГРИНРОЗНИЦА
№ ДОК 1
Кофе М в ассортименте
{CODE} 3.39 x1.000 3.39
ИТОГО К ОПЛАТЕ 3.39
13.10.2026 22:53:51''')
    upload(p)
    p.click('#scanRun')
    line = p.locator('.scan-row').first
    open_scan_row(line)
    expect(line.locator('.scan-row-quantity')).to_contain_text('260 мл')
    line.get_by_role('spinbutton', name='Объём порции').fill('280')
    expect(line.locator('.scan-row-quantity')).to_contain_text('280 мл')
    if change_shop:
        owner = dict(kind='barcode', code=CODE, source_id=301, other_source=True,
                     product_id=901, variant_id=41, product_name='Капучино (М)')
        p.route('**/catalog-products/lookup-codes', lambda r:r.fulfill(json={
            'items': [], 'auto_match': False, 'owners':[owner]}))
        p.locator('#scanShop').fill('KFC')
        expect(line.locator('.code-matches')).to_contain_text('Другой источник')
        expect(line.locator('.code-matches')).to_contain_text('Только в чеке')
        expect(line.locator('.scan-row-quantity')).not_to_contain_text('280 мл')
    p.locator('#scanConfirmed').check()
    p.click('#scanTransfer')
    data = p.evaluate(PAYLOAD)
    assert float(data['unit_price']) == 3.39
    if change_shop:
        assert not data.get('catalog_codes') and not data.get('catalog_measurement_touched')
        assert data['receipt_codes'] == [{'kind':'barcode','code': CODE}]
        assert not data.get('variant_id') and not data.get('package_quantity')
    else:
        assert data['catalog_edit_variant_id']==41 and data['catalog_measurement_touched']
        assert data['template_id']==701 and float(data['package_quantity'])==280

"""Keep store servings and shared retail barcodes independent across receipt paths."""
from decimal import Decimal

import pytest

from app.db.models import Category
from app.db.session import get_db
from app.main import app
from tests.api.test_catalog_identity_api import get
from tests.api.test_catalog_product_linkage_api import client, _category
from tests.api.test_receipt_codes_api import lookup, receipt

ROOT = '/api/v1/operations/catalog-products'
GREEN = {'kind': 'barcode', 'code': '4816413213090'}
OTHER = {'kind': 'barcode', 'code': '5901234123457'}


def cup(client, shop, size, entries=(), **kw):
    return receipt(client, list(entries), name='Капучино (M)', shop_name=shop,
                   sale_unit='piece', package_quantity=size, package_unit='ml' if size else None, **kw)


def row(response):
    assert response.status_code == 201, response.text
    return response.json()['receipt_items'][0]


def offers(client, pid):
    return {o['shop_name']: o for o in client.get(f'{ROOT}/{pid}').json()['offers']}


def assign(client, pid, line, vid):
    r = client.put(f"{ROOT}/{pid}/offers/{line['template_id']}/identity", json={'variant_id':vid})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize('entries', [[], [{'kind':'retailer','code':'1001235'}], [OTHER]])
def test_resizing_shared_package_does_not_take_codes_or_size_from_either_shop(client, entries):
    first = cup(client, 'Green', '250', [GREEN])
    green = row(first)
    pid = green['product_id']
    shared = green['variant_snapshot']['variant_id']
    kfc = row(cup(client, 'KFC', '250', product_id=pid))
    assign(client, pid, kfc, shared)
    cofix = row(cup(client, 'Cofix', '300', [{'kind':'barcode','code':'4811040140757'}], product_id=pid))
    changes = dict(product_id=pid, template_id=kfc['template_id'],
                   catalog_measurement_touched=True, catalog_edit_variant_id=shared)
    updated = row(cup(client, 'KFC', '300', entries, **changes))
    other_id = cofix['variant_snapshot']['variant_id']
    current = updated['variant_snapshot']
    assert current['codes'] == ([OTHER['code']] if OTHER in entries else [])
    assert current['variant_id'] not in (shared, other_id)
    assert lookup(client, [GREEN])['items'][0]['variant_id'] == shared
    by_shop = offers(client, pid)
    assert by_shop['Green']['variant_id'] == shared and by_shop['Cofix']['variant_id'] == other_id
    assert Decimal(by_shop['KFC']['package_quantity']) == 300
    assert Decimal(client.get(f'{ROOT}/{pid}').json()['package_quantity']) == 250
    assert row(cup(client, 'KFC', '300', entries, **changes))['variant_snapshot'] == current
    assert client.get(f"/api/v1/operations/{first.json()['id']}").json()['receipt_items'][0] == green


def test_resize_without_a_barcode_preserves_registration_even_for_only_offer(client):
    first = row(cup(client, 'Green', '250', [GREEN]))
    pid = first['product_id']
    vid = first['variant_snapshot']['variant_id']
    changed = row(cup(client, 'Green', '300', product_id=pid, template_id=first['template_id'],
                      catalog_edit_variant_id=vid, catalog_measurement_touched=True))
    assert changed['variant_snapshot']['codes'] == []
    assert lookup(client, [GREEN])['items'][0]['variant_id'] == vid


def test_cannot_implicitly_move_shared_or_unrelated_barcode_even_when_supplied(client):
    green = row(cup(client, 'Green', '250', [GREEN]))
    pid = green['product_id']
    shared = green['variant_snapshot']['variant_id']
    kfc = row(cup(client, 'KFC', '250', product_id=pid))
    assign(client, pid, kfc, shared)
    original = get(client, pid)
    rejected = cup(client, 'KFC', '300', [GREEN], product_id=pid, template_id=kfc['template_id'],
                   catalog_measurement_touched=True, catalog_edit_variant_id=shared)
    assert rejected.status_code == 400
    assert rejected.json()['detail']['type'] == 'receipt_code_conflict'
    assert get(client, pid) == original
    # The explicit transfer reviewed in the UI must remain usable in the same transaction.
    transfer = dict(**GREEN, from_product_id=pid, from_variant_id=shared, from_archived=False)
    result = row(cup(client, 'KFC', '300', [GREEN], product_id=pid, template_id=kfc['template_id'],
                     receipt_codes=[GREEN], code_transfers=[transfer],
                     catalog_measurement_touched=True, catalog_edit_variant_id=shared))
    assert lookup(client, [GREEN], 'KFC')['items'][0]['variant_id'] == result['variant_snapshot']['variant_id']


def test_source_servings_with_equal_sizes_stay_independent_and_preserve_old_receipts(client):
    category_id = _category(client, 'Кофе/кофейни')
    generator = app.dependency_overrides[get_db]()
    db = next(generator)
    try:
        db.get(Category, category_id).source_servings = True
        db.commit()
    finally:
        generator.close()

    original = cup(client, 'Green', '250', [GREEN], category_id=category_id)
    green = row(original)
    vid = green['variant_snapshot']['variant_id']
    pid = green['product_id']
    assert client.get(f'{ROOT}/{pid}').json()['package_quantity'] is None
    assert offers(client, pid)['Green']['source_serving']
    beans = row(receipt(client, [], name='Зерно', category_id=category_id,
                        sale_unit='pack', package_quantity='250', package_unit='g'))
    assert not offers(client, beans['product_id'])['Green']['source_serving']

    kfc = row(cup(client, 'KFC', '250', product_id=pid, catalog_measurement_touched=True))
    kvid = kfc['variant_snapshot']['variant_id']
    assert kvid != vid and not kfc['variant_snapshot']['codes']
    conflict = lookup(client, [GREEN], 'KFC')
    assert not conflict['auto_match'] and not conflict['items']
    assert conflict['owners'][0]['other_source']
    assert lookup(client, [GREEN])['auto_match']
    new_source = row(cup(client, 'Новая кофейня', None, product_id=pid))
    own = offers(client, pid)['Новая кофейня']
    assert own['source_serving'] and own['package_quantity'] is None
    assert own['variant_id'] == new_source['variant_snapshot']['variant_id']
    assert own['variant_id'] not in (kvid, vid)
    extra = client.post(f"{ROOT}/{pid}/offers", json={'shop_name':'Точка из каталога'})
    assert extra.status_code == 201, extra.text
    assert extra.json()['source_serving'] and extra.json()['package_quantity'] is None
    assert extra.json()['variant_id'] not in (None, kvid, vid, own['variant_id'])
    assert client.put(f"{ROOT}/{pid}/offers/{kfc['template_id']}/identity", json={'variant_id':vid}).status_code == 400
    assert cup(client, 'KFC', '250', product_id=pid, variant_id=vid).status_code == 400
    assert cup(client, 'KFC', '300', product_id=pid, catalog_measurement_touched=True,
               catalog_edit_variant_id=vid).status_code == 400
    assert cup(client, 'KFC', '250', [GREEN], product_id=pid).status_code == 400

    plan = client.post('/api/v1/plans', json={'kind':'expense','scheduled_date':'2026-12-22','receipt_items':[{
        'name':green['name'], 'product_id':pid, 'template_id':green['template_id'], 'shop_name':'Green',
        'quantity':'1', 'unit_price':'3.39', 'sale_unit':'piece', 'package_quantity':'260', 'package_unit':'ml',
        'catalog_measurement_touched':True, 'catalog_edit_variant_id':vid,
    }]})
    changed = row(plan)
    assert changed['variant_snapshot']['codes'] == [GREEN['code']]
    assert Decimal(lookup(client, [GREEN])['items'][0]['package_quantity']) == 260
    assert Decimal(offers(client, pid)['KFC']['package_quantity']) == 250
    assert client.get(f"/api/v1/operations/{original.json()['id']}").json()['receipt_items'][0] == green
    assert client.post(f"/api/v1/plans/{plan.json()['id']}/confirm").status_code == 200
    edited = client.patch(f'{ROOT}/{pid}', json={'codes':{'offer_sizes':[{
        'template_id':kfc['template_id'], 'use_product_size':False, 'sale_unit':'piece',
        'package_quantity':'260', 'package_unit':'ml', 'variant_id':kvid,
    }]}})
    assert edited.status_code == 200, edited.text
    by_shop = offers(client, pid)
    assert by_shop['Green']['variant_id'] == vid and by_shop['KFC']['variant_id'] == kvid
    assert Decimal(by_shop['KFC']['package_quantity']) == 260

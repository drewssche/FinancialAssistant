from collections import deque
from contextlib import contextmanager

import httpx
import pytest

from app.services import open_food_facts as facts
from app.services import receipt_site_service as site
from tests.api import test_receipt_site_codes_api as receipts
from tests.api.test_catalog_media_sources_api import _upload
from tests.api.test_receipt_codes_api import lookup as catalog_lookup, receipt
from tests.api.test_retailer_price_providers import GREEN

client = receipts.client
CODE = receipts.CODE
PHOTO = 'https://images.openfoodfacts.org/images/products/481/104/014/0757/front_ru.21.200.jpg'


def test_local_barcode_result_includes_owners_photo_across_stores(client):
    codes = [{'kind': 'barcode', 'code': CODE}]
    item, = receipt(client, codes).json()['receipt_items']
    response = _upload(client, f"/api/v1/operations/item-templates/{item['template_id']}/image")
    assert response.status_code == 200
    image_id = response.json()['image_id']
    for shop in ('Green', 'Другой магазин'):
        hit, = catalog_lookup(client, codes, shop)['items']
        assert hit['product_image_id'] == image_id
    receipts.app.dependency_overrides[receipts.get_current_user_id] = lambda: 2
    assert not catalog_lookup(client, codes)['items']
    assert client.get(f'/api/v1/operations/media/{image_id}/thumb').status_code == 404


@pytest.fixture(autouse=True)
def public_sources(monkeypatch):
    site.discover.cache_clear()
    facts.lookup.cache_clear()
    monkeypatch.setattr(site.preview, 'search_products', lambda *args: [])
    monkeypatch.setattr(facts, '_requests', deque())
    requests = []

    @contextmanager
    def stream(self, method, url, *, params, headers):
        requests.append((method, url, params, headers))
        yield httpx.Response(200, request=httpx.Request(method, url), json={'product': {
            'code': CODE, 'product_name_ru': 'Пельмени', 'product_name': 'Dumplings', 'quantity': '430 g',
            'brands': 'Бульварские', 'image_front_small_url': PHOTO}})

    monkeypatch.setattr(httpx.Client, 'stream', stream)
    yield requests
    site.discover.cache_clear()
    facts.lookup.cache_clear()


def test_unsupported_shop_public_preview_is_exact_read_only_and_cached(client, public_sources, monkeypatch):
    calls = []
    monkeypatch.setattr(site.preview, 'search_products', lambda *args: calls.append(args) or [])
    for _ in range(2):
        data = receipts.lookup(client, shop_name='Маяк', barcode_preview=True, name='Личные данные').json()
        assert data['state'] == 'found' and not data['auto_match']
        item, = data['items']
        assert item['name'] == 'Пельмени' and item['size_label'] == '430 г' and item['brand'] == 'Бульварские'
        assert item['source'] == 'Open Food Facts' and item['url'].endswith('/product/' + CODE)
        assert item['matched_code'] == CODE.zfill(14) and item['matched_by'] == 'barcode'
        assert item['reference_only'] and not item['site_selection'] and item['image_token']
        assert not {'site_price', 'measurement', 'image_url'} & item.keys()
    assert not calls  # A verified photo does not wait for unrelated retailer sites.
    (method, url, params, headers), = public_sources
    assert (method, url) == ('GET', f'https://world.openfoodfacts.org/api/v3/product/{CODE}')
    assert set(params) == {'fields'} and set(headers) == {'User-Agent'}
    monkeypatch.setattr(site.preview, 'thumbnail', lambda url, bucket: 'ok' if url == PHOTO else None)
    assert site.ReceiptSiteService(None).image(user_id=1, token=item['image_token'])['image'] == 'ok'
    assert not site.ReceiptSiteService(None).image(user_id=2, token=item['image_token'])['image']
    assert client.get('/api/v1/operations/catalog-products').json()['total'] == 0


def test_retailer_photo_completes_missing_reference_and_cannot_attach_or_supply_a_price(client, monkeypatch):
    def search(key, query, kind):
        assert key != 'edostavka' and query == CODE and kind == 'barcode'
        if key == 'sosedi':
            raise ValueError('unavailable')
        return [{'url': GREEN}]

    monkeypatch.setattr(facts, '_read', lambda code: {'code': CODE, 'product_name': 'Товар без фото'})
    monkeypatch.setattr(site.preview, 'search_products', search)
    monkeypatch.setattr(site.preview, 'fetch_product', lambda url: {
        'name': 'Товар', 'url': url, 'source': 'Green', 'image_url': 'https://cdn.ime.by/photo.jpg',
        'identifiers': {'barcodes': [CODE]}, 'site_price': {'price': '800.00'}, 'measurement': {'package_unit': 'g'}})
    item, = receipts.lookup(client, barcode_preview=True).json()['items']
    assert item['source'] == 'Green' and item['reference_only'] and not item['site_selection']
    assert item['image_token'] and 'site_price' not in item and 'measurement' not in item


def test_public_miss_checks_other_stores_only_by_barcode(client, monkeypatch):
    calls = []
    monkeypatch.setattr(facts, '_read', lambda code: None)
    monkeypatch.setattr(site.preview, 'search_products', lambda *args: calls.append(args) or [])
    result = receipts.lookup(client, barcode_preview=True, name='Личные данные')
    assert result.json()['state'] == 'not_found'
    assert set(calls) == {('green', CODE, 'barcode'), ('sosedi', CODE, 'barcode')}


@pytest.mark.parametrize('kind,code', [
    ('retailer', CODE), ('internal', CODE), ('barcode', '2233920228583'), ('unknown', '12345')])
def test_local_identifiers_never_leave_store(client, public_sources, monkeypatch, kind, code):
    monkeypatch.setattr(site.preview, 'search_products', lambda *a: pytest.fail('unexpected lookup'))
    result = receipts.lookup(client, codes=[{'kind': kind, 'code': code}], barcode_preview=True)
    assert result.json()['state'] == 'missing_codes' and not public_sources


@pytest.mark.parametrize('product', [None, {'code': '4810729017151', 'product_name': 'Пельмени'}, {'code': CODE}])
def test_name_alone_or_missing_result_cannot_produce_a_preview(client, monkeypatch, product):
    monkeypatch.setattr(facts, '_read', lambda code: product)
    data = receipts.lookup(client, barcode_preview=True, shop_name='Корона').json()
    assert data['state'] == 'not_found' and not data['items']


def test_unavailable_public_catalog_does_not_hide_a_verified_text_card(client, monkeypatch):
    monkeypatch.setattr(site.preview, 'search_products', lambda key, *a: [{'url': GREEN}] if key == 'green' else [])
    monkeypatch.setattr(site.preview, 'fetch_product', lambda url: {
        'name': 'Товар', 'url': url, 'source': 'Green', 'identifiers': {'barcodes': [CODE]}})
    monkeypatch.setattr(facts, '_requests', deque([facts.time.monotonic()] * 12))
    item, = receipts.lookup(client, barcode_preview=True).json()['items']
    assert item['source'] == 'Green' and not item['image_token']
    assert receipts.lookup(client, barcode_preview=True, shop_name='Green').json()['state'] == 'unavailable'


@pytest.mark.parametrize('url', ['https://images.openfoodfacts.org/anything.jpg', PHOTO.replace('.org/', '.org.example/'),
                                 PHOTO.replace('https:', 'http:'), 'https://cdn.ime.by/other.jpg'])
def test_public_catalog_photo_must_come_from_its_own_product_cdn(client, monkeypatch, url):
    monkeypatch.setattr(facts, '_read', lambda code: {'code': CODE, 'product_name': 'Товар', 'image_small_url': url})
    item, = receipts.lookup(client, barcode_preview=True).json()['items']
    assert not item['image_token']

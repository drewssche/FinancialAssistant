"""Public, read-only product lookup. Never send receipt text or retailer identifiers."""
import json
import re
import time
from collections import deque
from functools import lru_cache
from threading import Lock

import httpx

from app.services.catalog_match_service import barcodes
from app.services.receipt_product_preview import safe_image_url

ORIGIN = 'https://world.openfoodfacts.org'
FIELDS = ('code,product_name_ru,product_name,generic_name_ru,brands,quantity,'
          'image_front_small_url,image_small_url')
_requests: deque[float] = deque()
_lock = Lock()


def _reserve_request():
    # Leave headroom under the public product endpoint's limit (15 reads/min/IP).
    with _lock:
        now = time.monotonic()
        while _requests and _requests[0] <= now - 60:
            _requests.popleft()
        if len(_requests) >= 12:
            raise ValueError('Open Food Facts rate limit')
        _requests.append(now)


def _read(code):
    _reserve_request()
    with httpx.Client(timeout=3, follow_redirects=False, trust_env=False) as client:
        with client.stream('GET', f'{ORIGIN}/api/v3/product/{code}', params={'fields': FIELDS},
                           headers={'User-Agent': 'FinAsist/1.0 (https://financeweaselapp.duckdns.org)'}) as response:
            if response.status_code == 404:
                return None
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > 64_000:
                    raise ValueError('Unexpected product response size')
            data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get('product'), dict):
        raise ValueError('Unexpected product response')
    return data['product']


@lru_cache(maxsize=512)
def lookup(gtin, bucket):
    """Cache hits and misses, but allow transient failures to be retried."""
    if gtin not in barcodes([gtin]):
        raise ValueError('Expected a canonical GTIN')
    code = gtin[-8:] if gtin.startswith('000000') else gtin[1:] if gtin.startswith('0') else gtin
    product = _read(code)
    if not product or gtin not in barcodes([product.get('code')]):
        return None

    def field(key):
        value = product.get(key)
        return value.strip() if isinstance(value, str) else ''

    name = field('product_name_ru') or field('product_name') or field('generic_name_ru')
    if not name:
        return None
    url = f'{ORIGIN}/product/{code}'
    image = field('image_front_small_url') or field('image_small_url')
    size = field('quantity')[:80]
    amount = re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(kg|g|ml|l)(?:\s*[e℮])?', size, re.I)
    if amount:
        unit = {'kg': 'кг', 'g': 'г', 'ml': 'мл', 'l': 'л'}[amount[2].lower()]
        size = f'{amount[1]} {unit}'
    return {
        'name': name[:320], 'brand': field('brands')[:120], 'size_label': size,
        'url': url, 'source': 'Open Food Facts', 'matched_by': 'barcode', 'matched_code': gtin,
        'image_url': safe_image_url(image, url) if image.startswith('https://images.openfoodfacts.org/') else None,
    }

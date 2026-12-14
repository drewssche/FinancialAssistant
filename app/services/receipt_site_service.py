"""Read-only receipt discovery; verified selections join the operation transaction."""
import hashlib
import hmac
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from functools import lru_cache
from threading import BoundedSemaphore

import httpx
from jose import JWTError, jwt

from app.core.config import get_settings
from app.db.models.catalog_identity import CatalogOfferIdentity
from app.db.models.catalog_watch import CatalogOfferWatch
from app.services import retailer_price_provider as provider
from app.services import receipt_product_preview as preview
from app.services import korona_product_provider as korona
from app.services import open_food_facts
from app.db.models.operation_item_template import OperationItemTemplate
from app.services.catalog_match_service import barcodes
from app.services.catalog_watch_service import CatalogWatchService, now
from app.services.item_source_service import ItemSourceService
from app.services.receipt_code_service import variable_code

_reference_workers = ThreadPoolExecutor(max_workers=6, thread_name_prefix='receipt-preview')
_reference_slots = BoundedSemaphore(6)


def signing_key():
    # A receipt selection must never be usable as an API access token.
    return hmac.new(get_settings().app_secret_key.encode(), b'receipt-site-selection-v1', hashlib.sha256).hexdigest()


def code_context(codes):
    result = set()
    for entry in codes:
        code = entry['code'].strip()
        if not code:
            continue
        kind = entry['kind']
        # Internal store labels are not a website's stable SKU or global GTIN.
        if kind == 'internal' or variable_code(code):
            continue
        canonical = barcodes([code]) if kind in ('barcode', 'unknown') else set()
        if kind == 'barcode' and not canonical:
            raise ValueError('Проверьте контрольную цифру штрихкода')
        result.add(('barcode', next(iter(canonical))) if canonical else ('retailer', code))
    return sorted(result)


def matches_receipt_context(chosen, item, normalize):
    # Older clients signed catalog registrations. New reviews sign the printed codes,
    # which can include a code the user chose to keep only on this receipt.
    for field in ('catalog_codes', 'receipt_codes'):
        if chosen.get('codes') == [list(pair) for pair in normalize(item.get(field) or [])]:
            return True
    return False


@lru_cache(maxsize=128)
def discover(key, queries, bucket, saved_url=None):
    """Short bounded cache contains public retailer data only, never account data."""
    hits, exact, incomplete = {}, [], len(queries) > 3
    requested_barcodes = {code for kind, code in queries if kind == 'barcode'}
    articles = {code for kind, code in queries if kind == 'retailer'}

    def verify(url):
        actual_key, url = provider.identify_url(url)
        if actual_key != key:
            raise ValueError('Сайт результата не соответствует источнику')
        snapshot = preview.fetch_product(url)
        if provider.identify_url(snapshot['url']) != (key, url):
            raise ValueError('Карточка сайта не соответствует результату поиска')
        ids = snapshot.get('identifiers', {})
        actual_barcodes = barcodes(ids.get('barcodes', []))
        barcode_match = bool(requested_barcodes & actual_barcodes)
        article_match = str(ids.get('article') or '') in articles
        conflict = bool(requested_barcodes and actual_barcodes and not barcode_match)
        ambiguous = conflict or bool(articles and ids.get('article') and not article_match)
        if (barcode_match or article_match) and not conflict:
            snapshot['code_warning'] = 'Артикул на сайте отличается от артикула в чеке' if articles and not article_match else ''
            snapshot['matched_by'] = 'barcode' if barcode_match else 'retailer'
            snapshot['matched_code'] = next(iter(sorted(requested_barcodes & actual_barcodes))) if barcode_match else str(ids['article'])
            return snapshot, ambiguous
        return None, ambiguous

    if saved_url:
        try:
            snapshot, ambiguous = verify(saved_url)
            if snapshot and not ambiguous:
                return [snapshot], False
        except (ValueError, LookupError, OSError):
            pass
    for kind, code in queries[:3]:
        query = code[1:] if kind == 'barcode' and len(code) == 14 and code.startswith('0') else code
        try:
            found = preview.search_products(key, query, kind)
        except (ValueError, LookupError, OSError):
            incomplete = True
            continue
        incomplete |= len(found) >= (3 if key == 'sosedi' else 8)
        for hit in found:
            actual_key, url = provider.identify_url(hit['url'])
            if actual_key != key:
                raise ValueError('Сайт результата не соответствует источнику')
            hits[url] = hit
    if not hits and incomplete:
        raise ValueError('Поиск сайта не завершён')
    incomplete |= len(hits) > 8
    failed = 0
    for url in list(hits)[:8]:
        try:
            snapshot, ambiguous = verify(url)
            incomplete |= ambiguous
            if snapshot:
                exact.append(snapshot)
        except preview.ProductMissing:
            continue
        except (ValueError, LookupError, OSError):
            failed += 1
            incomplete = True
    if hits and failed == min(len(hits), 8):
        raise ValueError('Карточки сайта не удалось проверить')
    return exact, incomplete


def _barcode_reference(key, codes):
    """One verified card for the open row. Workers only see public codes, never the DB."""
    queries = tuple(c for c in code_context(codes) if c[0] == 'barcode')
    if not queries:
        return None, 'missing_codes'
    partial = len(queries) > 3
    queries = queries[:3]
    candidates, jobs = [], []
    # A small exact-code response can avoid several slow retailer search and product pages.
    for _, gtin in queries:
        try:
            item = open_food_facts.lookup(gtin, int(time.time() // 21600))
        except (ValueError, OSError, httpx.HTTPError):
            partial = True
            break
        if item:
            if item.get('image_url'):
                return item, 'found'
            candidates.append(item)

    for store in provider.PROVIDERS:
        if store == key:
            continue
        # A slow site must not build an unbounded queue when users open many rows.
        if not _reference_slots.acquire(blocking=False):
            partial = True
            continue
        try:
            job = _reference_workers.submit(discover, store, queries, int(time.time() // 300))
        except RuntimeError:
            _reference_slots.release()
            partial = True
            continue
        job.add_done_callback(lambda _: _reference_slots.release())
        jobs.append(job)
    try:
        for job in as_completed(jobs, timeout=6):
            try:
                matches, incomplete = job.result()
                partial |= incomplete
                for item in matches:
                    if item.get('image_url'):
                        return item, 'found'
                    candidates.append(item)
            except (ValueError, LookupError, OSError, httpx.HTTPError):
                partial = True
    except TimeoutError:
        partial = True
    if candidates:
        return max(candidates, key=lambda s: bool(s.get('brand')) + bool(s.get('size_label'))), 'found'
    return None, 'unavailable' if partial else 'not_found'


def _image_token(user_id, snapshot):
    if not snapshot.get('image_url'):
        return None
    return jwt.encode({'user_id': user_id, 'purpose': 'receipt-thumbnail', 'url': snapshot['image_url'],
                       'exp': now() + timedelta(hours=1)}, signing_key(), algorithm='HS256')


class ReceiptSiteService:
    def __init__(self, db):
        self.db = db

    def lookup(self, *, user_id, codes, name='', shop_name='', source_id=None, template_id=None, other_sources=False,
               barcode_preview=False, refresh=False, refresh_selection=None):
        if source_id:
            shop_name = ItemSourceService(self.db).get(user_id=user_id, source_id=source_id)['name']
        if barcode_preview:
            snapshot, state = _barcode_reference(provider.source_provider(shop_name), codes)
            items = []
            if snapshot:
                # No price, measurement, or signed link from a different source.
                fields = ('name', 'url', 'source', 'matched_by', 'matched_code', 'size_label', 'brand')
                items.append({field: snapshot.get(field) for field in fields} | {
                    'site_selection': None, 'reference_only': True, 'barcode_preview': True,
                    'image_token': _image_token(user_id, snapshot)})
            return {'items': items, 'state': state, 'auto_match': False}
        if korona.is_source(shop_name) and not other_sources:
            return self.lookup_korona(user_id=user_id, codes=codes, name=name, template_id=template_id, refresh=refresh)
        key = provider.source_provider(shop_name)
        context = code_context(codes)
        if other_sources:
            # A store SKU/internal label has no meaning at another retailer.
            context = [(kind, code) for kind, code in context if kind == 'barcode']
        if not context:
            return {'items': [], 'auto_match': False, 'state': 'missing_codes'}
        if not key and not other_sources:
            return {'items': [], 'auto_match': False, 'state': 'unsupported'}
        saved_url = None
        if template_id:
            identity = self.db.get(CatalogOfferIdentity, template_id)
            if identity and identity.user_id != user_id:
                raise LookupError('Предложение не найдено')
            if identity and identity.product_url:
                try:
                    saved_key, url = provider.identify_url(identity.product_url)
                    if saved_key == key:
                        saved_url = url
                except ValueError:
                    pass
        # A page revisited for a price refresh can still be an unsaved choice.
        linked_url = saved_url
        if refresh and refresh_selection and not other_sources:
            # Revisit the previously verified page, without repeating the retailer search.
            try:
                chosen = jwt.decode(refresh_selection, signing_key(), algorithms=['HS256'])
                if (chosen.get('user_id') == user_id and chosen.get('provider') == key
                        and chosen.get('codes') == [list(c) for c in context]):
                    saved_key, url = provider.identify_url(chosen['snapshot']['url'])
                    if saved_key == key:
                        saved_url = url
            except (JWTError, ValueError, KeyError, TypeError):
                pass  # Expired or mismatched selections fall back to normal code discovery.
        keys = [k for k in provider.PROVIDERS if k != key] if other_sources else [key]
        items, incomplete, failures = [], False, 0
        for search_key in keys:
            try:
                snapshots, partial = (discover.__wrapped__ if refresh else discover)(search_key, tuple(context), int(time.time() // 300), saved_url if search_key == key else None)
                incomplete |= partial
            except (ValueError, LookupError, OSError):
                failures += 1
                incomplete = True
                continue
            for snapshot in snapshots:
                # The signed selection is small; images are fetched separately on demand.
                selection = None if other_sources else jwt.encode({'user_id': user_id, 'provider': key, 'codes': context,
                    'snapshot': snapshot, 'exp': now() + timedelta(days=7)}, signing_key(), algorithm='HS256')
                image_token = _image_token(user_id, snapshot)
                items.append({field: snapshot.get(field) for field in ('name', 'url', 'source', 'matched_by', 'matched_code', 'size_label', 'brand', 'code_warning', 'measurement', 'site_price')} |
                    {'site_selection': selection, 'image_token': image_token, 'reference_only': other_sources,
                     'already_linked': bool(not other_sources and linked_url and
                                            provider.identify_url(snapshot['url']) == (key, linked_url))})
        return {'items': items[:8], 'auto_match': False,
                'state': 'found' if items else 'unavailable' if failures else 'not_found',
                'partial': incomplete, 'source': provider.PROVIDERS[key]['source'] if key else shop_name}

    @staticmethod
    def korona_context(codes):
        # Internal codes have meaning only inside this store. Keep their exact
        # type/value in the signed confirmation, including leading zeroes.
        return sorted({(entry['kind'], entry['code'].strip()) for entry in codes if entry['code'].strip()})

    def lookup_korona(self, *, user_id, codes, name, template_id, refresh):
        saved_url = None
        if template_id:
            template = self.db.get(OperationItemTemplate, template_id)
            if not template or template.user_id != user_id or template.is_archived:
                raise LookupError('Предложение не найдено')
            source = ItemSourceService(self.db).get(user_id=user_id, source_id=template.source_id) if template.source_id else None
            if not korona.is_source(source['name'] if source else template.shop_name):
                raise ValueError('Предложение не относится к Короне')
            identity = self.db.get(CatalogOfferIdentity, template_id)
            if identity and identity.user_id == user_id and identity.product_url:
                saved_url = korona.canonical_url(identity.product_url)
        context = self.korona_context(codes)
        if not saved_url and not korona.words(name):
            return {'items': [], 'auto_match': False, 'state': 'missing_name', 'source': 'Корона'}
        try:
            snapshots = [korona.fetch_product(saved_url)] if saved_url else korona.search(name, refresh=refresh)
        except (ValueError, LookupError, OSError, httpx.HTTPError, TypeError):
            return {'items': [], 'auto_match': False, 'state': 'unavailable', 'source': 'Корона'}
        items = []
        for snapshot in snapshots:
            if saved_url:
                snapshot = dict(snapshot, matched_by='saved_link', requires_confirmation=False)
            token = jwt.encode({'user_id': user_id, 'provider': 'korona', 'codes': context,
                                'template_id': template_id, 'snapshot': snapshot,
                                'exp': now() + timedelta(days=7)}, signing_key(), algorithm='HS256')
            image_token = _image_token(user_id, snapshot)
            items.append({k: v for k, v in snapshot.items() if k != 'image_url'} |
                         {'site_selection': token, 'image_token': image_token, 'reference_only': False,
                          'already_linked': bool(saved_url)})
        return {'items': items, 'auto_match': False, 'state': 'found' if items else 'not_found', 'source': 'Корона'}

    def attach_korona(self, *, user_id, template, item, chosen):
        source = ItemSourceService(self.db).get(user_id=user_id, source_id=template.source_id) if template.source_id else None
        if (chosen.get('user_id') != user_id or not korona.is_source(source['name'] if source else template.shop_name)
                or not matches_receipt_context(chosen, item, self.korona_context)
                or chosen.get('template_id') not in (None, template.id)):
            raise ValueError('Магазин, товар или коды изменились. Подтвердите карточку Короны заново.')
        snapshot = chosen['snapshot']
        url = korona.canonical_url(snapshot['url'])
        identity = self.db.get(CatalogOfferIdentity, template.id)
        if identity is None:
            identity = CatalogOfferIdentity(template_id=template.id, user_id=user_id, variant_id=item.get('variant_id'))
            self.db.add(identity)
        if identity.user_id != user_id or (identity.product_url and identity.product_url.rstrip('/') != url):
            raise ValueError('У предложения уже другая ссылка. Измените её в карточке товара.')
        identity.product_url, identity.external_name = url, snapshot['name']
        # ReceiptCodeService attaches the codes in this same transaction. This
        # catalogue publishes no prices: do not create a price watch or event.

    def image(self, *, user_id, token):
        try:
            chosen = jwt.decode(token, signing_key(), algorithms=['HS256'])
            if chosen.get('user_id') != user_id or chosen.get('purpose') != 'receipt-thumbnail':
                raise ValueError('Invalid thumbnail token')
            return {'image': preview.thumbnail(chosen['url'], int(time.time() // 3600))}
        except (JWTError, ValueError, KeyError, OSError, httpx.HTTPError):
            return {'image': None}

    def attach(self, *, user_id, template, item):
        try:
            chosen = jwt.decode(item['site_selection'], signing_key(), algorithms=['HS256'])
        except JWTError as exc:
            raise ValueError('Выбор товара на сайте устарел. Откройте чек и повторите поиск товара.') from exc
        if chosen.get('provider') == 'korona':
            return self.attach_korona(user_id=user_id, template=template, item=item, chosen=chosen)
        key = CatalogWatchService(self.db).provider(template)
        if chosen.get('user_id') != user_id or chosen.get('provider') != key or not matches_receipt_context(chosen, item, code_context):
            raise ValueError('Магазин или коды изменились. Повторите поиск товара на сайте в чеке.')
        snapshot = chosen['snapshot']
        provider_key, url = provider.identify_url(snapshot['url'])
        if provider_key != key:
            raise ValueError('Сайт товара не соответствует магазину')
        identity = self.db.get(CatalogOfferIdentity, template.id)
        if identity is None:
            identity = CatalogOfferIdentity(template_id=template.id, user_id=user_id, variant_id=item.get('variant_id'))
            self.db.add(identity)
        if identity.product_url and provider.identify_url(identity.product_url)[1] != url:
            raise ValueError('У предложения уже другая ссылка. Измените её в карточке товара.')
        identity.product_url, identity.external_name = url, snapshot['name']
        watch = self.db.get(CatalogOfferWatch, template.id)
        if watch and watch.url != url:
            raise ValueError('У предложения уже отслеживается другая страница магазина.')
        if watch is None:
            # Discovery snapshots can be old after a long review; schedule a fresh observation.
            watch = CatalogOfferWatch(template_id=template.id, user_id=user_id, product_id=template.product_id,
                                      url=url, snapshot={}, next_check_at=now())
            self.db.add(watch)
        # No receipt/template price changes, no commits, no notification on linking.

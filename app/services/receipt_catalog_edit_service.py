"""Explicit edits in receipt fields join the operation's transaction."""
from sqlalchemy import select

from app.core.measurement import measurement_snapshot, normalize_measurement
from app.db.models import (
    CatalogOfferIdentity, CatalogProduct, CatalogVariant, CatalogVariantCode, OperationItemTemplate,
)
from app.services.activity_service import ActivityService
from app.services.catalog_identity_service import normalize_codes, set_source_serving, uses_source_servings
from app.services.receipt_code_service import variable_code


class ReceiptCatalogEditService:
    def __init__(self, db):
        self.db = db

    def apply(self, *, user_id, product, template, item, new_offer=False):
        rename = bool(item.get('catalog_name_touched'))
        resize = bool(item.get('catalog_measurement_touched'))
        if (new_offer and template.source_id and not resize and not item.get('variant_snapshot')
                and not item.get('variant_id')):
            self._initial_serving(user_id, product, template, item)
        if not (rename or resize):
            return
        if item.get('product_id') != product.id:
            raise ValueError('Для изменения карточки выберите товар из каталога')
        self.db.scalar(select(CatalogProduct).where(CatalogProduct.id == product.id,
            CatalogProduct.user_id == user_id).with_for_update())
        if product.is_archived:
            raise ValueError('Сначала восстановите товар из архива')
        before = {'name': product.name, **measurement_snapshot(product, json_safe=True)}
        if rename:
            name = ' '.join(item['name'].split())
            conflict = self.db.scalar(select(OperationItemTemplate.id).where(
                OperationItemTemplate.user_id == user_id,
                OperationItemTemplate.id != template.id,
                OperationItemTemplate.shop_name_ci == template.shop_name_ci,
                OperationItemTemplate.name_ci == name.casefold()))
            if conflict:
                raise ValueError('В этом магазине уже есть позиция с таким названием. Выберите её или используйте объединение.')
            product.name = template.name = name
            product.name_ci = template.name_ci = name.casefold()
        target = self._resize(user_id, product, template, item, before) if resize else product
        self.db.flush()
        ActivityService(self.db).record_updated(user_id=user_id, actor_user_id=user_id,
            entity_type='catalog_product', entity_id=product.id, before=before,
            after={'name':product.name, **measurement_snapshot(target, json_safe=True)},
            labels={'name':'Название', 'sale_unit':'Единица продажи', 'package_quantity':'Размер упаковки', 'package_unit':'Единица упаковки'},
            metadata={'template_id': template.id, 'shop_name': template.shop_name},
            title='Товар уточнён при сохранении чека')

    def _initial_serving(self, user_id, product, template, item):
        """First receipt for a new menu item or a new location of a known one."""
        size = normalize_measurement(item)
        new_product = item.get('product_id') is None
        if not uses_source_servings(self.db, product, size):
            if new_product or not self.db.scalar(select(CatalogVariant.id).where(
                    CatalogVariant.user_id == user_id, CatalogVariant.product_id == product.id,
                    CatalogVariant.is_archived.is_(False), CatalogVariant.source_id.is_not(None)).limit(1)):
                return
        # Multiple lines can share the newly created offer in the same receipt.
        if self.db.get(CatalogOfferIdentity, template.id):
            return
        if new_product:
            # Do not guess a common size for conflicting lines in one receipt.
            if size != normalize_measurement(product):
                return
            product.package_quantity = product.package_unit = None
        variant = set_source_serving(self.db, product, template, size)
        self.db.add(CatalogOfferIdentity(user_id=user_id, template_id=template.id, variant_id=variant.id))
        self.db.flush()
        item['variant_id'] = variant.id

    def _resize(self, user_id, product, template, item, before):
        new = normalize_measurement(item)
        old = normalize_measurement(product)
        variants = list(self.db.scalars(select(CatalogVariant).where(
            CatalogVariant.user_id == user_id, CatalogVariant.product_id == product.id,
            CatalogVariant.is_archived.is_(False)).with_for_update()))
        by_id = {v.id: v for v in variants}
        original_id = item.get('catalog_edit_variant_id')
        source = by_id.get(original_id)
        if original_id and (not source or source.source_id not in (None, template.source_id)):
            raise ValueError('Исходная фасовка недоступна. Выберите товар заново.')

        mapping = self.db.get(CatalogOfferIdentity, template.id)
        linked = by_id.get(mapping.variant_id) if mapping else None
        if linked:
            before.update(measurement_snapshot(linked, json_safe=True))
        if template.source_id and (linked is None or linked.source_id is not None) and (
                any(v.source_id is not None for v in variants) or uses_source_servings(self.db, product, new)):
            if original_id and source is not linked:
                raise ValueError('Размер источника изменился. Выберите товар заново.')
            target = set_source_serving(self.db, product, template, new, linked)
        else:
            target = self._resize_package(product, template, item, variants, linked, new, old, before['name'])

        if mapping is None:
            mapping = CatalogOfferIdentity(template_id=template.id, user_id=user_id)
            self.db.add(mapping)
        mapping.variant_id = target.id
        item['variant_id'] = target.id
        item['variant_snapshot'] = None
        return target

    def _resize_package(self, product, template, item, variants, linked, new, old, old_name):
        user_id = product.user_id
        variants = [v for v in variants if v.source_id is None]
        others = list(self.db.scalars(select(OperationItemTemplate).where(
            OperationItemTemplate.user_id == user_id, OperationItemTemplate.product_id == product.id,
            OperationItemTemplate.id != template.id)))
        mappings = {m.template_id: m for m in self.db.scalars(select(CatalogOfferIdentity).where(
            CatalogOfferIdentity.user_id == user_id,
            CatalogOfferIdentity.template_id.in_([o.id for o in others])))} if others else {}

        def create(size, name):
            variant = CatalogVariant(user_id=user_id, product_id=product.id, name=name[:160], **size)
            self.db.add(variant)
            self.db.flush()
            variants.append(variant)
            return variant

        def default_variant():
            matches = [v for v in variants if normalize_measurement(v) == old]
            if len(matches) > 1:
                return None
            return matches[0] if matches else create(old, old_name)

        # Keep inherited offers on their old size. Never infer a barcode owner from
        # an arbitrary variant ID sent by the client or from the new dimensions.
        previous = linked or default_variant()
        inherited = [o for o in others if o.id not in mappings or mappings[o.id].variant_id is None]
        if inherited:
            default = default_variant()
            if default:
                for offer in inherited:
                    if offer.id not in mappings:
                        mappings[offer.id] = CatalogOfferIdentity(template_id=offer.id, user_id=user_id)
                        self.db.add(mappings[offer.id])
                    mappings[offer.id].variant_id = default.id

        if previous and normalize_measurement(previous) == new:
            return previous
        supplied = normalize_codes([e['code'] for e in item.get('catalog_codes') or []
                                    if e['kind'] == 'barcode' and not variable_code(e['code'].strip())])
        candidates = [v for v in variants if normalize_measurement(v) == new]
        # Prefer a precise, already registered match. Equal volume alone does
        # not mean the new shop sells another shop's package.
        target = None
        if candidates and supplied:
            registered = self.db.scalar(select(CatalogVariantCode.variant_id).where(
                CatalogVariantCode.user_id == user_id, CatalogVariantCode.gtin14.in_(supplied),
                CatalogVariantCode.variant_id.in_([v.id for v in candidates])))
            target = next((v for v in candidates if v.id == registered), None)
        if target is None and candidates:
            # Reuse an empty, unused size left by an earlier correction.
            occupied = {m.variant_id for m in mappings.values()}
            occupied.update(self.db.scalars(select(CatalogVariantCode.variant_id).where(
                CatalogVariantCode.user_id == user_id,
                CatalogVariantCode.variant_id.in_([v.id for v in candidates]))))
            unused = [v for v in candidates if v.id not in occupied]
            if len(unused) == 1:
                target = unused[0]
        if target is None:
            target = create(new, product.name)

        # A correction to the only shop's explicitly selected and scanned
        # package is safe. Shared registrations require a reviewed code_transfer
        # in ReceiptCodeService (which verifies the previous owner under lock).
        if (supplied and not others and linked and item.get('catalog_edit_variant_id') == linked.id
                and not item.get('code_transfers')):
            for code in self.db.scalars(select(CatalogVariantCode).where(
                    CatalogVariantCode.user_id == user_id, CatalogVariantCode.variant_id == linked.id,
                    CatalogVariantCode.gtin14.in_(supplied)).with_for_update()):
                code.variant_id = target.id
        if not others:
            for key, value in new.items():
                setattr(product, key, value)
        return target

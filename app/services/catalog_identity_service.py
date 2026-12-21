import re
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from app.core.measurement import normalize_measurement, measurement_snapshot
from app.db.models import CatalogProduct, CatalogVariant, CatalogVariantCode, CatalogOfferIdentity, Category, OperationItemTemplate
from app.services.activity_service import ActivityService
from app.services.catalog_product_service import CatalogProductService


def normalize_codes(codes):
    result = {}
    for raw in codes:
        code = raw.strip()
        if not re.fullmatch(r'(?:[0-9]{8}|[0-9]{12,14})', code):
            raise ValueError('GTIN/EAN: нужны 8, 12, 13 или 14 цифр. Артикул магазина укажите в предложении.')
        total = sum(int(digit) * (3 if i % 2 == 0 else 1) for i, digit in enumerate(reversed(code[:-1])))
        if (10 - total % 10) % 10 != int(code[-1]) or not int(code):
            raise ValueError('Неверная контрольная цифра GTIN/EAN')
        result.setdefault(code.zfill(14), code)
    return result


def uses_source_servings(db, product, size):
    """Opt in by personal category, never by guessing from a name or a volume."""
    if (not product.category_id or size['sale_unit'] not in (None, 'piece')
            or size['package_unit'] not in (None, 'ml', 'l')):
        return False
    category = db.get(Category, product.category_id)
    return bool(category and category.user_id == product.user_id and category.source_servings)


def set_source_serving(db, product, offer, size, variant=None):
    """Update only the serving at this location, keeping its own identifier.

    A portion size is an attribute of the menu entry. Previous receipts already
    carry their own quantity/unit and variant snapshot.
    """
    if not offer.source_id or offer.product_id != product.id or offer.user_id != product.user_id:
        raise ValueError('Выберите источник для размера порции')
    if variant is None:
        variant = CatalogVariant(user_id=product.user_id, product_id=product.id, source_id=offer.source_id,
                                 name=f'{product.name} · {offer.shop_name}'[:160])
        db.add(variant)
    elif (variant.source_id != offer.source_id or variant.product_id != product.id
          or variant.user_id != product.user_id or variant.is_archived):
        raise ValueError('Размер относится к другому источнику')
    for key, value in normalize_measurement(size).items():
        setattr(variant, key, value)
    db.flush()
    return variant


class CatalogIdentityService:
    def __init__(self, db):
        self.db = db

    def product(self, user_id, product_id, *, lock=False):
        stmt = select(CatalogProduct).where(CatalogProduct.id == product_id, CatalogProduct.user_id == user_id)
        product = self.db.scalar(stmt.with_for_update() if lock else stmt)
        if product is None:
            raise LookupError('Товар не найден')
        return product

    def get(self, *, user_id, product_id):
        self.product(user_id, product_id)
        variants = list(self.db.scalars(select(CatalogVariant).where(CatalogVariant.product_id == product_id, CatalogVariant.user_id == user_id).order_by(CatalogVariant.is_archived, CatalogVariant.id)))
        codes = {}
        if variants:
            for row in self.db.scalars(select(CatalogVariantCode).where(CatalogVariantCode.user_id == user_id, CatalogVariantCode.variant_id.in_([v.id for v in variants])).order_by(CatalogVariantCode.id)):
                codes.setdefault(row.variant_id, []).append(row.code)
        mappings = self.db.scalars(select(CatalogOfferIdentity).join(OperationItemTemplate, OperationItemTemplate.id == CatalogOfferIdentity.template_id).where(CatalogOfferIdentity.user_id == user_id, OperationItemTemplate.user_id == user_id, OperationItemTemplate.product_id == product_id))
        return {'variants': [dict(id=v.id, name=v.name, source_id=v.source_id, is_archived=v.is_archived, **measurement_snapshot(v, json_safe=True), codes=codes.get(v.id, [])) for v in variants],
                'offers': [dict(template_id=m.template_id, variant_id=m.variant_id, retailer_code=m.retailer_code, internal_codes=m.internal_codes or [], external_name=m.external_name, product_url=m.product_url) for m in mappings]}

    def save_variant(self, *, user_id, product_id, data, variant_id=None, commit=True):
        product = self.product(user_id, product_id, lock=True)
        if product.is_archived:
            raise ValueError('Сначала восстановите товар из архива')
        measurement = normalize_measurement(data)
        name = ' '.join(data['name'].split())
        if not name:
            raise ValueError('Укажите название фасовки')
        codes = normalize_codes(data['codes'])
        row = None
        if variant_id:
            row = self.db.scalar(select(CatalogVariant).where(CatalogVariant.id == variant_id, CatalogVariant.user_id == user_id, CatalogVariant.product_id == product_id))
            if row is None:
                raise LookupError('Фасовка не найдена')
        if codes:
            conflict = self.db.scalar(select(CatalogVariantCode.id).where(CatalogVariantCode.user_id == user_id, CatalogVariantCode.gtin14.in_(codes), CatalogVariantCode.variant_id != (variant_id or 0)))
            if conflict:
                raise ValueError('Этот штрихкод уже закреплён за другой фасовкой, в том числе архивной')
        if row is None:
            row = CatalogVariant(user_id=user_id, product_id=product_id)
            self.db.add(row)
        row.name = name
        row.is_archived = data['is_archived']
        for key,value in measurement.items():
            setattr(row,key,value)
        try:
            self.db.flush()
            self.db.execute(delete(CatalogVariantCode).where(CatalogVariantCode.variant_id == row.id, CatalogVariantCode.user_id == user_id))
            self.db.add_all([CatalogVariantCode(user_id=user_id, variant_id=row.id, code=code, gtin14=canonical) for canonical,code in codes.items()])
            ActivityService(self.db).record(user_id=user_id, actor_user_id=user_id, entity_type='catalog_product', entity_id=product_id, event_type='updated', title='Фасовка и штрихкоды сохранены', metadata={'variant_id':row.id, 'name':name, 'codes':list(codes.values()), 'is_archived':row.is_archived})
            self.db.flush()
            if commit: self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise ValueError('Штрихкод уже занят другой фасовкой. Обновите карточку.') from exc
        if commit: CatalogProductService(self.db)._invalidate(user_id)
        return self.get(user_id=user_id, product_id=product_id)

    def save_offer(self, *, user_id, product_id, template_id, data, commit=True):
        self.product(user_id, product_id, lock=True)
        offer = self.db.scalar(select(OperationItemTemplate).where(OperationItemTemplate.id == template_id, OperationItemTemplate.product_id == product_id, OperationItemTemplate.user_id == user_id))
        if offer is None:
            raise LookupError('Предложение не найдено')
        row = self.db.get(CatalogOfferIdentity, template_id)
        if row is not None and row.user_id != user_id:
            raise LookupError('Предложение не найдено')
        if data['variant_id']:
            variant = self.db.scalar(select(CatalogVariant).where(CatalogVariant.id == data['variant_id'], CatalogVariant.product_id == product_id, CatalogVariant.user_id == user_id))
            if variant is None or variant.source_id not in (None, offer.source_id) or (variant.is_archived and (row is None or row.variant_id != variant.id)):
                raise ValueError('Выберите действующую фасовку этого товара')
        if row is None:
            row = CatalogOfferIdentity(template_id=template_id, user_id=user_id)
            self.db.add(row)
        if data.get('internal_codes') is not None:
            from app.services.catalog_internal_code_service import CatalogInternalCodeService
            CatalogInternalCodeService(self.db).save(user_id=user_id, template=offer, codes=data['internal_codes'])
        row.variant_id = data['variant_id']
        for key in ('retailer_code','external_name','product_url'):
            value = data[key]
            setattr(row,key,str(value).strip() or None if value is not None else None)
        ActivityService(self.db).record(user_id=user_id, actor_user_id=user_id, entity_type='catalog_product', entity_id=product_id, event_type='updated', title='Соответствие предложения сохранено', metadata={'template_id':template_id,'variant_id':row.variant_id,'retailer_code':row.retailer_code,'internal_codes':row.internal_codes or [],'product_url':row.product_url})
        if commit: self.db.commit()
        if commit: CatalogProductService(self.db)._invalidate(user_id)
        return self.get(user_id=user_id, product_id=product_id)

    def save_product_codes(self, *, user_id, product_id, data):
        """Join the product save transaction; identifiers never outlive a failed save."""
        from app.services.item_source_service import ItemSourceService
        from app.db.models.item_source import ItemSource
        product = self.product(user_id, product_id, lock=True)
        if product.is_archived:
            raise ValueError('Сначала восстановите товар из архива')
        for edit in data.get('barcodes', []):
            variant_id = edit.get('variant_id')
            if variant_id:
                variant = self.db.scalar(select(CatalogVariant).where(CatalogVariant.id == variant_id, CatalogVariant.user_id == user_id, CatalogVariant.product_id == product_id, CatalogVariant.is_archived.is_(False)))
                if variant is None:
                    raise ValueError('Выберите действующую фасовку этого товара')
            else:
                matches = [v for v in self.db.scalars(select(CatalogVariant).where(CatalogVariant.user_id == user_id, CatalogVariant.product_id == product_id, CatalogVariant.source_id.is_(None), CatalogVariant.is_archived.is_(False))) if measurement_snapshot(v) == measurement_snapshot(product)]
                if len(matches) > 1:
                    raise ValueError('Выберите фасовку для штрихкода')
                variant = matches[0] if matches else None
                if variant and self.db.scalar(select(CatalogVariantCode.id).where(CatalogVariantCode.variant_id == variant.id)):
                    raise ValueError('У этого размера уже есть штрихкоды. Выберите его для изменения.')
            if variant is None and not edit['codes']: continue
            self.save_variant(user_id=user_id, product_id=product_id, variant_id=variant.id if variant else None,
                data=dict(name=variant.name if variant else product.name[:160], codes=edit['codes'], is_archived=False, **measurement_snapshot(variant or product)), commit=False)
        for edit in data.get('retailers', []):
            code = edit['retailer_code'].strip()
            if edit.get('template_id'):
                offer = self.db.scalar(select(OperationItemTemplate).where(OperationItemTemplate.id == edit['template_id'], OperationItemTemplate.product_id == product_id, OperationItemTemplate.user_id == user_id, OperationItemTemplate.is_archived.is_(False)))
                if offer is None: raise ValueError('Предложение магазина не найдено')
            else:
                if not code: continue
                source = ItemSourceService(self.db).resolve(user_id=user_id, source_id=None, shop_name=edit.get('shop_name'))
                if source is None: raise ValueError('Укажите магазин для артикула')
                offers = list(self.db.scalars(select(OperationItemTemplate).where(OperationItemTemplate.user_id == user_id, OperationItemTemplate.product_id == product_id, OperationItemTemplate.source_id == source.id, OperationItemTemplate.is_archived.is_(False))))
                if len(offers) > 1: raise ValueError('Выберите предложение этого магазина')
                offer = offers[0] if offers else OperationItemTemplate(user_id=user_id, product_id=product_id, source_id=source.id, shop_name=source.name, shop_name_ci=source.name_ci, name=product.name, name_ci=product.name_ci, brand_id=product.brand_id, last_category_id=product.category_id, image_id=product.image_id)
                if not offers: self.db.add(offer); self.db.flush()
            if not offer.source_id: raise ValueError('У предложения не указан магазин')
            self.db.scalar(select(ItemSource).where(ItemSource.id == offer.source_id, ItemSource.user_id == user_id).with_for_update())
            if code and self.db.scalar(select(CatalogOfferIdentity).join(OperationItemTemplate, OperationItemTemplate.id == CatalogOfferIdentity.template_id).where(CatalogOfferIdentity.user_id == user_id, OperationItemTemplate.source_id == offer.source_id, CatalogOfferIdentity.retailer_code == code, CatalogOfferIdentity.template_id != offer.id)):
                raise ValueError('Артикул этого магазина уже закреплён за другим товаром')
            mapping = self.db.get(CatalogOfferIdentity, offer.id)
            self.save_offer(user_id=user_id, product_id=product_id, template_id=offer.id, data=dict(
                retailer_code=code, variant_id=mapping.variant_id if mapping else None,
                external_name=mapping.external_name if mapping else None, product_url=mapping.product_url if mapping else None), commit=False)

        for edit in data.get('internals', []):
            offer = self.db.scalar(select(OperationItemTemplate).where(OperationItemTemplate.id == edit['template_id'],
                OperationItemTemplate.user_id == user_id, OperationItemTemplate.product_id == product_id,
                OperationItemTemplate.is_archived.is_(False)))
            if offer is None:
                raise ValueError('Предложение магазина не найдено')
            from app.services.catalog_internal_code_service import CatalogInternalCodeService
            CatalogInternalCodeService(self.db).save(user_id=user_id, template=offer, codes=edit['codes'])

        for edit in data.get('offer_sizes', []):
            offer = self.db.scalar(select(OperationItemTemplate).where(OperationItemTemplate.id == edit['template_id'], OperationItemTemplate.product_id == product_id, OperationItemTemplate.user_id == user_id, OperationItemTemplate.is_archived.is_(False)))
            if offer is None:
                raise ValueError('Предложение магазина не найдено')
            mapping = self.db.get(CatalogOfferIdentity, offer.id)
            variant = None
            if not edit['use_product_size']:
                size = normalize_measurement(edit)
                if not size['sale_unit']:
                    raise ValueError('Укажите единицу продажи для размера источника')
                variants = list(self.db.scalars(select(CatalogVariant).where(
                    CatalogVariant.user_id == user_id, CatalogVariant.product_id == product_id,
                    CatalogVariant.is_archived.is_(False))))
                current = next((v for v in variants if mapping and v.id == mapping.variant_id), None)
                selected_id = edit.get('variant_id') or (mapping.variant_id if mapping else None)
                if (current and current.source_id) or (not current and (
                        any(v.source_id for v in variants) or uses_source_servings(self.db, product, size))):
                    if selected_id and (not current or selected_id != current.id):
                        raise ValueError('Проверьте размер выбранного источника')
                    variant = set_source_serving(self.db, product, offer, size, current)
                else:
                    matches = [v for v in variants if v.source_id is None and measurement_snapshot(v) == size]
                    linked = next((v for v in matches if v.id == selected_id), None)
                    if edit.get('variant_id') and linked is None:
                        raise ValueError('Выбранная фасовка не соответствует размеру источника')
                    if len(matches) > 1 and not linked:
                        raise ValueError('У этого размера несколько записей. Сначала уточните фасовку источника.')
                    variant = linked or (matches[0] if matches else None)
                # Never rewrite measurements/codes of the previous package.
                if variant is None:
                    variant = CatalogVariant(user_id=user_id, product_id=product_id, name=product.name[:160], is_archived=False, **size)
                    self.db.add(variant); self.db.flush()
                if edit.get('codes') is not None:
                    self.save_variant(user_id=user_id, product_id=product_id, variant_id=variant.id, data=dict(name=variant.name, codes=edit['codes'], is_archived=False, **size), commit=False)
            self.save_offer(user_id=user_id, product_id=product_id, template_id=offer.id, data=dict(variant_id=variant.id if variant else None, retailer_code=mapping.retailer_code if mapping else None, external_name=mapping.external_name if mapping else None, product_url=mapping.product_url if mapping else None), commit=False)

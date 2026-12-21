"""Exact, owner-scoped receipt identifiers. Writes join the receipt transaction."""
from sqlalchemy import select, or_
from sqlalchemy.exc import IntegrityError
from app.db.models import CatalogProduct, CatalogVariant, CatalogVariantCode, CatalogOfferIdentity, OperationItemTemplate
from app.db.models.item_source import ItemSource
from app.core.measurement import normalize_measurement, measurement_snapshot
from app.services.catalog_identity_service import normalize_codes
from app.services.catalog_internal_code_service import CatalogInternalCodeService, normalize_internal_codes


def variable_code(code):
    if len(code) == 14 and code.startswith('0'): code = code[1:]
    if not (code.isascii() and code.isdigit() and code[:2] in {str(n) for n in range(20, 30)}):
        return False
    if len(code) == 13:
        return True
    # Some tills print a 14-digit local identifier, not a valid GTIN-14.
    # Do not classify valid GTIN-14 shipping identifiers as variable codes.
    if len(code) == 14:
        try:
            normalize_codes([code])
        except ValueError:
            return True
    return False


class ReceiptCodeConflict(ValueError):
    """Actionable, owner-scoped receipt field error; no catalog writes are committed."""
    def __init__(self, message, codes, owners=None):
        super().__init__(message)
        self.detail = {"type": "receipt_code_conflict", "message": message,
                       "codes": codes, "owners": owners or []}


class ReceiptCodeService:
    def __init__(self, db):
        self.db = db

    def _claims(self, user_id, code, kind, source_id, canonical=None):
        """Return registered identifiers, including reserved identifiers of archived cards."""
        if kind == 'barcode':
            query = (select(CatalogVariant, CatalogProduct)
                     .join(CatalogVariantCode, CatalogVariantCode.variant_id == CatalogVariant.id)
                     .join(CatalogProduct, CatalogProduct.id == CatalogVariant.product_id)
                     .where(CatalogVariantCode.user_id == user_id, CatalogVariant.user_id == user_id,
                            CatalogProduct.user_id == user_id, CatalogVariantCode.gtin14 == canonical))
            return [(variant, None, product) for variant, product in self.db.execute(query)]
        if not source_id:
            return []
        if kind == 'internal':
            rows = CatalogInternalCodeService(self.db).matches(
                user_id=user_id, source_id=source_id, codes=[code], include_archived=True)
        else:
            query = (select(CatalogOfferIdentity, OperationItemTemplate, CatalogProduct)
                     .join(OperationItemTemplate, OperationItemTemplate.id == CatalogOfferIdentity.template_id)
                     .join(CatalogProduct, CatalogProduct.id == OperationItemTemplate.product_id)
                     .where(CatalogOfferIdentity.user_id == user_id, OperationItemTemplate.user_id == user_id,
                            CatalogProduct.user_id == user_id, OperationItemTemplate.source_id == source_id,
                            CatalogOfferIdentity.retailer_code == code))
            rows = self.db.execute(query)
        claims = []
        for mapping, offer, product in rows:
            variant = self.db.get(CatalogVariant, mapping.variant_id) if mapping.variant_id else None
            if mapping.variant_id and (not variant or variant.user_id != user_id or variant.product_id != product.id
                                       or variant.source_id not in (None, offer.source_id)):
                continue
            claims.append((variant, offer, product))
        return claims

    @staticmethod
    def _archived(variant, offer, product):
        return bool(product.is_archived or (variant and variant.is_archived) or (offer and offer.is_archived))

    def _owner(self, code, kind, variant, offer, product):
        return dict(code=code, kind=kind, product_id=product.id, product_name=product.name,
                    source_id=variant.source_id if variant else None,
                    variant_id=variant.id if variant else None, variant_name=variant.name if variant else None,
                    template_id=offer.id if offer else None, archived=self._archived(variant, offer, product),
                    **measurement_snapshot(variant or product, json_safe=True))

    def lookup(self, *, user_id, codes, shop_name='', source_id=None):
        from app.services.item_source_service import canonical_source_name
        shop_name = canonical_source_name(shop_name)
        source_query = select(ItemSource).where(ItemSource.user_id == user_id, ItemSource.is_archived.is_(False))
        source = self.db.scalar(source_query.where(ItemSource.id == source_id)) if source_id else self.db.scalar(source_query.where(ItemSource.name_ci == ' '.join((shop_name or '').split()).casefold()))
        results, warnings, matched = {}, [], set()
        owners, reserved = [], set()
        for index, entry in enumerate(codes):
            code, kind = entry['code'].strip(), entry['kind']
            canonical = None
            internal = kind == 'internal' or variable_code(code)
            if kind in ('barcode', 'unknown') and not internal:
                try:
                    canonical = next(iter(normalize_codes([code])))
                except ValueError:
                    if kind == 'barcode':
                        warnings.append(f'{code}: проверьте цифры штрихкода')
            if internal and not source:
                warnings.append('Для внутреннего штрихкода выберите магазин')
            methods = []
            if canonical:
                methods.append('barcode')
            if source and (internal or (kind == 'unknown' and code.isascii() and code.isdigit() and len(code) <= 32)):
                methods.append('internal')
            if source and kind in ('retailer', 'unknown') and not internal:
                methods.append('retailer')
            elif kind == 'retailer' and not source:
                warnings.append('Для поиска артикула выберите магазин из каталога')
            pairs = []
            for method in methods:
                for variant, offer, product in self._claims(user_id, code, method, source.id if source else None, canonical):
                    owner = self._owner(code, method, variant, offer, product)
                    owners.append(owner)
                    if owner['archived']:
                        reserved.add(index)
                        continue
                    if (variant and variant.source_id and (source_id or shop_name)
                            and (not source or source.id != variant.source_id)):
                        # Show the existing owner for explicit resolution, never
                        # auto-select another location's serving on a receipt.
                        owner['other_source'] = True
                        reserved.add(index)
                        continue
                    if method == 'barcode' and (source or variant.source_id):
                        offer_source_id = source.id if source else variant.source_id
                        offers = self.db.scalars(select(OperationItemTemplate).outerjoin(
                            CatalogOfferIdentity, CatalogOfferIdentity.template_id == OperationItemTemplate.id).where(
                            OperationItemTemplate.user_id == user_id, OperationItemTemplate.product_id == product.id,
                            OperationItemTemplate.source_id == offer_source_id, OperationItemTemplate.is_archived.is_(False),
                            or_(CatalogOfferIdentity.variant_id.is_(None), CatalogOfferIdentity.variant_id == variant.id))).all()
                        pairs.extend((variant, match, product, method) for match in (offers or [None]))
                    else:
                        pairs.append((variant, offer, product, method))
            for variant, offer, product, method in pairs:
                key = (product.id, variant.id if variant else None, offer.id if offer else None)
                if key not in results:
                    variant_codes = list(self.db.scalars(select(CatalogVariantCode.code).where(CatalogVariantCode.user_id == user_id, CatalogVariantCode.variant_id == variant.id))) if variant else []
                    results[key] = dict(product_id=product.id, product_name=product.name, name=offer.name if offer else product.name,
                        template_id=offer.id if offer else None, source_id=source.id if source else (offer.source_id if offer else None),
                        source_serving=bool(variant and variant.source_id),
                        category_id=product.category_id, brand_id=product.brand_id, product_image_id=product.image_id,
                        variant_id=variant.id if variant else None,
                        variant_snapshot=dict(variant_id=variant.id, name=variant.name, codes=variant_codes) if variant else None,
                        **measurement_snapshot(variant or product, json_safe=True), matched_by=[], matched_codes=[], matched_entries=[])
                result = results[key]
                if method not in result['matched_by']: result['matched_by'].append(method)
                result['matched_codes'].append(code)
                pair = {'kind': method, 'code': code}
                if pair not in result['matched_entries']:
                    result['matched_entries'].append(pair)
                matched.add(index)
        # An SKU without a package link can corroborate one exact barcode result for the same offer.
        for key, entry in list(results.items()):
            if entry['variant_id'] is not None: continue
            specific = [v for v in results.values() if v['product_id'] == entry['product_id'] and v['template_id'] == entry['template_id'] and v['variant_id'] is not None]
            if len(specific) == 1:
                target = specific[0]
                target['matched_by'] = list(dict.fromkeys(target['matched_by'] + entry['matched_by']))
                target['matched_codes'] = list(dict.fromkeys(target['matched_codes'] + entry['matched_codes']))
                target['matched_entries'].extend(pair for pair in entry['matched_entries'] if pair not in target['matched_entries'])
                del results[key]
        items = list(results.values())
        from app.repositories.catalog_price_reference_repo import offer_price_references
        prices = offer_price_references(self.db, user_id=user_id,
                                        template_ids=[i['template_id'] for i in items if i['template_id']])
        for item in items:
            item['catalog_price'] = prices.get(item['template_id'])
        # Two codes resolving to different variants/offers must not silently select one.
        return dict(items=items[:20], auto_match=len(items) == 1 and len(matched) == len(codes) and not reserved,
                    owners=owners, archived_owners=[owner for owner in owners if owner['archived']],
                    warnings=list(dict.fromkeys(warnings)), unmatched=[c['code'] for i,c in enumerate(codes) if i not in matched and i not in reserved])

    def attach(self, *, user_id, product, template, item, item_index=None):
        try:
            self._attach(user_id=user_id, product=product, template=template, item=item)
        except (ValueError, IntegrityError) as exc:
            error = exc if isinstance(exc, ReceiptCodeConflict) else ReceiptCodeConflict(
                'Код уже занят. Найдите товар по коду.' if isinstance(exc, IntegrityError) else str(exc),
                [{"kind": e["kind"], "code": e["code"]} for e in item.get("catalog_codes", [])])
            error.detail.update(item_index=item_index, item_name=item.get("name", ""))
            if isinstance(exc, IntegrityError):
                self.db.rollback()
            raise error from (exc if error is not exc else None)

    def _barcode_conflict(self, *, user_id, message, codes, existing):
        owners = []
        for code in existing:
            variant = self.db.scalar(select(CatalogVariant).where(CatalogVariant.id == code.variant_id, CatalogVariant.user_id == user_id))
            product = self.db.scalar(select(CatalogProduct).where(CatalogProduct.id == variant.product_id, CatalogProduct.user_id == user_id)) if variant else None
            if product:
                owners.append(dict(code=codes[code.gtin14], kind="barcode", product_id=product.id,
                                   product_name=product.name, variant_id=variant.id,
                                   variant_name=variant.name, archived=bool(product.is_archived or variant.is_archived)))
        entries = [{"kind": "barcode", "code": codes[c.gtin14]} for c in existing]
        raise ReceiptCodeConflict(message, entries or [{"kind": "barcode", "code": c} for c in codes.values()], owners)

    def _release_for_transfer(self, user_id, template, transfer):
        """Release only the exact registration the user reviewed, in the receipt transaction."""
        kind, code = transfer['kind'], transfer['code'].strip()
        entry = dict(kind=kind, code=code)
        if kind == 'barcode':
            canonical = next(iter(normalize_codes([code])))
            registration = self.db.scalar(select(CatalogVariantCode).where(
                CatalogVariantCode.user_id == user_id, CatalogVariantCode.gtin14 == canonical).with_for_update())
        else:
            canonical = None
            self.db.scalar(select(ItemSource).where(ItemSource.user_id == user_id,
                ItemSource.id == template.source_id).with_for_update())
            registration = self.db.scalar(select(CatalogOfferIdentity).where(
                CatalogOfferIdentity.user_id == user_id, CatalogOfferIdentity.template_id == transfer.get('from_template_id'),
                CatalogOfferIdentity.template_id.in_(select(OperationItemTemplate.id).where(
                    OperationItemTemplate.user_id == user_id, OperationItemTemplate.source_id == template.source_id))
            ).with_for_update())
        claims = self._claims(user_id, code, kind, template.source_id, canonical)
        owners = [self._owner(code, kind, *claim) for claim in claims]
        if registration is None or len(owners) != 1 or any(
            owners[0][key] != transfer.get('from_' + key) for key in ('product_id', 'variant_id', 'template_id', 'archived')
        ):
            raise ReceiptCodeConflict('Привязка изменилась. Проверьте совпадение.', [entry], owners)
        if kind == 'barcode':
            self.db.delete(registration)
        elif kind == 'retailer':
            registration.retailer_code = None
        else:
            registration.internal_codes = [value for value in registration.internal_codes if value != code]
        self.db.flush()

    def _attach(self, *, user_id, product, template, item):
        entries = item.get('catalog_codes') or []
        transfers = item.get('code_transfers') or []
        # Catalog editors also lock the product. Protect both ends while checking the reviewed owner.
        product_ids = {product.id, *(t['from_product_id'] for t in transfers)}
        locked = select(CatalogProduct).where(CatalogProduct.id.in_(product_ids),
            CatalogProduct.user_id == user_id).order_by(CatalogProduct.id).with_for_update()
        if transfers:
            self.db.flush()
            locked = locked.execution_options(populate_existing=True)
        self.db.scalars(locked).all()
        if transfers and product.is_archived:
            raise ValueError('Для переноса выберите действующий товар')
        # A receipt records what was printed even when an archived card still owns that code.
        printed = {(e['kind'], e['code'].strip()) for e in item.get('receipt_codes') or []}
        requested = {(e['kind'], e['code'].strip()) for e in entries}
        seen = set()
        for transfer in sorted(transfers, key=lambda t: (t['kind'], t['code'])):
            key = transfer['kind'], transfer['code'].strip()
            if key not in printed or key not in requested or key in seen or (variable_code(key[1]) and key[0] != 'internal'):
                raise ReceiptCodeConflict('Проверьте код для переноса.', [dict(kind=key[0], code=key[1])])
            self._release_for_transfer(user_id, template, transfer)
            seen.add(key)
        registrations = []
        for entry in entries:
            code, kind = entry['code'].strip(), entry['kind']
            if (kind, code) in printed and kind in ('barcode', 'internal', 'retailer'):
                method = 'internal' if variable_code(code) else kind
                canonical = next(iter(normalize_codes([code]))) if method == 'barcode' else None
                claims = self._claims(user_id, code, method, template.source_id, canonical)
                if claims and all(self._archived(*claim) for claim in claims):
                    continue
            registrations.append(entry)
        entries = registrations
        if not entries:
            return
        internal_values = normalize_internal_codes([e['code'] for e in entries if e['kind'] == 'internal' or variable_code(e['code'].strip())])
        barcode_values = [e['code'] for e in entries if e['kind'] == 'barcode' and not variable_code(e['code'].strip())]
        codes = {gtin: code for gtin, code in normalize_codes(barcode_values).items() if not variable_code(code)}
        # Internal barcodes have their own store-scoped registry, separate from SKUs.
        retailers = {e['code'].strip() for e in entries if e['kind'] == 'retailer' and not variable_code(e['code'].strip())}
        if len(retailers) > 1: raise ValueError('Укажите один артикул магазина для предложения')
        if any(not e['code'].strip() or e['kind'] not in ('barcode','retailer','internal') for e in entries):
            raise ValueError('Подтвердите тип каждого кода: штрихкод, внутренний штрихкод или артикул')
        variant = None
        variant_id = item.get('variant_id') or (item.get('variant_snapshot') or {}).get('variant_id')
        if variant_id:
            variant = self.db.scalar(select(CatalogVariant).where(CatalogVariant.id == variant_id, CatalogVariant.product_id == product.id, CatalogVariant.user_id == user_id, CatalogVariant.is_archived.is_(False)))
            if variant is None or variant.source_id not in (None, template.source_id):
                raise ValueError('Выберите действующую фасовку этого источника перед добавлением кода')
        if codes:
            existing = self.db.scalars(select(CatalogVariantCode).where(CatalogVariantCode.user_id == user_id, CatalogVariantCode.gtin14.in_(codes))).all()
            ids = {c.variant_id for c in existing}
            incompatible = []
            for code in existing:
                owner = self.db.scalar(select(CatalogVariant).where(CatalogVariant.id == code.variant_id, CatalogVariant.user_id == user_id))
                if (owner is None or owner.product_id != product.id or owner.is_archived
                        or owner.source_id not in (None, template.source_id) or (variant and owner.id != variant.id)):
                    incompatible.append(code)
            if incompatible or len(ids) > 1:
                self._barcode_conflict(user_id=user_id, message='Штрихкод закреплён за другим товаром или фасовкой', codes=codes, existing=incompatible or existing)
            if ids and variant is None:
                variant = self.db.scalar(select(CatalogVariant).where(CatalogVariant.id == next(iter(ids)), CatalogVariant.product_id == product.id, CatalogVariant.user_id == user_id, CatalogVariant.is_archived.is_(False)))
                if variant is None: self._barcode_conflict(user_id=user_id, message='Штрихкод закреплён за другим товаром или архивной фасовкой', codes=codes, existing=existing)
            measurement = normalize_measurement(item)
            if variant and normalize_measurement(measurement_snapshot(variant)) != measurement:
                self._barcode_conflict(user_id=user_id, message='Штрихкод относится к другой фасовке. Выберите найденный вариант.', codes=codes, existing=existing)
            if variant is None:
                variants = self.db.scalars(select(CatalogVariant).where(CatalogVariant.user_id == user_id, CatalogVariant.product_id == product.id, CatalogVariant.is_archived.is_(False))).all()
                matches = [v for v in variants if v.source_id in (None, template.source_id)
                           and normalize_measurement(v) == measurement]
                mapping = self.db.get(CatalogOfferIdentity, template.id)
                linked = next((v for v in matches if mapping and v.id == mapping.variant_id), None)
                if linked:
                    matches = [linked]
                if len(matches) > 1: raise ValueError('У товара несколько одинаковых фасовок. Выберите нужную для штрихкода.')
                variant = matches[0] if matches else CatalogVariant(user_id=user_id,product_id=product.id,name=product.name[:160],**measurement)
                if not matches: self.db.add(variant); self.db.flush()
            present = {c.gtin14 for c in existing}
            self.db.add_all([CatalogVariantCode(user_id=user_id,variant_id=variant.id,code=value,gtin14=key) for key,value in codes.items() if key not in present])
            self.db.flush()
            item['variant_id'] = variant.id
        if retailers:
            if not template.source_id: raise ValueError('Для артикула укажите магазин')
            code = next(iter(retailers))
            # Source lock prevents two simultaneous registrations assigning the same SKU differently.
            self.db.scalar(select(ItemSource).where(ItemSource.id == template.source_id, ItemSource.user_id == user_id).with_for_update())
            conflict = self.db.scalar(select(CatalogOfferIdentity).join(OperationItemTemplate, OperationItemTemplate.id == CatalogOfferIdentity.template_id).where(
                CatalogOfferIdentity.user_id == user_id, OperationItemTemplate.user_id == user_id,
                OperationItemTemplate.source_id == template.source_id, CatalogOfferIdentity.retailer_code == code,
                CatalogOfferIdentity.template_id != template.id))
            if conflict:
                owner_offer = self.db.scalar(select(OperationItemTemplate).where(OperationItemTemplate.id == conflict.template_id, OperationItemTemplate.user_id == user_id))
                owner_product = self.db.scalar(select(CatalogProduct).where(CatalogProduct.id == owner_offer.product_id, CatalogProduct.user_id == user_id)) if owner_offer else None
                owners = [dict(kind="retailer", code=code, product_id=owner_product.id, product_name=owner_product.name)] if owner_product else []
                raise ReceiptCodeConflict('Артикул этого магазина закреплён за другим предложением', [{"kind":"retailer", "code":code}], owners)
            mapping = self.db.get(CatalogOfferIdentity, template.id)
            if mapping and mapping.retailer_code and mapping.retailer_code != code:
                raise ReceiptCodeConflict(
                    f'У предложения уже есть артикул {mapping.retailer_code}. Проверьте код из чека.',
                    [{"kind": "retailer", "code": code}])
            if mapping is None:
                mapping = CatalogOfferIdentity(template_id=template.id,user_id=user_id)
                self.db.add(mapping)
            if mapping.variant_id and variant and mapping.variant_id != variant.id:
                raise ValueError('Артикул уже связан с другой фасовкой')
            mapping.retailer_code = code
            if variant: mapping.variant_id = variant.id
        elif variant:
            # A barcode alone also identifies this shop's package. Preserve an
            # explicit existing mapping when an older receipt is edited.
            mapping = self.db.get(CatalogOfferIdentity, template.id)
            if mapping is None:
                mapping = CatalogOfferIdentity(template_id=template.id, user_id=user_id)
                self.db.add(mapping)
            if mapping.variant_id is None:
                mapping.variant_id = variant.id
        if internal_values:
            try:
                CatalogInternalCodeService(self.db).save(user_id=user_id, template=template, codes=internal_values, append=True)
            except ReceiptCodeConflict as error:
                # Old tabs may still submit these digits as barcode/retailer.
                for entry in error.detail['codes']:
                    entry['kind'] = next(e['kind'] for e in entries if e['code'].strip() == entry['code'])
                raise
        self.db.flush()

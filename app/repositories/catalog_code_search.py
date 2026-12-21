"""Codes used in catalog, offer and historical receipt searches."""
from collections import defaultdict

from sqlalchemy import String, and_, column, or_, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

from app.core.measurement import MEASUREMENT_FIELDS, measurement_snapshot
from app.db.models import (
    CatalogOfferIdentity,
    CatalogProduct,
    CatalogVariant,
    CatalogVariantCode,
    OperationItemTemplate,
)
from app.repositories.search import search_match


class _array_values(FunctionElement):
    inherit_cache = True


@compiles(_array_values, "postgresql")
def _pg_array_values(element, compiler, **kw):
    return f"json_array_elements_text({compiler.process(element.clauses, **kw)})"


@compiles(_array_values, "sqlite")
def _sqlite_array_values(element, compiler, **kw):
    return f"json_each({compiler.process(element.clauses, **kw)})"


class _entry_field(FunctionElement):
    type = String()
    inherit_cache = True


@compiles(_entry_field, "postgresql")
def _pg_entry_field(element, compiler, **kw):
    entry, field = element.clauses
    return f"(CAST({compiler.process(entry, **kw)} AS json) ->> {compiler.process(field, **kw)})"


@compiles(_entry_field, "sqlite")
def _sqlite_entry_field(element, compiler, **kw):
    entry, field = element.clauses
    return f"json_extract({compiler.process(entry, **kw)}, '$.' || {compiler.process(field, **kw)})"


def _array_match(array, q, *, original_only, receipt_entries=False):
    rows = _array_values(array).table_valued(column("value", String()))
    code = _entry_field(rows.c.value, "code") if receipt_entries else rows.c.value
    condition = search_match(code, q, original_only=original_only)
    if _gtin_query(q):
        digits = q.lstrip("0")
        equivalent = code.in_([digits.zfill(size) for size in (8, 12, 13, 14) if len(digits) <= size])
        if receipt_entries:
            equivalent = and_(_entry_field(rows.c.value, "kind") == "barcode", equivalent)
        condition = or_(condition, equivalent)
    return select(1).select_from(rows).where(condition).exists()


def _gtin_query(q):
    return len(q) in (8, 12, 13, 14) and q.isascii() and q.isdigit()


def archived_matches(db, user_id, query, brand_id=None, category_id=None):
    """Small search hints, including retired packages/offers of a still-active product."""
    q = (query or "").strip()
    if not q:
        return []
    product, variant, offer, identity = CatalogProduct, CatalogVariant, OperationItemTemplate, CatalogOfferIdentity
    scope = [product.user_id == user_id]
    if brand_id is not None:
        scope.append(product.brand_id == brand_id)
    if category_id is not None:
        scope.append(product.category_id == category_id)
    matches = {}

    def add(p, v=None, shop=None):
        size = v or p
        key = (p.id, v.id if v else None, shop)
        matches[key] = dict(product_id=p.id, name=p.name, shop_name=shop, **measurement_snapshot(size))

    if _gtin_query(q):
        rows = select(product, variant).join(variant, variant.product_id == product.id).join(
            CatalogVariantCode, CatalogVariantCode.variant_id == variant.id).where(
            *scope, variant.user_id == user_id, CatalogVariantCode.user_id == user_id,
            CatalogVariantCode.gtin14 == q.zfill(14), or_(product.is_archived, variant.is_archived))
        for p, v in db.execute(rows):
            add(p, v)
    code_match = identity.retailer_code == q
    if q.isascii() and q.isdigit():
        values = _array_values(identity.internal_codes).table_valued(column("value", String()))
        code_match = or_(code_match, select(1).select_from(values).where(values.c.value == q).exists())
    rows = (select(product, variant, offer.shop_name).select_from(product)
            .join(offer, offer.product_id == product.id).join(identity, identity.template_id == offer.id)
            .outerjoin(variant, and_(variant.id == identity.variant_id, variant.user_id == user_id))
            .where(*scope, offer.user_id == user_id, identity.user_id == user_id, code_match,
                   or_(product.is_archived, offer.is_archived, variant.is_archived)).order_by(product.name_ci, offer.id).limit(8))
    for p, v, shop in db.execute(rows):
        add(p, v, shop)
    if len(q) >= 2 and any(c.isalpha() for c in q) and len(matches) < 8:
        matched_ids = {key[0] for key in matches}
        by_name = select(product).where(*scope, product.is_archived, product.id.not_in(matched_ids),
            search_match(product.name, q)).order_by(product.name_ci, product.id).limit(8 - len(matches))
        for p in db.scalars(by_name):
            add(p)
    return list(matches.values())[:8]


def matching_store_offers(user_id, q, *, original_only=False, active_variants_only=False):
    identity = CatalogOfferIdentity
    condition = search_match(identity.retailer_code, q, original_only=original_only)
    if q.isascii() and q.isdigit():
        # Internal codes contain only digits. A digit substring cannot span two JSON members.
        condition = or_(condition, search_match(identity.internal_codes.cast(String), q, original_only=True))
    query = select(identity.template_id).where(identity.user_id == user_id, condition)
    if active_variants_only:
        retired = select(CatalogVariant.id).where(CatalogVariant.user_id == user_id, CatalogVariant.is_archived)
        query = query.where(or_(identity.variant_id.is_(None), identity.variant_id.not_in(retired)))
    return query


def barcode_variants(user_id, q, *, include_archived=False):
    conditions = [CatalogVariantCode.code.contains(q, autoescape=True)]
    if _gtin_query(q):
        conditions.append(CatalogVariantCode.gtin14 == q.zfill(14))
    query = (
        select(CatalogVariant)
        .join(CatalogVariantCode, CatalogVariantCode.variant_id == CatalogVariant.id)
        .where(
            CatalogVariant.user_id == user_id,
            CatalogVariantCode.user_id == user_id,
            or_(*conditions),
        )
    )
    return query if include_archived else query.where(CatalogVariant.is_archived.is_(False))


def _barcode_offers(user_id, q):
    variant = barcode_variants(user_id, q).subquery()
    offer = OperationItemTemplate
    identity = CatalogOfferIdentity
    default_size = and_(*(
        variant.c[key].is_not_distinct_from(getattr(CatalogProduct, key))
        for key in MEASUREMENT_FIELDS
    ))
    return (
        select(offer.id)
        .join(CatalogProduct, and_(CatalogProduct.id == offer.product_id, CatalogProduct.user_id == user_id))
        .join(variant, variant.c.product_id == offer.product_id)
        .outerjoin(identity, and_(identity.template_id == offer.id, identity.user_id == user_id))
        .where(
            offer.user_id == user_id,
            or_(variant.c.source_id.is_(None), variant.c.source_id == offer.source_id),
            or_(identity.variant_id == variant.c.id, and_(
                identity.variant_id.is_(None), variant.c.source_id.is_(None), default_size)),
        )
    )


def matching_offers(user_id, q, *, original_only=False):
    stores = matching_store_offers(user_id, q, original_only=original_only)
    if q.isascii() and q.isdigit():
        return stores.union_all(_barcode_offers(user_id, q))
    return stores


def receipt_code_match(row, user_id, q, *, original_only=False):
    conditions = [
        _array_match(row.receipt_codes, q, original_only=original_only, receipt_entries=True),
        row.template_id.in_(matching_store_offers(user_id, q, original_only=original_only)),
    ]
    if q.isascii() and q.isdigit():
        conditions.extend((
            _array_match(row.variant_snapshot["codes"], q, original_only=True),
            # A saved size records the barcodes at purchase, even after the offer is relinked.
            and_(row.variant_snapshot.is_(None), row.template_id.in_(_barcode_offers(user_id, q))),
        ))
    return or_(*conditions)


def page_identifiers(db, *, user_id, products, offers):
    """Load codes in batches, including variants that have no linked store offer yet."""
    product_map = {p.id: p for p in products}
    missing = {offer.product_id for offer in offers if offer.product_id} - product_map.keys()
    if missing:
        parents = db.scalars(select(CatalogProduct).where(
            CatalogProduct.user_id == user_id, CatalogProduct.id.in_(missing),
        ))
        product_map.update((p.id, p) for p in parents)
    variants = defaultdict(dict)
    if product_map:
        stmt = (
            select(CatalogVariant, CatalogVariantCode.code)
            .join(CatalogVariantCode, CatalogVariantCode.variant_id == CatalogVariant.id)
            .where(
                CatalogVariant.user_id == user_id, CatalogVariantCode.user_id == user_id,
                CatalogVariant.product_id.in_(product_map), CatalogVariant.is_archived.is_(False),
            )
            .order_by(CatalogVariant.id, CatalogVariantCode.id)
        )
        for variant, code in db.execute(stmt):
            if variant.id not in variants[variant.product_id]:
                variants[variant.product_id][variant.id] = {
                    "id": variant.id, "source_id": variant.source_id, **measurement_snapshot(variant), "codes": [],
                }
            variants[variant.product_id][variant.id]["codes"].append(code)
    mappings = {}
    if offers:
        identities = db.scalars(select(CatalogOfferIdentity).where(
            CatalogOfferIdentity.user_id == user_id,
            CatalogOfferIdentity.template_id.in_([offer.id for offer in offers]),
        ))
        mappings = {mapping.template_id: mapping for mapping in identities}
    offer_codes = {}
    for offer in offers:
        mapping = mappings.get(offer.id)
        store_codes = [mapping.retailer_code, *(mapping.internal_codes or [])] if mapping else []
        options = variants.get(offer.product_id, {})
        product = product_map.get(offer.product_id)
        if mapping and mapping.variant_id:
            sizes = [options[mapping.variant_id]] if mapping.variant_id in options else []
        elif product:
            size = measurement_snapshot(product)
            sizes = [v for v in options.values() if not v["source_id"] and all(v[k] == value for k, value in size.items())]
        else:
            sizes = []
        offer_codes[offer.id] = {
            "store_codes": [code for code in store_codes if code],
            "barcodes": [code for v in sizes if v["source_id"] in (None, offer.source_id) for code in v["codes"]],
        }
    return {pid: list(rows.values()) for pid, rows in variants.items()}, offer_codes

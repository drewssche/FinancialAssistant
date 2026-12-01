from app.main import app
from app.api.deps import get_current_user_id
from tests.api.test_catalog_product_linkage_api import client, _source
from tests.api.test_catalog_identity_api import product, variant, get, CODE


def lookup(client,codes,shop='Green'):
    result=client.post('/api/v1/operations/catalog-products/lookup-codes',json={'codes':codes,'shop_name':shop})
    assert result.status_code==200,result.text
    return result.json()


def receipt(client,entries,**fields):
    row={'name':'Молоко','shop_name':'Green','quantity':'2','unit_price':'3.10',
         'sale_unit':'pack','package_quantity':'900','package_unit':'ml','catalog_codes':entries,**fields}
    return client.post('/api/v1/operations',json={'kind':'expense','operation_date':'2026-10-16','receipt_items':[row]})


def test_atomic_codes_new_product_exact_lookup_and_repeat_edit(client):
    codes=[{'kind':'barcode','code':'0'+CODE},{'kind':'retailer','code':'000-42'}]
    result=receipt(client,codes)
    assert result.status_code==201,result.text
    operation=result.json();row=operation['receipt_items'][0];p=row['product_id']
    assert str(operation['receipt_total'])=='6.20'
    assert row['variant_snapshot']['codes']==['0'+CODE]
    identity=get(client,p)
    assert identity['offers'][0]['retailer_code']=='000-42'
    matched=lookup(client,[{'kind':'barcode','code':CODE},{'kind':'retailer','code':'000-42'}])
    assert matched['auto_match'] and len(matched['items'])==1
    assert matched['items'][0]['product_id']==p
    assert set(matched['items'][0]['matched_by'])=={'barcode','retailer'}
    assert matched['items'][0]['package_quantity']=='900.000'
    assert not lookup(client,[{'kind':'retailer','code':'000-42'}],'Соседи')['items']
    # Repeat an existing receipt save: append-only registration must not duplicate codes or change money.
    updated=client.patch(f"/api/v1/operations/{operation['id']}",json={'receipt_items':[{**row,'catalog_codes':codes}]})
    assert updated.status_code==200,updated.text
    assert updated.json()['receipt_total']==operation['receipt_total']
    assert len(get(client,p)['variants'])==1
    app.dependency_overrides[get_current_user_id]=lambda:2
    assert lookup(client,codes)['items']==[]


def test_conflicting_codes_roll_back_all_receipt_changes(client):
    p=product(client);assert variant(client,p).status_code==201
    before=client.get('/api/v1/operations').json()['total']
    rejected=receipt(client,[{'kind':'barcode','code':CODE},{'kind':'retailer','code':'new-sku'}],name='Другой товар')
    assert rejected.status_code==400,rejected.text
    assert client.get('/api/v1/operations').json()['total']==before
    assert lookup(client,[{'kind':'retailer','code':'new-sku'}])['items']==[]
    assert len(get(client,p)['variants'])==1
    detail=rejected.json()['detail']
    assert detail['type']=='receipt_code_conflict'
    assert detail['item_index']==0 and detail['item_name']=='Другой товар'
    assert detail['codes']==[{'kind':'barcode','code':CODE}]
    assert detail['owners'][0]['product_id']==p
    assert detail['owners'][0]['product_name']=='Молоко'


def test_conflict_reports_second_position_and_rolls_back_create_and_edit(client):
    p=product(client);assert variant(client,p).status_code==201
    original=receipt(client,[],name='Первый товар').json()
    before=client.get('/api/v1/operations').json()['total']
    rows=[{'name':'Первый товар','quantity':'1','unit_price':'1.23','shop_name':'Green'},
          {'name':'Конфликтующий товар','quantity':'4','unit_price':'1.10','shop_name':'Green',
           'catalog_codes':[{'kind':'barcode','code':CODE}]}]
    rows=[{**row,'sale_unit':None,'package_quantity':None,'package_unit':None} for row in rows]
    for method,url,payload in [('POST','/api/v1/operations',{'kind':'expense','operation_date':'2026-10-16','receipt_items':rows}),
                               ('PATCH',f"/api/v1/operations/{original['id']}",{'receipt_items':rows})]:
        result=client.request(method,url,json=payload)
        assert result.status_code==400,result.text
        detail=result.json()['detail']
        assert isinstance(detail,dict), (method,detail)
        assert detail['item_index']==1 and detail['item_name']=='Конфликтующий товар'
        assert detail['codes'][0]['code']==CODE and detail['owners'][0]['product_id']==p
        assert client.get('/api/v1/operations').json()['total']==before
        assert client.get(f"/api/v1/operations/{original['id']}").json()==original


def test_other_users_barcode_does_not_leak_owner_in_conflict(client):
    owner=product(client,'Приватный товар');assert variant(client,owner).status_code==201
    app.dependency_overrides[get_current_user_id]=lambda:2
    result=receipt(client,[{'kind':'barcode','code':CODE}],name='Мой товар')
    assert result.status_code==201,result.text
    assert 'Приватный товар' not in result.text



def test_sku_conflict_identifies_only_sku_and_owner(client):
    first=receipt(client,[{'kind':'retailer','code':'00042'}])
    assert first.status_code==201,first.text
    owner=first.json()['receipt_items'][0]['product_id']
    rejected=receipt(client,[{'kind':'barcode','code':CODE},{'kind':'retailer','code':'00042'}],name='Другой товар')
    assert rejected.status_code==400,rejected.text
    detail=rejected.json()['detail']
    assert detail['item_index']==0
    assert detail['codes']==[{'kind':'retailer','code':'00042'}]
    assert detail['owners'][0]['product_id']==owner
    # The barcode created earlier in the same transaction is rolled back too.
    assert lookup(client,[{'kind':'barcode','code':CODE}])['items']==[]


def test_sku_is_source_scoped_and_ambiguity_never_auto_matches(client):
    first=receipt(client,[{'kind':'retailer','code':'00042'}]);assert first.status_code==201,first.text
    second=receipt(client,[{'kind':'barcode','code':CODE},{'kind':'retailer','code':'00042'}],name='Другое молоко',shop_name='Соседи')
    assert second.status_code==201,second.text
    assert lookup(client,[{'kind':'retailer','code':'00042'}])['items'][0]['product_id']==first.json()['receipt_items'][0]['product_id']
    assert lookup(client,[{'kind':'retailer','code':'00042'}],'Соседи')['items'][0]['product_id']==second.json()['receipt_items'][0]['product_id']
    result=lookup(client,[{'kind':'barcode','code':CODE},{'kind':'retailer','code':'00042'}])
    assert len(result['items'])==2 and not result['auto_match']
    assert not lookup(client,[{'kind':'unknown','code':'000042'}])['items']


def test_invalid_archived_weight_and_foreign_variants(client):
    p=product(client);v=variant(client,p).json()['variants'][0]
    bad=lookup(client,[{'kind':'barcode','code':'4006381333932'}])
    assert bad['warnings'] and not bad['auto_match'] and not bad['items']
    assert receipt(client,[{'kind':'barcode','code':'4006381333932'}]).status_code==400
    client.put(f"/api/v1/operations/catalog-products/{p}/variants/{v['id']}",json={**v,'is_archived':True})
    assert not lookup(client,[{'kind':'barcode','code':CODE}])['items']
    prefix='223186022940'
    weight=prefix+str((10-sum(int(n)*(3 if i%2==0 else 1) for i,n in enumerate(reversed(prefix)))%10)%10)
    weighted=receipt(client,[{'kind':'barcode','code':weight}],name='Колбаса')
    assert weighted.status_code==201,weighted.text
    result=lookup(client,[{'kind':'barcode','code':weight}])
    assert len(result['items'])==1 and result['auto_match']
    assert result['items'][0]['matched_by']==['internal']
    assert weighted.json()['receipt_items'][0]['receipt_codes']==[{'kind':'barcode','code':weight}]
    assert receipt(client,[{'kind':'barcode','code':weight}],name='Другой весовой товар',shop_name='Соседи').status_code==201


def test_plan_code_registration_and_confirmation_preserve_identity(client):
    result=client.post('/api/v1/plans',json={'kind':'expense','scheduled_date':'2026-10-20','receipt_items':[
        {'name':'Молоко','shop_name':'Green','quantity':'1','unit_price':'3.10','catalog_codes':[{'kind':'barcode','code':CODE}]}]})
    assert result.status_code==201,result.text
    row=result.json()['receipt_items'][0]
    assert row['variant_snapshot']['codes']==[CODE]
    assert lookup(client,[{'kind':'barcode','code':CODE}])['items'][0]['product_id']==row['product_id']
    confirmed=client.post(f"/api/v1/plans/{result.json()['id']}/confirm")
    assert confirmed.status_code==200,confirmed.text
    saved=confirmed.json()['operation']['receipt_items'][0]
    assert saved['product_id']==row['product_id']
    assert saved['variant_snapshot']==row['variant_snapshot']


def test_existing_sku_without_variant_corroborates_barcode_and_conflicts_do_not_reassign(client):
    p=product(client);s=_source(client,'Green')
    from tests.api.test_catalog_product_linkage_api import _operation
    op=_operation(client,product_id=p,source_id=s,name='Молоко',price='3',operation_date='2026-10-01')
    offer=op['receipt_items'][0]['template_id']
    assert variant(client,p).status_code==201
    endpoint=f'/api/v1/operations/catalog-products/{p}/offers/{offer}/identity'
    assert client.put(endpoint,json={'retailer_code':'sku-1'}).status_code==200
    result=lookup(client,[{'kind':'barcode','code':CODE},{'kind':'retailer','code':'sku-1'}])
    assert len(result['items'])==1 and result['auto_match']
    assert set(result['items'][0]['matched_by'])=={'barcode','retailer'}
    denied=receipt(client,[{'kind':'retailer','code':'sku-1'}],name='Другой товар')
    assert denied.status_code==400,denied.text
    assert get(client,p)['offers'][0]['retailer_code']=='sku-1'
    # A direct type choice is required to persist a damaged/uncertain OCR candidate.
    assert receipt(client,[{'kind':'unknown','code':'1234567'}]).status_code==422


def test_barcode_without_sku_links_existing_product_offer_and_survives_card_save(client):
    from tests.api.test_product_primary_codes_api import create
    p = create(client, sale_unit='piece', package_quantity='45', package_unit='g').json()['id']
    saved = receipt(client, [{'kind':'barcode','code':CODE}], product_id=p,
                    sale_unit=None, package_quantity=None, package_unit=None)
    assert saved.status_code == 201, saved.text
    row = saved.json()['receipt_items'][0]
    identity = get(client, p)
    v = identity['variants'][0]
    mapping = identity['offers'][0]
    assert mapping['template_id'] == row['template_id']
    assert mapping['variant_id'] == v['id'] == row['variant_snapshot']['variant_id']
    assert mapping['retailer_code'] is None
    assert v['codes'] == [CODE] and v['package_quantity'] is None
    found = lookup(client, [{'kind':'barcode','code':CODE}])
    assert found['items'][0]['template_id'] == row['template_id']
    edited = client.patch(f'/api/v1/operations/catalog-products/{p}', json={
        'codes': {'barcodes':[{'variant_id':v['id'], 'codes':[CODE]}]}})
    assert edited.status_code == 200, edited.text
    assert edited.json()['package_quantity'] == '45.000'
    assert get(client, p)['variants'][0]['codes'] == [CODE]
    old = client.get(f"/api/v1/operations/{saved.json()['id']}").json()
    assert old['receipt_items'][0]['variant_snapshot'] == row['variant_snapshot']
    assert old['receipt_total'] == saved.json()['receipt_total']


def test_barcode_only_fills_empty_mapping_without_overwriting_existing_metadata_or_package(client):
    from tests.api.test_product_primary_codes_api import create
    p = create(client, codes={'retailers':[{'shop_name':'Green','retailer_code':'sku-1'}]}).json()['id']
    mapping = get(client, p)['offers'][0]
    endpoint = f"/api/v1/operations/catalog-products/{p}/offers/{mapping['template_id']}/identity"
    assert client.put(endpoint, json={'retailer_code':'sku-1','external_name':'Milk','product_url':'https://example.com/milk'}).status_code == 200
    saved = receipt(client, [{'kind':'barcode','code':CODE}], product_id=p)
    assert saved.status_code == 201, saved.text
    first = get(client, p)['offers'][0]
    assert first['variant_id'] is not None
    assert first['retailer_code'] == 'sku-1' and first['external_name'] == 'Milk'
    assert first['product_url'] == 'https://example.com/milk'
    # A receipt for another package must not silently replace the shop's explicit mapping.
    other = receipt(client, [{'kind':'barcode','code':'5901234123457'}], product_id=p, package_quantity='1000')
    assert other.status_code == 201, other.text
    assert get(client, p)['offers'][0] == first
    assert other.json()['receipt_items'][0]['variant_snapshot']['variant_id'] != first['variant_id']


def test_internal_receipt_codes_preserve_stable_sku_and_money(client):
    # Actual 14-digit code printed by the till, plus a subsequent purchase code.
    original=receipt(client,[{'kind':'retailer','code':'1582951'}],name='Лук красный',
                     sale_unit='kg',package_quantity=None,package_unit=None)
    assert original.status_code==201,original.text
    owner=original.json()['receipt_items'][0]
    before=get(client,owner['product_id'])
    for code in ['22373102227750','2237310222750']:
        codes=[{'kind':'retailer','code':code}]
        response=receipt(client,codes,name='Лук красный',product_id=owner['product_id'],template_id=owner['template_id'],
                         quantity='0.370',unit_price='3.66',sale_unit='kg',package_quantity=None,package_unit=None)
        assert response.status_code==201,response.text
        operation=response.json();row=operation['receipt_items'][0]
        assert operation['receipt_total']=='1.35'
        assert float(row['quantity'])==.37 and row['unit_price']=='3.66'
        assert row['receipt_codes']==codes
        identity=get(client,owner['product_id'])
        assert identity['offers'][0]['retailer_code']=='1582951'
        assert code in identity['offers'][0]['internal_codes']
        found=lookup(client,codes)
        assert found['auto_match'] and found['items'][0]['product_id']==owner['product_id']
        assert found['items'][0]['matched_by']==['internal']
        assert not lookup(client,codes,shop='Соседи')['items']
        saved=client.get(f"/api/v1/operations/{operation['id']}").json()
        assert saved['receipt_items'][0]['receipt_codes']==codes
        stale={k:v for k,v in saved['receipt_items'][0].items() if k!='receipt_codes'}
        assert client.patch(f"/api/v1/operations/{operation['id']}",json={'receipt_items':[stale]}).status_code==400
        result=client.patch(f"/api/v1/operations/{operation['id']}",json={'receipt_items':saved['receipt_items']})
        assert result.status_code==200,result.text
        assert result.json()['receipt_total']=='1.35'
        assert result.json()['receipt_items'][0]['receipt_codes']==codes
        # Exact full codes are unique within a store; other stores can reuse them.
        rejected=receipt(client,codes,name='Другой весовой товар',shop_name='Green')
        assert rejected.status_code==400,rejected.text
        other=receipt(client,codes,name='Другой весовой товар',shop_name='Соседи')
        assert other.status_code==201,other.text
        assert not any(v['codes'] for v in get(client,other.json()['receipt_items'][0]['product_id'])['variants'])
    # Genuine SKU conflicts remain actionable and atomic.
    denied=receipt(client,[{'kind':'retailer','code':'another-sku'}],name='Лук красный',
                   product_id=owner['product_id'],template_id=owner['template_id'])
    assert denied.status_code==400,denied.text
    assert '1582951' in denied.json()['detail']['message']
    assert get(client,owner['product_id'])['offers'][0]['retailer_code']=='1582951'


def test_internal_codes_survive_plan_confirmation_and_can_be_removed(client):
    codes=[{'kind':'retailer','code':'22373102227750'}]
    response=client.post('/api/v1/plans',json={'kind':'expense','scheduled_date':'2026-10-23','receipt_items':[
        {'name':'Лук','shop_name':'Green','quantity':'.37','unit_price':'3.66','sale_unit':'kg','catalog_codes':codes}]})
    assert response.status_code==201,response.text
    plan=response.json()
    assert plan['receipt_items'][0]['receipt_codes']==codes
    confirmed=client.post(f"/api/v1/plans/{plan['id']}/confirm")
    assert confirmed.status_code==200,confirmed.text
    operation=confirmed.json()['operation'];row=operation['receipt_items'][0]
    assert row['receipt_codes']==codes and operation['receipt_total']=='1.35'
    changed=client.patch(f"/api/v1/operations/{operation['id']}",json={'receipt_items':[{**row,'catalog_codes':[],'receipt_codes':[]}]})
    assert changed.status_code==200,changed.text
    assert changed.json()['receipt_items'][0]['receipt_codes']==[]


def test_internal_classifier_does_not_capture_valid_gtin14():
    from app.services.receipt_code_service import variable_code
    assert variable_code('22373102227750') and variable_code('02237310222750')
    assert not variable_code('24006381333935')  # Valid GTIN-14 with an indicator digit.
    assert not variable_code('1582951') and not variable_code('2not-a-code00')


def test_explicit_internal_code_accepts_non_gtin_lengths_and_is_owner_scoped(client):
    codes=[{'kind':'internal','code':'0012345'}]
    response=receipt(client,codes)
    assert response.status_code==201,response.text
    row=response.json()['receipt_items'][0]
    assert lookup(client,codes)['auto_match']
    assert lookup(client,[{'kind':'unknown','code':'0012345'}])['auto_match']
    assert lookup(client,codes)['items'][0]['product_id']==row['product_id']
    assert receipt(client,[{'kind':'barcode','code':'4006381333932'}],name='Ошибка OCR').status_code==400
    assert receipt(client,[{'kind':'internal','code':'bad-code'}]).status_code==400
    assert receipt(client,[{'kind':'internal','code':'12345'}],shop_name='').status_code==400
    app.dependency_overrides[get_current_user_id]=lambda:2
    assert not lookup(client,codes)['items']
    assert receipt(client,codes,name='Другой пользователь').status_code==201


def test_internal_code_from_old_barcode_tab_and_catalog_editor(client):
    code='22373102227750'
    response=receipt(client,[{'kind':'barcode','code':code}],name='Лук',sale_unit='kg',package_quantity=None,package_unit=None)
    assert response.status_code==201,response.text
    row=response.json()['receipt_items'][0];p=row['product_id'];offer=row['template_id']
    identity=get(client,p)
    assert identity['offers'][0]['internal_codes']==[code]
    assert not any(v['codes'] for v in identity['variants'])
    endpoint=f'/api/v1/operations/catalog-products/{p}'
    updated=client.patch(endpoint,json={'codes':{'internals':[{'template_id':offer,'codes':[code,'00012345']}]}})
    assert updated.status_code==200,updated.text
    assert lookup(client,[{'kind':'internal','code':'00012345'}])['auto_match']
    assert not lookup(client,[{'kind':'internal','code':'12345'}])['items']
    other=receipt(client,[],name='Другой товар').json()['receipt_items'][0]
    rejected=client.patch(f"/api/v1/operations/catalog-products/{other['product_id']}",json={'name':'Не сохранять','codes':{'internals':[{'template_id':other['template_id'],'codes':[code]}]}})
    assert rejected.status_code==400,rejected.text
    assert client.get(f"/api/v1/operations/catalog-products/{other['product_id']}").json()['name']=='Другой товар'
    foreign=client.patch(endpoint,json={'codes':{'internals':[{'template_id':other['template_id'],'codes':['456']}]}})
    assert foreign.status_code==400
    cleared=client.patch(endpoint,json={'codes':{'internals':[{'template_id':offer,'codes':[]}]}})
    assert cleared.status_code==200,cleared.text
    assert not lookup(client,[{'kind':'internal','code':code}])['items']
    assert client.get(f"/api/v1/operations/{response.json()['id']}").json()['receipt_items'][0]['receipt_codes']==[{'kind':'barcode','code':code}]


def test_mixed_codes_share_one_offer_identity_and_internal_save_api(client):
    codes=[{'kind':'barcode','code':CODE},{'kind':'internal','code':'22373102227750'}]
    response=receipt(client,codes)
    assert response.status_code==201,response.text
    row=response.json()['receipt_items'][0]
    found=lookup(client,codes)
    assert found['auto_match'] and set(found['items'][0]['matched_by'])=={'barcode','internal'}
    assert len(get(client,row['product_id'])['offers'])==1
    other=receipt(client,[],name='Хлеб').json()['receipt_items'][0]
    endpoint=f"/api/v1/operations/catalog-products/{other['product_id']}/offers/{other['template_id']}/identity"
    saved=client.put(endpoint,json={'internal_codes':['000123']})
    assert saved.status_code==200,saved.text
    assert lookup(client,[{'kind':'internal','code':'000123'}])['auto_match']
    assert client.put(endpoint,json={'retailer_code':'sku'}).status_code==200
    assert get(client,other['product_id'])['offers'][0]['internal_codes']==['000123']


def test_ambiguous_imported_internal_codes_never_auto_match(client):
    from app.db.session import get_db
    from app.db.models import CatalogOfferIdentity
    first=receipt(client,[{'kind':'internal','code':'00123'}]).json()['receipt_items'][0]
    second=receipt(client,[],name='Другой товар').json()['receipt_items'][0]
    generator=app.dependency_overrides[get_db]()
    db=next(generator)
    try:
        db.add(CatalogOfferIdentity(user_id=1,template_id=second['template_id'],internal_codes=['00123']))
        db.commit()
    finally:
        generator.close()
    found=lookup(client,[{'kind':'internal','code':'00123'}])
    assert not found['auto_match'] and len(found['items'])==2
    assert {r['product_id'] for r in found['items']}=={first['product_id'],second['product_id']}


def test_code_and_name_catalog_prices_are_offer_scoped_and_read_only(client):
    saved=receipt(client,[{'kind':'barcode','code':CODE}],unit_price='3.10').json()
    row=saved['receipt_items'][0]
    hit=lookup(client,[{'kind':'barcode','code':CODE}])['items'][0]
    assert hit['catalog_price']=={'amount':'3.10','currency':'BYN','recorded_at':'2026-10-16'}
    named=client.get(f"/api/v1/operations/catalog-products/{row['product_id']}").json()
    assert named['offers'][0]['catalog_price']==hit['catalog_price']
    other=lookup(client,[{'kind':'barcode','code':CODE}],shop='Соседи')['items'][0]
    assert other['template_id'] is None and other['catalog_price'] is None
    assert client.get(f"/api/v1/operations/{saved['id']}").json()==saved
    app.dependency_overrides[get_current_user_id]=lambda:2
    assert lookup(client,[{'kind':'barcode','code':CODE}])['items']==[]


def test_named_size_can_be_saved_without_barcode_conflict_and_preserves_history(client):
    old=receipt(client,[{'kind':'barcode','code':CODE}],name='Укроп 40г',sale_unit='pack',package_quantity=None,package_unit=None).json()
    row=old['receipt_items'][0]
    new=receipt(client,[{'kind':'barcode','code':CODE}],name='Укроп 40г',product_id=row['product_id'],template_id=row['template_id'],
                sale_unit='pack',package_quantity='40',package_unit='g',catalog_measurement_touched=True,
                catalog_edit_variant_id=row['variant_snapshot']['variant_id'])
    assert new.status_code==201,new.text
    assert new.json()['receipt_total']==old['receipt_total']
    assert lookup(client,[{'kind':'barcode','code':CODE}])['items'][0]['package_quantity']=='40.000'
    historic=client.get(f"/api/v1/operations/{old['id']}").json()['receipt_items'][0]
    assert historic['package_quantity'] is None


def test_archived_codes_remain_printed_on_new_receipts_without_moving_the_registration(client):
    code = '4810223024396'
    barcode = {'kind': 'barcode', 'code': code}
    sku = {'kind': 'retailer', 'code': 'SKU-045'}
    internal = {'kind': 'internal', 'code': '123456'}
    root = '/api/v1/operations/catalog-products'
    archived = receipt(client, [barcode, sku, internal], name='Весёлые внучата').json()['receipt_items'][0]
    assert client.delete(f"{root}/{archived['product_id']}").status_code == 204
    current = receipt(client, [], name='Сырок Бабушкина Крынка какао 45г').json()['receipt_items'][0]
    for entry in (barcode, sku, internal):
        found = lookup(client, [entry])
        assert not found['auto_match'] and not found['items'] and not found['unmatched']
        assert [(v['kind'], v['product_id']) for v in found['archived_owners']] == [(entry['kind'], archived['product_id'])]
        products = client.get(root, params={'q': entry['code'], 'include_identifiers': True, 'include_archived': True})
        assert [p['id'] for p in products.json()['items']] == [archived['product_id']]
    original = [barcode, sku, internal]
    # Old review tabs submit both catalog registrations and the printed receipt.
    new = receipt(client, original, receipt_codes=original, product_id=current['product_id'],
                  template_id=current['template_id'], name=current['name'], unit_price='0.95', quantity='4')
    assert new.status_code == 201, new.text
    row = new.json()['receipt_items'][0]
    assert row['receipt_codes'] == original and row['line_total'] == '3.80'
    assert row['template_id'] == current['template_id'] and row['product_id'] == current['product_id']
    assert not get(client,current['product_id'])['variants']
    assert get(client,archived['product_id'])['variants'][0]['codes'] == [code]
    assert not lookup(client,[sku],shop='Соседи')['archived_owners']
    # Without printed evidence an attempted registration must still respect the reservation.
    assert receipt(client,[barcode],receipt_codes=[],product_id=current['product_id']).status_code == 400


def test_archived_package_is_searchable_only_when_archive_requested(client):
    p = product(client)
    size = variant(client,p).json()['variants'][0]
    assert client.put(f"/api/v1/operations/catalog-products/{p}/variants/{size['id']}",
                      json={**size,'is_archived':True}).status_code == 200
    for archived in (False, True):
        result = client.get('/api/v1/operations/catalog-products',
                            params={'q':CODE,'include_identifiers':True,'include_archived':archived})
        assert [v['id'] for v in result.json()['items']] == ([p] if archived else [])
    found = lookup(client,[{'kind':'barcode','code':'0'+CODE}])
    assert found['archived_owners'][0]['variant_id'] == size['id'] and not found['auto_match']


def transfer_from(owner):
    return {**{key: owner[key] for key in ('kind', 'code')},
            **{'from_' + key: owner[key] for key in ('product_id', 'variant_id', 'template_id', 'archived')}}


def test_transfer_from_archive_at_checkout_keeps_history_and_scans_in_another_shop(client):
    root = '/api/v1/operations/catalog-products'
    barcode = {'kind': 'barcode', 'code': '4810223024396'}
    old_op = receipt(client, [barcode], name='Весёлые внучата', shop_name='Соседи').json()
    old_row = old_op['receipt_items'][0]
    assert client.delete(f"{root}/{old_row['product_id']}").status_code == 204
    target = receipt(client, [], name='Сырок Бабушкина Крынка').json()['receipt_items'][0]
    archive = lookup(client, [barcode])['owners'][0]
    assert archive['archived'] and archive['template_id'] is None
    params = {'q': '0' + barcode['code'], 'include_identifiers': True, 'include_archived_matches': True}
    matches = client.get(root, params=params).json()
    assert not matches['items']
    assert [h['name'] for h in matches['archived_matches']] == ['Весёлые внучата']
    selected = dict(product_id=target['product_id'], template_id=target['template_id'], name=target['name'],
                    receipt_codes=[barcode], code_transfers=[transfer_from(archive)], quantity='4', unit_price='0.95')
    saved = receipt(client, [barcode], **selected)
    assert saved.status_code == 201, saved.text
    row = saved.json()['receipt_items'][0]
    assert row['line_total'] == '3.80' and row['receipt_codes'] == [barcode]
    assert row['product_id'] == target['product_id'] and row['variant_snapshot']['codes'] == [barcode['code']]
    assert get(client, old_row['product_id'])['variants'][0]['codes'] == []
    historical = client.get('/api/v1/operations/'+str(old_op['id'])).json()['receipt_items'][0]
    for key in ('variant_snapshot', 'receipt_codes', 'line_total', 'product_id'):
        assert historical[key] == old_row[key]
    next_scan = lookup(client, [barcode], shop='Другой магазин')
    assert next_scan['auto_match'] and next_scan['items'][0]['product_id'] == target['product_id']
    assert next_scan['items'][0]['template_id'] is None and not next_scan['archived_owners']
    assert not client.get(root, params=params).json()['archived_matches']
    # Stale archive decision must never take the code from its new owner.
    again = receipt(client, [barcode], **{**selected, 'name':'Третья карточка', 'product_id':None, 'template_id':None})
    assert again.status_code == 400 and again.json()['detail']['owners'][0]['product_id'] == target['product_id']


def test_active_store_codes_transfer_only_in_the_selected_store_and_only_together_with_receipt(client):
    sku = {'kind':'retailer', 'code':'001-45'}
    local = {'kind':'internal', 'code':'00045'}
    spare = {'kind':'internal', 'code':'00046'}
    first = receipt(client, [sku, local, spare], name='Старый товар').json()['receipt_items'][0]
    other = receipt(client, [sku, local], name='Товар в другом магазине', shop_name='Корона').json()['receipt_items'][0]
    codes = [sku, local]
    decisions = [transfer_from(o) for o in lookup(client, codes)['owners']]
    assert {c['from_template_id'] for c in decisions} == {first['template_id']}
    row = dict(name='Новая карточка', shop_name='Green', quantity=1, unit_price='2.17', catalog_codes=codes,
               receipt_codes=codes, code_transfers=decisions)
    blocked = client.post('/api/v1/operations', json={'kind':'expense','operation_date':'2026-12-01','receipt_items':[
        row, {**row, 'name':'Ошибочная строка','code_transfers':[], 'catalog_codes':[{'kind':'barcode','code':'00000000'}]}]})
    assert blocked.status_code == 400 and blocked.json()['detail']['item_index'] == 1
    assert {o['product_id'] for o in lookup(client,codes)['owners']} == {first['product_id']}
    wrong_store = receipt(client, codes, **{k:v for k,v in row.items() if k != 'catalog_codes'} | {'shop_name':'Корона'})
    assert wrong_store.status_code == 400
    saved = receipt(client, codes, name=row['name'], receipt_codes=codes, code_transfers=decisions)
    assert saved.status_code == 201, saved.text
    target = saved.json()['receipt_items'][0]
    assert {o['product_id'] for o in lookup(client,codes)['owners']} == {target['product_id']}
    assert {o['product_id'] for o in lookup(client,codes,shop='Корона')['owners']} == {other['product_id']}
    assert lookup(client,[spare])['owners'][0]['product_id'] == first['product_id']
    assert get(client,first['product_id'])['offers'][0]['retailer_code'] is None


def test_transfer_requires_printed_code_exact_owner_and_archive_state(client):
    code = {'kind':'barcode','code':CODE}
    source = receipt(client, [code], name='Первый товар').json()['receipt_items'][0]
    cmd = transfer_from(lookup(client,[code])['owners'][0])
    for changes in ({'from_archived':True},{'from_product_id':source['product_id']+1},{'from_variant_id':None}):
        result = receipt(client, [code], name='Цель', receipt_codes=[code], code_transfers=[cmd | changes])
        assert result.status_code == 400 and result.json()['detail']['type'] == 'receipt_code_conflict'
    for catalog, printed in (([code],[]),([],[code])):
        result = receipt(client, catalog, name='Цель', receipt_codes=printed, code_transfers=[cmd])
        assert result.status_code == 400
    assert lookup(client,[code])['owners'][0]['product_id'] == source['product_id']


def test_catalog_exact_archived_offer_hints_preserve_store_scope_and_active_results(client):
    root = '/api/v1/operations/catalog-products'
    sku = {'kind':'retailer','code':'001-45'}
    internal = {'kind':'internal','code':'00145'}
    barcode = {'kind':'barcode','code':CODE}
    retired = receipt(client,[barcode,sku,internal],name='Старая упаковка',shop_name='Green').json()['receipt_items'][0]
    current = receipt(client,[sku,internal],name='Действующий товар',shop_name='Корона').json()['receipt_items'][0]
    identity = get(client,retired['product_id'])
    size = identity['variants'][0]
    archived = client.put(f"{root}/{retired['product_id']}/variants/{size['id']}",json={**size,'is_archived':True})
    assert archived.status_code == 200, archived.text
    def search(query):
        return client.get(root,params={'q':query,'include_identifiers':True,'include_archived_matches':True}).json()
    for code in (sku['code'],internal['code']):
        listing=search(code)
        assert [i['id'] for i in listing['items']] == [current['product_id']]
        assert [(h['product_id'],h['shop_name']) for h in listing['archived_matches']] == [(retired['product_id'],'Green')]
    assert not search('014')['archived_matches']
    app.dependency_overrides[get_current_user_id]=lambda:2
    assert not search(sku['code'])['archived_matches']

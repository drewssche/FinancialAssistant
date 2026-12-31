(() => {
  const {core} = window.App;
  let codeHintId=0;
  const thumbnails=new Map();
  function requestQueue(limit) {
    const queue=[];
    let active=0;
    function drain() {
      while(active<limit&&queue.length) {
        const job=queue.shift();active++;
        Promise.resolve().then(job.run).then(job.resolve,job.reject).finally(()=>{active--;drain();});
      }
    }
    return run=>new Promise((resolve,reject)=>{queue.push({run,resolve,reject});drain();});
  }
  const siteRequest=requestQueue(2), catalogRequest=requestQueue(3), referenceRequest=requestQueue(2);
  const catalogResults=new WeakMap();
  function validBarcode(value) {
    if (!/^(?:\d{8}|\d{12,14})$/.test(value) || !Number(value)) return false;
    const digits=[...value].map(Number),check=digits.pop();
    return (10-digits.reverse().reduce((sum,n,i)=>sum+n*(i%2?1:3),0)%10)%10===check;
  }
  function internalRetailerCode(code) {
    const value=code.length===14&&code.startsWith('0')?code.slice(1):code;
    return /^2\d{12}$/.test(value)||(/^2\d{13}$/.test(value)&&!validBarcode(value));
  }
  const publicBarcode=e=>e.kind==='barcode'&&validBarcode(e.code)&&!internalRetailerCode(e.code);
  function entries(row) {
    return row.code_entries ||= (row.catalog_codes || []).map(e=>({...e}));
  }
  function inferKind(code) {
    return !code.trim()?'unknown':internalRetailerCode(code)?'internal':validBarcode(code)||/^(?:\d{8}|\d{12,14})$/.test(code)?'barcode':'retailer';
  }
  function payload(row) {
    return entries(row).filter(e=>e.code.trim()&&!e.from_catalog&&!e.receipt_only&&(!e.archive_only||e.transfer)).map(e=>({kind:internalRetailerCode(e.code.trim())?'internal':e.kind==='unknown'?inferKind(e.code.trim()):e.kind,code:e.code.trim()}));
  }
  function receiptPayload(row) {
    return entries(row).filter(e=>e.code.trim()&&(!e.from_catalog||e.from_receipt)).map(e=>({kind:internalRetailerCode(e.code.trim())?'internal':e.kind==='unknown'?inferKind(e.code.trim()):e.kind,code:e.code.trim()}));
  }
  function targetKey(row, shop) {
    const current = row.catalog || row;
    return JSON.stringify([current.product_id || null, current.template_id || null, row.variant_id || null,
      String(row.name || '').trim().replace(/\s+/g,' '), String(shop || '').trim().replace(/\s+/g,' ').toLocaleLowerCase('ru'), row.sale_unit || null,
      Number(row.package_quantity) || null, row.package_unit || null]);
  }
  function checkTarget(row, shop) {
    for (const entry of entries(row)) {
      if (entry.transfer && entry.transfer.target !== targetKey(row, shop)) {
        delete entry.transfer;
        entry.receipt_only = true;
      }
    }
  }
  function transferFields(row) {
    checkTarget(row, row.shop_name);
    const commands = entries(row).filter(e => e.transfer && !e.receipt_only && !e.from_catalog)
      .map(e => ({kind:e.kind, code:e.code.trim(), ...e.transfer.owner}));
    return commands.length ? {code_transfers:commands} : {};
  }
  function restoreTransfers(row, shop, commands) {
    for(const {kind,code,...owner} of commands||[]){
      const entry=entries(row).find(e=>e.code===code&&e.kind===kind);
      if(entry)entry.transfer={owner,target:targetKey(row,shop)};
    }
  }
  function packageLabel(item) {
    return item.package_quantity && item.package_unit
      ? window.App.measurements.summary(item).replace(/ в упаковке$/, '') : '';
  }
  function savedEntries(seed) {
    const saved=(seed.receipt_codes||[]).map(e=>({...e,kind:internalRetailerCode(e.code)?'internal':e.kind,from_catalog:true,from_receipt:true}));
    for(const code of seed.variant_snapshot?.codes||[]){
      if(!saved.some(e=>e.kind==='barcode'&&e.code===code))saved.push({kind:'barcode',code,from_catalog:true});
    }
    return saved;
  }
  function validationError(codes, shop) {
    const invalid=codes.find(e=>e.kind==='barcode'&&!internalRetailerCode(e.code)&&!validBarcode(e.code));
    const badInternal=codes.find(e=>e.kind==='internal'&&!/^[0-9]{1,32}$/.test(e.code));
    const unknown=codes.find(e=>!['barcode','retailer','internal'].includes(e.kind));
    const retailers=new Set(codes.filter(e=>e.kind==='retailer'&&!internalRetailerCode(e.code)).map(e=>e.code));
    return invalid?`Проверьте длину и контрольную цифру штрихкода ${invalid.code}.`:badInternal?'Внутренний штрихкод должен содержать от 1 до 32 цифр.':codes.some(e=>e.kind==='internal')&&!shop?.trim()?'Выберите магазин для внутреннего штрихкода.':unknown?`Выберите тип кода ${unknown.code}.`:retailers.size>1?'Оставьте один артикул этого магазина.':retailers.size&&!shop?.trim()?'Укажите магазин для артикула.':'';
  }
  function conflict(row, found) {
    const current=window.App.measurements.snapshot(row);
    const sizes={кг:['g',1000],г:['g',1],л:['ml',1000],мл:['ml',1]};
    const named=String(row.name||'').match(/(?:^|[^\p{L}\d])(\d+(?:[.,]\d+)?)\s*(кг|мл|г|л)(?=$|[^\p{L}])/iu);
    if(named&&found.package_quantity){
      const [unit,scale]=sizes[named[2].toLowerCase()];
      const conversions={kg:['g',1000],g:['g',1],l:['ml',1000],ml:['ml',1]};
      const target=conversions[found.package_unit];
      if(target&&(unit!==target[0]||Math.abs(Number(named[1].replace(',','.'))*scale-Number(found.package_quantity)*target[1])>.001))return true;
    }
    return ['sale_unit','package_unit','package_quantity'].some(key=>current[key]!=null && current[key]!=='' && (key==='package_quantity'?Number(current[key])!==Number(found[key]):String(current[key])!==String(found[key]??'')));
  }
  function apply(row,found) {
    if(Number(row.template_id)!==Number(found.template_id)){
      const list=entries(row),kept=list.filter(e=>!e.from_catalog||e.from_receipt).map(e=>e.from_receipt?{...e,from_catalog:false}:e);list.splice(0,list.length,...kept);row.codes_loaded_entity=null;
    }
    row.catalog_name_touched=false;row.catalog_measurement_touched=false;row.catalog_edit_variant_id=null;
    row.source_serving=Boolean(found.source_serving);
    row.site_selection=null;row.site_name='';row.site_preview=null;
    row.code_errors=[];row.variant_id=null;row.variant_snapshot=null;row.variant_options=null;row.variant_status='';row.brand_touched=false;
    for(const key of ['product_id','product_name','name','template_id','source_id','brand_id']) row[key]=found[key]??null;
    if(!row.category_touched) row.category_id=found.category_id||null;
    if(found.variant_id){
      Object.assign(row,window.App.measurements.snapshot(found),{variant_id:found.variant_id,variant_snapshot:found.variant_snapshot,measurement_touched:true});
    }else if(!row.measurement_touched)Object.assign(row,window.App.measurements.snapshot(found));
    row.price_touched=true;
    const brand=window.App.state.itemBrands?.find(b=>Number(b.id)===Number(found.brand_id));
    row.brand_name=brand?.name||'';row.brand_accent_color=brand?.accent_color||null;row.brand_image_id=brand?.image_id||null;
    row.code_match_label=found.matched_by.includes('internal')?'Найден по внутреннему штрихкоду':found.matched_by.includes('barcode')?'Найден по штрихкоду':'Найден по артикулу магазина';
    if(!found.template_id&&found.source_id)row.code_match_label+=' · Новый магазин';
  }
  function markRejected(row, detail) {
    const current=payload(row);
    for(const entry of entries(row)){
      if(detail.codes?.some(e=>e.kind===entry.kind&&e.code===entry.code)){delete entry.transfer;delete entry.archive_only;}
    }
    catalogResults.delete(row);
    row.code_errors=(detail.codes||[]).filter(code=>current.some(e=>e.kind===code.kind&&e.code===code.code))
      .map(code=>({...code,message:detail.message,...(detail.owners||[]).find(owner=>owner.code===code.code&&owner.kind===code.kind)}));
    return row.code_errors.length>0;
  }
  function mount(host,{row,shop,onSelect,onChange=()=>{},onCodeStatus=()=>{},auto=false,loadKnown=false,siteSearch=false,allowTransfer=true,onSiteSelect=()=>{},isActive=()=>true}) {
    const list=entries(row);
    let matchData=null, matchRevision=0, renderedMatches='', timer, seq=0, localSeq=0;
    const isKorona=()=>String(shop()||'').trim().toLocaleLowerCase('ru')==='корона';
    const details=document.createElement('section');details.className='receipt-codes';
    const heading=document.createElement('strong');heading.textContent='Коды товара';details.append(heading);
    const fields=document.createElement('div');fields.className='receipt-code-fields';details.append(fields);
    const actions=document.createElement('div');actions.className='receipt-code-actions';
    const add=document.createElement('button');add.type='button';add.className='btn btn-secondary btn-xs';window.App.icons.apply(add,'plus','Ещё код');
    const search=document.createElement('button');search.type='button';search.className='btn btn-secondary btn-xs';window.App.icons.apply(search,'refresh','Повторить поиск кода');search.hidden=true;
    actions.append(add,search);heading.after(actions);
    const hint=document.createElement('p');hint.className='form-error receipt-code-error';hint.id='receiptCodeError'+(++codeHintId);hint.setAttribute('aria-live','polite');details.append(hint);
    const codeRecovery=document.createElement('div');codeRecovery.className='receipt-code-actions';codeRecovery.hidden=true;details.append(codeRecovery);
    function refreshCodes(){
      checkTarget(row,shop());
      const reason=validationError(payload(row),shop());
      const conflicts=(row.code_errors||[]).filter(error=>list.some(entry=>entry.code.trim()===error.code&&entry.kind===error.kind));
      const invalidBarcodes=list.filter(e=>!e.from_catalog&&e.kind==='barcode'&&e.code.trim()&&!validBarcode(e.code.trim()));
      hint.textContent=reason;hint.hidden=!reason;
      codeRecovery.replaceChildren();codeRecovery.hidden=!invalidBarcodes.length;
      for(const entry of invalidBarcodes){
        const button=document.createElement('button');button.type='button';button.className='btn btn-secondary btn-xs';
        button.textContent='Использовать как внутренний штрихкод'+(invalidBarcodes.length>1?' · '+entry.code:'');
        button.disabled=!shop()?.trim();button.title=button.disabled?'Сначала укажите магазин':'Сохранить исходные цифры как внутренний штрихкод выбранного магазина';
        button.dataset.receiptCodeAsRetailer=entry.code;
        button.onclick=()=>{entry.kind='internal';entry.manual_kind=true;entry.from_catalog=false;delete entry.transfer;delete entry.archive_only;changed();draw();lookup(false);};
        codeRecovery.append(button);
      }
      for(const [index,input] of [...fields.querySelectorAll('input')].entries()){
        input.setAttribute('aria-describedby',hint.id);
        const entry=list[index], invalid=Boolean(reason && (validationError([{kind:entry.kind,code:entry.code}],shop()) || (entry.kind==='retailer'&&reason.startsWith('Оставьте')))) || conflicts.some(error=>error.code===entry.code.trim()&&error.kind===entry.kind);
        input.setAttribute('aria-invalid',String(invalid));input.closest('.receipt-code-line').classList.toggle('is-invalid',invalid);
      }
      renderMatches();
    }
    const connected=()=>details.isConnected&&isActive();
    host.refreshCodeState=refreshCodes;
    const status=document.createElement('p');status.className='muted-small';status.setAttribute('role','status');details.append(status);
    host.replaceChildren(details);
    const siteStatus=document.createElement('p');siteStatus.className='muted-small';siteStatus.setAttribute('role','status');
    const siteResults=document.createElement('div');siteResults.className='receipt-code-results';
    if(siteSearch)details.append(siteStatus,siteResults);
    const siteActions=document.createElement('div');siteActions.className='receipt-preview-actions';
    if(siteSearch)details.append(siteActions);
    host.resumeBarcodePreview=null;
    function webActions(){
      siteActions.replaceChildren();
      const source=window.App.state.itemSources?.find(s=>!s.is_archived&&window.App.search.normalize(s.name)===window.App.search.normalize(shop()));
      if(source?.website_url){
        const link=document.createElement('a');link.className='btn btn-secondary btn-xs';link.textContent='Каталог источника';
        link.href=source.website_url;link.target='_blank';link.rel='noopener noreferrer';siteActions.append(link);
      }
      const barcode=receiptPayload(row).find(publicBarcode);
      if(isKorona()){
        const find=document.createElement('button');find.type='button';find.className='btn btn-secondary btn-xs';find.textContent='Найти на сайте по названию';
        find.onclick=()=>lookupSite(false,true);siteActions.append(find);
      }
      if(!barcode)return;
      const others=document.createElement('button');others.type='button';others.className='btn btn-secondary btn-xs';others.textContent='Другие магазины';
      others.onclick=()=>lookupSite(true,true);siteActions.append(others);
      const web=document.createElement('a');web.className='btn btn-secondary btn-xs';web.textContent='Поиск в интернете';
      web.href='https://www.google.com/search?q='+encodeURIComponent('"'+barcode.code+'"');web.target='_blank';web.rel='noopener noreferrer';siteActions.append(web);
    }
    function showPreview(items){
      siteResults.replaceChildren();
      for(const found of items){
        const card=document.createElement('article');card.className='receipt-product-preview';
        const photo=document.createElement('div');photo.className='receipt-preview-photo';photo.textContent='Нет фото';
        const body=document.createElement('div');body.className='receipt-preview-body';
        const title=document.createElement('strong');title.textContent=found.name;
        const source=document.createElement('small');source.className='muted-small';
        source.textContent=[found.source,found.reference_only?'Другой магазин · для сверки':'Сайт выбранного источника'].filter(Boolean).join(' · ');
        const match=document.createElement('small');
        if(found.barcode_preview){
          card.classList.add('receipt-barcode-preview');
          const barcodes=receiptPayload(row).filter(publicBarcode);
          const code=barcodes.find(e=>e.code.padStart(14,'0')===found.matched_code)?.code;
          match.className='receipt-preview-confirmed';
          match.textContent='Штрихкод совпадает'+(barcodes.length>1&&code?' · '+code:'')+' · Для сверки';
          source.textContent=found.source;
        }else{
          match.textContent=(found.matched_by==='name'?'Совпадение по названию · подтвердите товар':found.matched_by==='saved_link'?'Связь сохранена в вашем каталоге':found.matched_by==='retailer'?'Артикул совпадает':'Штрихкод совпадает')+(found.matched_code?' · '+found.matched_code.replace(/^0(?=\d{13}$)/,''):'');
        }
        const size=document.createElement('small');
        const named=String(found.size_label||found.name||'').match(/(?:^|[^\p{L}\d])(\d+(?:[.,]\d+)?)\s*(кг|мл|г|л)(?=$|[^\p{L}])/iu);
        if(found.barcode_preview)size.textContent=found.size_label||'';
        else if(named)size.textContent='Фасовка на сайте: '+named[1]+' '+named[2];
        if(found.brand)size.textContent=[found.brand,size.textContent].filter(Boolean).join(' · ');
        const warning=document.createElement('small');warning.className='receipt-preview-warning';
        warning.textContent=[found.code_warning,sizeMismatch(found)?'Другая фасовка — проверьте товар':''].filter(Boolean).join(' · ');
        const price=document.createElement('div');price.className='receipt-preview-price';
        const quote=found.site_price,current=Number(quote?.price),regular=Number(quote?.regular_price);
        if(!found.barcode_preview&&Number.isFinite(current)&&current>0){
          const money=value=>value.toLocaleString('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2})+' '+(quote.currency||'');
          const label=document.createElement('small');label.textContent='Цена на сайте'+(quote.unit?' · за '+quote.unit:'');
          const amount=document.createElement('strong');amount.textContent=money(current);price.append(label,amount);
          if(Number.isFinite(regular)&&regular>current){
            const old=document.createElement('s');old.textContent=money(regular);old.title='Исходная цена';
            const discount=document.createElement('small');discount.textContent='Скидка '+money(regular-current)+' (−'+((regular-current)/regular*100).toLocaleString('ru-RU',{maximumFractionDigits:1})+'%)';
            price.append(old,discount);
          }
          const conditions=document.createElement('small');conditions.className='muted-small';
          const checked=quote.checked_at&&Number.isFinite(Date.parse(quote.checked_at))?'Проверено '+core.formatDateTimeRu(quote.checked_at):'';
          conditions.textContent=[quote.available===false?'Нет в наличии':'',quote.conditions,checked,'Суммы чека не меняются.'].filter(Boolean).join(' · ');price.append(conditions);
        }else if(!found.barcode_preview){
          const missing=document.createElement('small');missing.className='muted-small';missing.textContent=found.price_unpublished?'Сайт не публикует цену. Цена и скидка остаются из чека.':'Не удалось получить цену при последней проверке. Можно обновить данные сайта.';price.append(missing);
        }
        const actions=document.createElement('div');actions.className='receipt-preview-actions';
        if(!found.barcode_preview){
          const refresh=document.createElement('button');refresh.type='button';refresh.className='btn btn-secondary btn-xs';refresh.textContent=found.price_unpublished?'Обновить карточку':'Обновить цену';
          refresh.onclick=()=>lookupSite(Boolean(found.reference_only),true,found.site_selection);actions.append(refresh);
        }
        let safeUrl=null;try{const u=new URL(found.url);if(u.protocol==='https:'&&!u.username&&!u.password)safeUrl=u.href;}catch{}
        if(safeUrl){
          const link=document.createElement('a');link.href=safeUrl;link.target='_blank';link.rel='noopener noreferrer';
          if(found.barcode_preview){
            link.textContent=found.source+' ↗';source.replaceChildren(link);
            if(found.source==='Open Food Facts'){
              const license=document.createElement('a');license.href='https://world.openfoodfacts.org/terms-of-use';
              license.target='_blank';license.rel='noopener noreferrer';license.textContent=found.image_token?'ODbL · CC BY-SA':'ODbL';
              source.append(' · ',license);
            }
          }else{link.className='btn btn-secondary btn-xs';link.textContent='Открыть страницу';actions.append(link);}
        }
        if(found.site_selection&&!found.reference_only){
          const linked=found.already_linked||found.matched_by==='saved_link';
          const pending=row.site_selection===found.site_selection;
          if(linked||pending){
            const label=linked?'Уже связано':'Свяжем при сохранении';
            match.textContent=found.matched_by==='saved_link'?label:match.textContent+' · '+label;
            match.classList.add('receipt-preview-confirmed');
          }
          if(!linked){
            const select=document.createElement('button');select.type='button';select.className='btn btn-secondary btn-xs';
            select.textContent=pending?'Отменить связь':'Связать с магазином';
            select.title=pending?'Отменить выбор страницы':'При сохранении чека добавим эту страницу в каталог товара';
            select.onclick=()=>{
              row.site_selection=pending?null:found.site_selection;row.site_name=pending?'':found.name;row.site_preview=items;
              if(!pending&&!found.code_warning&&!sizeMismatch(found))onSiteSelect({...found,use_measurement:true});
              showPreview(items);onChange();
            };
            actions.append(select);
          }
        }
        // Public metadata is a proposal: never replace receipt fields automatically.
        const use=document.createElement('button');use.type='button';use.className='btn btn-secondary btn-xs';use.textContent='Использовать название';
        use.onclick=()=>{onSiteSelect({...found,use_name:true});onChange();};
        if(!found.product_image_id||found.name!==row.name)actions.append(use);
        const description=document.createElement('small');description.className='muted-small';description.textContent=found.description||'';
        body.append(title);
        if(found.barcode_preview){
          if(size.textContent)body.append(size);
          body.append(match,source);
        }else{
          body.append(source,match);
          if(description.textContent)body.append(description);
          if(size.textContent)body.append(size);
          if(price.childElementCount)body.append(price);
        }
        if(warning.textContent)body.append(warning);
        body.append(actions);card.append(photo,body);siteResults.append(card);
        if(found.product_image_id){
          photo.innerHTML=window.App.getRuntimeModule('catalog-media').renderThumb(found.product_image_id,{kind:'item',alt:found.name});
        }else if(found.image_token){
          const expected=seq;
          const render=data=>{if(!connected()||expected!==seq||!photo.isConnected||!data?.image?.startsWith('data:image/jpeg;base64,'))return;
            const img=document.createElement('img');img.src=data.image;img.alt=found.name;img.width=80;img.height=80;photo.replaceChildren(img);};
          if(thumbnails.has(found.image_token))render(thumbnails.get(found.image_token));
          else (found.barcode_preview?referenceRequest:siteRequest)(()=>expected===seq&&connected()&&photo.isConnected?core.requestJson('/api/v1/operations/catalog-products/receipt-thumbnail',{method:'POST',headers:{...core.authHeaders(),'Content-Type':'application/json'},body:JSON.stringify({token:found.image_token})}):null)
            .then(data=>{if(!data?.image)return;if(thumbnails.size>=32)thumbnails.delete(thumbnails.keys().next().value);thumbnails.set(found.image_token,data);render(data);}).catch(()=>{});
        }
      }
    }
    const sizeMismatch=found=>{
      const size=text=>String(text||'').match(/(?:^|[^\p{L}\d])(\d+(?:[.,]\d+)?)\s*(кг|мл|г|л)(?=$|[^\p{L}])/iu);
      const named=size(row.name),site=size(found.size_label||found.name);
      const units={kg:['g',1000],кг:['g',1000],g:['g',1],г:['g',1],l:['ml',1000],л:['ml',1000],ml:['ml',1],мл:['ml',1]};
      const current=row.package_quantity&&units[row.package_unit]?[Number(row.package_quantity),row.package_unit]:named?[Number(named[1].replace(',','.')),named[2].toLowerCase()]:null;
      return Boolean(current&&site&&(units[current[1]][0]!==units[site[2].toLowerCase()][0]||Math.abs(current[0]*units[current[1]][1]-Number(site[1].replace(',','.'))*units[site[2].toLowerCase()][1])>.001));
    };
    const siteContext=()=>JSON.stringify([shop(),row.template_id||row.catalog?.template_id,isKorona()?row.name:null,receiptPayload(row)]);
    function catalogPreview(codes){
      const hit=matchData?.auto_match&&matchData.items?.length===1&&matchData.items[0];
      if(!hit?.product_image_id||row.catalog_new||!matchesSelection(hit)||!window.App.getRuntimeModule?.('catalog-media')?.renderThumb)return null;
      const match=hit.matched_entries?.find(pair=>pair.kind==='barcode'&&codes.some(e=>e.code===pair.code));
      if(!match||list.some(e=>e.transfer||e.receipt_only||e.archive_only))return null;
      return {name:hit.product_name||hit.name,product_image_id:hit.product_image_id,source:'Ваш каталог',
        brand:window.App.state.itemBrands?.find(b=>b.id===hit.brand_id)?.name,size_label:packageLabel(hit),
        matched_by:'barcode',matched_code:match.code.padStart(14,'0'),barcode_preview:true,reference_only:true};
    }
    function offerBarcodePreview(context,token,sourceFailed){
      const codes=receiptPayload(row).filter(publicBarcode);
      if(!codes.length)return;
      const current=()=>token===seq&&connected()&&context===siteContext();
      // A long receipt can have 150 lines. Only query other sources for a line being reviewed.
      const run=async()=>{
        if(!current())return;
        if(!host.closest('.scan-row')?.open){host.resumeBarcodePreview=run;return;}
        host.resumeBarcodePreview=null;
        const local=catalogPreview(codes);
        if(local){
          siteStatus.textContent='';showPreview([local]);return;
        }
        siteStatus.textContent='Ищу товар по штрихкоду…';
        try{
          const data=await referenceRequest(()=>{
            if(!current())return null;
            if(!host.closest('.scan-row')?.open){host.resumeBarcodePreview=run;return null;}
            return core.requestJson('/api/v1/operations/catalog-products/lookup-site-codes',{
              timeoutMs:18000,method:'POST',headers:{...core.authHeaders(),'Content-Type':'application/json'},
              body:JSON.stringify({codes,shop_name:shop()||'',barcode_preview:true})});
          });
          if(!current()||!data)return;
          const items=(data.items||[]).filter(item=>item.reference_only&&item.matched_by==='barcode'
            &&codes.some(e=>e.code.padStart(14,'0')===String(item.matched_code).padStart(14,'0')));
          if(!items.length){
            siteStatus.textContent=sourceFailed||data.state==='unavailable'?'Не все источники ответили. Можно продолжить без карточки.':'По штрихкоду товар не найден';
            return;
          }
          row.site_preview=items;row.site_preview_context=context;row.site_price_retry_at=Date.now();
          siteStatus.textContent='';showPreview(items);
        }catch{
          if(current())siteStatus.textContent='Не удалось проверить штрихкод. Можно продолжить без карточки.';
        }
      };
      run();
    }
    host.invalidateSite=()=>{seq++;host.resumeBarcodePreview=null;onSiteSelect({clear_measurement:true});row.site_selection=null;row.site_name='';row.site_preview=null;siteStatus.textContent='';siteResults.replaceChildren();webActions();};
    async function lookupSite(otherSources=false,force=false,refreshSelection=null){
      if(!siteSearch||!connected())return;
      host.resumeBarcodePreview=null;
      const context=siteContext();
      if(row.site_preview_context!==context)row.site_preview=null;
      if(!force&&row.site_preview?.length){
        const complete=row.site_preview.every(item=>Number(item.site_price?.price)>0);
        if(complete||Date.now()-(row.site_price_retry_at||0)<300000){showPreview(row.site_preview);webActions();return;}
        if(!row.site_preview[0].reference_only){
          row.site_price_retry_at=Date.now();force=true;refreshSelection=row.site_preview.find(item=>item.site_selection)?.site_selection;
        }
      }
      const codes=receiptPayload(row);
      if((!codes.length&&!isKorona())||validationError(codes,shop()))return;
      const token=++seq,before=signature();siteStatus.textContent=otherSources?'Ищу по штрихкоду в других магазинах…':isKorona()?'Ищу по названию в каталоге Короны…':'Ищу на сайте магазина…';siteResults.replaceChildren();siteActions.replaceChildren();
      try{
        const template=row.template_id||row.catalog?.template_id;
        const request={codes,...(isKorona()?{name:row.name||''}:{}),shop_name:shop()||'',...(template?{template_id:Number(template)}:{}),...(otherSources?{other_sources:true}:{}),...(force?{refresh:true,...(refreshSelection?{refresh_selection:refreshSelection}:{})}:{})};
        const data=await siteRequest(()=>{if(token!==seq||!connected()||before!==signature())return null;return core.requestJson('/api/v1/operations/catalog-products/lookup-site-codes',{timeoutMs:60000,method:'POST',headers:{...core.authHeaders(),'Content-Type':'application/json'},body:JSON.stringify(request)});});
        if(!data||token!==seq||!connected()||before!==signature())return;
        const items=data.items||[];
        const selected=row.site_preview?.find(item=>item.site_selection&&item.site_selection===row.site_selection);
        const refreshed=selected?.url&&items.find(item=>!item.reference_only&&item.url===selected.url&&item.site_selection);
        if(refreshed)row.site_selection=refreshed.already_linked?null:refreshed.site_selection;
        row.site_preview=items;row.site_preview_context=context;
        row.site_price_retry_at=Date.now();
        siteStatus.textContent=items.length?(otherSources?'Найдено в других магазинах — для сверки':'Найдено на сайте источника'):data.state==='unavailable'?'Не удалось проверить сайт или прочитать карточку. Повторите поиск или проверьте другие магазины.':data.state==='not_found'?(isKorona()&&!otherSources?'В каталоге Короны похожих товаров не найдено. Можно сохранить товар без ссылки.':'На сайте точных совпадений по коду не найдено'):data.state==='unsupported'?'Поиск на сайте этого источника пока не поддерживается.':data.state==='missing_name'?'Введите название товара для поиска в каталоге Короны.':data.state==='missing_codes'?'Внутренние коды проверяются только в каталоге выбранного магазина.':'';
        if(data.partial&&items.length)siteStatus.textContent+=' · Поиск выполнен не полностью';
        if(!otherSources&&!data.partial&&items.length===1&&!items[0].requires_confirmation&&!items[0].reference_only&&!items[0].code_warning&&!sizeMismatch(items[0])){
          if(onSiteSelect({...items[0],use_measurement:true}))onChange();
        }
        showPreview(items);webActions();
        if(!otherSources&&!items.length)offerBarcodePreview(context,token,data.state==='unavailable'||data.partial);
      }catch(error){
        if(token!==seq||!connected()||before!==signature())return;
        siteStatus.textContent='Не удалось проверить сайт. Повторите поиск.';webActions();
        if(!otherSources&&(!error.status||error.status>=500))offerBarcodePreview(context,token,true);
      }
    }
    const signature=()=>JSON.stringify([targetKey(row,shop()),list,row.catalog_new]);
    function changed() {
      localSeq++; seq++;
      host.invalidateSite();
      matchData=null;matchRevision++;search.hidden=true;status.textContent='';
      row.code_errors=(row.code_errors||[]).filter(e=>list.some(entry=>entry.kind===e.kind&&entry.code===e.code));
      row.code_match_label='';
      refreshCodes(); onChange();
    }
    function setCodeType(index, kind) {
      const control=fields.querySelectorAll('select')[index];
      control.value=kind;
      window.App.fixedChoices.sync(control);
    }
    function draw(){
      fields.replaceChildren(); renderedMatches='';
      list.forEach((entry,index)=>{
        if(internalRetailerCode(entry.code))entry.kind='internal';else if(!entry.manual_kind&&entry.kind==='unknown')entry.kind=inferKind(entry.code);
        const line=document.createElement('div');line.className='receipt-code-line';
        const input=document.createElement('input');input.type='text';input.maxLength=160;input.autocomplete='off';input.value=entry.code;input.placeholder='Штрихкод или артикул';input.setAttribute('aria-label','Код товара');
        const type=document.createElement('select');type.dataset.choices='Тип кода';
        for(const [value,label,short] of [['unknown','Определить','Авто'],['barcode','Штрихкод'],['internal','Внутренний штрихкод','Внутр.'],['retailer','Артикул']]){
          const option=new Option(label,value);
          if(short)option.dataset.short=short;
          type.add(option);
        }
        type.value=entry.kind||'unknown';
        const remove=document.createElement('button');remove.type='button';remove.className='btn btn-secondary btn-icon';window.App.icons.apply(remove,'close','Удалить код');
        input.oninput=()=>{entry.code=input.value.trim();entry.from_catalog=false;entry.receipt_only=false;delete entry.transfer;delete entry.archive_only;if(!entry.manual_kind){entry.kind=inferKind(entry.code);setCodeType(index, entry.kind);}changed();clearTimeout(timer);timer=setTimeout(()=>lookup(false),300);};
        input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();clearTimeout(timer);lookup(false);}};
        type.onchange=()=>{entry.receipt_only=false;entry.from_catalog=false;delete entry.transfer;delete entry.archive_only;entry.kind=type.value;entry.manual_kind=type.value!=='unknown';changed();draw();lookup(false);};
        remove.onclick=()=>{list.splice(index,1);changed();draw();lookup(false);};
        const field=document.createElement('div');field.className='receipt-code-field';
        const matches=document.createElement('div');matches.className='code-matches';matches.id='receiptCodeMatches'+(++codeHintId);
        matches.setAttribute('aria-live','polite');input.setAttribute('aria-details',matches.id);
        line.append(input,type,remove);field.append(line,matches);fields.append(field);
        window.App.fixedChoices.sync(type);
      });
      add.disabled=list.length>=10;window.App.icons.apply(add,'plus',list.length?'Ещё код':'Добавить код');refreshCodes();
    }
    function matchesSelection(found) {
      const current=row.catalog||row;
      return Number(current.product_id)===Number(found.product_id)
        &&(!row.variant_id||!found.variant_id||Number(row.variant_id)===Number(found.variant_id))
        &&(!current.template_id||!found.template_id||Number(current.template_id)===Number(found.template_id)||found.matched_by.includes('barcode'))
        &&!conflict(row,found);
    }
    function matchingKinds(found,code) {
      return found.matched_entries ? found.matched_entries.filter(e=>e.code===code).map(e=>e.kind)
        : found.matched_codes.includes(code)?found.matched_by:[];
    }
    function choose(found,automatic=false,chosenEntry=null,chosenKind=null) {
      for(const entry of list){
        const kinds=matchingKinds(found,entry.code);
        if(!kinds.length)continue;
        if(chosenEntry===entry&&chosenKind){entry.kind=chosenKind;entry.manual_kind=true;}
        else if(!entry.manual_kind&&kinds.length===1)entry.kind=kinds[0];
        entry.receipt_only=false;delete entry.transfer;delete entry.archive_only;
      }
      onSelect(found,automatic);
      if(!connected())return;
      status.textContent='';draw();lookupSite();
      if(!automatic)add.focus({preventScroll:true});
      if(list.length>1)lookup(false,true);
    }
    function decide(entry, owner, decision) {
      delete entry.transfer;
      entry.receipt_only=decision==='receipt';
      if(decision==='reset'&&!owner?.archived)delete entry.archive_only;
      if(decision==='transfer'){
        entry.kind=owner.kind;entry.manual_kind=true;entry.from_catalog=false;
        setCodeType(list.indexOf(entry),entry.kind);
        entry.transfer={target:targetKey(row,shop()),owner:{from_product_id:owner.product_id,
          from_variant_id:owner.variant_id??null,from_template_id:owner.template_id??null,from_archived:owner.archived}};
      }
      row.code_errors=(row.code_errors||[]).filter(e=>e.code!==entry.code||e.kind!==entry.kind);
      updateConflicts();refreshCodes();onChange();onCodeStatus();
      fields.querySelectorAll('input')[list.indexOf(entry)]?.focus({preventScroll:true});
    }
    function button(label,action){
      const el=document.createElement('button');el.type='button';el.className='btn btn-secondary btn-xs';
      el.textContent=label;el.onclick=action;return el;
    }
    function badge(label, tone=''){
      const el=document.createElement('span');el.className='code-badge'+(tone?' '+tone:'');el.textContent=label;return el;
    }
    function matchLine(container,entry,owner,found,error){
      const selected=found&&matchesSelection(found);
      const staged=Boolean(entry.transfer), only=entry.receipt_only||(!owner?.archived&&!owner?.other_source&&entry.archive_only&&!staged);
      const editable=!entry.from_catalog||entry.from_receipt;
      const canTransfer=allowTransfer&&editable&&row.name?.trim()&&owner?.product_id
        &&(owner.kind==='barcode'?owner.variant_id:owner.template_id)&&!selected;
      const canChoose=found&&(!selected||(!row.variant_id&&found.variant_id));
      const choices=staged||only||canTransfer||(!owner?.archived&&error);
      const line=document.createElement('div');line.className='code-match';
      const main=canChoose?button('',()=>choose(found,false,entry,owner?.kind)):document.createElement('span');
      main.className='code-match-main'+(canChoose?' receipt-code-result':'');
      if(canChoose)main.title='Выбрать товар для этой позиции';
      const name=found?.product_name||owner?.product_name||error?.product_name;
      if(name){const title=document.createElement('strong');title.textContent=name;main.append(title);}
      const size=packageLabel(found||owner||{});
      const variant=owner?.variant_name||found?.variant_snapshot?.name;
      const label=size||(variant&&variant!==name?variant:'');
      if(label&&!(name||'').toLowerCase().includes(label.toLowerCase())){
        const detail=document.createElement('small');detail.textContent=label;main.append(detail);
      }
      if(owner?.archived)main.append(badge('Архив'));
      if(owner?.other_source)main.append(badge('Другой источник'));
      if(staged)main.append(badge('К переносу','pending'));
      else if(only||owner?.archived||owner?.other_source)main.append(badge('Только в чеке'));
      else if(found&&conflict(row,found))main.append(badge('Другая фасовка','pending'));
      else if(error)main.append(badge('Другой товар','pending'));
      else if(selected)main.append(badge('Совпадает','matched'));
      if(found&&!found.template_id&&shop()?.trim())main.append(badge('Новый магазин'));
      if(!main.childNodes.length)return;
      line.append(main);container.append(line);
      if(!choices)return;
      const toggle=button('',()=>{panel.hidden=!panel.hidden;toggle.setAttribute('aria-expanded',String(!panel.hidden));});
      toggle.className='code-match-toggle';toggle.textContent='⋯';toggle.title='Действия с кодом';
      toggle.setAttribute('aria-label',toggle.title);toggle.setAttribute('aria-expanded','false');
      const panel=document.createElement('div');panel.className='code-match-actions';panel.hidden=true;
      panel.id='receiptCodeActions'+(++codeHintId);toggle.setAttribute('aria-controls',panel.id);
      if(staged||only){
        panel.append(button('Отменить',()=>decide(entry,owner,'reset')));
      }else{
        if(canTransfer){
          const target=document.createElement('span');target.className='code-match-target';
          target.textContent='→ '+row.name+(packageLabel(row)?' · '+packageLabel(row):'');
          panel.append(target,button('Перенести код',()=>decide(entry,owner,'transfer')));
        }
        if(!owner?.archived)panel.append(button('Только в чеке',()=>decide(entry,owner,'receipt')));
      }
      line.append(toggle);container.append(panel);
    }
    function renderMatches(){
      const key=JSON.stringify([targetKey(row,shop()),list,row.code_errors||[],matchRevision]);
      if(key===renderedMatches)return;
      renderedMatches=key;
      const slots=fields.querySelectorAll('.code-matches');
      list.forEach((entry,index)=>{
        const slot=slots[index];if(!slot)return;
        slot.replaceChildren();
        if(!entry.code.trim())return;
        const fixed=entry.manual_kind||entry.from_catalog;
        const owners=(matchData?.owners||matchData?.archived_owners||[]).filter(o=>o.code===entry.code&&(!fixed||o.kind===entry.kind));
        const hits=(matchData?.items||[]).filter(f=>matchingKinds(f,entry.code).some(kind=>!fixed||kind===entry.kind));
        const error=(row.code_errors||[]).find(e=>e.code===entry.code&&e.kind===entry.kind);
        for(const found of hits){
          const owner=owners.find(o=>!o.archived&&o.product_id===found.product_id&&(!o.variant_id||o.variant_id===found.variant_id)
            &&(!o.template_id||o.template_id===found.template_id));
          matchLine(slot,entry,owner,found,error);
        }
        for(const owner of owners.filter(o=>o.archived||o.other_source))matchLine(slot,entry,owner,null,error);
        if(!slot.childNodes.length){
          if(entry.receipt_only||entry.archive_only||entry.transfer||error)matchLine(slot,entry,error,null,error);
          else if(matchData?.unmatched?.includes(entry.code)&&!entry.from_catalog&&!validationError([entry],shop()))
            slot.append(badge('Новый код','matched'));
        }
      });
    }
    function updateConflicts(autoSelect=false){
      const current=row.catalog||row, previous=row.code_errors||[];
      row.code_errors=previous.filter(e=>!e.from_lookup);
      for(const entry of list){
        if(autoSelect||entry.transfer||entry.receipt_only||entry.archive_only||entry.from_catalog||(!current.product_id&&!row.name?.trim()))continue;
        const hits=(matchData?.items||[]).filter(item=>matchingKinds(item,entry.code).includes(entry.kind));
        if(!hits.length||hits.some(matchesSelection)||row.code_errors.some(e=>e.kind===entry.kind&&e.code===entry.code))continue;
        row.code_errors.push({kind:entry.kind,code:entry.code,from_lookup:true,product_name:hits[0].product_name,message:'Выберите привязку кода'});
      }
    }
    async function lookup(allowAuto, reuse=false){
      const codes=list.filter(e=>e.code.trim()).map(e=>({kind:e.manual_kind||e.from_catalog?e.kind:'unknown',code:e.code.trim()}));
      if(!codes.length)return;
      const token=++localSeq, before=signature(), store=shop();status.textContent='Ищу по кодам…';search.hidden=true;
      try{
        const body=JSON.stringify({codes,shop_name:shop()||''}), cached=catalogResults.get(row);
        const isCurrent=()=>token===localSeq&&connected()&&store===shop();
        const data=reuse&&cached?.body===body&&Date.now()-cached.time<30000?cached.data:
          await catalogRequest(()=>isCurrent()?core.requestJson('/api/v1/operations/catalog-products/lookup-codes',
            {method:'POST',headers:{...core.authHeaders(),'Content-Type':'application/json'},body}):null);
        if(!data||!isCurrent())return;
        const sameSelection=before===signature();
        catalogResults.set(row,{body,data,time:Date.now()});matchData=data;matchRevision++;
        const items=data.items||[], owners=data.owners||data.archived_owners||[];
        for(const [index,entry] of list.entries()){
          if(entry.manual_kind||entry.from_catalog||entry.receipt_only||entry.transfer)continue;
          const methods=new Set(owners.filter(o=>o.code===entry.code).map(o=>o.kind));
          if(!methods.size)for(const item of items.filter(i=>i.matched_codes.includes(entry.code)))for(const kind of item.matched_by)methods.add(kind);
          if(methods.size===1){entry.kind=[...methods][0];setCodeType(index,entry.kind);}
        }
        const autoSelect=allowAuto&&sameSelection&&data.auto_match&&items.length===1&&!conflict(row,items[0])&&!list.some(e=>e.receipt_only||e.transfer);
        for(const entry of list){
          const claims=owners.filter(o=>o.code===entry.code&&o.kind===entry.kind);
          if(claims.some(o=>o.archived||o.other_source)&&!items.some(i=>i.matched_codes.includes(entry.code)&&i.matched_by.includes(entry.kind)))entry.archive_only=true;
          else if(claims.length)delete entry.archive_only;
        }
        const previous=row.code_errors?.length;
        updateConflicts(autoSelect);refreshCodes();
        if(previous||row.code_errors.length)onCodeStatus();
        status.textContent=(data.warnings||[]).filter(w=>!list.some(e=>w.startsWith(e.code+':'))).join(' · ');
        if(autoSelect){choose(items[0],true);return;}
        lookupSite();
      }catch(error){if(token===localSeq&&connected()&&before===signature()){lookupSite();search.hidden=false;status.textContent='Не удалось проверить коды';}}
    }
    add.onclick=()=>{list.push({kind:'unknown',code:''});changed();draw();fields.lastElementChild.querySelector('input').focus();lookup(false,true);};
    search.onclick=()=>{clearTimeout(timer);lookup(false);};
    host.lookupCodes=()=>lookup(false);
    draw();webActions();if(list.some(e=>e.code)&&(auto||siteSearch||loadKnown||list.some(e=>!e.from_catalog)))timer=setTimeout(()=>{if(connected())lookup(auto,true);},350);
    else if(siteSearch&&isKorona()&&row.name?.trim())timer=setTimeout(()=>{if(connected())lookupSite();},500);
    const entity=String(row.product_id||'')+':'+String(row.template_id||'');
    if(loadKnown&&row.product_id&&row.template_id&&row.codes_loaded_entity!==entity){
      const before=signature();
      core.requestJson(`/api/v1/operations/catalog-products/${row.product_id}/identity`,{headers:core.authHeaders()}).then(data=>{
        if(!connected()||before!==signature())return;
        row.codes_loaded_entity=entity;
        const saved=data.offers?.find(offer=>Number(offer.template_id)===Number(row.template_id));
        for(const code of saved?.internal_codes||[]){if(!list.some(e=>e.code===code))list.push({kind:'internal',code,from_catalog:true});}
        draw();
        if(saved?.retailer_code&&!list.some(e=>e.code===saved.retailer_code)){
          list.push({kind:'retailer',code:saved.retailer_code,from_catalog:true});draw();
        }
      }).catch(()=>{if(connected())status.textContent='Не удалось загрузить сохранённые коды. Можно повторить, открыв детали заново.';});
    }
  }
  async function saveRequest(url, options, mode, items) {
    const stateKey=mode==='edit'?'editReceiptItems':'createReceiptItems';
    const remaining=[...(window.App.state[stateKey]||[])];
    const signatures=(items||[]).map(item=>{
      const index=remaining.findIndex(row=>row.name?.trim()===item.name&&JSON.stringify(payload(row))===JSON.stringify(item.catalog_codes||[]));
      const row=index<0?null:remaining.splice(index,1)[0];
      return {row, name:row?.name, codes:row?JSON.stringify(entries(row)):null, product:row?.product_id, variant:row?.variant_id, shop:row?.shop_name};
    });
    try {return await core.requestJson(url,options);}
    catch(error){
      const detail=error.detail, saved=signatures[detail?.item_index];
      if(detail?.type==='receipt_code_conflict'&&saved?.row){
        const row=saved.row;
        const current=(window.App.state[stateKey]||[]).includes(row)&&row.name===saved.name&&JSON.stringify(entries(row))===saved.codes&&row.product_id===saved.product&&row.variant_id===saved.variant&&row.shop_name===saved.shop;
        if(current){
          markRejected(row,detail);
          window.App.getRuntimeModule('operation-modal').renderReceiptItems(mode);
          const host=document.querySelector(`#${mode}Modal [data-receipt-item-id="${row.draft_id}"] .receipt-codes-host`);
          host?.scrollIntoView({block:'center',behavior:'smooth'});
          host?.querySelector('input[aria-invalid="true"]')?.focus({preventScroll:true});
          host?.lookupCodes?.();
          error.message=`Позиция ${detail.item_index+1} «${detail.item_name}»: ${detail.message}. Проверьте выделенный код.`;
        }
      }
      throw error;
    }
  }
  window.App.receiptCodes={validBarcode,entries,payload,receiptPayload,transferFields,restoreTransfers,packageLabel,savedEntries,validationError,mount,apply,conflict,saveRequest,markRejected};
})();

(() => {
  // Conservative extraction: never repair digits, infer packaging or merge repeated rows.
  const money = value => /^\d{1,7}[.,]\d{2}$/.test(String(value).trim()) ? Math.round(Number(String(value).replace(',', '.')) * 100) : null;
  const subtotal = (price, quantity) => Number((BigInt(price) * BigInt(Math.round(quantity * 1000)) + 500n) / 1000n);
  const validQuantity = q => Number.isFinite(q) && q > 0 && q <= 100000 && Math.abs(q * 1000 - Math.round(q * 1000)) <= 1e-6;
  function rowSubtotal(row) {
    if (!Number.isSafeInteger(row.price) || row.price <= 0 || row.price > 999999999 || !validQuantity(row.quantity)) return null;
    return subtotal(row.price, row.quantity);
  }
  function receiptTotals(rows) {
    let gross = 0, discount = 0, paid = 0;
    for (const row of rows) {
      const printed = Number.isSafeInteger(row.printed_total) && row.printed_total > 0 ? row.printed_total : null;
      const before = rowSubtotal(row) ?? printed;
      gross = gross !== null && before !== null ? gross + before : null;
      discount = discount !== null && Number.isSafeInteger(row.discount) && row.discount >= 0 ? discount + row.discount : null;
      paid = paid !== null && Number.isSafeInteger(row.total) && row.total > 0 ? paid + row.total : null;
    }
    return {gross, discount, paid};
  }
  // All amounts here and in the scanner draft are integer minor units.
  // The printed total already includes all discounts, but no payment methods.
  function payment(values = {}, goods) {
    const discount = (values.promo || 0) + (values.coupon || 0) + (values.loyalty_points || 0);
    const certificate = values.certificate || 0;
    const total = goods == null ? null : goods - discount;
    const own = total == null ? null : total - certificate;
    let error = '';
    if (Object.values(values).some(v => !Number.isSafeInteger(v) || v < 0)) error = 'Проверьте сумму скидки или сертификата';
    else if (discount && total != null && total <= 0) error = 'Скидки должны быть меньше стоимости товаров';
    else if (certificate && own != null && own < 0) error = 'Сертификат превышает итог чека';
    return {discount, certificate, total, own, error};
  }
  // Only offer a remainder when both printed totals independently confirm the same line.
  function missingLineDiscount(draft) {
    if (!Number.isSafeInteger(draft.printed_discount) || !Number.isSafeInteger(draft.total)) return null;
    const {discount} = payment(draft.receipt_adjustments);
    let index = -1, remaining = draft.printed_discount - discount, paid = 0;
    for (const [i, row] of draft.rows.entries()) {
      const gross = rowSubtotal(row);
      if (gross === null) return null;
      if (row.discount == null && row.discount_type && index === -1) {
        if (row.printed_total != null && row.printed_total !== gross) return null;
        index = i;
        paid += gross;
      } else {
        if (!Number.isSafeInteger(row.discount) || row.discount < 0 || !(row.total > 0) ||
            gross - row.discount !== row.total) return null;
        paid += row.total;
        remaining -= row.discount;
      }
    }
    if (index < 0 || remaining < 0 || paid - remaining - discount !== draft.total) return null;
    const target = draft.rows[index];
    const linePaid = rowSubtotal(target) - remaining;
    if (linePaid <= 0 || (target.total != null && target.total !== linePaid)) return null;
    return {index, amount: remaining};
  }
  const amountAtEnd = line => money(line.match(/(?:^|[^\d.,])(\d{1,7}[.,]\d{2})\s*$/)?.[1] || '');
  const fiscalLetters = {a: 'а', c: 'с', k: 'к', o: 'о', t: 'т'};
  const cleanName = line => line.replace(/(?:артикул|арт\.|код товара)\s*[:№]?\s*[a-zа-я0-9_-]+/gi, '').replace(/^\d{4,14}\s+(?=[а-яa-z])/i, '').replace(/(?:^|\s)\d{8,14}(?=\s|$)/g, ' ').replace(/\s+/g, ' ').trim();
  function extractCodes(source) {
    const found=new Map();
    for(const line of source.split('\n')){
      for(const match of line.matchAll(/(?<![\d.,])\d{8,14}(?![\d.,])/g))found.set(match[0],{kind:'unknown',code:match[0]});
      const prefix=line.match(/^\s*(\d{4,7})\s+(?=[а-яa-z])/i)||line.match(/^\s*(\d{4,7})\s+(?=\d+[.,]\d{2}\s*[xх×*])/i);
      if(prefix)found.set(prefix[1],{kind:'unknown',code:prefix[1]});
      const labelled=line.match(/(?:артикул|арт\.|код товара)\s*[:№]?\s*([a-zа-я0-9_-]+)/i);
      if(labelled)found.set(labelled[1],{kind:'retailer',code:labelled[1],manual_kind:true});
    }
    return [...found.values()].slice(0,10);
  }
  function validDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const d = new Date(`${value}T12:00:00Z`);
    return !isNaN(d) && d.toISOString().slice(0, 10) === value;
  }
  function parse(text) {
    const lines = String(text).slice(0, 80000).split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    const unsupported = /возврат|сторно/i.test(text);
    const rows = [], dates = new Set(), totals = new Set(), warnings = [];
    const printedDiscounts = new Set(), printedReceiptTotals = new Set(), cardTotals = new Set();
    const certificates = [], bankFallback = new Set();
    let paymentSection = false;
    let names = [], ended = false, pendingDiscount = false, pendingDiscountType = 'promo', pendingDiscountBase = 0, shop = '';
    for (let i = 0; i < lines.length; i++) {
      const rawLine = lines[i];
      const line = rawLine.replace(/^[|*+¥\s]+/, '').replace(/[|\s]+$/, '');
      // Camera watermark and promotion dates are not purchase timestamps.
      if (!/redmi|note\s*\d|дата (начала|окончания)|действия|акци/i.test(line)) {
        const stamp = line.match(/\b(\d{2})[.,-](\d{2})[.,-](20\d{2})\s+(\d{2}[:;]\d{2}[:;]\d{2})/);
        const shortStamp = /^дата\s+(\d{2})[.,-](\d{2})[.,-](\d{2})\s+время\s+(\d{2}[:;]\d{2}[:;]\d{2})/i.exec(line);
        if(shortStamp){const date=`20${shortStamp[3]}-${shortStamp[2]}-${shortStamp[1]}`;if(validDate(date))dates.add(date);}
        if (stamp) { const date = `${stamp[3]}-${stamp[2]}-${stamp[1]}`; if (validDate(date)) dates.add(date); }
      }
      if (!ended && !rows.length) {
        const merchant = /гринрозница/i.test(line) ? 'Green' : /евроторг/i.test(line) ? 'Евроопт' : /соседи|либрет[ие]к/i.test(line) ? 'Соседи' : '';
        if (merchant) shop = merchant;
        else if (!shop && /(?:ООО|ОАО|000\s*["«]|ЧТУП|магазин|аптека|общество с)/i.test(line)) shop = line;
      }
      // OCR mixes Latin and Cyrillic letters in footer labels. Leave monetary digits untouched.
      const fiscalLine = line.replace(/[ackot]/gi, letter => fiscalLetters[letter.toLowerCase()]);
      const receiptTotal = /^итого\s*[:.]?\s*(\d{1,7}[.,]\d{2})?$/i.exec(fiscalLine);
      const cardTotal = /^[бb][аa][нh][кk][.\s]*[кk][аa][рp][тt][аa]\s*[:.]?\s*(\d{1,7}[.,]\d{2})?$/i.exec(line);
      if (receiptTotal || cardTotal) paymentSection = true;
      if (/^(кассир|уи(?:\s|$)|фн(?:\s|$)|спасибо|дата(?:\s|$)|\d{2}[.-]\d{2}[.-]\d{4}\s)/i.test(line)) paymentSection = false;
      if (paymentSection) {
        // Green truncates the label to “Подарочный сертифика”. Do not
        // recognize a gift card sold as merchandise or a coupon below the footer.
        const cert = /^(?:оплата\s+)?(?:подарочн[а-я.]*\s+)?сертиф(?:ик(?:а(?:т(?:ом)?)?)?)?\.?(?=$|[\s:=])/i.exec(line);
        if (cert) {
          const raw = line.slice(cert[0].length).replace(/^[\s:=]+/, '');
          certificates.push(money(raw || (lines[i + 1] || '').replace(/^\|+|[|\s]+$/g, '')));
          continue;
        }
        if (!cardTotal && /^(?:[нh][кk]\s+)?[кk][аa][рp][тt][аa]\s+\d+[.,]\d{2}$/i.test(line)) {
          cardTotals.add(amountAtEnd(line));
        }
      }
      if (receiptTotal || cardTotal) {
        const value = money((receiptTotal || cardTotal)[1] || lines[i + 1] || '');
        if (value !== null) (receiptTotal ? printedReceiptTotals : cardTotals).add(value);
        ended = true;
      }
      const discountFooter = /^итого\s*[.:]?\s*скид(?:ка|ки|ок)(?=$|[\s.:=−–—-])\s*[:.=]?\s*(.*)$/i.exec(fiscalLine);
      if (discountFooter) {
        const amount = /^[-−–—]?$/.test(discountFooter[1]) ? lines[i + 1] || '' : discountFooter[1];
        const digits = /^[-−–—]?\s*(\d{1,7}\s*[.,]\s*\d{2})$/.exec(amount)?.[1];
        printedDiscounts.add(digits ? money(digits.replace(/\s/g, '')) : null);
        ended = true;
        continue;
      }
      if (/итого[.,:]?\s*к[.,:]?\s*[оo][а-яa-z]{4,7}|(?:^|\s)к\s+[оo]плате(?:\s|$)/i.test(fiscalLine)) {
        paymentSection = true;
        ended = true;
        const value=amountAtEnd(line);
        if(value!==null)totals.add(value);
        else {
          // Only an adjacent amount, optionally separated by the bank-card label.
          const next=lines[i+1]||'',after=lines[i+2]||'';
          if(/^\d+[.,]\d{2}$/.test(next))totals.add(money(next));
          else if(/^[бb][аa][нh][кk][.\s]*[кk][аa][рp][тt][аa](?:\s|$)/i.test(next)){
            const bank=amountAtEnd(next);if(bank!==null)bankFallback.add(bank);
            if(/^\d+[.,]\d{2}$/.test(after))bankFallback.add(money(after));
          }
        }
      }
      if (/^(итого|банк|кассир|оплата|фишки|номер карты)/i.test(line)) { ended = true; names = []; }
      if (ended) continue;
      if (pendingDiscount && !/^[-−]?\s*\d+[.,]\d{2}$/.test(line) && !/скидк|оплата бонус/i.test(line)) pendingDiscount = false;
      if (/скидк|оплата бонус/i.test(line) || pendingDiscount) {
        if (/скидк|оплата бонус/i.test(line)) pendingDiscountType = /бонус|балл/i.test(line) ? 'loyalty_points' : 'promo';
        const discount = amountAtEnd(line.replace(/[-−]\s*(\d)/g, '$1'));
        // A failed product line must not donate its discount to the previous item.
        if (names.length && /[а-яa-z]/i.test(names.join(' '))) {
          if(rows.length>=151){names=[];continue;}
          rows.push({name: names.map(cleanName).join(' '), price:null, quantity:null, printed_total:null, total:null, discount:0, discount_type:null, source:names.join('\n'), issue:'Проверьте нераспознанную строку'});
          names=[];
        }
        if (rows.length && discount !== null) {
          const row = rows[rows.length - 1];
          row.discount = (row.discount ?? pendingDiscountBase) + discount; row.discount_type = pendingDiscountType;
          row.total = row.printed_total === null ? null : row.printed_total - row.discount; row.source += '\n' + line;
          pendingDiscount = false; pendingDiscountBase = 0;
        } else {
          pendingDiscount = /скидк|оплата бонус/i.test(line);
          if(pendingDiscount && rows.length){
            const row=rows[rows.length-1];
            pendingDiscountBase=row.discount ?? pendingDiscountBase;
            row.discount=null;row.total=null;row.discount_type=pendingDiscountType;row.source+='\n'+line;
          }
        }
        if (/скидк|оплата бонус/i.test(line) || pendingDiscount || /^[-−]?\s*\d+[.,]\d{2}$/.test(line)) continue;
      }
      const normalized = line
        .replace(/^(\d{8,14})\s+[‚_]\s*(?=\d+[.,]\d{2}\s)/, '$1 ')
        .replace(/(\d[.,]\d{2})\s+_\s*(?=[хx×*]\s*\d)/i, '$1 ')
        .replace(/^(\d{8,14}\s+)(\d+[.,]\d{2})\s+%\s*(1[.,]000)\s+\2$/, '$1$2 x$3 $2')
        .replace(/(\d)\s*([.,‚])\s*(?=\d)/g, '$1$2').replace(/‚/g, ',');
      let match = normalized.match(/(?<![\d.,а-яa-z])(\d{1,7}[.,]\d{2})\s*[xхХX×*]\s*(\d{1,7}(?:[.,]\d{1,3})?)\s+(\d{1,7}[.,]\d{2})\s*$/i);
      // The currency suffix makes the pharmacy quantity × unit-price order explicit.
      const reverse=normalized.match(/(?<![\d.,а-яa-z])(\d{1,7}(?:[.,]\d{1,3})?)\s*[xхХX×*]\s*(\d{1,7}[.,]\d{2})\s*BYN\s+(\d{1,7}[.,]\d{2})\s*$/i);
      if(!match&&reverse)match=Object.assign([reverse[0],reverse[2],reverse[1],reverse[3]],{index:reverse.index});
      if (match) {
        if (rows.length >= 151) continue;
        if (/[-−]\s*$/.test(normalized.slice(0, match.index))) {warnings.push('Отрицательные позиции требуют ручного ввода');continue;}
        const prefix = cleanName(normalized.slice(0, match.index)).replace(/^\d{5,14}$/, '');
        const name = [...names.map(cleanName), prefix].filter(Boolean).join(' ').trim();
        const price = money(match[1]), quantity = Number(match[2].replace(',', '.')), total = money(match[3]);
        const calculated = subtotal(price, quantity);
        rows.push({name, price, quantity, printed_quantity: quantity, printed_total: total, total, discount: 0, discount_type: null,
          source: [...names, line].join('\n'), issue: calculated !== total ? 'Цена × количество не совпадает с суммой строки' : ''});
        names = []; pendingDiscount = false;
      } else if (names.length && ((/(?:^|\s)[\dЗОOIl|]+[.,][\dОOIl|]{2}\s*[xхХX×*]\s*[\d!|]/i.test(normalized) && /\d[.,]\d/.test(normalized)) || (/^\d{8,14}\s/.test(normalized) && amountAtEnd(normalized)!==null && (normalized.match(/[а-яa-z]/gi)||[]).length<=4))) {
        // Keep uncertain money rows visible, with unknown fields empty. Never
        // turn OCR lookalikes (!/I/O) into digits or infer price from the total.
        if(rows.length<151)rows.push({name:names.map(cleanName).join(' '),price:null,quantity:null,printed_total:amountAtEnd(normalized),total:amountAtEnd(normalized),discount:0,discount_type:null,source:[...names,rawLine].join('\n'),issue:'Проверьте нераспознанную строку'});
        names=[];pendingDiscount=false;
      } else if (/^\d{5,14}$/.test(line) && names.length) names.push(line);
      else if (/^[\d\s.,*xх−-]+$/.test(line)) continue;
      else if (/упн|скко|платеж|документ|^[№N]\s*[дd][оo][кk]|^кол.?во|^цена|^г\.\s*минск|^чек:|^касса/i.test(line)) names = [];
      else if (/[а-яa-z]/i.test(line)) names = [...names, rawLine.replace(/\s+цена\s+кол.?во\s+итого\s*$/i,'')].slice(-4);
    }
    const printedDiscount = printedDiscounts.size === 1 ? [...printedDiscounts][0] : null;
    const certificate = certificates.length === 1 && certificates[0] > 0 ? certificates[0] : 0;
    if (!certificates.length) for (const candidate of bankFallback) totals.add(candidate);
    if (!totals.size && printedReceiptTotals.size === 1) {
      const [printed] = printedReceiptTotals;
      const sums = receiptTotals(rows);
      const agreesWithLines = rows.length > 0 && sums.paid === printed && printedDiscount != null && sums.discount === printedDiscount;
      const confirmed = certificate
        ? (cardTotals.size === 1 && cardTotals.has(printed - certificate)) || (!cardTotals.size && sums.paid === printed)
        : !certificates.length && ((cardTotals.size === 1 && cardTotals.has(printed)) || (!cardTotals.size && agreesWithLines));
      if (confirmed) totals.add(printed);
    }
    const reviewPayment = certificates.length && (!certificate || totals.size !== 1 || cardTotals.size > 1 ||
      (cardTotals.size === 1 && !cardTotals.has([...totals][0] - certificate)));
    if (reviewPayment) warnings.push('Сверьте оплату сертификатом');
    for(const row of rows) row.code_entries=extractCodes(row.source);
    if (dates.size !== 1) warnings.push('Проверьте дату покупки по чеку');
    if (totals.size !== 1) warnings.push('Проверьте итог к оплате');
    if (!rows.length) warnings.push('Строки не распознаны — исправьте текст или добавьте вручную');
    if (rows.some(r => r.issue)) warnings.push('Есть строки с несовпадением цены и количества');
    return {unsupported: unsupported || warnings.includes('Отрицательные позиции требуют ручного ввода'), date: dates.size === 1 ? [...dates][0] : '', shop, total: totals.size === 1 ? [...totals][0] : null, rows, warnings,
      ...(certificate ? {receipt_adjustments: {certificate}} : {}),
      ...(reviewPayment ? {review_payment: true} : {}),
      ...(printedDiscounts.size ? {printed_discount: printedDiscount} : {})};
  }
  // Recalculate only after a user edits a number. Printed OCR values stay intact on load.
  function recalculateRow(row, field, previousQuantity=null) {
    const changed=[];
    // An amount entered for a weighed portion stays with that portion when its weight is corrected.
    const measured = row.sale_unit ? ['kg','g','l','ml'].includes(row.sale_unit) :
      (validQuantity(row.printed_quantity) && !Number.isInteger(row.printed_quantity)) ||
      (row.printed_total != null && [previousQuantity, row.quantity].some(q => validQuantity(q) && !Number.isInteger(q)));
    if (['price','discount','total'].includes(field) || (field === 'quantity' && measured)) delete row.discount_basis;
    if(field==='quantity'&&!measured&&Number.isSafeInteger(row.discount)&&row.discount>=0){
      if(!row.discount_basis&&Number.isFinite(previousQuantity)&&previousQuantity>0&&previousQuantity<=100000){
        row.discount_basis={quantity:Math.round(previousQuantity*1000),amount:row.discount};
      }
      const basis=row.discount_basis;
      if(validQuantity(row.quantity)&&basis&&Number.isSafeInteger(basis.quantity)&&basis.quantity>0&&Number.isSafeInteger(basis.amount)&&basis.amount>=0){
        const denominator=BigInt(basis.quantity);
        row.discount=Number((BigInt(basis.amount)*BigInt(Math.round(row.quantity*1000))*2n+denominator)/(2n*denominator));
        changed.push('discount');
      }
    }
    const gross=rowSubtotal(row);
    if(['price','quantity','discount'].includes(field)){
      row.total=gross!==null&&Number.isSafeInteger(row.discount)&&row.discount>=0 ? gross-row.discount : null;
      return [...changed,'total'];
    }
    if(field==='total'&&gross!==null&&Number.isSafeInteger(row.total)&&row.total>=0&&row.total<=gross){
      row.discount=gross-row.total;
      return ['discount'];
    }
    return [];
  }
  function validationIssues(draft, totals = receiptTotals(draft.rows)) {
    const errors = [];
    const add=(message,rowIndex=null)=>errors.push({message,rowIndex});
    if (draft.unsupported) add('Возврат или отрицательная позиция: используйте ручной ввод операции');
    if (!validDate(draft.date)) add('Укажите дату покупки');
    if (!draft.shop.trim() || draft.shop.length > 160) add('Укажите магазин');
    if (!Number.isInteger(draft.total) || draft.total <= 0) add('Укажите итог чека');
    if (!draft.rows.length || draft.rows.length > 150) add('В чеке должно быть от 1 до 150 позиций');
    let sum = 0;
    draft.rows.forEach((r, i) => {
      const fields = [];
      if (!r.name.trim() || r.name.length > 160) fields.push('name');
      if (!Number.isInteger(r.price) || r.price <= 0) fields.push('price');
      if (!validQuantity(r.quantity)) fields.push('quantity');
      if (!Number.isInteger(r.discount) || r.discount < 0) fields.push('discount');
      if (!Number.isInteger(r.total) || r.total <= 0) fields.push('total');
      if (fields.length) errors.push({message: `Проверьте поля позиции ${i + 1}`, rowIndex: i, fields});
      else if (subtotal(r.price, r.quantity) - r.discount !== r.total) add(`Проверьте цену, количество и скидку позиции ${i + 1}`, i);
      sum += r.total || 0;
    });
    const paymentInfo = payment(draft.receipt_adjustments, sum);
    if (draft.review_payment) add('Сверьте оплату сертификатом');
    if (paymentInfo.error) add(paymentInfo.error);
    if (paymentInfo.total !== draft.total) {
      const label = paymentInfo.discount ? 'После скидок' : 'Сумма позиций';
      add(`${label} ${(paymentInfo.total / 100).toFixed(2)} не совпадает с итогом чека`);
    }
    if (draft.rows.length && Number.isSafeInteger(draft.printed_discount) && totals.discount !== null && draft.printed_discount !== totals.discount + paymentInfo.discount) {
      errors.push({message: 'Сумма скидок по позициям расходится со строкой «Итого скидка»', rowIndex: null, field: 'printed_discount'});
    }
    return errors;
  }
  function validate(draft) { return validationIssues(draft).map(issue=>issue.message); }
  // Group only compatible rows and retain independent originals for reversal.
  function mergeDuplicates(rows, validBarcode) {
    if(rows.length>150)return rows;
    const groups=new Map(),result=[];
    const gcd=(a,b)=>b?gcd(b,a%b):a;
    function key(row){
      const quantity=Math.round(row.quantity*1000);
      if(row.issue||!row.name?.trim()||!Number.isSafeInteger(row.price)||row.price<=0||!Number.isSafeInteger(quantity)||quantity<=0||quantity>100000000||Math.abs(row.quantity*1000-quantity)>1e-6||!Number.isSafeInteger(row.discount)||row.discount<0||!Number.isSafeInteger(row.total)||row.total<=0||subtotal(row.price,row.quantity)-row.discount!==row.total)return null;
      const codes=(row.code_entries||[]).filter(e=>e.code?.trim());
      const barcodes=codes.filter(e=>e.kind!=='retailer'&&validBarcode(e.code.trim())).map(e=>e.code.trim().padStart(14,'0'));
      if(new Set(barcodes).size!==1)return null;
      // In-store variable-weight/price codes are not stable product identifiers.
      if(/^02\d{12}$/.test(barcodes[0]))return null;
      const divisor=gcd(row.discount,quantity);
      const identifiers=codes.map(e=>[e.kind!=='retailer'&&validBarcode(e.code.trim())?'barcode':e.kind,e.kind!=='retailer'&&validBarcode(e.code.trim())?e.code.trim().padStart(14,'0'):e.code.trim()]).sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
      return JSON.stringify([barcodes[0],identifiers,row.price,row.discount/divisor,quantity/divisor,row.discount?row.discount_type||'promo':null,
        row.sale_unit||null,row.package_quantity||null,row.package_unit||null,row.variant_id||null,row.catalog||null,row.category_id||null,Boolean(row.category_touched),Boolean(row.measurement_touched)]);
    }
    for(const row of rows){
      const id=key(row),previous=id&&groups.get(id);
      const quantity=previous?Math.round((previous.quantity+row.quantity)*1000)/1000:0;
      if(previous&&quantity<=100000&&subtotal(row.price,quantity)-previous.discount-row.discount===previous.total+row.total){
        previous.merged_rows ||= [structuredClone(previous)];
        previous.merged_rows.push(...structuredClone(row.merged_rows||[row]));
        previous.quantity=quantity;previous.total+=row.total;previous.discount+=row.discount;
        previous.printed_total=previous.total+previous.discount;
        previous.source=[previous.source,row.source].filter(Boolean).join('\n');
      }else{
        const copy=structuredClone(row);result.push(copy);if(id)groups.set(id,copy);
      }
    }
    return result;
  }
  function mergedMoneyChanged(row){
    const originals=row.merged_rows;
    if(!originals?.length)return false;
    return row.price!==originals[0].price || Math.round(row.quantity*1000)!==originals.reduce((n,r)=>n+Math.round(r.quantity*1000),0)
      || row.discount!==originals.reduce((n,r)=>n+r.discount,0) || row.total!==originals.reduce((n,r)=>n+r.total,0)
      || (row.discount>0&&(row.discount_type||'promo')!==(originals[0].discount_type||'promo'));
  }
  function splitMergedRow(row){
    if(!row.merged_rows?.length)return [structuredClone(row)];
    // Keep catalog/category/code edits on every restored line. Money comes from the photo.
    const shared=['catalog','catalog_new','product_id','product_name','template_id','source_id','brand_id','category_id','category_touched',
      'sale_unit','package_quantity','package_unit','measurement_touched','measurement_user_edited','catalog_size_from_name','catalog_measurement_touched','catalog_edit_variant_id','variant_id','variant_snapshot',
      'code_entries','code_match_label','code_auto_attempted'];
    return row.merged_rows.map(original=>{
      const restored=structuredClone(original);
      for(const key of shared){if(key in row)restored[key]=structuredClone(row[key]);else delete restored[key];}
      if(row.name!==row.merged_rows[0].name)restored.name=row.name;
      delete restored.merged_rows;
      return restored;
    });
  }
  function catalogMeasurement(item) {
    const result=Object.fromEntries(['sale_unit','package_quantity','package_unit'].map(key=>[key,item[key]??null]));
    // Only a deliberately selected catalog item may supply a named package size.
    // Weighted goods, multipacks and ambiguous names must remain explicit choices.
    if(!['piece','pack'].includes(result.sale_unit)||result.package_quantity!=null||result.package_unit!=null)return result;
    const name=String(item.variant_snapshot?.name||item.name||item.product_name||'');
    if(/\d\s*[xх×*]\s*\d/iu.test(name))return result;
    const sizes=[...name.matchAll(/(?<![\p{L}\d.,])(\d+(?:[.,]\d+)?)\s*(кг|мл|шт\.?|г|л)(?!\p{L})/giu)];
    if(sizes.length!==1)return result;
    const quantity=Number(sizes[0][1].replace(',','.'));
    if(!(quantity>0&&quantity<1e8)||Math.abs(quantity*1000-Math.round(quantity*1000))>1e-6)return result;
    return {...result,package_quantity:quantity,package_unit:({кг:'kg',г:'g',мл:'ml',л:'l',шт:'piece'})[sizes[0][2].toLowerCase().replace('.','')],catalog_size_from_name:true};
  }
  window.App.receiptScanParser = {parse, validate, validationIssues, payment, money, subtotal, rowSubtotal, receiptTotals, missingLineDiscount, recalculateRow, mergeDuplicates, mergedMoneyChanged, splitMergedRow, catalogMeasurement};
})();

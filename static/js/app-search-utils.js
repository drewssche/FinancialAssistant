(() => {
  // Contract shared with app/core/search.py; never use for stored identities.
  const enKeys = "`qwertyuiop[]asdfghjkl;'zxcvbnm,.";
  const ruKeys = "ёйцукенгшщзхъфывапролджэячсмитьбю";
  const normalize = (value) => String(value ?? "").toLowerCase().replaceAll("ё", "е").trim().replace(/\s+/gu, " ");
  const translate = (value, from, to) => Array.from(value, (char) => from.includes(char) ? to[from.indexOf(char)] : char).join("");

  function variants(query) {
    const raw = String(query ?? "").toLowerCase();
    const result = [normalize(raw)];
    if (/[a-z]/u.test(raw)) result.push(normalize(translate(raw, enKeys + '~{}:"<>', ruKeys + "ёхъжэбю")));
    if (/[а-яё]/u.test(raw)) result.push(normalize(translate(raw, ruKeys, enKeys)));
    return [...new Set(result)];
  }

  function rank(value, query) {
    const text = normalize(value);
    const options = variants(query);
    const index = options.findIndex((option) => text.includes(option));
    return index < 0 ? options.length : index;
  }

  function matches(value, query) {
    return rank(value, query) < variants(query).length;
  }

  function compare(query, left, right) {
    const score = (values) => Math.min(...[].concat(values).map((value) => rank(value, query)));
    return score(left) - score(right);
  }

  function prioritize(items, query, values = (item) => item.name) {
    return [...items].sort((a, b) => compare(query, values(a), values(b)));
  }

  function highlightRanges(value, query) {
    if (!normalize(query)) return [];
    const escape = (char) => char.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const pattern = variants(query).map((variant) => Array.from(variant, (char) => (
      char === "е" ? "[её]" : char === " " ? "\\s+" : escape(char)
    )).join("")).join("|");
    return Array.from(String(value ?? "").matchAll(new RegExp(pattern, "giu")), (match) => [match.index, match.index + match[0].length]);
  }

  function codeRank(code, query, barcode = false) {
    const value = normalize(code);
    const needle = normalize(query);
    if (!value || !needle) return 2;
    if (value === needle) return 0;
    const gtin = /^(?:[0-9]{8}|[0-9]{12,14})$/;
    if (barcode && gtin.test(value) && gtin.test(needle) && value.padStart(14, "0") === needle.padStart(14, "0")) return 0;
    return matches(value, needle) ? 1 : 2;
  }

  function offerMatchesCode(offer, query) {
    return (offer.store_codes || []).some(code => codeRank(code, query) < 2)
      || (offer.barcodes || []).some(code => codeRank(code, query, true) < 2);
  }

  function matchingReceiptProduct(row, query) {
    if (!query) return "";
    const name = [row.product_name, row.name].find(name => name && matches(name, query));
    if (name) return name;
    const printed = (row.receipt_codes || []).some(entry => codeRank(entry.code, query, entry.kind === "barcode") < 2);
    const variant = (row.variant_snapshot?.codes || []).some(code => codeRank(code, query, true) < 2);
    return printed || variant || normalize(row.matched_code_query) === normalize(query) ? row.product_name || row.name || "" : "";
  }

  window.App.search = { normalize, variants, rank, matches, compare, prioritize, highlightRanges, codeRank, offerMatchesCode, matchingReceiptProduct };
})();

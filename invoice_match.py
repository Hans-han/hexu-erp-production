"""Local suggestions only. No approval, stock writes or external calls."""
from collections import Counter, defaultdict
from decimal import Decimal
from heapq import nlargest
import re
import unicodedata

import compact_products


def catalog():
    """Use the same immutable owner/SKU identity as the compact product library."""
    state, items, _ = compact_products._stock()
    products = [dict(owner=p['owner'], sku=p['sku'], name=p['name'],
                     code=p['code'], spec=p['spec'], barcode=p['barcode'])
                for p in items.values() if not p['conflict'] and p['name'].strip()
                and p['owner'].strip() and re.fullmatch(r'JKY:\d+:\d+', p['sku'])]
    if state != 'ready' or not products:
        raise ValueError('没有可核对的吉客云库存商品，请先核实本地快照及货主、规格冲突')
    return sorted(products, key=lambda p: (p['owner'], p['sku']))


def _text(value):
    return unicodedata.normalize('NFKC', value or '').strip().casefold()


def _name(value):
    # Printed invoices can include a category prefix, e.g. *化妆品*精华乳.
    s = re.sub(r'^\*[^*]{1,32}\*', '', _text(value))
    for a,b in (('毫升','ml'), ('千克','kg'), ('公斤','kg'), ('毫克','mg'), ('升','l'), ('克','g')):
        s = s.replace(a,b)
    return re.sub(r'[\W_]+', '', s)


_AMOUNT = r'(\d+(?:\.\d+)?)\s*'
_UNIT = r'(毫升|毫克|千克|公斤|升|克|kg|mg|ml|g|l)'
_NUMBER = re.compile(_AMOUNT + r'(?:' + _UNIT + r'|(%?))')
_PACK_COUNT = r'(\d+)(?![\d.])'
_TIMES = r'\s*[×x*]\s*'
_PACK_AFTER = re.compile(_AMOUNT + _UNIT + _TIMES + _PACK_COUNT)
_PACK_BEFORE = re.compile(r'(?<![\da-z.])' + _PACK_COUNT + _TIMES + _AMOUNT + _UNIT)


def _measure(n, unit):
    value = Decimal(n)
    unit = {'毫升':'ml','千克':'kg','公斤':'kg','升':'l','克':'g','毫克':'mg'}.get(unit,unit)
    if unit in ('l','kg'):
        return value * 1000, 'ml' if unit == 'l' else 'g'
    if unit == 'mg':
        return value / 1000, 'g'
    return value, unit


def _numbers(value):
    # A multiplier belongs to its dose (30ml×2 and 60ml are not interchangeable).
    # Keep the dose itself for abbreviated names; never infer packs from invoice
    # quantities, SKU digits, or receipt counts.
    s = _text(value)
    numbers = {_measure(n, unit or percent) for n, unit, percent in _NUMBER.findall(s)}
    if not any(mark in s for mark in ('×','x','*')):
        return numbers
    for n, unit, count in _PACK_AFTER.findall(s):
        dose, normalized = _measure(n, unit)
        numbers.add((dose, normalized + '×' + str(int(count))))
    for count, n, unit in _PACK_BEFORE.findall(s):
        dose, normalized = _measure(n, unit)
        numbers.add((dose, normalized + '×' + str(int(count))))
    return numbers


def _grams(s):
    return {s[i:i+2] for i in range(len(s)-1)}


def _similarity(a, chars, grams, b):
    if not a or not b:
        return 0
    if a == b:
        return 100
    other = set(b)
    single = 2*len(chars & other)/(len(chars)+len(other))
    pairs = _grams(b)
    double = 2*len(grams & pairs)/max(1,len(grams)+len(pairs))
    similarity = .45*single + .55*double
    if min(len(a),len(b)) >= 2 and (a in b or b in a):
        similarity = max(similarity, .58+.37*min(len(a),len(b))/max(len(a),len(b)))
    return round(100*similarity)


def rank(rows, products, rerank=None):
    """Return per-row suggestions, never decisions.

    Optional rerank(row, candidates) may only permute zero-based positions.
    The local scores, warnings, product identities and original data survive
    malformed model output or an unavailable model. No provider is configured.
    """
    by_code, by_name, by_gram = (defaultdict(list) for _ in range(3))
    short_chars = defaultdict(list)
    prepared = []
    for i,p in enumerate(products):
        sku = _text(p['sku'])
        aliases = {sku, _text(p.get('code')), _text(p.get('barcode'))}
        if sku.startswith('jky:'):
            aliases.add(sku.split(':')[-1])
        for alias in aliases - {''}:
            by_code[alias].append(i)
        name = _name(p['name'])
        full = name + _name(p.get('spec'))
        by_name[name].append(i)
        if len(name) <= 6:
            for c in set(name):
                short_chars[c].append(i)
        for pair in _grams(full):
            by_gram[pair].append(i)
        prepared.append((name, full, _text(p['owner']), _numbers(p['name']+' '+p.get('spec',''))))

    def suggest(row):
        name, code, owner = _name(row.get('name')), _text(row.get('sku')), _text(row.get('owner'))
        chars, grams, nums = set(name), _grams(name), _numbers(row.get('name')+' '+row.get('spec',''))
        def allowed(i):
            return not owner or prepared[i][2] == owner or (
                products[i]['sku'].startswith('JKY:') and products[i]['sku'].split(':')[1] == owner)
        codes = {i for i in by_code.get(code,()) if allowed(i)}
        names = [i for i in by_name.get(name,()) if name and allowed(i)]
        # Rare pairs retrieve distinctive brands/models before generic categories.
        votes = Counter()
        for pair in sorted(grams,key=lambda g:(len(by_gram.get(g,())),g))[:20]:
            indexes = by_gram.get(pair,())
            for i in indexes:
                if allowed(i):
                    votes[i] += 1/(1+len(indexes))**.5
        # Short Chinese names may have no common bigram after a single substitution.
        near = set()
        if 3 <= len(name) <= 6 and not names:
            counts = Counter(i for c in sorted(chars) for i in short_chars.get(c,()) if allowed(i))
            near = {i for i,n in counts.most_common(30) if n >= max(2,len(name)-1)}
        pool = codes | set(names[:50]) | {i for i,_ in votes.most_common(60)} | near
        ranked = []
        for i in sorted(pool):
            p = products[i]
            base, full, _, specs = prepared[i]
            raw = max(_similarity(name,chars,grams,b) for b in (base,full))
            if i in near and len(base) == len(name) and sum(x!=y for x,y in zip(base,name)) == 1:
                raw = max(raw, round(100*(len(name)-1)/len(name)))
            if i not in codes and raw < 40:
                continue
            reasons = []
            score = raw
            if i in codes:
                reasons.append('SKU 命中' if len(codes)==1 else 'SKU 对应多个商品')
                score = 80 + raw//5
                if name and raw < 40:
                    reasons.append('品名差异大')
                    score = min(score,65)
            elif code:
                reasons.append('SKU 不一致')
                score = min(score,70)
            if raw == 100:
                reasons.append('品名一致' if name == base else '品名及规格一致')
            elif name:
                reasons.append('品名相似度 %d%%' % raw)
            if len(by_name[base]) > 1:
                reasons.append('同名多规格或多货主')
                score = min(score,92)
            if row.get('spec') and _name(row['spec'])==_name(p.get('spec','')):
                reasons.append('规格一致')
                score=min(100,score+5)
            elif row.get('spec') and not nums:
                reasons.append('规格待核')
                score=min(score,75)
            if nums and specs and not nums.issubset(specs):
                reasons.append('规格数字或单位冲突')
                score = min(score,55)
            elif nums and not specs:
                reasons.append('规格数字待核')
                score = min(score,78)
            if len(codes)>1 and i in codes:
                score = min(score,89)
            ranked.append((score,i in codes,raw,-i,dict(p,score=score,reason='；'.join(reasons))))
        best = [entry[-1] for entry in nlargest(5, ranked)]
        if rerank and len(best)>1:
            try:
                order = rerank(dict(row), [dict(p) for p in best])
                if (isinstance(order,list) and all(type(i) is int for i in order)
                        and sorted(order)==list(range(len(best)))):
                    return [best[i] for i in order]
            except (TypeError, ValueError, OSError, RuntimeError):
                pass
        return best

    return [suggest(row) for row in rows]

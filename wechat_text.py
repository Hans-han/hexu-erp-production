"""Conservative offline parsing for pasted WeChat messages and local OCR."""
import re
import unicodedata

KINDS = ('下游订货','上游供货','询价','变更取消','售后','待判断')
FIELDS = {'kind':'业务类型','party':'客户或供应商','order_no':'原订单号','name':'原品名','spec':'规格',
          'sku':'货号或条码','qty':'数量','unit':'单位','price':'单价（元）','recipient':'收件人',
          'phone':'电话','address':'收货地址','note':'备注','evidence':'原文摘录'}
META = {'客户名称':'party','客户':'party','供应商':'party','上游':'party','下游':'party','店铺':'party',
        '收货人':'recipient','收件人':'recipient','联系人':'recipient','收件':'recipient','收件姓名':'recipient',
        '订单号':'order_no','订单编号':'order_no','单号':'order_no','订单':'order_no',
        '电话':'phone','联系电话':'phone','收件电话':'phone','手机':'phone','手机号':'phone','联系方式':'phone','收货地址':'address','收件地址':'address',
        '送货地址':'address','地址':'address','备注':'note'}
TAG = re.compile(r'('+'|'.join(sorted(META,key=len,reverse=True))+r')\s*[:：]\s*')
PHONE = re.compile(r'(?<!\d)(?:\+?86[- ]?)?(1[3-9]\d[- ]?\d{4}[- ]?\d{4})(?!\d)')
SPEC = re.compile(r'(?<![\w.])\d+(?:\.\d+)?\s*(?:ml|mL|kg|mg|g|L|毫米|毫升|公斤|千克|克|升|cm|mm|米)(?![a-z])',re.I)
CODE = re.compile(r'(?:SKU|货号|编码|条码)\s*[:：]?\s*([A-Za-z0-9_-]+)|(?<![A-Za-z\d])([A-Za-z]{1,10}[-_]\d[\w-]*|[A-Za-z]{1,6}\d{2,10}|\d{12,14})(?![A-Za-z0-9])',re.I|re.ASCII)
NUMBER = r'(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十百]+)'
UNITS = r'(?:公斤|千克|套装|箱|件|支|个|套|袋|斤|份|桶|包|盒|瓶|台|张|卷|只|条|把|辆|双|罐|组|托|盘|单|枚|对|本|块|包|根)'
QTY = re.compile('('+NUMBER+r')\s*('+UNITS+r')|(?:数量\s*[:：]?|(?<![a-zA-Z])[xX]|[×*])\s*('+NUMBER+r')\s*('+UNITS+r')?')
MINUS = re.compile(r'[-−负]\s*$')
PRICE = re.compile(r'(?:单价|每(?:件|盒|箱|支|瓶)|报价|采购价|供货价|售价|[¥￥@])\s*[:：]?\s*[¥￥]?\s*(\d+(?:\.\d+)?)\s*元?(?:\s*/\s*'+UNITS+r')?|(\d+(?:\.\d+)?)\s*元\s*/\s*'+UNITS)
ITEM_TAG = re.compile(r'^(SKU|货号|条码|编码|数量|订货数量|单位|单价|商品名|商品名称|商品|产品|品名|规格)\s*:',re.I)
SUMMARY = re.compile(r'(?:合计|总计|共计|一共|总价|总金额|总数量|小计|实付|应付|运费|价格:)\s*[:为]?\s*[¥￥]?\s*'+NUMBER)
PACKING = re.compile(r'\(?\s*(?:每箱\s*'+NUMBER+r'\s*'+UNITS+'|'+NUMBER+r'\s*'+UNITS+r'\s*/\s*箱)\s*\)?')
RISK = re.compile('取消|作废|不要了|不用发|别发|暂停|改成|改为|改到|换成|改发|改下|更改|撤回|先不发|少发|加到|去掉')
AFTER = re.compile('退货|退款|补发|退换|换货|售后|漏发|破损|发错')
QUOTE = re.compile('询价|多少钱|什么价|问价|有货吗|有现货|报价|能发吗|有没有|价格.*[吗?]|能不能|什么价格|怎么卖|有吗|能发不|还有货|能便宜')
ORDER = re.compile(r'(?<![a-zA-Z0-9])(?:SIM|ORD|SO|PO|XS)-\d{3,}(?!\d)',re.I)


def number(raw):
    if not raw or raw[0].isdigit():
        return raw
    total = digit = 0
    for ch in raw.replace('两','二'):
        if ch in '十百':
            total += (digit or 1) * (10 if ch == '十' else 100)
            digit = 0
        else:
            digit = '零一二三四五六七八九'.index(ch)
    return str(total+digit)


def intent(text):
    if RISK.search(text):
        return '变更取消'
    if AFTER.search(text):
        return '售后'
    if QUOTE.search(text):
        return '询价'
    return ''


def _item(raw):
    line = re.sub(r'^\s*\d{1,2}\s*(?:[、)]|\.(?!\d))\s*','',raw.strip())
    row = dict(evidence=raw.strip())
    line = re.sub(r'订货数量\s*:', '数量:', line)
    line = re.sub(r'(?:商品名称|商品名)\s*:', '品名:', line)
    # "每箱12支" is a case size, not a price of 12 yuan.
    packing=PACKING.findall(line)
    if packing:
        line=PACKING.sub(' ',line)
    prices = list(PRICE.finditer(line))
    if prices:
        if len(prices)==1:
            row['price'] = prices[0][1] or prices[0][2]
        else:
            row['note']='有多个单价，请核对拆行'
        line = PRICE.sub(' ',line)
    unit = re.search(r'单位\s*:\s*('+UNITS+r')',line)
    if unit:
        line=line[:unit.start()]+' '+line[unit.end():]
    # A SKU such as X120 or BOX3 is not a multiplier.
    code = CODE.search(line)
    if code:
        row['sku'] = code[1] or code[2]
        line = CODE.sub(' ',line,count=1)
    quantities = list(QTY.finditer(line))
    if len(quantities) == 1:
        m = quantities[0]
        sign=MINUS.search(line[:m.start()])
        row.update(qty=('-' if sign else '') + number(m[1] or m[3]),unit=m[2] or m[4] or (unit[1] if unit else ''))
        if unit and unit[1]!=row['unit']:
            row['unit']=''
            row['note']='原文有不同单位，请核对'
        if sign:
            line=line[:sign.start()]+' '+line[m.start():]
            row['note']='原文有负数，请核实退货或数量变更'
    if quantities:
        line = QTY.sub(' ',line)
    line = re.sub(r'(?<=[\u4e00-\u9fff])(?=\d)', ' ',line)
    spec = SPEC.search(line)
    if spec:
        row['spec'] = spec[0].replace(' ','')
        line = SPEC.sub(' ',line,count=1)
    line = re.sub(r'^(?:请|麻烦|帮我|再|给我|我们|今天|明天|这次|安排|要|来|发货|发|订购|订|拿|下单|品名|商品|规格|产品|采购|供货|送|加|补|出库|需要|一下|[ ,:])+','',line.strip())
    line = re.sub(r'(?:规格|品名|商品|产品|数量)\s*:', ' ',line)
    # Retain every amendment or instruction in evidence, separate from the product label.
    parts=re.split(r'[,;]',line)
    if len(parts)>1 and any(intent(p) for p in parts[1:]) and parts[0].strip():
        line=parts[0]
    row['name'] = re.sub(r'\s+',' ',line).strip(' ,:，。、+')
    if len(quantities)>1:
        row['note']='同一句有多个数量，请核对拆行'
    if packing:
        row['note']='；'.join(filter(None,(row.get('note'),'箱规 '+ '、'.join(p.strip() for p in packing))))
    return row


def parse(text):
    result, batch, context, pending = [], [], {}, []
    contact_end = None
    split_delivery = False

    def flush():
        nonlocal contact_end, split_delivery
        if pending:
            batch.append(_item(' '.join(pending)))
            pending.clear()
        if split_delivery and not batch:
            raise ValueError('出现第二组收件信息，未找到对应商品。请按收件人分段，每段写明商品和数量')
        for row in batch:
            kind = intent(row['evidence']) or intent(context.get('note','')) or context.get('kind')
            row['kind'] = kind or ('下游订货' if row.get('qty') else '待判断')
            for k,v in context.items():
                if k == 'note' and row.get(k):
                    row[k] += '；'+v
                else:
                    row.setdefault(k,v)
            result.append(row)
        batch.clear()
        context.clear()
        contact_end = None
        split_delivery = False

    def contact(fields):
        """Do not replace the destination of a previous delivery in the same chat."""
        nonlocal contact_end, split_delivery
        fields = {k:v for k,v in fields.items() if v}
        if not fields:
            return
        repeated=any(k in context for k in fields)
        if repeated and (contact_end!=len(batch) or any(k in context and context[k]!=v for k,v in fields.items())):
            if contact_end is None or contact_end==len(batch) or pending:
                raise ValueError('同一段有不同收件信息。请按收件人分段，每段写明商品和数量')
            # If the first destination followed its items, the next group
            # also ends at its destination. Otherwise contacts lead each group.
            next_items=batch[contact_end:] if contact_end else []
            if next_items:
                del batch[contact_end:]
            same_order={k:context[k] for k in ('party','kind','order_no') if k in context}
            flush()
            context.update(same_order)
            batch.extend(next_items)
            split_delivery=True
        context.update(fields)
        contact_end=len(batch)

    def add_part(part):
        summary=SUMMARY.search(part)
        if summary:
            context['note']='；'.join(filter(None,(context.get('note'),part[summary.start():])))
            part=part[:summary.start()].strip(' ,;')
            if not part:
                return
        # A single product is often pasted as separate labelled lines, or
        # split by OCR between the SKU, quantity and unit price.
        tag=ITEM_TAG.match(part)
        if batch and not pending and contact_end!=len(batch) and not intent(part):
            prev=batch[-1]
            product=_item(part)
            labels=tag[1] if tag else ''
            follows=(labels in ('数量','订货数量','单价','规格','单位') or PACKING.fullmatch(part) or
                     (not product.get('name') and (product.get('price') or product.get('qty'))) or
                     (prev.get('sku') and not prev.get('name') and not prev.get('qty') and
                      product.get('name') and not product.get('sku')) or
                     (tag and product.get('sku') and not prev.get('sku') and not product.get('name')))
            if follows and not any(prev.get(k) and product.get(k) for k in ('qty','sku','price','spec')):
                batch[-1]=_item(prev['evidence']+' '+part)
                return
        if not (QTY.search(part) or intent(part) or CODE.search(part) or PRICE.search(part)):
            if batch and re.search('明天|今天|发货|包邮|到付|开票|谢谢|运费',part):
                context['note']=(context.get('note','')+' '+part).strip()
            else:
                pending.append(part)
            return
        batch.append(_item(' '.join(pending+[part])))
        pending.clear()

    def add_items(value):
        for clause in re.split('[;；]',value):
            current=''
            for fragment in re.split('[,、+]',clause):
                fragment=fragment.strip()
                if not fragment:
                    continue
                if (current and QTY.search(current) and QTY.search(fragment)
                        and not PACKING.fullmatch(fragment) and not intent(clause)):
                    add_part(current)
                    current=''
                current=','.join(filter(None,(current,fragment)))
            if current:
                add_part(current)

    def separate_order(value):
        if context.get('order_no') and context['order_no']!=value:
            sender={k:context[k] for k in ('party','kind') if k in context}
            flush()
            context.update(sender)

    for line in unicodedata.normalize('NFKC',text).splitlines()+['']:
        line = line.strip()
        if not line:
            flush()
            continue
        line = re.sub(r'^(?:(?:昨天|今天|上午|下午|晚上|中午)\s*)?\d{1,2}:\d{2}(?::\d{2})?\s*','',line)
        if not line or line in ('微信','以下是新消息','以下为新消息'):
            continue
        if len(line)>1400:
            raise ValueError('单条原文过长，请按客户或商品分行后重试')
        # A new named sender starts a new order. Never inherit a previous address.
        sender = re.match(r'^([^:,，\n]{1,32}):\s*(.*)$',line)
        if sender and sender[1].strip() not in META and not ITEM_TAG.match(line) and not SUMMARY.match(line):
            flush()
            context['party']=sender[1].strip()
            line=sender[2]
        phone = PHONE.search(line)
        order = ORDER.search(line)
        tags=list(TAG.finditer(line))
        if tags:
            prefix=line[:tags[0].start()].strip(' ,;')
            if prefix:
                add_items(prefix)
            for idx,m in enumerate(tags):
                tail=''
                field=META[m[1]]
                value=line[m.end():tags[idx+1].start() if idx+1<len(tags) else None].strip(' ,;')
                if field=='party' and ('party' in context or batch):
                    flush()
                if field in ('order_no','party') and value:
                    pieces=re.split(r'[,;]|\s+(?=\S)',value,maxsplit=1)
                    if len(pieces)>1 and (field!='party' or QTY.search(pieces[1]) or CODE.search(pieces[1])):
                        value,tail=pieces
                if field=='order_no' and value:
                    separate_order(value)
                if field in ('recipient','address','phone'):
                    ph=PHONE.search(value)
                    details={field:value}
                    if ph:
                        details={'phone':ph[1].replace(' ','').replace('-','')}
                        before,after=value[:ph.start()].strip(' ,'),value[ph.end():].strip(' ,')
                        if field=='address':
                            details['address']=' '.join(filter(None,(before,after)))
                        else:
                            details.update(recipient=before,address=after)
                    contact(details)
                    continue
                if field=='party':
                    context['kind']='上游供货' if m[1] in ('上游','供应商') else '下游订货'
                if field=='note' and value:
                    context['note']='；'.join(filter(None,(context.get('note'),value)))
                elif value:
                    context[field]=value
                if tail:
                    add_items(tail)
            continue
        elif phone:
            before,after=line[:phone.start()].strip(' ,'),line[phone.end():].strip(' ,')
            if QTY.search(before) or CODE.search(before):
                add_items(before)
                before=''
            contact(dict(phone=phone[1].replace(' ','').replace('-',''),
                         recipient=before if len(before)<=8 else '',
                         address=after or (before if len(before)>8 else '')))
            continue
        elif order:
            separate_order(order[0])
            context['order_no']=order[0]
            line=ORDER.sub('',line)
        elif re.match(r'^.{1,12}(?:省|市|自治区).{1,80}(?:路|街|区|县|号|村|镇)',line) and not QTY.search(line):
            contact({'address':line})
            continue
        add_items(line)
    return result

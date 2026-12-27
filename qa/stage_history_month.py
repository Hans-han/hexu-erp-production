"""Reconcile a closed, unfiltered Jackyun sales export with a private history copy.

Requires a baseline already covering every requested day. Never publishes, overwrites
the source, reuses a ledger, changes an order's financial identity or approves it.
"""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from decimal import InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from zipfile import BadZipFile

import order_snapshot as snap
from qa import history_day_audit, history_excel, local_wms, sales_period
from qa.stage_history_day import EXTRA, NAME, SIDE_FILES, _copy, _supplement, require


# Do not use row sequence to align repeated products or transfer evidence between IDs.
KEY=('order_no','web_order_no','ordered_at','sku','goods_name','spec','qty','gift',
     'source_sale_unit_cents','sale_cents')
# Bound proofs must be rebuilt against the actual staged snapshot.
SIDE=set(SIDE_FILES)-{'quote-web.json','invoice-web-screen.json'}
SIDE.update(('catalog-brands.json','catalog-erp-goods.goods.sku.search.json',
             'catalog-erp-goods.pricelist.get.json','catalog-erp.brand.get.json',
             'catalog-erp.pricetype.get.json','catalog-goods-local.json',
             'catalog-match.json','catalog-references.json'))


def _key(r):
    return tuple(r[k] for k in KEY)


def _merge(prior,rows):
    """Retain the API fields and IDs of existing lines. Only common facts apply to duplicates."""
    groups=defaultdict(list)
    orders=set()
    for row in prior:
        groups[_key(row)].append(row)
        orders.add(row['order_no'])
    current=defaultdict(list)
    headers={}
    for row in rows:
        current[_key(row)].append(row)
        header=tuple(row.get(k) for k in ('ordered_at','status','customer_code','source_shop_key'))
        require(headers.setdefault(row['order_no'],header)==header,'同单客户、渠道、日期或状态冲突')
    require(groups.keys()<=current.keys(),'旧单缺失，或双号、下单时间、品名、规格、数量、价格或赠品状态与原单不同')
    stats=dict(retained_ids=0,added_orders=len(headers.keys()-orders),added_lines=0,
               updated_status=0,updated_warehouse=0,added_codes=0,duplicate_rows=0)
    merged=[]
    for key,fresh in current.items():
        old=groups.get(key)
        if not old:
            require(key[0] not in orders,'既有订单出现额外商品行，请复核整单')
            merged.extend(fresh)
            stats['added_lines']+=len(fresh)
            continue
        require(len(old)==len(fresh),'同款重复明细数量变化，请复核原单')
        row=fresh[0]
        if len(fresh)>1:
            stats['duplicate_rows']+=len(fresh)
            # E.g. two units of the same item with different platform line numbers.
            # No positional association is valid. Apply only identical updates to the group.
            require(all(all(r.get(k)==row.get(k) for k in set(row)|set(r) if k!='line_id') for r in fresh),
                    '重复商品行存在不同更新，无法唯一对应')
        for existing in old:
            entry=dict(existing)
            for k in ('customer_code','channel_id',*EXTRA.values()):
                if row.get(k):
                    require(not entry[k] or entry[k]==row[k],'商品资料、客户或渠道有冲突，未沿用旧凭证')
                    stats['added_codes']+=int(k=='customer_code' and not entry[k])
                    entry[k]=row[k]
            if entry['status']!=row['status']:
                stats['updated_status']+=1
            entry.update(status=row['status'],status_name=row['status_name'])
            if entry['warehouse_name']!=row['warehouse_name']:
                stats['updated_warehouse']+=1
                entry.update(warehouse_name=row['warehouse_name'],warehouse_code='',inventory_warehouse_name='')
            # API shop IDs and spreadsheet channel labels use different namespaces.
            # Keep the verified ID. For web-only rows, detect an actual channel change.
            if not entry['channel_id'] and row.get('source_shop_key') and entry['source_shop_key']:
                require(entry['source_shop_key']==row['source_shop_key'],'网页来源渠道发生变化，需核实')
            stats['retained_ids']+=1
            merged.append(entry)
    return merged,stats


def _refresh(path,first,last,part):
    bounds=(str(first)+' 00:00:00',str(last)+' 23:59:59')
    days={str(first+timedelta(days=n)) for n in range((last-first).days+1)}
    require({r['ordered_at'][:10] for r in part['rows']}==days,'导出日期未覆盖全部目标日')
    with closing(sqlite3.connect(path)) as db,db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.row_factory=sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        meta,=db.execute('SELECT * FROM snapshot LIMIT 2').fetchall()
        begin,until=sales_period.valid(meta['start'],meta['end'],meta['observed_at'])
        manifest=snap.history_coverage(db,begin,until,include_days=True)
        require(meta['format']==snap.FORMAT and
                tuple(r[1] for r in db.execute('PRAGMA table_info(lines)'))==(*snap.COLUMNS,'words') and
                db.execute('SELECT count(*) FROM lines').fetchone()[0]==meta['size'],'原库销售单版本或行数不匹配')
        require(bounds[1]==meta['end'] and days<=set(manifest['collected_dates']),'请先在独立副本补齐原历史日期')
        require(not db.execute('SELECT 1 FROM import_issues WHERE ordered_at BETWEEN ? AND ? LIMIT 1',bounds).fetchone(),
                '涉及旧异常单，先核查原始订单')
        require(not db.execute('SELECT 1 FROM imported_days WHERE day BETWEEN ? AND ? AND observed>? LIMIT 1',
                               (str(first),str(last),part['observed'])).fetchone(),'已存在更新的导出数据')
        baseline=history_day_audit.totals(db,first,last)
        previous=history_day_audit.totals(db,first-timedelta(days=1),last-timedelta(days=1))
        prior=[dict(r) for r in db.execute('SELECT l.*,c.code customer_code,c.channel channel_id FROM lines l '
                      'JOIN crm c USING(line_id) WHERE ordered_at BETWEEN ? AND ?',bounds)]
        require(len(prior)==baseline['lines'],'客户映射不完整，停止核对')
        for row in prior:
            row.pop('words')
        merged,stats=_merge(prior,part['rows'])
        ids={r['order_no'] for r in merged}
        require(len(ids)==part['count']==len(part['deliveries']) and
                ids=={d['order_no'] for d in part['deliveries']},'订单与物流表头数量不符')
        db.execute('CREATE TEMP TABLE period_ids(order_no TEXT PRIMARY KEY)')
        db.executemany('INSERT INTO period_ids VALUES (?)',((n,) for n in ids))
        require(not db.execute('SELECT 1 FROM lines JOIN period_ids USING(order_no) '
                               'WHERE ordered_at NOT BETWEEN ? AND ? LIMIT 1',bounds).fetchone() and
                not db.execute('SELECT 1 FROM import_issues JOIN period_ids USING(order_no) LIMIT 1').fetchone(),
                '发现跨账期订单，停止核对')
        shipping={d['order_no']:dict(d) for d in db.execute('SELECT d.* FROM delivery d JOIN period_ids USING(order_no)')}
        for d in part['deliveries']:
            old=shipping.get(d['order_no'])
            if old:
                require(not old['evidence_at'] or old['evidence_at']<=part['observed'],'已有更新物流凭证')
                if d['tracking_no'] and d['shipped_at'] and all(
                        old[k]==d[k] for k in ('tracking_no','carrier','shipped_at')):
                    for field in ('stockout_no','company'):
                        d[field]=old[field]
            d['evidence_at']=part['observed']
        crm=[(r['line_id'],r.pop('customer_code'),r.pop('channel_id')) for r in merged]
        db.executemany('DELETE FROM crm WHERE line_id=?',((r['line_id'],) for r in prior))
        db.execute('DELETE FROM lines WHERE ordered_at BETWEEN ? AND ?',bounds)
        db.execute('DELETE FROM delivery WHERE order_no IN (SELECT order_no FROM period_ids)')
        db.executemany('INSERT INTO lines VALUES ('+','.join('?' for _ in (*snap.COLUMNS,'words'))+')',snap._values(merged))
        db.executemany('INSERT INTO crm(line_id,code,channel) VALUES (?,?,?)',crm)
        db.executemany("""INSERT INTO delivery(order_no,carrier,tracking_no,stockout_no,shipped_at,picked_at,signed_at,
                       audited_at,company,due_cents,source_audit,source_logistics,source_dispatch,evidence_at)
                       VALUES(:order_no,:carrier,:tracking_no,:stockout_no,:shipped_at,:picked_at,:signed_at,
                       :audited_at,:company,:due_cents,:source_audit,:source_logistics,:source_dispatch,:evidence_at)""",
                       part['deliveries'])
        db.execute('DELETE FROM imported_days WHERE day BETWEEN ? AND ?',(str(first),str(last)))
        db.executemany('INSERT INTO imported_days(day,observed,digest) VALUES(?,?,?)',
                       ((d,part['observed'],part['digest']) for d in sorted(days)))
        db.execute('UPDATE snapshot SET observed_at=?,size=size+?',(str(snap._now()),stats['added_lines']))
        db.execute('UPDATE coverage SET archive=0')
        total,orders=db.execute('SELECT count(*),count(DISTINCT order_no) FROM lines').fetchone()
        require(total==meta['size']+stats['added_lines'] and total<=600000 and orders<=400000,'历史合计校验未通过')
        rolling=history_day_audit.totals(db,first,last)
        require(rolling['orders']==part['count'] and rolling['lines']==len(part['rows']) and
                rolling['known_sales_cents']==sum((r['sale_cents'] or 0) for r in part['rows']) and
                rolling['missing_sales']==sum(r['sale_cents'] is None for r in part['rows']) and
                (rolling['known_due_cents'] or 0)==sum((d['due_cents'] or 0) for d in part['deliveries']),
                '销售明细或订单级金额核对不符')
        require(db.execute('PRAGMA quick_check').fetchone()[0]=='ok','暂存数据库校验失败')
        stats.update(previous=previous,before_refresh=baseline,rolling=rolling,history_orders=orders,
                     history_lines=total,days=manifest['days'],customer_codes=sum(bool(c) for _,c,_ in crm),
                     dual_ids=sum(bool(r['web_order_no']) for r in merged),observed=part['observed'])
        return stats


def stage(file,first,last,expected,lines,baseline,destination,sources=None):
    source=Path(sources or sales_period.ROOT).absolute()
    src=Path(baseline).absolute()
    destination=Path(destination).absolute()
    require(not os.path.lexists(destination) and destination.parent.is_dir(),'目标须为不存在的独立目录')
    require(not any(destination.resolve().is_relative_to(p.resolve()) for p in (src.parent,source)),
            '请在原始账套目录之外暂存')
    require(type(expected) is int and type(lines) is int and 0<expected<=lines and last<snap._now().date(),
            '请确认完整导出单数、行数和下单日期')
    require(not any(os.path.lexists(str(src)+suffix) for suffix in ('-wal','-journal')),'原快照有未处理日志')
    with tempfile.TemporaryDirectory(dir=destination.parent,prefix='.erp-month-') as private:
        folder=Path(private)/'stage'
        folder.mkdir(mode=0o700)
        part,stamp,digest,issues=history_excel.read_closed(file,first,last,expected,folder)
        require(not issues and len(part['rows'])==lines and last<stamp.date() and stamp<=snap._now(),
                '日期、数量或异常明细需核实')
        part.update(observed=str(stamp),digest=digest,issues=[])
        _supplement(file,part)
        stamps={src:_copy(src,folder/NAME)}
        result=_refresh(folder/NAME,first,last,part)
        for name in sorted(SIDE):
            path=source/name
            if os.path.lexists(path):
                stamps[path]=_copy(path,folder/name)
        result.update(staged_only=True,side_files=len(stamps)-1,web_recheck_required=True)
        require(all(local_wms._private_file(p)==stamp for p,stamp in stamps.items()),
                '原资料发生变化，请重新暂存')
        require(not os.path.lexists(destination),'暂存目录已存在')
        folder.rename(destination)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key,kind in (('file',Path),('first',date.fromisoformat),('last',date.fromisoformat),
                     ('orders',int),('lines',int),('baseline',Path),('destination',Path)):
        parser.add_argument(key,type=kind)
    args=parser.parse_args()
    try:
        print(json.dumps(stage(args.file,args.first,args.last,args.orders,args.lines,
                               args.baseline,args.destination),ensure_ascii=False))
    except ValueError as e:
        parser.exit(1,'暂存中止。'+str(e)+'\n')
    except (OSError,sqlite3.Error,KeyError,TypeError,BadZipFile,InvalidOperation,OverflowError):
        parser.exit(1,'请检查工作簿、快照版本和目录权限。\n')


if __name__=='__main__':
    main()

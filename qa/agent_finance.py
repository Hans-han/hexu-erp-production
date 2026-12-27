"""Administrator-only reconciliation questions. All figures stay in the local ERP."""
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import re
import sqlite3
import unicodedata

import full_runtime
import invoice_requests
import order_snapshot
import sales_desk
import server
from qa import customer_price_book, local_stats


_TOPICS = {
    'invoice_review': r'财务待审|待审核?(?:的)?(?:工单|开票|发票)|(?:开票|发票)(?:申请)?(?:的)?待审|财务审核|开票预检|财务校对|开票前校对|送审|推给财务|推送到?财务',
    'quote_review': r'报价差异|客户报价|客户专属价|价格档案|报价匹配|报价和退款|报价与退款',
    'refund_review': r'退款差异|退款初筛|退款校对|退款成功|退款匹配|退款和报价|退款与报价|售后差异',
}
# Reject requests for writes, unsupported filters, and attempts to smuggle
# identifiers into an unfiltered report. Never provide an LLM with free text.
_WORDS = re.compile(
    r'请|帮我|给我|查一下|查查|查询|查看|查|看看|看一下|统计|分析|告诉我|列出|显示|解释|核对|整理|能否|可以|'
    r'本地|当前|现在|里|那里|页面|最近30天|最近一个月|一共有|几个|一下|有|多少|为什么|为何|怎么|如何|处理|是|为|还是|零|0|的|了|吗|呢|嘛|'
    r'直接|自动|能|可|推给|推送|给|到|和|与|及|或|已|未|待审核|待审|审核|开票前|开票|发票|预检|财务|校对|原因|结果|情况|'
    r'送审|订单|商品|工单|申请|状态|数量|汇总|行|单|笔|长期|客户|专属|报价|价格|档案|差异|匹配率|匹配|初筛|成功|退款|售后|金额'
)


def intent(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 160:
        return None
    clean = re.sub(r'[\s?。,，!、]+', '', unicodedata.normalize('NFKC', text))
    view = next((name for name, pattern in _TOPICS.items() if re.search(pattern, clean)), None)
    # A pending sales order is an upstream status, not an invoice waiting for finance.
    if not view and not re.search(r'订单|销售单|吉客云', clean) and re.search(r'待审核?(?:为什么|为何|怎么|是|为|有|数量)', clean):
        view = 'invoice_review'
    if not view:
        return None
    # Tokenise greedily instead of backtracking over repeated user input.
    pos = 0
    while pos < len(clean):
        word = _WORDS.match(clean, pos)
        if not word:
            raise server.ResponseError(400, '仅支持本机账套整体预检，不执行提交或审批。可问「财务待审核为什么是零」。')
        pos = word.end()
    if '审核' in clean.replace('待审核', '').replace('财务审核', ''):
        raise server.ResponseError(400, '助手只读，不能审批工单。')
    return view


def authorize(auth):
    who, scope = auth
    if (os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance' or full_runtime.enabled() or
            who.get('role') != 'admin' or who.get('name') != 'localadmin' or
            who.get('ad_scoped') or scope is not None):
        raise server.ResponseError(403, '仅本机管理员可查询财务校对汇总。')


def _read(path, who):
    signature = customer_price_book._signature(path)
    path = signature[0][0]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as source:
        source.row_factory = sqlite3.Row
        source.execute('PRAGMA trusted_schema=OFF')
        meta, = source.execute('SELECT start,end FROM snapshot LIMIT 2').fetchall()
        coverage = order_snapshot.coverage_info(source, meta)
        first, last = meta['start'], coverage.get('coverage_end')
        if not last:
            raise server.ResponseError(409, '订单采集日期无法核实，暂不能预检。请先核对快照覆盖范围。')
    end = date.fromisoformat(last[:10])
    start = max(date.fromisoformat(first[:10]), end-timedelta(days=29)).isoformat()
    end = end.isoformat()
    with local_stats._ledger() as db:
        if db is None:
            raise ValueError('找不到对应的本机账本')
        version = db.execute('PRAGMA data_version').fetchone()[0]
        review = local_stats.report(path.parent, path, {'view': 'invoice_review', 'from': start, 'to': end})
        if review.get('delivery') is None:
            raise ValueError('预检和账本未完成核对')
        db.row_factory = sqlite3.Row
        pool = invoice_requests.read(db, {'view': 'invoice_summary'}, sales_desk._rights(who))
        book = None
        try:
            book = customer_price_book.report(path, db, start, end)
        except (sqlite3.Error, ValueError, OSError):
            # The main invoice summary is still usable with no local price book.
            pass
        db.rollback()
        if version != db.execute('PRAGMA data_version').fetchone()[0] or customer_price_book._signature(path) != signature:
            raise server.ResponseError(409, '刚有数据更新，请重新查询财务校对。')
    return dict(review, coverage=coverage), pool, book


def _yuan(cents):
    return f'¥{cents // 100:,}.{cents % 100:02d}'


def report(path, auth, view):
    authorize(auth)
    if view not in _TOPICS:
        raise ValueError('请选择财务校对项目')
    try:
        result, pool, book = _read(Path(path), auth[0])
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError):
        raise server.ResponseError(409, '本地订单、账本或预检数据暂时无法核实。请核对账套后重试。') from None
    delivery = result['delivery']
    coverage = result['coverage']
    missing = coverage['coverage_missing_days']
    cutoff = coverage['coverage_end']
    freshness = '订单快照已过期' if order_snapshot.is_stale(coverage) else '订单快照'
    notice = f'{freshness}，截至 {cutoff}。'
    if missing:
        notice += f'快照全期缺采 {missing} 天，缺采日不按零统计。'
    pending = pool['counts']['pending']['count']
    eligible, sendable = result['eligible'], delivery['sendable']
    answers = {
        'invoice_review': (f'财务待审核 {pending} 行，只统计已提交且处于待审核状态的申请。'
                           f'快照内有 {eligible} 行完单非赠品，已核价 {delivery["priced"]} 行，'
                           f'可新送审 {sendable} 行。本次仅预检，未提交或审批。'),
        'quote_review': '先核实客户编号，再按商品、渠道和有效期核对客户报价。长期价格须管理员确认，匹配结果不自动改价。',
        'refund_review': '平台退款按网店单号初筛，再比对规格和数量。需核实完整凭证及对应金额后处理，不自动冲减应收。',
    }
    rows = [
        ['财务待审核（全账本）', f'{pending} 行', f'其中 {pool["awaiting_receipt"]} 行待签收'],
        ['可新送审', f'{sendable} 行', '由销售确认提交'],
        ['待审且可复用进项', f'{delivery["finance_ready"]} 行', '由财务审核'],
        ['原单金额一致', f'{result["matched"]} / {eligible} 行', '按原单核对'],
        ['已核价', f'{delivery["priced"]} / {eligible} 行', '完单非赠品'],
        ['进项已登记', f'{delivery["incoming"]["registered"]} 行', '草稿不计入'],
    ]
    actions = {'unpriced':'核对价格', 'source':'核对原单', 'closed':'检查关账与调整', 'variance':'复核价差',
               'after_sales':'核实售后凭证', 'net_amount':'核实净额与数量', 'missing_name':'补齐开票品名',
               'need':'确认是否开票', 'title_missing':'补齐抬头', 'title_choose':'指定抬头', 'returned':'处理退回'}
    blockers = sorted(((delivery['counts'][k], action) for k, action in actions.items()
                       if delivery['counts'].get(k)), reverse=True)
    rows.extend(['送审前待办', f'{count} 行', action] for count, action in blockers)
    if blockers and view == 'invoice_review' and not sendable:
        answers[view] += f'优先{blockers[0][1]}，涉及 {blockers[0][0]} 行。'
    if result['quote_evidence'] in ('web', 'api'):
        rate = f'{result["agreed"]/eligible:.2%}' if eligible else '无可比行'
        quotes = [['吉客云报价一致', f'{result["agreed"]} / {eligible} 行', rate],
                  ['吉客云有效报价单', f'{result["quotes"]} 张', f'{result["quote_conflicts"]} 行有价差'],
                  ['缺客户编号', f'{result["missing_customer"]} 行', '核对客户归属'],
                  ['客户无报价', f'{result["no_customer_quote"]} 行', '检查报价覆盖范围']]
    else:
        quotes = [['吉客云报价', '证据不足', '补充有效报价单']]
    if book is None:
        quotes.append(['长期价格档案', '暂不可查', '检查本机档案'])
    else:
        if book['pending'] and view == 'quote_review':
            answers[view] += f'本地 {book["pending"]} 行已归为 {book["group_count"]} 组待确认。'
        quotes.extend([['长期价格档案', f'{book["matched"]} 行命中', f'{book["pending"]} 行 / {book["group_count"]} 组待确认'],
                       ['价格档案冲突', f'{book["conflict"]} 行', '逐项核对差异']])
    web = result.get('web_screen')
    if web and web.get('order_through') and web['order_through'] < result['end']:
        answers[view]+=f'网页售后仅初筛截至 {web["order_through"]} 的原单，此后订单仍需核对。'
    if web and not web.get('unavailable'):
        if view == 'refund_review':
            answers[view] += f'初筛成功退款 {web["success"]} 笔，其中 {web["unique_paid"]} 笔能唯一定位。'
        refunds = [['平台退款成功', f'{web["success"]} 笔', _yuan(web['amount'])],
                   ['其中唯一候选', f'{web["unique_paid"]} 笔', _yuan(web['unique_amount'])]]
    else:
        refunds = [['平台退款初筛', '证据不足', '补充平台售后导出']]
    evidence = delivery['after_sales']
    refunds.append(['整单售后核验', f'{evidence["verified"]} 行通过',
                    f'{evidence["missing"]+evidence["conflict"]+evidence["expired"]} 行待核实'])
    sections = {'invoice_review': rows, 'quote_review': quotes, 'refund_review': refunds}
    title = {'invoice_review': '财务送审预检', 'quote_review': '客户报价校对', 'refund_review': '平台退款初筛'}
    ordered = sections.pop(view)
    for remaining in sections.values():
        ordered.extend(remaining)
    return dict(answer=answers[view]+notice, finance_review=True, card=dict(kind='jky', title=title[view],
        columns=['检查项', '数量', '说明'], rows=ordered,
        source=f'快照生成 {result["observed_at"]} · 除全账本外按下单日 {result["start"]} 至 {result["end"]} · 只读'))

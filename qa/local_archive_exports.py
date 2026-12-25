"""Read-only local report generation; the existing archive stores all output."""
import base64
from datetime import date, datetime, timezone
import os
from pathlib import Path

import invoice_requests
import jobs
import sales_desk
import staff_modules
import trade
from local_archive import handle
from qa import local_match, local_stats, local_wms

TITLES = {'invoice_pool': '开票池工作清单', 'finance': '经营财务盘点', 'parcel_outbound': '出库与运单明细'}
STAGES = {'pending':'待审核','returned':'已退回','ready':'待开票','handoff':'待回录',
          'issued':'已开票','blocked':'异常待复核'}
SOURCES = {'sales':'销售财务单','payable':'应付单','settlement':'销售结算单',
           'customer_balance':'客户余额','supplier_balance':'供应商余额'}


def money(value):
    return value / 100 if type(value) is int else None


def _date(value):
    if not isinstance(value,str) or (value and date.fromisoformat(value).isoformat()!=value):
        raise ValueError('日期无效')
    return value


def _meta(label, value):
    return label, value


def _invoices(db,who,start,end,keyword):
    db.execute('BEGIN')
    result=invoice_requests.read(db,dict(view='invoice_pool',start=start or '2000-01-01',
        end=end or trade.today().isoformat(),q=keyword),sales_desk._rights(who),export=True)
    def project(line):
        source=line['source']
        invoice=line.get('invoice') or {}
        request=line.get('invoice_request') or invoice.get('request') or {}
        return (source['order_no'],source.get('web_order_no'),source['ordered_at'],line['client'],line['sku'],
                source['goods_name'],STAGES.get(line['status'],'待复核'),invoice.get('kind') or request.get('kind'),
                money(line['net']), (invoice.get('issued') or {}).get('out_no'),
                line.get('hold') or request.get('reason') or '')
    headers=('订单号','网店单号','下单时间','客户','SKU','品名','处理状态','票种','本行销售净额（元）','实票号码','待办说明')
    rows=[project(line) for line in result['rows']]
    return headers, [*rows, (), _meta('统计口径','按下单日期。仅为内部工作清单，不是税局导入表，不会实际开票。'),
            _meta('符合条件的申请行数',len(rows))], len(rows)


def _finance(source,start,end,keyword):
    sales=local_stats.report(source.parent,source,dict(view='sales',by='client',q=keyword,**{'from':start,'to':end}))
    cash=local_stats.report(source.parent,source,dict(view='cash',**{'from':start,'to':end}))
    t=sales['total']
    headers=('板块','项目 / 日期','笔数 / 行数','订单金额 / 流入（元）','核价净额 / 流出（元）','数据说明')
    rows=[
      ('口径','销售按下单日，资金按收付款日',None,None,None,'不是银行余额、利润表或全公司审定数据；未取得的数据留空'),
      ('来源','吉客云订单快照',None,None,None,sales['source']),
      ('销售合计','订单商品金额与ERP已核价净额',t['lines'],money(t['sale']),money(t['net']),
       f"已核价 {t['priced']} 行；缺订单商品金额 {t['missing']} 行；日期不明 {sales['undated']['lines']} 行另核"),
    ]
    rows.extend(('销售分客户',r['label'],r['lines'],money(r['sale']),money(r['net']),
                 f"已核价 {r['priced']} 行；缺订单金额 {r['missing']} 行") for r in sales['rows'])
    posted=cash['rows']
    rows.append(('资金汇总','本机已登记收付',sum(r['count'] for r in posted) if cash['ledger'] else None,
                 money(sum(r['income'] for r in posted)) if posted else None,
                 money(sum(r['expense'] for r in posted)) if posted else None,
                 '本机未登记不代表未发生；不包含销售额、开票额或投放消耗'))
    rows.extend(('资金明细',r['day']+' '+r['label'],r['count'],money(r['income']),money(r['expense']),None) for r in posted)
    for key,label in SOURCES.items():
        value=cash['sources'].get(key,{})
        state={'ready':'已读取','stale':'上次快照','error':'读取或验证失败','missing':'未导入'}.get(value.get('state'),'未取得')
        if value.get('origin')=='observation': state='只有来源概况，不是对账凭证'
        if value.get('total')==0: state+='；接口返回空表，不代表余额为零'
        rows.append(('来源覆盖',label,value.get('total'),None,None,
                     f"{value.get('start') or '未提供'} 至 {value.get('end') or '未提供'}；{state}"))
    evidence=local_match.read(source,{'limit':'1'})['counts']
    for key,label in (('matched','三方匹配'),('review','待复核'),('missing','缺财务或结算凭据')):
        rows.append(('全快照对账覆盖',label,evidence.get(key),None,None,
                     '独立的全快照口径，不随本页日期筛选；未匹配不等于金额无差异'))
    rows.append(('投放参考','千川日报',None,None,None,'消耗不等同实际付款，不并入收付款合计'))
    return headers,rows,len(sales['rows'])+len(posted)


def _parcels(source,start,end,keyword):
    items, stamp=local_wms.export_outbound(source,start,end,keyword)
    headers=('ERP订单号','网店订单号','出库单号','仓库','快递公司','运单号','物流状态','发货时间','签收时间','物流凭据来源','物流来源采集时间','SKU与原单数量')
    rows=[tuple(x) for x in items]
    rows.extend([(),_meta('吉客云快照',stamp),_meta('记录数',len(items)),
        _meta('口径','每行一单，包含已核对到同单的历史物流凭据；日期筛选按发货日。未采到的包裹、揽收轨迹、SKU实际出库数量不推断。'),
        _meta('参考','沿用出库单号、平台订单、运单、状态和SKU字段思路；不包含收件人或地址。')])
    return headers,rows,len(items)


def generate(db, root, who, payload):
    if (os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or who['role']!='admin' or who['name']!='localadmin'
            or who['ad_scoped'] or staff_modules.selection(db,who) is not None):
        raise PermissionError('仅限本机验收管理员生成')
    if set(payload)-{'action','report','start','end','keyword'}:
        raise ValueError('报表参数不正确')
    report=payload.get('report')
    if not isinstance(report,str) or report not in TITLES:
        raise ValueError('请选择报表')
    start,end=_date(payload.get('start','')),_date(payload.get('end',''))
    if start and end and start>end:
        raise ValueError('开始日期晚于结束日期')
    keyword=payload.get('keyword','')
    if (not isinstance(keyword,str) or len(keyword)>120 or (keyword and not keyword.isprintable())
            or (report=='finance' and keyword)):
        raise ValueError('筛选条件不正确')
    source=Path(os.environ['ERP_JKY_ORDERS_FILE'])
    if report=='invoice_pool':
        result=_invoices(db,who,start,end,keyword)
    else:
        result=(_finance if report=='finance' else _parcels)(source,start,end,keyword)
    headers,rows,count=result
    batch='报表-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    title=TITLES[report]
    span=(start or '不限')+' 至 '+(end or '不限')
    # Use the same workbook and archive helpers as the existing ERP exports.
    raw=jobs.xlsx(headers,rows)
    stored=handle(root,who['name'],dict(action='save',title=title+' · '+span,
        kind='系统生成报表',batch=batch,note=f'本地生成 · {span} · {count} 条业务明细。'+
        ('仅为经营核对，缺失或未核对的数据不是 0。' if report=='finance' else '请查看表内口径，不向外提交。'),
        file=dict(name=title+'_'+batch+'.xlsx',content=base64.b64encode(raw).decode('ascii'))))
    return {**stored,'count':count}

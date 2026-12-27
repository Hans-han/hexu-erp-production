"""Local chat reports. Model chooses presentation only. Data scope is enforced before aggregation."""
import hashlib,http.client,json,re,sqlite3,os,secrets,threading,time
from qa.assistant_history import history
from contextlib import closing
from datetime import date,timedelta
from urllib.parse import urlsplit
from functools import lru_cache
import jky_goods_brand
import order_snapshot as snap
import server,trade,agent_pilot_key
from agent_pilot_runtime import MODEL_ID

MODES=('表格','摘要','柱状图','折线图','饼图','热力图','报告','Excel')
DIMS={'状态':"coalesce(nullif(status_name,''),status)",'品牌':"erp_brand(source_brand,sku,goods_name,spec,barcode,combo_role,goods_type)",
      '日期':"coalesce(nullif(substr(ordered_at,1,10),''),'日期待核')",
      '商品':"coalesce(nullif(goods_name,''),sku)",'平台':"coalesce(nullif(source_platform,''),'平台待核')"}
SAFE=re.compile('销售额|销售金额|销售单|订单|数量|金额|对比|趋势|汇总|明细|排行|变化|占比|分布|分析|整理|报告|简报|图表|图形|表格|列表|摘要|概览|按|分组|每天|每日|柱状图|折线图|饼图|热力图|品牌|日期|状态|商品|平台|下载|导出|开票|资料|信息|Excel|PDF')

SLOTS=threading.BoundedSemaphore(3)


def plan(text,proxy,uid=None):
    # Never forward free text, business values or identifiers.
    tokens=SAFE.findall(re.sub('「[^」]*」|“[^”]*”|"[^"]*"','',text))
    if not tokens or os.getenv('ERP_LOCAL_DEEPSEEK')!='1':return {},False
    key=agent_pilot_key.credential()
    if not key:return {},False
    fields={'mode':MODES,'dimension':tuple(DIMS)+('明细',),'metric':('订单数','销售金额','数量')}
    schema=dict(type='object',properties={k:dict(type='string',enum=v) for k,v in fields.items()},required=list(fields),additionalProperties=False)
    tool='design_report'
    body=dict(model=MODEL_ID,max_tokens=160,thinking={'type':'disabled'},stream=False,
        system='按用户给出的脱敏业务词选择报告展示方式、分组和指标。占比用饼图，时间趋势用日期折线图，未指定分组的表格用明细。开票资料选 mode=Excel、dimension=明细、metric=销售金额。禁止写入。',
        messages=[dict(role='user',content=' '.join(tokens))],tools=[dict(name=tool,description='规划只读报表',input_schema=schema)],tool_choice=dict(type='tool',name=tool))
    p=urlsplit(proxy)
    if p.scheme=='http' and p.hostname in ('localhost','127.0.0.1') and p.port:
        c=http.client.HTTPSConnection(p.hostname,p.port,timeout=14)
        c.set_tunnel('api.deepseek.com',443)
    else:c=http.client.HTTPSConnection('api.deepseek.com',timeout=14)
    try:
        import ai_usage
        with ai_usage.agent_request(uid,'report',MODEL_ID) as record:
            c.request('POST','/anthropic/v1/messages',json.dumps(body).encode(),{'Content-Type':'application/json','x-api-key':key,'anthropic-version':'2023-06-01'})
            res=c.getresponse()
            if res.status==200:
                reply=json.loads(res.read(65536))
                record(reply.get('usage'))
        if res.status==200:
            for item in reply['content']:
                data=item.get('input',{})
                # DeepSeek sometimes returns a detail dimension as the display mode.
                if isinstance(data,dict) and data.get('mode')=='明细' and data.get('dimension')=='明细':
                    data=dict(data,mode='Excel' if '开票' in tokens else '表格')
                if item.get('name')==tool and isinstance(data,dict) and set(data)==set(fields) and all(data[k] in vals for k,vals in fields.items()):
                    return data,True
    except (ValueError,KeyError,OSError,http.client.HTTPException,AttributeError,TypeError):
        # Keep local report generation available if the account is out of quota.
        pass
    finally:c.close()
    return {},False

def rolling(text):
    # Ignore dates inside quoted product names, including pre-upgrade histories.
    text=re.sub('「[^」]*」|“[^”]*”|"[^"]*"','',text)
    if re.search(r'\d{4}-\d\d-\d\d|全部日期',text):return None
    match=re.search(r'(?:近|过去)(\d{1,3})天',text)
    if not match and not re.search('昨天|昨日|今天|今日|本月',text):return None
    return [int(match[1]) if match else 0 if '本月' in text else 1,
            int(bool(re.search('昨天|昨日',text)))]

def refresh_window(saved):
    plan=dict(saved['plan'])
    window=plan.get('window',rolling(saved['text']))
    if window:
        n,offset=window
        end=trade.today()-timedelta(days=offset)
        plan.update(window=window,dates=[(end-timedelta(days=(n or end.day)-1)).isoformat(),end.isoformat()])
    return plan

def parse(text,previous,model):
    p=dict(previous)
    if not previous or re.search('重新查询|新查询|全部订单|所有订单',text):p={}
    keys=re.findall(r'[「“"]([^」”"]{1,80})[」”"]',text)
    if len(keys)>1:raise ValueError('每次请指定一个「关键词」')
    if keys:
        p['q']=keys[0]
        p['field']='source_brand' if re.search('品牌[为是 ]*[「“"]',text) else 'words'
        text=re.sub('「[^」]*」|“[^”]*”|"[^"]*"','',text)
    ident=re.search(r'(?<![A-Za-z0-9])(?:[A-Za-z]{1,10}[-_]?)?\d{7,40}',text)
    if ident:p.update(q=ident[0],field='words')
    if re.search('只看|筛选|改成|换成|这批|上面|刚才|继续|改为|改用|按|导出|下载|生成|做成|画|整理|给我',text) is None and previous and '订单' in text and not keys and not ident:
        p.pop('q',None)
    states=[k for k in ('待审核','审核中','已完成','已取消','发货在途') if k in text]
    if len(states)>1 or re.search('排除|去掉|剔除|不含|除了|未核价|已核价|按客户|按销售人员|待发货|上月|上周|本周|去年',text):
        raise ValueError('该筛选组合暂不支持。请按单一状态、日期或「商品关键词」来查。')
    if states:p['status']=states[0]
    if re.search('按客户|指定客户|客户[为是 ]*[「“"]|大于|小于|高于|低于|超过|不超过|去年|今年|[0-9]月|[0-9]日|近一|本季度|上季度|最近一|排除|未发货|已发货|未付款|已付款|未回款|只要|不包括|不是|不要|去掉',text):
        raise ValueError('该条件暂不能准确应用，请用 YYYY-MM-DD、近 N 天、订单状态或「商品名」查询。')
    if not keys and re.search('品牌为|品牌是|客户为|客户是|商品为|商品是|指定品牌',text):
        raise ValueError('请用中文引号标记查询对象，例如 品牌「名称」的订单。')
    # An explicit follow-up replaces just the drilled dimension. Do not
    # mutate a saved report or silently keep the former status/date constraint.
    if states and '全部状态' in text:
        raise ValueError('请指定一个订单状态或选择全部状态。')
    if '全部状态' in text:p.pop('status',None)
    if 'cuts' in p:
        cuts=dict(p['cuts'])
        if states or '全部状态' in text:cuts.pop('状态',None)
        if re.search(r'全部日期|昨天|昨日|今天|今日|本月|(?:近|过去)\d{1,3}天|\d{4}-\d\d-\d\d',text):
            cuts.pop('日期',None)
        if cuts:p['cuts']=cuts
        else:p.pop('cuts')
    today=trade.today()
    days=re.search(r'(?:近|过去)(\d{1,3})天',text)
    dates=re.findall(r'\d{4}-\d\d-\d\d',text)
    if dates:
        p.pop("window",None)
        from datetime import date
        if len(dates)>2 or dates[0]>dates[-1]:raise ValueError('请核对起止日期')
        p['dates']=[date.fromisoformat(d).isoformat() for d in (dates[0],dates[-1])]
    elif days or re.search('昨天|昨日|今天|今日|本月',text):
        p['window']=rolling(text)
        end=today-timedelta(days=int(bool(re.search('昨天|昨日',text))))
        n=int(days[1]) if days else end.day if '本月' in text else 1
        if not 1<=n<=366:raise ValueError('请选择 1 至 366 天')
        p['dates']=[(end-timedelta(days=n-1)).isoformat(),end.isoformat()]
    elif '全部日期' in text:
        p.pop('dates',None)
        p.pop('window',None)
    mode=next((m for m in MODES if m.lower() in text.lower()),None)
    if re.search('pdf|简报|报告',text,re.I):mode='报告'
    elif re.search('下载|导出|excel|开票资料|开票信息',text,re.I):mode='Excel'
    elif '占比' in text and not mode:mode='饼图'
    elif '趋势' in text and not mode:mode='折线图'
    elif '明细' in text and not mode:mode='表格'
    p['mode']=mode or model.get('mode') or p.get('mode','摘要')
    dim=next((k for k in DIMS if re.search('按'+k+'|各'+k+'|'+k+'(分布|占比|排行|销售|汇总|对比)',text)),None)
    if re.search('每日|每天|按天|趋势|逐日',text):dim='日期'
    limit=re.search(r'(?:最近|前|最新)?(\d{1,3})[行笔条]',text)
    if limit:p['limit']=max(1,min(int(limit[1]),100))
    if '明细' in text and not dim:dim='明细'
    if not previous and not mode and not dim and (states or ident or keys or '我的订单' in text):
        p['mode']='表格';dim='明细'
    if '报告' in text and not dim and not previous:dim='日期'
    if '状态' in text and not dim:dim='状态'
    if not dim and not previous and p['mode'] in ('表格','Excel') and '汇总' not in text:dim='明细'
    p['dim']=dim or p.get('dim') or model.get('dimension','状态')
    if p['dim']=='明细' and p['mode'] not in ('表格','Excel'):
        p['dim']='日期' if p['mode']=='折线图' else '状态'
    p['metric']='销售金额' if re.search('金额|销售额|业绩',text) else '数量' if re.search('件数|商品数量|销量',text) else '订单数' if re.search('订单数|单量',text) else p.get('metric',model.get('metric','订单数'))
    p['invoice']=bool('开票' in text or p.get('invoice'))
    if not '开票' in text and re.search('图|报告|摘要|明细',text):p['invoice']=False
    if p['invoice'] and 'limit' in p:raise ValueError('请按单号或日期重新筛选，避免将预览行数误作开票范围。')
    if p['invoice']:p.update(dim='明细',mode='Excel')
    return p

def report(path,auth,p,export=False,archive=False,*,selection=None):
    who,scope=auth
    if who['role']=='sales' and scope is None:raise PermissionError
    if p['invoice'] and who['role']!='admin':raise server.ResponseError(403,'仅管理员可导出财务开票资料')
    with closing(server.connect()) as ledger,closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        ledger.execute('BEGIN')
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA temp_store=MEMORY')
        meta=db.execute('select * from snapshot').fetchone()
        snap._window(meta['start'],meta['end'],meta['observed_at'])
        freshness=snap.coverage_info(db,meta)
        cutoff=freshness.get('coverage_end')
        if not cutoff:
            raise server.ResponseError(409,'订单采集日期无法核实，请先核对快照覆盖范围。')
        if not 0<=meta['size']<=snap.MAX_LINES or meta['size']!=db.execute('select count(*) from lines').fetchone()[0]:
            raise ValueError('吉客云快照不完整')
        catalog=jky_goods_brand.cache(path.parent)
        @lru_cache(maxsize=4096)
        def brand(source_brand,sku,goods_name,spec,barcode,combo_role,goods_type):
            name,_,conflict=jky_goods_brand.project(locals(),catalog)
            return '品牌待核' if conflict or not name else name
        db.create_function('erp_brand',7,brand,deterministic=True)
        clauses=[];args=[]
        if 'dates' in p:
            clauses.append("ordered_at between ? and ?")
            args.extend([p['dates'][0]+' 00:00:00',p['dates'][1]+' 23:59:59'])
        if 'status' in p:
            clauses.append('status=?')
            args.append(next(k for k,v in snap.STATUS_NAMES.items() if v==p['status']))
        if p.get('q'):
            field=DIMS['品牌'] if p.get('field')=='source_brand' else 'words'
            clauses.append('instr(lower('+field+'),lower(?))>0')
            args.append(p['q'])
        # Drill keys are data, never query operators. Keep every parent filter.
        cuts=p.get('cuts',{})
        for key,value in cuts.items():
            clauses.append(DIMS[key]+' IS ?')
            args.append(value)
        def where():return ' WHERE '+' AND '.join(clauses) if clauses else ''
        if scope is not None:
            db.execute('create temp table visible(id text primary key)')
            db.executemany('insert into visible values(?)',scope.page_keys(ledger,db,snap.line_columns(meta['format']),where(),args))
            clauses.append('line_id in (select id from visible)')
        tail=' FROM lines'+where()
        count,orders,cents,missing,qty=db.execute('select count(*),count(distinct order_no),sum(sale_cents),count(*)-count(sale_cents),sum(qty)'+tail,args).fetchone()
        role='管理员' if scope is None else '共享池' if scope.pooled else '本人订单'
        source='吉客云快照 '+meta['observed_at']+' · '+role+' · '+(' 至 '.join(p['dates']) if p.get('dates') else '全部日期')+('' if '状态' in cuts else ' · '+p.get('status','全部状态'))+(' · '+p['q'] if p.get('q') else '')
        # A salesperson may still have a saved drill after its lines were reassigned.
        # Recompute with its original filters, but never echo inaccessible group values.
        if cuts and scope is not None and not count:
            cuts=dict.fromkeys(cuts,'无可见记录')
        if cuts:source+=' · '+' / '.join(k+' '+str(v) for k,v in cuts.items())
        metrics=[['订单数',orders],['明细行',count],['商品件数',qty],['已知销售额（元）',None if cents is None else cents/100]]
        answer=f'{orders:,} 单，{count:,} 行。商品销售额按原单统计，未扣取消和售后。'
        if missing:answer+=f' 缺金额 {missing} 行。'
        if not count:answer='当前权限和快照范围内没有匹配记录，未采集日期不能视为零。'
        if snap.is_stale(freshness):
            answer+=' 快照已过期，数据截至 '+cutoff+'。'
        elif cutoff[:10]<trade.today().isoformat():
            answer+=' 历史快照，覆盖至 '+cutoff[:10]+'。'
        dim=p['dim'];limit=5000 if export else 100
        ids=[]
        if dim=='明细':
            if not p['invoice']:
                limit=p.get('limit',limit if export else 50)
            headers=['吉客云单号','网店单号','下单时间','商品','SKU','品牌','状态','数量','销售额（元）']
            raw=db.execute('select line_id,order_no,web_order_no,ordered_at,goods_name,sku,'+DIMS['品牌']+',status_name,status,qty,sale_cents'+tail+' order by ordered_at desc,order_no,line_id limit ?',(*args,limit)).fetchall()
            rows=[[*r[1:7],r[7] or snap.STATUS_NAMES.get(r[8],r[8]),r[9],None if r[10] is None else r[10]/100] for r in raw]
            total=count if p['invoice'] else min(count,p.get('limit',count))
            if total<count:answer+=f' 已限定最近 {total} 行，顶部汇总仍按全部匹配记录计算。'
            if p['invoice']:
                import invoice_requests,sales_desk
                if count>5000:raise ValueError('开票核对最多 5000 行，请缩小日期或订单范围')
                ready=invoice_requests.read(ledger,dict(view='invoice_pool',start='2000-01-01',end=trade.today().isoformat(),status='ready'),sales_desk._rights(who),export=True)
                byid={x['source']['line_id']:x for x in ready['rows'] if x['status']=='ready'}
                headers+=['购方抬头','税号','票种','开票品名','开票金额（元）','核对状态']
                for row,r in zip(rows,raw):
                    line=byid.get(r[0])
                    if not line:row.extend(['','','','',None,'未找到已审核申请']);continue
                    inv=line.get('invoice') or {}
                    title=inv.get('title') or {}
                    row.extend([title.get('title'),title.get('tax'),inv.get('kind'),inv.get('name'),inv['amount']/100,'已审核，待财务核对'])
                answer+=' 仅供开票核对，未审核的资料留空。请勿直接提交税局。'
            elif len(raw)<=50:
                if selection is not None:selection.extend(r[0] for r in raw)
                if scope is None:ids=[r[0] for r in raw]
        else:
            headers=[dim,'订单数','数量','销售金额（元）','缺金额行']
            idx={'订单数':1,'数量':2,'销售金额':3}[p['metric']]
            grouped='select '+DIMS[dim]+',count(distinct order_no),sum(qty),sum(sale_cents),count(*)-count(sale_cents)'+tail+' group by 1'
            grouped='select *,count(*) over() from ('+grouped+')'
            order='1' if dim=='日期' else str(idx+1)+' desc,1'
            raw=db.execute(grouped+' order by '+order+' limit ?',(*args,limit)).fetchall()
            total=raw[0][-1] if raw else 0
            rows=[[a,b,c,None if d is None else d/100,e] for a,b,c,d,e,_ in raw]
            if rows:
                peak=max((r for r in rows if r[idx] is not None),key=lambda r:r[idx],default=None)
                if peak:answer+=f' 展示范围内{p["metric"]}最高的是{peak[0]}（{peak[idx]:,}）。'
            if dim in ('商品','品牌'):answer+=' 同一订单可能跨组，组间单量不可相加。'
        if 'dates' in p and dim=='日期':
            answer+=' 仅列有记录的日期，未列日期不补零。'
        if total>len(rows): answer+=f' 仅展示前 {len(rows)} 项，共 {total} 项。'
        title='开票资料核对稿' if p['invoice'] else '销售订单'+('明细' if dim=='明细' else ' · 按'+dim)
        card=dict(kind='brief',columns=headers,rows=rows,title=title,source=source,metrics=metrics,mode=p['mode'],metric=p['metric'],dim=dim,total=total)
        coverage=card['coverage']=dict(through=cutoff[:10],missing=missing)
        if not p.get('dates') and freshness['coverage_missing_days']:
            absent=freshness['coverage_missing_days']
            expected=(date.fromisoformat(meta['end'][:10])-date.fromisoformat(meta['start'][:10])).days+1
            coverage.update(days=expected-absent,expected=expected)
            answer+=f' 快照全期缺采 {absent} 天，缺采日不按零统计。'
        elif p.get('dates'):
            lo,hi=p['dates']
            expected=(date.fromisoformat(hi)-date.fromisoformat(lo)).days+1
            if freshness['coverage_missing_days']:
                from qa import local_wms
                days=local_wms._history_coverage(db,meta,include_days=True)['collected_dates']
                covered=sum(lo<=d<=hi for d in days)
            else:
                first=max(lo,meta['start'][:10])
                last=min(hi,meta['end'][:10])
                covered=max(0,(date.fromisoformat(last)-date.fromisoformat(first)).days+1)
            coverage.update(days=covered,expected=expected)
            if covered<expected:
                answer+=f' 日期覆盖 {covered}/{expected} 天。'
                if not covered and not count:
                    card['metrics']=[[name,None] for name,_ in metrics]
        # Infer a unique party/brand only from the already filtered result.
        card['archive']={}
        if count and archive:
            labels=card['archive']
            notes=[]
            descriptors=[('brand','品牌',DIMS['品牌'])]
            if 'source_client' in {r[1] for r in db.execute('pragma table_info(lines)')}:
                descriptors.append(('party','客户','source_client'))
            for field,label,expr in descriptors:
                # Stop at the second distinct value and never copy raw candidates.
                values=db.execute('SELECT DISTINCT '+expr+tail+' LIMIT 2',args).fetchall()
                if len(values)>1:
                    notes.append('多'+label+'或信息不全')
                    continue
                name=values[0][0] if values else ''
                if field=='party':name=snap.customer_display_name(name)
                if name and name!='品牌待核' and len(name)<=180 and name.isprintable():
                    labels[field]=name
            labels['note']=' · '.join(['按授权订单归类',*notes])
        if p.get('dates') and p['dates'][0][:7]==p['dates'][1][:7]:
            card['archive']['month']=p['dates'][0][:7]
        # This digest only detects stale views. Authority always comes from the live session.
        proof=hashlib.sha256(json.dumps([source,headers,rows,total,metrics,
            [r[0] for r in raw[:100]] if dim=='明细' else None],ensure_ascii=False).encode()).hexdigest()
        card.update(proof=proof,cuts=cuts,invoice=bool(p['invoice']))
        return dict(answer=answer,card=card,pricing_lines=ids)


def require_view(data,payload):
    if data['card']['proof']!=payload.get('proof'):
        raise server.ResponseError(409,'原单或授权范围有变化，请重新打开报表再操作。')


def select_view(card,view):
    if not isinstance(view,dict) or set(view)!={'rows','columns'}:
        raise ValueError('请重新选择表格范围')
    def checked(key,limit):
        v=view[key]
        if not isinstance(v,list) or not v or not all(type(i) is int and 0<=i<limit for i in v) or len(set(v))!=len(v):
            raise ValueError('所选列或行已变化')
        return v
    cols=checked('columns',len(card['columns']))
    rows=checked('rows',len(card['rows']))
    card['columns']=[card['columns'][i] for i in cols]
    card['rows']=[[card['rows'][r][i] for i in cols] for r in rows]
    card['total']=len(rows)
    card['source']+=' · 当前视图 '+str(len(rows))+' 行'


def respond(auth,payload,path,proxy):
    key=payload.get('ref','')
    op=payload.get('brief')
    if op in ('list','star','clear','delete'):
        return history(auth,op,key,before=payload.get('before',0),stars=payload.get('stars',False),search=payload.get('search',''))
    if op not in ('ask','restore','excel','drill'):raise ValueError('不支持的操作')
    # Reading a report and exporting order rows are separate staff grants.
    # Resolve grants again for saved reports, including a PDF or archived copy.
    if auth[1] is not None:
        archive=payload.get('archive') is True
        text=payload.get('message')
        download=(op=='excel' or payload.get('pdf') is True or archive or
                  (op=='ask' and isinstance(text,str) and len(text)<=160 and
                   re.search(r'导出|下载|excel|pdf',re.sub('「[^」]*」|“[^”]*”|"[^"]*"','',text),re.I)))
        if download:
            import staff_modules
            with closing(server.connect()) as db:
                grants=staff_modules.selection(db,auth[0]) or []
            if 'orders_excel' not in grants:
                raise server.ResponseError(403,'未授权订单导出，可在对话中查看报表。')
            if archive and 'materials' not in grants:
                raise server.ResponseError(403,'未授权资料空间。')
    saved=history(auth,'get',key) if key else {}
    if op!='ask' and not saved:raise ValueError('请重新选择对话')
    if saved and 'plan' not in saved:
        if op!='restore':raise ValueError('请选择报表记录')
        if 'auto_batch' in saved:
            from qa import agent_review
            result=agent_review.selection(path,auth,saved['auto_batch'],save=False)
            return dict(result,question=saved['text'],runtime='restore')
        if 'auto_review' in saved:
            from qa import agent_review
            result=agent_review.report(path,auth,saved['text'],saved['auto_review'])
            return dict(result,question=saved['text'],runtime='restore')
        if 'finance' in saved:
            from qa import agent_finance
            result=agent_finance.report(path,auth,saved['finance'])
            return dict(result,question=saved['text'],runtime='restore')
        if 'query' in saved:
            from qa.jky_assistant import read
            result=read(path,*saved['query'],scope=auth[1])
            return dict(result,question=saved['text'],runtime='restore')
        if saved.get('attachment') and auth[1] is not None:
            import staff_modules
            with closing(server.connect()) as db:
                if 'materials' not in (staff_modules.selection(db,auth[0]) or []):
                    raise server.ResponseError(403,'无附件访问权限')
        return dict(saved['result'],question=saved['text'],runtime='restore')
    if saved:saved['plan']=refresh_window(saved)
    if not SLOTS.acquire(blocking=False):raise server.ResponseError(429,'报表生成中，请稍后重试')
    try:
        if op=='drill':
            original=report(path,auth,saved['plan'])
            require_view(original,payload)
            index=payload.get('index')
            c=original['card']
            if type(index) is not int or not 0<=index<len(c['rows']) or c['dim'] not in DIMS or c['invoice']:
                raise ValueError('请重新选择分组')
            label=c['rows'][index][0]
            p=dict(saved['plan'],cuts={**c['cuts'],c['dim']:label},mode='表格',dim='明细')
            text=('按'+c['dim']+'查看订单明细' if auth[1] is not None
                  else (c['dim']+'「'+str(label)+'」的订单明细')[:160])
            ok=False
        elif op=='ask':
            text=payload.get('message')
            if not isinstance(text,str) or not 0<len(text.strip())<=160:raise ValueError('请输入 1 至 160 个字')
            if re.search('成本|利润|毛利|进价|底价|采购|供货|密钥|其他销售|别人|cost|profit|margin|sk-|密码|修改|删除|写入|付款|退款|提交|直接开票|确认开票|回写|转账',re.sub(r'[\W_]','',''.join(text)).lower()) or 'sk-' in text:
                raise server.ResponseError(403,'只支持授权销售数据的查询与整理，不执行写入。')
            if '开票' in text and auth[1] is not None:raise server.ResponseError(403,'财务开票资料仅管理员可导出。')
            if re.search('客户[为是 ]*[「“"]|按客户|按销售|按负责人|发票抬头',text) and not '按销售额' in text and not '按销售金额' in text:raise ValueError('暂不支持该分组，请按品牌、状态、日期、商品或平台查询。')
            if re.search('广告|千川|物流|库存|回款|应收|客户画像',text):raise ValueError('请单独查询该业务，不能混用销售订单口径。')
            if not saved and not re.search('订单|销售|品牌|经营|开票|业绩|商品|待审核|审核中|销量|单量',text):raise ValueError('请先指定要分析的销售订单。')
            # Validate locally before contacting the provider.
            parse(text,saved.get('plan',{}),{})
            model,ok=plan(text,proxy,auth[0]['id'])
            p=parse(text,saved.get('plan',{}),model)
        else:
            text,p,ok=saved['text'],saved['plan'],False
        view=op=='excel' and 'view' in payload
        data=report(path,auth,p,op=='excel' and not view,op!='ask' and payload.get('archive') is True)
        if view:
            require_view(data,payload)
            select_view(data['card'],payload['view'])
            data['answer']='按当前视图的顺序及可见列导出，不含其他分页。'
        if op=='excel':
            import jobs,base64
            card=data['card']
            if card['total']>5000:raise ValueError('超过 5,000 行，请缩小日期范围再下载。')
            if not card['rows']:raise ValueError('没有可下载的明细')
            notes=[('范围',card['source']),('说明',data['answer'])]
            if len(card['columns'])==1:notes=[(' '.join(item),) for item in notes]
            raw=jobs.xlsx(card['columns'],[*card['rows'],(),*notes])
            return dict(name=card['title']+'.xlsx',archive=card['archive'],content=base64.b64encode(raw).decode())
        if op in ('ask','drill'):key=history(auth,'save',entry=dict(text=text,plan=p))
        return dict(data,ref=key,question=text,runtime='deepseek-plan' if ok else 'restore' if op=='restore' else 'rules')
    finally:SLOTS.release()

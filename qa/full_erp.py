"""Start the actual compact ERP on disposable, offline sample data."""
import argparse
from contextlib import closing
import datetime as dt
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def populate(folder, check=False, *, p0=False):
    import ads, inventory_catalog, jackyun_report, live_compact_ads
    import order_snapshot, sales_desk, server, trade, collection_desk, invoice_match
    def item(i, qty, **fields):
        return dict(quantityId=i+1, ownerId='1990000000000000019',
                    skuId=str(9900000000000000000+i), skuBarcode=f'00{i:06d}',
                    unitName='个', useQuantity=qty, **fields)
    today = trade.today()
    customers = ['山野研究所','禾木生活','有间好物']
    days = {}
    for i in range(1, 76):
        entries = []
        for j, customer in enumerate(customers):
            amount = [1800000,1090000,785000][j]*(89+(i*7+j*11)%24)//100
            entries.append(dict(advertiser_id=str(190000000000987650+j),
                customer=customer, advertiser_name=customer+' · 店铺推广', company_id=str(34+j),
                cost_cents=amount, bid_cents=amount, bid_grant_cents=0, mismatch=False))
        days[str(today-dt.timedelta(days=i))] = entries
    (folder/'ads.json').write_text(json.dumps(dict(version=1,agent_id=90,days=days)))
    now = order_snapshot._now()
    def time(seconds):
        return (now-dt.timedelta(seconds=seconds)).strftime('%Y-%m-%d %H:%M:%S')
    orders, stock = [], []
    goods = [('SKN-001','山茶护手霜','50g',19),('CH-030','山茶花保湿精华液','30ml',8),
             ('AA-120','氨基酸洁面乳','120g',80),('BT-500','白茶香氛沐浴露','500ml',3),
             ('CH-050','山茶花保湿精华液','50ml',45)]
    for i,(sku,name,spec,qty) in enumerate(goods,1):
        stock.append(item(i,qty,ownerName='素植研社',goodsName=name,goodsNo=sku,skuName=spec,
                          warehouseId='1',warehouseName='品牌代发仓',warehouseCode='001',currentQuantity=qty))
        orders.append(dict(line_id='JKY-'+str(i)*64,order_no=f'SIM-000{i}',sku=sku,goods_name=name,
            gift=0,ordered_at=time(0),status='9090',qty=3,sale_cents=7800,amount_cents=7800,allocated_cents=7800))
    jackyun_report.publish(folder/'stock.json',inventory_catalog.merge_snapshot(None,
        dict(start=time(0),end=time(0),observed_at=time(0),rows=stock)))
    unpriced = [dict(orders[i-5],line_id='JKY-'+str(i)*64,order_no=f'SIM-000{i}')
                for i in (6,7)] if p0 else []
    order_snapshot.publish(folder/'sales.sqlite',dict(start=time(3600),end=time(0),observed_at=time(0),rows=orders+unpriced))
    actor=dict(id=1,name='localfinance',role='admin')
    with closing(server.connect()) as db, db:
        ads.seed(db)
        trade.seed(db)
        def read(**params):
            return sales_desk.handle(db,actor,'GET',params)
        def write(action,index=0,**fields):
            if action!='rate':
                fields.update(line_id=orders[index]['line_id'])
            return sales_desk.handle(db,actor,'POST',dict(action=action,version=read()['version'],**fields))
        write('rate',platform='店铺直销',bps=100)
        for i,row in enumerate(orders):
            live=read(view='line',line_id=row['line_id'])['live']
            write('line',i,client='青禾优选',brand='素植研社',sku=row['sku'],platform='店铺直销',
                  sale=2600,supply=1600,freight=310,packing=50,other=0,signature=live['signature'])
            if i==0:
                write('invoice_kind',i,kind='专票')
        write('title',title='青禾优选（模拟）有限公司',tax='TEST1234567890')
        write('title',title='青禾优选零售部',tax='')
        name=orders[0]['goods_name']
        write('invoice',title_id=1,kind='专票',name=name,incoming=name,in_qty=3,
              in_amount=4800,in_no='SIM-IN-001',out_qty=3,amount=7800)
        write('receivable',bill='SIM-AR-001',company='演练收款主体',issued=str(today),days=7,
              confirmed=True,evidence='演练对账记录',amount=7800,received=0)
        scope=dict(start=str(today),end=str(today))
        write('attribution',1,owner='演练销售',spend=1200,evidence='仅演练 · 单行分摊示例')
        sales_desk.handle(db,actor,'POST',dict(action='invoice_request',version=read()['version'],
            entries=[dict(line_id=row['line_id'],title_id=1,kind='专票',note='演练申请') for row in orders[1:3]]))
        if check:
            for i in (3,4):
                write('invoice_kind',i,kind='专票')
        selected=next(p for p in invoice_match.catalog() if p['code']==orders[1]['sku'])
        write('alias_review',1,product=selected,supplier='素植研社（模拟供货方）',incoming='护肤品·山茶精华 30ml',
              ledger='山茶精华 30毫升装',outgoing='保湿精华液 30ml',reason='演练合同与包装条码一致',confirmed=True)
        report=read(view='report',**scope)
        excel=read(view='invoice_excel',**scope)
        pool=collection_desk.handle(db,actor,'GET',dict(origin='销售对账'))
        checks=dict(广告天数=len(live_compact_ads.read(actor,False)['days']),
                    团次=db.execute('SELECT count(*) FROM tr_groups').fetchone()[0],
                    库存规格=len(invoice_match.catalog()),销售行=report['matched'],
                    开票抬头=len(report['invoice_titles']),可导出申请=excel['count'],销售应收=pool['total'])
        if list(checks.values())!=[75,4,5,5,2,1,1]:
            raise RuntimeError(checks)
        print('系统演练数据核对通过',checks,flush=True)
        if p0:
            write('invoice_handoff', reference='SIM-HAND-001',evidence='模拟交接单',confirmed=True)
            write('invoice_issued', title_id=1,kind='专票',name=name,amount=7800,
                  out_no='SIM-OUT-001',qty=3,confirmed=True)
            for side in ('in','out'):
                group=next(g for g in read(view='report',**scope)['invoice_groups'] if g['side']==side)
                sales_desk.handle(db,actor,'POST',dict(action='invoice_total',version=read()['version'],
                    confirmed=True,**{k:group[k] for k in ('side','number','amount','fingerprint')}))
            entry=collection_desk.handle(db,actor,'GET',dict(origin='销售对账'))['rows'][0]
            collection_desk.handle(db,actor,'POST',dict(action='collect',item=entry['item'],version=entry['version'],
                ref='SIM-BANK-001',payer='青禾优选',payee='演练收款主体',paid_on=str(today),
                amount=7800,evidence='模拟银行流水',confirmed=True))
            print('专项演练另有两笔待核价订单。SIM-0001 的模拟开票、整票复核和回款已登记。')
        elif check:
            # Rehearse on the same temporary data, never on a serving instance.
            entries = [dict(line_id=row['line_id'],title_id=1,in_no='IN-DEMO-02',
                incoming='护肤品·山茶精华 30ml' if row==orders[1] else row['goods_name'],in_qty=3,in_amount=4800) for row in orders[1:]]
            result=sales_desk.handle(db,actor,'POST',dict(action='invoice_batch',
                version=report['version'],entries=entries))
            workbook=read(view='invoice_excel',**scope)
            if result['count']!=4 or (workbook['count'],workbook['total_cents'])!=(5,39000):
                raise RuntimeError('销售与批量开票导出结果不符')
            write('invoice_handoff',1,reference='DEMO-HAND-02',evidence='模拟交接单',confirmed=True)
            remaining=read(view='invoice_excel',**scope)
            if (remaining['count'],remaining['total_cents'])!=(4,31200):
                raise RuntimeError('交接后的排除结果不符')
            print('销售 → 批量申请 → 导出 390 元 → 交接一行 → 剩余 312 元，核对通过')


def main(*,probe=None):
    cli=argparse.ArgumentParser()
    cli.add_argument('--check',action='store_true',help='只检查临时账套，不启动服务')
    cli.add_argument('--p0',action='store_true',help='本机专项验收，含核价、千川和回款样表')
    cli.add_argument('--separate-roles', action='store_true', help='模拟账套按原岗位分配权限，默认与统一管理员试用模式一致')
    cli.add_argument('--open',action='store_true')
    cli.add_argument('--materials',action='store_true',help='仅本机保存资料空间，使用本次终端显示的个人登录密码')
    cli.add_argument('--allow-models',action='store_true',help='允许用户填写个人 Key，逐次确认后调用云端模型')
    cli.add_argument('--wechat',action='store_true',help='登录后直接打开微信收单')
    cli.add_argument('--reports',type=Path,help='只读平台报表目录，不生成演练数据')
    args=cli.parse_args()
    if args.materials and (args.allow_models or args.wechat or args.check):
        cli.error('资料空间须单独启动，不启用外部模型或微信收单')
    if args.p0 and (args.reports or args.allow_models or args.wechat):
        cli.error('专项演练须使用独立模拟账套')
    import local_reports
    try:
        paths=local_reports.resolve(args.reports,os.environ) if args.reports else None
    except ValueError as e:
        cli.error(str(e))
    with tempfile.TemporaryDirectory(prefix='hexu-local-erp-') as tmp:
        folder=Path(tmp)
        for name in list(os.environ):
            if name.startswith('ERP_'):
                del os.environ[name]
        os.environ.update(ERP_DB=str(folder/'local.sqlite3'),ERP_DEMO='0',
            ERP_LOCAL_CONTEXT='reports' if paths else 'sample',
            ERP_ADMIN_USER='localfinance',ERP_ADMIN_PASSWORD=secrets.token_urlsafe(18),
            ERP_SECURE_COOKIE='0',ERP_EMPLOYEE_PROVIDERS='')
        if args.allow_models and not args.check:
            os.environ.update(ERP_ASSISTANT_BYOK='1',ERP_EMPLOYEE_BYOK='1',
                              ERP_EMPLOYEE_PROVIDERS='deepseek,openai')
            print('已开放个人密钥选项。表格分析、品名校对与云端收单需逐次确认，费用由密钥所属账户承担。')
        if paths:
            os.environ.update(paths)
            try:
                local_reports.verify()
            except (OSError,ValueError,TypeError,KeyError) as e:
                cli.error('报表核验未通过：'+str(e))
        else:
            # Never promote users of imported report sets or any persistent ledger.
            if not args.separate_roles:
                os.environ['ERP_UNIFIED_ADMIN']='1'
            print('模拟账号权限 · '+('按预设岗位演练' if args.separate_roles else '启用的内部账号统一为管理员，客户和限定广告账号除外'))
            os.environ.update(ERP_SAMPLE_FULL_STAFF='1', ERP_AGENT_FILE=str(folder/'ads.json'),ERP_JKY_INVENTORY_FILE=str(folder/'stock.json'),
                ERP_JKY_ORDERS_FILE=str(folder/'sales.sqlite'),ERP_REBATE_AGENT_ID='90')
        import wechat_intake
        if not args.check and not args.materials:
            wechat_intake.prepare_ocr(folder)
        import server
        server.initialize()
        if not paths:
            if args.p0:
                import trade
                today=trade.today()
                os.environ['ERP_LOCAL_TRIAL_DAY']=str(today)
                for key,offset in [('INVENTORY',6),('ORDERS',1),('FINANCE',-1),('RETAIL',30)]:
                    os.environ[f'ERP_JKY_{key}_UNTIL']=str(today+dt.timedelta(days=offset))+' 23:59:59'
            populate(folder,args.check,p0=args.p0)
            with closing(server.connect()) as db:
                employee_password=secrets.token_urlsafe(24)
                server.maintain_user(db, 'employee01', employee_password, 'editor')
                with db:
                    db.execute("INSERT INTO erp_user_profiles(user_id,display_name) SELECT id,'示例员工' FROM erp_users WHERE name='employee01'")
        else:
            print('使用平台已发布报表。仅本地临时账套，未接入云端 ERP 账本，退出后本地录入清除。')
        if args.check:
            if probe and args.p0:
                probe()
            elif args.p0:
                from qa.p0_check import check
                check(employee_password, unified=not args.separate_roles)
            return
        application = server.application
        if args.materials:
            from local_archive.gateway import mount, private_folder
            if args.p0:
                from qa.p0_wsgi import prepare_session
                sample=prepare_session(tax_batch=True)
                sample.call('/api/logout',{})
            archive_path = private_folder(reports=bool(paths))
            if archive_path.is_symlink() or archive_path.parent.is_symlink():
                cli.error('本机资料目录不可为符号链接')
            application = mount(application, archive_path)
        class LocalRequest(server.RequestHandler):
            # A browser can preconnect without sending an HTTP request. Keep the
            # single-threaded local launcher available to the active window.
            timeout = 5

        with server.make_server('127.0.0.1',0,application,handler_class=LocalRequest) as httpd:
            url=f'http://127.0.0.1:{httpd.server_port}/'
            if args.materials:
                url+='#materials'
                print('本机资料空间 · 文件和版本会保留，关闭服务不会删除。', archive_path,
                      '\n订单和财务数据为本地临时账套，未连接正式站。登录时请使用下方本次临时密码。')
            if args.wechat:
                url+='#wechat'
            print('禾序 ERP 平台报表' if paths else '禾序 ERP 全系统本机演练',url,'\n临时业务账套，退出后清除。本次临时用户名 localfinance',
                  '\n本次临时密码',os.environ['ERP_ADMIN_PASSWORD'],'\n按 Ctrl+C 结束。',flush=True)
            if args.open:
                webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__=='__main__':
    main()

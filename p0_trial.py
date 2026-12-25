"""Fictional source sheets for the explicitly requested local acceptance ledger."""
from datetime import date, timedelta


def sheets(day):
    ref=date.fromisoformat(day)
    previous=str(ref-timedelta(days=1))
    prices=['订单号,SKU,下游客户,品牌,销售平台,数量,供货单价（元）,对下单价（元）']
    for n,sku in [(6,'CH-030'),(7,'AA-120')]:
        prices.append(f'SIM-000{n},{sku},青禾优选,素植研社,店铺直销,3,16.00,26.00')
    ads=['日期\t账户ID\t客户\t全域消耗\t全域赠款\t全域非赠款\t标准推广\t标准赠款\t标准非赠款\t凭证号']
    for j,(name,cost) in enumerate([('山野研究所',17280),('禾木生活',11663),('有间好物',7379)]):
        ads.append(f"{previous}\t'{190000000000987650+j}\t{name}\t{cost}.00\t10.00\t{cost-10}.00\t100.00\t5.00\t95.00\tQC-{j+1}")
    bank=['流水号\t订单号\t到账日\t往来单位\tSKU\t我方主体\t销项票号\t金额（元）',
         f'SIM-BANK-001\tSIM-0001\t{ref}\t青禾优选\tSKN-001\t演练收款主体\tSIM-OUT-001\t78.00']
    mapping=dict(supplier='演练供应商甲',
                 text='白茶沐浴露\t白茶香氛沐浴露500ml\n山茶精华50ml\t山茶花保湿精华液\n产品 3\t\n护手霜\t山茶护手霜')
    return dict(mapping=mapping,day=day,price='\r\n'.join(prices),ads='\r\n'.join(ads),bank='\r\n'.join(bank))

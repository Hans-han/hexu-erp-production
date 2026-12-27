from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from qa import agent_brief as b
from local_archive import handle

class Organize(TestCase):
    def test_window(self):
        for q,dates in [('近30天订单数趋势',['2026-12-03','2027-01-01']),
                        ('昨天的订单',['2026-12-31']*2),('本月销售订单',['2027-01-01']*2),
                        ('2026-12-15销售订单',['2026-12-15']*2)]:
            with patch.object(b.trade,'today',return_value=date(2026,12,26)):
                p=b.parse(q,{}, {})
                second=b.parse('换成柱状图',p,{})
            with patch.object(b.trade,'today',return_value=date(2027,1,1)):
                self.assertEqual(b.refresh_window(dict(text='换成柱状图',plan=second))['dates'],dates)
                p.pop('window',None)
                self.assertEqual(b.refresh_window(dict(text=q,plan=p))['dates'],dates)
    def test_labels(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)/'store'
            doc=dict(action='save',title='客户：甲公司_品牌：禾序_2026-12_合同',kind='自动识别')
            item=handle(root,'A',doc)['item']
            self.assertEqual([item[k] for k in ('party','brand','month','kind')],['甲公司','禾序','2026-12','合同'])
            self.assertEqual(handle(root,'B',dict(action='list'))['items'],[])
            handle(root,'A',dict(action='save',id=item['id'],expected=item['updated'],brand='修改值',month='2026-10'))
            row=handle(root,'A',dict(action='list'))['items'][0]
            self.assertEqual((row['brand'],row['month']),('修改值','2026-10'))
            mixed=handle(root,'A',dict(doc,title='品牌：甲_品牌：乙_物流单'))['item']
            self.assertEqual((mixed['brand'],mixed['kind']),('','物流单据'))
    def test_report_does_not_infer_from_name(self):
        with TemporaryDirectory() as folder:
            item=handle(Path(folder)/'store','A',dict(action='save',title='品牌：甲_销售报表',kind='系统生成报表',fromReport=True))['item']
            self.assertEqual(item['brand'],'')

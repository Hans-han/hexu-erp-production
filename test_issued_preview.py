import base64
import unittest
import invoice_import as reader
import jobs
import test_sales_finance as fx


class Preview(unittest.TestCase):
    def test_template_and_readonly_preview(self):
        f=fx.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        before=f.report()['version']
        self.assertTrue(f.fin.call(fx.SALES,dict(action='issued_template'))['content'].startswith('UEs'))
        row=['001','0010','客户','普票','0000045','商品',2,7.25]
        def packet(r):
            raw=jobs.xlsx(reader.ISSUED_HEADERS,[r])
            return dict(action='issued_preview',format='xlsx',content=base64.b64encode(raw).decode())
        f.ops.call(fx.SALES,packet(row),expected=403)
        self.assertEqual(f.fin.call(fx.SALES,packet(row))['text'],'\t'.join(map(str,row)))
        row[4]=123
        f.fin.call(fx.SALES,packet(row),expected=400)
        self.assertEqual(before,f.report()['version'])

    def test_csv_limits(self):
        def read(n):
            raw=(','.join(reader.ISSUED_HEADERS)+'\n'+'001,002,公司,专票,001234,产品,2,1.25\n'*n).encode()
            return reader.issued_preview(dict(format='csv',content=base64.b64encode(raw).decode()))
        self.assertEqual(len(read(50)['text'].splitlines()),50)
        for n in [0,51]:
            with self.assertRaises(ValueError):
                read(n)

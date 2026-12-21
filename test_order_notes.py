"""Exercise order notes through the same authenticated WSGI boundary as the sales desk."""
import unittest
import test_sales_finance as fixture


class Notes(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.key = f.source[0]['line_id']
        self.payload = dict(action='order_note', line_id=self.key, order_no=f.source[0]['order_no'],
                            request_id='n'*32, note='周二补发\n客户已确认')
        self.query = fixture.SALES+'?view=order_notes&line_id='

    def test_personal_staff_shared_order_and_accountability(self):
        f = self.f
        before = f.fin.call(fixture.SALES)['version']
        choice=f.ops.call(fixture.SALES,self.payload)
        self.assertFalse(choice['duplicate'])
        self.assertTrue(f.ops.call(fixture.SALES,self.payload)['duplicate'])
        f.ops.call(fixture.SALES,dict(self.payload,note='冲突'),expected=400)
        rows=f.fin.call(self.query+self.key)
        self.assertEqual(rows['total'],1)
        self.assertEqual(rows['rows'][0]['actor'],'employee5')
        self.assertEqual(rows['rows'][0]['note'],self.payload['note'])
        self.assertEqual(f.ops.call(self.query+f.source[1]['line_id'])['total'],0)
        self.assertEqual(f.fin.call(fixture.SALES)['version'],before)
        row = dict(f.source[0],line_id='JKY-'+'c'*64,sku='SECOND')
        f.publish([*f.source,row])
        self.assertEqual(f.fin.call(self.query+row['line_id'])['rows'],rows['rows'])

    def test_read_only_and_invalid_submission(self):
        f=self.f
        f.preview.call(self.query+self.key,expected=403)
        f.preview.call(fixture.SALES,self.payload,expected=403)
        for entry in [dict(order_no='X'),dict(note='   '),dict(note='n'*601),
                      dict(note='a\x00b'),dict(request_id=''),dict(line_id='JKY-'+'a'*64)]:
            f.ops.call(fixture.SALES,dict(self.payload,**entry),expected=400)
        self.assertEqual(f.fin.call(self.query+self.key)['total'],0)

    def test_order_thread_paging(self):
        for i in range(27):
            self.f.fin.call(fixture.SALES,dict(self.payload,note=str(i),request_id=str(i).zfill(16)))
        top=self.f.ops.call(self.query+self.key)
        more=self.f.ops.call(self.query+self.key+'&before='+str(top['next_before']))
        self.assertEqual([x['note'] for x in top['rows']+more['rows']],[str(i) for i in reversed(range(27))])
        self.assertIsNone(more['next_before'])

import unittest

from qa import exception_queue as queue


def line(i,**fields):
    row=dict(shop='s',account='store',customer_name='same',channel='t',order_type='type',
             client_code='001',entity='',goods_name='item',sku='012',unit='件',spec='30ml×2',
             order_no=f'j{i}',web_order_no=f'w{i}',line_id=str(i),barcode='003',_term=f'w{i}')
    return {**row,**fields}


class QueueTest(unittest.TestCase):
    def test_strict_grouping(self):
        for k in ('shop','client_code','sku','unit','spec','barcode','goods_name'):
            self.assertEqual(len(queue._cards('quote',[line(1),line(2,**{k:'different'})])),2,k)
        for k in ('shop','client_code','sku','unit'):
            self.assertEqual(len(queue._cards('quote',[line(i,**{k:''}) for i in range(2)])),2,k)
        self.assertEqual(len(queue._cards('customer',[line(1),line(2,shop='other')])),2)
        self.assertEqual(len(queue._cards('customer',[line(1),line(2,client_code='002')])),2)
        self.assertEqual(len(queue._cards('customer',[line(i,shop='') for i in range(2)])),2)
        self.assertEqual(len(queue._cards('refund',[line(1),line(2,order_no='j1')])),2)
    def test_paging_and_exact_membership(self):
        rows=[line(i) for i in range(12)]+[line(12,shop='other')]
        groups=queue._cards('quote',rows)
        n,cards=queue._page(groups,'',0,'')
        self.assertEqual((n,cards[0]['lines'],cards[0]['order_no']),(2,12,''))
        gid=cards[0]['group']
        n,detail=queue._page(groups,'',10,gid)
        self.assertEqual((n,[r['order_no'] for r in detail]),(12,['j10','j11']))
        self.assertNotIn('_term',detail[0])
        self.assertEqual(queue._page(groups,'w12',0,gid),(0,[]))
        self.assertEqual(queue._page(groups,'w11',0,'')[1][0]['lines'],1)
        with self.assertRaises(ValueError):
            queue._page(queue._cards('customer',rows),'',0,gid)

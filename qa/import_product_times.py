"""Extract the master file creation date, excluding operator names, prices and contact fields."""
from pathlib import Path
import sys
from xml.etree import ElementTree as E
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from jky_local_catalog import ROOT,store
from qa import month_export
from qa import local_operations as ops


def read(path):
    records=[]
    with ZipFile(path) as book,book.open('xl/worksheets/sheet1.xml') as stream:
        columns=None
        for _,row in E.iterparse(stream):
            if not row.tag.endswith('}row'):continue
            if columns is None:
                columns={c.get('r').rstrip('0123456789'):''.join(c.itertext()).strip() for c in row}
                if not {'货品编号','建档时间'}<=set(columns.values()):raise ValueError('缺少货品档案字段')
            else:
                raw={}
                for c in row:
                    name=columns.get(c.get('r').rstrip('0123456789'))
                    if name not in ('货品编号','建档时间','条码'):continue
                    if c.get('t')=='s' or any(t.tag.endswith('}f') for t in c):raise ValueError('需要原始导出')
                    raw[name]=''.join(c.itertext()).strip()
                if raw.get('货品编号'):
                    records.append(dict(sku=raw['货品编号'],barcode=raw.get('条码',''),
                        created_at=month_export.serial(raw.get('建档时间'))))
            row.clear()
    if not records or len(records)>100000:raise ValueError('缺少商品或超出容量')
    return records


if __name__=='__main__':
    records=read(sys.argv[1])
    store(ROOT,'product-times.json',dict(format='goods-times.v1',rows=records))
    rows,_=ops._stock(ROOT,None,'产品管理',7,0)
    print('货品档案',len(records),'条，库存规格',len(rows),'个，准确取得建档时间',sum(bool(r['created_at']) for r in rows))

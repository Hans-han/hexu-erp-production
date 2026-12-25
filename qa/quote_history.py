"""Read quotation creation dates selected in the sales pricing console."""
import datetime as dt
import sys
from qa.jky_catalog_read import connect,quotes,save

def collect(read,dates):
 rows={}
 windows=[]
 def by_creation(method,p):
  p['gmtCreateBegin']=p.pop('expirydateBegin')
  p['gmtCreateEnd']=p.pop('expirydateEnd')
  return read(method,p)
 for day in sorted(set(dates)):
  quotes(by_creation,rows,windows,'gmtCreateBegin',day)
 save('history',list(rows.values()),windows=windows)
if __name__=='__main__':
 collect(connect(),[dt.date.fromisoformat(x) for x in sys.argv[1:]])

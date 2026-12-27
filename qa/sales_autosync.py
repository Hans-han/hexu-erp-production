"""Bounded, local-only resume for a single requested six-month period."""
import argparse
import datetime as dt
import fcntl,os,time,json,subprocess
from qa.half_sales import daypart,window,CACHE,api,snap
from qa.jky_catalog_read import connect
from qa.half_quotes import update,archives,QUOTE
from qa.sales_period import publish
from qa import jky_budget as meter

class Limit(Exception):pass

class Reader:
    def __init__(self,read,remaining=180):
        self.read=read
        self.remaining=remaining
    def __call__(self,method,params):
        if method not in (api.SALES,QUOTE):raise PermissionError
        if self.remaining<=0:raise Limit
        self.remaining-=1
        reply=self.read(method,params)
        if any(x in str(reply.get('msg','')) for x in ('最多调用','限流','次数上限','额度','套餐','付费')):
            raise Limit
        return reply

def run(period):
    first,last=period
    if not meter.budget(CACHE.parent)['history']:
        print('已到历史采集上限，保留实时业务预算')
        return False
    read=Reader(connect(history=True))
    try:
        for i in range((last-first).days+1):
            day=last-dt.timedelta(days=i)
            if not (CACHE/(str(day)+'-web.json')).is_file():daypart(read,day,1)
        # First close uncovered dates, then enrich Excel-only days with customer IDs.
        for i in range((last-first).days+1):
            day=last-dt.timedelta(days=i)
            if (CACHE/(str(day)+'-web.json')).is_file():daypart(read,day,1)
        update(read,first,last)
        archives(read,first,last)
    except (Limit,meter.Exhausted):
        print('已停止本轮，保留完整日',flush=True)
    finally:
        publish(True,period)
    checks=json.loads((CACHE/'archive.api').read_text())['checks'] if (CACHE/'archive.api').exists() else []
    return bool(checks and checks[0][0][:10]==str(first) and checks[-1][1][:10]==str(last) and (CACHE/'quotes.api').exists() and all((CACHE/(str(last-dt.timedelta(days=i))+'-1.json')).exists() for i in range((last-first).days+1)))

def selected_period(args, today):
    if args.start is None and args.end is None:
        return window(today)
    if args.start is None or args.end is None or not args.start <= args.end < today or (
            args.end - args.start).days > 183:
        raise ValueError('请指定完整、已结束且不超过 184 天的历史日期范围')
    return args.start, args.end


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', type=dt.date.fromisoformat)
    parser.add_argument('--end', type=dt.date.fromisoformat)
    parser.add_argument('--resume-daily', action='store_true')
    args = parser.parse_args(argv)
    try:
        period = selected_period(args, snap._now().date())
    except ValueError as exc:
        parser.error(str(exc))
    CACHE.mkdir(exist_ok=True,mode=0o700)
    if CACHE.is_symlink() or CACHE.stat().st_mode&0o077:raise PermissionError
    with open(CACHE/'.sync.lock','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if not args.resume_daily:
            run(period)
            return
        for _ in range(7):
            now=snap._now()
            wake=dt.datetime.combine(now.date()+dt.timedelta(days=1),dt.time(9,10))
            print('下次尝试',wake,flush=True)
            while snap._now()<wake:time.sleep(min(300,max(1,(wake-snap._now()).total_seconds())))
            try:
                if run(period):break
            except (RuntimeError,PermissionError,subprocess.TimeoutExpired):
                print('本地授权不可用，已暂停',flush=True)
                break
            except (ValueError,OSError,KeyError,TypeError) as exc:
                print('保留上次结果',type(exc).__name__,flush=True)
if __name__=='__main__':main()

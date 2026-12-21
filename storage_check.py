"""Run on a snapshot. Never display names, credentials, paths or file contents."""
import json
import sys
from contextlib import closing
from pathlib import Path

import dbtools


def inspect(path):
    with closing(dbtools.readonly(path)) as db:
        db.execute('BEGIN')
        dbtools.verify(db)
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        report = {'mode':db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()[0],
                  'database_bytes':path.stat().st_size, 'tables':{}, 'external_files_checked':False,
                  'deletion_authorized':False}
        for name in ('erp_users','portal_users','erp_trace','sd_changes','invoice_name_log',
                     'sd_name_rules','sd_lines','finance_uploads','finance_objects','product_sources',
                     'job_reports','tr_orders','ad_spend'):
            report['tables'][name]=db.execute('SELECT COUNT(*) FROM '+name).fetchone()[0] if name in tables else None
        report['attachments_bytes']={}
        for table, column in [('finance_objects','body'),('product_sources','blob'),('job_reports','payload')]:
            if table in tables:
                report['attachments_bytes'][table]=db.execute(
                    f'SELECT coalesce(sum(length({column})),0) FROM {table}').fetchone()[0]
        if 'finance_uploads' in tables:
            report['metadata_only']=db.execute('SELECT count(*) FROM finance_uploads WHERE object_id IS NULL').fetchone()[0]
        return report


if __name__=='__main__':
    if len(sys.argv)!=2:
        sys.exit('storage_check.py SNAPSHOT')
    print(json.dumps(inspect(Path(sys.argv[1])),indent=2))

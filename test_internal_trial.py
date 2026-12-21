import json, os, secrets, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
import server, internal_trial, finance_files, oss_archive

class Trial(unittest.TestCase):
    def test_staff_archive(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,ERP_DB=tmp+'/data.db',
                ERP_DEMO='0',ERP_ADMIN_PASSWORD=secrets.token_urlsafe(24),ERP_FINANCE_FILES_MIB='1'):
            server.initialize()
            root=Path(tmp)
            internal_trial.prepare(root/'private')
            hashes=json.loads((root/'private/staff.json').read_text())
            with closing(server.connect()) as db:
                internal_trial.apply(db,hashes)
                with self.assertRaises(ValueError):
                    internal_trial.apply(db,hashes)
                self.assertEqual(db.execute("SELECT count(*) FROM portal_users").fetchone()[0],0)
                self.assertEqual(dict(db.execute("SELECT name,job FROM erp_users JOIN erp_job_roles ON user_id=id")),internal_trial.STAFF)
                self.assertEqual(db.execute("SELECT count(*) FROM erp_trace WHERE action='CLI internal_trial'").fetchone()[0],5)
                def put(body):
                    with db:
                        finance_files.record(db,dict(name='pilot04'),'names','a.csv','test',body)
                put(b'abc')
                put(b'abc')
                with self.assertRaises(ValueError):
                    put(b'x'*1048576)
                self.assertEqual(db.execute("SELECT count(*) FROM finance_objects").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT count(*) FROM finance_uploads").fetchone()[0],2)
            receipt=oss_archive.prepare(server.dbpath(),root/'backup')
            oss_archive.restore(str(root/'backup'),receipt,root/'out','finance',1)
            self.assertEqual((root/'out').read_bytes(),b'abc')
            oss_archive.restore(str(root/'backup'),receipt,root/'restored')
            import storage_check
            result=storage_check.inspect(root/'backup'/'erp.sqlite3')
            self.assertEqual(result['attachments_bytes']['finance_objects'],3)
            self.assertEqual(result['tables']['erp_users'],6)
            self.assertEqual(result['metadata_only'],0)
            self.assertFalse(result['deletion_authorized'])

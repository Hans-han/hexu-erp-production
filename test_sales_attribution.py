"""Sales attribution uses real sales-desk routing and an isolated local snapshot."""
import json
import sqlite3
import unittest

import test_sales_desk as fixture


class AttributionTests(unittest.TestCase):
    setUp = fixture.DeskTests.setUp
    publish = fixture.DeskTests.publish
    read = fixture.DeskTests.read
    write = fixture.DeskTests.write
    line = fixture.DeskTests.line

    def update(self, who=fixture.FIN, **changes):
        return self.write('attribution', who, **dict(
            dict(owner='小王', spend=325, evidence='账户 A · 11月7日 · 2%'), **changes))

    def test_save_clear_and_real_zero(self):
        self.line()
        original = self.read()
        result = self.update()
        self.assertEqual(result['version'], original['version'] + 1)
        self.assertEqual(self.read()['totals'], original['totals'])
        self.assertEqual(self.read()['line']['attribution']['spend'], 325)
        self.assertNotIn('evidence', self.read(who=fixture.OPS)['line']['attribution'])
        actor, payload = self.db.execute(
            "SELECT actor,payload FROM sd_changes WHERE action='attribution'").fetchone()
        self.assertEqual(actor, fixture.FIN['name'])
        self.assertEqual(json.loads(payload)['line_id'], fixture.LINE)
        self.update(spend=0)
        self.assertEqual(self.read()['line']['attribution']['spend'], 0)
        self.update(spend=None, evidence='')
        self.assertIsNone(self.read()['line']['attribution']['spend'])
        with self.assertRaisesRegex(ValueError, '归属'):
            self.line(client='其他客户')
        self.update(owner='', spend=None, evidence='')
        self.assertNotIn('attribution', self.read()['line'])
        with self.assertRaisesRegex(ValueError, '核价依据'):
            self.line(client='其他客户')
        self.line(client='其他客户',note='新客户报价已核对')

    def test_validation_permission_and_stale_version(self):
        with self.assertRaisesRegex(ValueError, '核价'):
            self.update()
        self.line()
        for who in (fixture.OPS, fixture.VIEW):
            with self.assertRaises(PermissionError):
                self.update(who)
        for changes in (dict(spend=True), dict(spend=-1), dict(spend=0.25),
                        dict(spend=None), dict(evidence=' '), dict(version=0)):
            with self.assertRaises(ValueError):
                self.update(**changes)
        with self.assertRaises(ValueError):
            self.write('attribution', owner='销售')
        self.assertNotIn('attribution', self.read()['line'])

    def test_snapshot_hold_and_closed_period(self):
        self.line()
        self.publish(qty=5)
        with self.assertRaisesRegex(ValueError, '有变'):
            self.update()
        self.publish()
        with self.db:
            self.db.execute("UPDATE fin_control SET closed_through=?", (fixture.DAY,))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '关闭'):
            self.update()
        self.assertNotIn('attribution', self.read()['line'])

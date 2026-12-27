"""Offline checks using temporary workbooks with synthetic account IDs."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from jobs import xlsx
from qa.fangzhou_spend_import import read


HEADER = ['日期', '账户ID', '账户名称', '公司ID', '公司名称', '代理商账户ID',
          '昨日总消耗', '消耗', '赠款消耗', '非赠款消耗']
DAY = '2026-12-27'
ACCOUNT = '9007199254740993'
AGENT = '9007199254740995'


def row(**changes):
    values = dict(zip(HEADER, [DAY, ACCOUNT, '甲店', 1234567890, '甲公司', AGENT,
                               80, '0.29', 0, 0]))
    return dict(values, **changes)


def save(path, rows, header=HEADER):
    path.write_bytes(xlsx(header, [[r[k] for k in header] for r in rows]))


def replace_xml(path, old, new):
    with zipfile.ZipFile(BytesIO(path.read_bytes())) as src, zipfile.ZipFile(path, 'w') as dest:
        for entry in src.namelist():
            data = src.read(entry)
            if entry.endswith('sheet1.xml'):
                if old not in data:
                    raise AssertionError('test cell missing')
                data = data.replace(old, new)
            dest.writestr(entry, data)


class FangzhouSpendTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.paths = [Path(folder.name) / f'营销投放数据-{name}-账户列表-123_1 (1).xlsx'
                      for name in ('巨量千川-竞价(整体（不含标准）)',
                                   '巨量千川商品-竞价(整体（不含标准）)', '巨量千川-竞价(标准投放)')]
        for path in self.paths:
            save(path, [row()])

    def test_exact_join_across_days_reordered_rows_and_columns(self):
        other = row(账户ID='9007199254740992', 消耗='10.1')
        yesterday = row(日期='2026-12-26', 公司ID=33, 公司名称='乙公司', 消耗=0)
        live, goods, standard = self.paths
        save(live, [row(), other, yesterday])
        save(goods, [other, yesterday, row(消耗=2.11)], HEADER[::-1])
        save(standard, [yesterday, row(消耗=1), other])
        replace_xml(live, b'<v>1234567890</v>', b'<v>1.23456789E9</v>')
        result = read(*self.paths)
        self.assertEqual(result['agent_id'], AGENT)
        self.assertEqual(set(result['days']), {DAY, '2026-12-26'})
        today = result['days'][DAY]
        self.assertEqual(today[ACCOUNT], dict(name='甲店', company_id='1234567890', customer='甲公司',
                                             live_cents=29, goods_cents=211, standard_cents=100))
        self.assertEqual(today[other['账户ID']]['standard_cents'], 1010)
        self.assertEqual(result['days']['2026-12-26'][ACCOUNT]['company_id'], '33')

    def test_sources_must_be_distinct_and_valid(self):
        live, goods, standard = self.paths
        for files in [(goods, live, standard), (live, live, standard), (live, standard, goods)]:
            with self.assertRaises(ValueError):
                read(*files)
        goods.write_bytes(b'{"error":"rate limit"}')
        with self.assertRaises(ValueError):
            read(*self.paths)

    def test_reject_missing_duplicate_inconsistent_or_invalid_values(self):
        for rows in ([], [row(), row()], [row(日期='2026-12-26')], [row(账户ID='123')],
                     [row(), row(账户ID='123')], [row(代理商账户ID='22')],
                     [row(), row(账户ID='123', 代理商账户ID='22')],
                     [row(公司ID=55)], [row(公司名称='乙公司')], [row(账户名称='乙店')],
                     [row(账户ID=int(ACCOUNT))], [row(代理商账户ID=int(AGENT))],
                     [row(消耗='0.001')], [row(消耗='-1')], [row(消耗='')],
                     [row(消耗='1.25', 公司ID=1234.9)], [row(日期='2026-02-30')]):
            with self.subTest(rows=rows):
                save(self.paths[1], rows)
                with self.assertRaises(ValueError):
                    read(*self.paths)

    def test_never_guess_consumption_from_other_columns_or_formula_cache(self):
        for header in (HEADER + ['消耗'], [key for key in HEADER if key != '消耗']):
            save(self.paths[0], [row()], header)
            with self.assertRaises(ValueError):
                read(*self.paths)
        save(self.paths[0], [row(消耗=32)])
        replace_xml(self.paths[0], b'<v>32</v>', b'<f>16+16</f><v>32</v>')
        with self.assertRaises(ValueError):
            read(*self.paths)


if __name__ == '__main__':
    unittest.main()

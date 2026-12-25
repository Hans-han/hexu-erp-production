import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import jobs
import tax_workbook
import local_archive as archive


def upload(raw=b'v1', name='合同.txt'):
    return dict(name=name, content=base64.b64encode(raw).decode('ascii'))


class LocalArchive(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'private'
        self.path = self.root / 'archive.sqlite3'

    def call(self, action, actor='甲', **payload):
        return archive.handle(self.root, actor, dict(action=action, **payload))

    def create(self, **kw):
        return self.call('save', title='样品供货协议', kind='合同', **kw)['item']

    def test_offline_reopen_search_and_permissions(self):
        doc = self.create(orders=[' A01 ', 'A01', 'b02'], invoices=['000123'], party='甲供应商',
                          batch='开票-23', note='付款\n需确认', file=upload())
        self.assertIsNotNone(datetime.fromisoformat(doc['updated']).tzinfo)
        self.assertEqual(doc['orders'], ['A01', 'b02'])
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        for term in ['甲供应商', 'a01', 'Ｂ０２', '000123', '开票-23', '付款', '合同.txt', '样品 b02 000123']:
            self.assertEqual(self.call('list', q=term)['items'], [doc])
        self.assertFalse(self.call('list', q='乙供应商')['items'])
        self.assertNotIn('content', doc)
        second = subprocess.check_output([sys.executable, '-B', '-c',
            "import json,sys,local_archive; print(json.dumps(local_archive.handle(sys.argv[1],'甲',dict(action='list'))))",
            str(self.root)], cwd=Path(__file__).resolve().parent)
        self.assertEqual(json.loads(second)['items'], [doc])

    def test_pending_revisions_dedup_history_and_read_events(self):
        sent = self.create()
        self.assertEqual((sent['version'], sent['size'], sent['filename']), (0, 0, ''))
        key = sent['id']
        with self.assertRaises(ValueError):
            self.call('read', id=key, purpose='download', version=1)
        first = self.call('save', id=key, expected=sent['updated'], file=upload())['item']
        dupe = self.call('save', id=key, expected=first['updated'], file=upload())['item']
        self.assertEqual(first, dupe)
        second = self.call('save', id=key, expected=first['updated'], file=upload(b'v2'))['item']
        third = self.call('save', id=key, expected=second['updated'], orders=['销售单-01'])['item']
        self.assertEqual(third['version'], 2)
        self.create(orders=['销售单-02'], file=upload(b'v2', '另一名称.txt'))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM objects').fetchone()[0], 2)
        for v, purpose in [(1, 'preview'), (2, 'download')]:
            response = self.call('read', id=key, purpose=purpose, version=v)
            self.assertEqual(response['content'], upload(f'v{v}'.encode('ascii'))['content'])
            self.assertEqual(response['mime'], 'text/plain')
        record = self.call('detail', id=key)
        self.assertEqual(record['item'], third)
        self.assertEqual([v['version'] for v in record['versions']], [2, 1])
        self.assertNotIn('content', json.dumps(record))
        self.assertEqual([e['action'] for e in record['events']],
                         ['下载 · V2', '预览 · V1', '修改资料', '更新原件 · V2', '上传原件 · V1', '新建资料'])

    def test_prevent_unauthorised_access_to_every_version(self):
        doc = self.create(file=upload())
        self.assertFalse(self.call('list', actor='乙')['items'])
        for action, data in [('detail', {}), ('read', dict(version=1, purpose='download')),
                             ('save', dict(note='资料', expected=doc['updated'])),
                             ('archive', dict(archived=True, expected=doc['updated']))]:
            with self.assertRaisesRegex(ValueError, '访问权限'):
                self.call(action, actor='乙', id=doc['id'], **data)
        for who in ['', '  ', '甲 ', None, True]:
            with self.assertRaises(ValueError):
                self.call('list', actor=who)
        for payload in [{'action': 'list', 'actor': '甲'}, {'action': 'clear'},
                        {'action': 'detail', 'id': True}, {'action': 'list', 'root': '/tmp'},
                        {'action': 'save', 'id': doc['id'], 'note': '丢失版本'}]:
            with self.assertRaises(ValueError):
                archive.handle(self.root, '乙', payload)
        self.assertEqual(self.call('list')['items'], [doc])

    def test_archive_and_restore_keep_file(self):
        doc = self.create(file=upload())
        key = doc['id']
        out = self.call('archive', id=key, archived=True, expected=doc['updated'])['item']
        self.assertTrue(out['archived'])
        self.assertEqual(self.call('read', id=key, version=1, purpose='download')['content'], upload()['content'])
        with self.assertRaisesRegex(ValueError, '恢复'):
            self.call('save', id=key, expected=out['updated'], title='误改')
        with self.assertRaisesRegex(ValueError, '变化'):
            self.call('archive', id=key, archived=False, expected=doc['updated'])
        restored = self.call('archive', id=key, archived=False, expected=out['updated'])['item']
        self.assertFalse(restored['archived'])
        self.assertEqual(restored['version'], 1)

    def test_two_windows_cannot_silently_overwrite_metadata(self):
        doc = self.create()
        def attempt(note):
            try:
                return self.call('save', id=doc['id'], expected=doc['updated'], note=note)['item']['note']
            except ValueError as exc:
                self.assertIn('变化', str(exc))
                return ''
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(attempt, ['窗口一', '窗口二']))
        self.assertEqual(results.count(''), 1)
        changed = self.call('list')['items'][0]
        self.assertEqual(changed['note'], ''.join(results))
        with self.assertRaisesRegex(ValueError, '变化'):
            self.call('save', id=doc['id'], expected=doc['updated'], file=upload())
        self.assertEqual(self.call('list')['items'], [changed])

    def test_invalid_upload_does_not_change_metadata_or_store_original(self):
        doc = self.create()
        bad = [upload(name=name) for name in ('../test.txt', '/x.txt', 'X:\\file.txt', 'x.txt\x00',
               'x.txt\u202e', 'x.xls', 'x.docx', 'x.pdf', 'x.pptx', 'x.xlsx', 'x.html',
               'x.jpg', 'x.webp', 'x.png', 'abc.svg', 'test.exe', 'a.txt/../../a.txt')]
        bad += [upload(b''), upload(b'\0\0'), dict(name='a.txt',content='!!!'),
                dict(name='a.txt', content='data:text/plain;base64,aGVsbG8='), upload(b'PK\x03\x04BAD','a.xlsx')]
        for file in bad:
            with self.subTest(filename=file['name']), self.assertRaises(ValueError):
                self.call('save', id=doc['id'], expected=doc['updated'], title='错误修改', file=file)
        with patch.object(archive, 'MAX_FILE', 3):
            with self.assertRaises(ValueError):
                self.create(file=upload(b'1234'))
        self.assertEqual(self.call('list')['items'], [doc])
        self.assertEqual(self.call('detail', id=doc['id'])['versions'], [])

    def test_xlsx_preview_uses_visible_sheet_and_preserves_zeroes(self):
        raw = jobs.xlsx(['票号', '含税金额'], [['00000000000123', '150.01']] * 39)
        item = self.create(file=upload(raw, '开票表.XLSX'))
        preview = self.call('read', id=item['id'], purpose='preview', version=1)
        self.assertEqual(preview['rows'][1], ['00000000000123', '150.01'])
        self.assertEqual(len(preview['rows']), 30)
        download = self.call('read', id=item['id'], purpose='download', version=1)
        self.assertNotIn('rows', download)
        self.assertEqual(base64.b64decode(download['content']), raw)

    def test_xlsx_preview_masks_hidden_values_and_formulas(self):
        seed = jobs.xlsx(['A','B','C'], [['purchase', 'value', 'formula']])
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(seed)) as original, zipfile.ZipFile(buf, 'w') as output:
            for path in original.namelist():
                body = original.read(path)
                if path == 'xl/worksheets/sheet1.xml':
                    start = body.index(b'<cols>')
                    body = body[:start] + (b'<cols><col min="2" max="2" hidden="1"/></cols>'
                        b'<sheetData><row r="1"><c r="A1"><v>123</v></c><c r="B1"><v>45</v></c>'
                        b'<c r="C1"><f>1+1</f><v>2</v></c></row>'
                        b'<row r="2" hidden="1"><c r="A2"><v>789</v></c></row></sheetData></worksheet>')
                output.writestr(path, body)
        item = self.create(file=upload(buf.getvalue(), '含公式.xlsx'))
        preview = self.call('read', id=item['id'], purpose='preview', version=1)
        self.assertEqual(preview['rows'], [['123', '', '（公式）']])

    def test_image_pdf_and_chinese_csv_are_preserved_byte_for_byte(self):
        pixel = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        for name, mime, raw in [('图片.png','image/png',pixel),
                                ('合同.pdf','application/pdf',b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n'),
                                ('明细.csv','text/csv','品名,数量\n山茶精华,2'.encode('gb18030'))]:
            doc = self.create(file=upload(raw, name))
            data = self.call('read', id=doc['id'], version=1, purpose='download')
            self.assertEqual(data['mime'], mime)
            self.assertEqual(base64.b64decode(data['content']),raw)

    def test_ooxml_checks_kind_and_forbids_unsafe_paths(self):
        def make(extra):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as doc:
                doc.writestr('[Content_Types].xml', '<types/>')
                doc.writestr('word/document.xml', '<document/>')
                if extra:
                    doc.writestr(extra, b'foo')
            return buf.getvalue()
        doc = self.create(file=upload(make(None), '合同.docx'))
        self.assertEqual(doc['version'], 1)
        for raw, name in [(make(None), 'x.xlsx'), (make('../bad'), 'x.docx'), (make('word/vbaProject.bin'), 'x.docx')]:
            with self.assertRaises(ValueError):
                self.create(file=upload(raw, name))

    def test_symlink_and_shared_root_refused(self):
        other = self.root.parent / 'other'
        other.mkdir(mode=0o700)
        os.symlink(other, self.root)
        with self.assertRaises(ValueError):
            self.call('list')
        self.root.unlink()
        self.root.mkdir(mode=0o700)
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            self.call('list')
        self.root.chmod(0o700)
        target = other / 'innocent'
        target.write_bytes(b'original')
        os.symlink(target, self.path)
        with self.assertRaises(ValueError):
            self.call('list')
        self.assertEqual(target.read_bytes(), b'original')

    def test_tax_bundle_real_xlsx_and_all_inputs_idempotent_per_actor_and_batch(self):
        record = dict(serial='10000000000000000001', kind='普票', buyer='演练购方',
                      buyer_tax_id='123456789012345678', product='演练商品', unit='件', spec='',
                      code='', quantity=3, price=Decimal('26'), amount=Decimal('78'), rate=Decimal('0.13'))
        generated = tax_workbook.build([record], general=True)
        source = dict(title='原始资料', kind='开票资料', orders=['SIM-0003'], invoices=['0123'],
                      batch='批次A', file=upload(name='收集记录.txt'))
        output = dict(source, title='结果', kind='开票表', file=upload(generated, '待补码草稿.xlsx'))
        def submit():
            return self.call('bundle', items=[source, output])['items']
        with ThreadPoolExecutor(2) as pool:
            first, second = list(pool.map(lambda n: submit(), range(2)))
        self.assertEqual(first, second)
        self.assertEqual(len(self.call('list')['items']), 2)
        report = self.call('read', id=first[1]['id'], purpose='preview', version=1)
        self.assertEqual(base64.b64decode(report['content']), generated)
        self.assertTrue(report['rows'])
        self.assertEqual(self.call('bundle', items=[dict(source, title='新标题')])['items'], [first[0]])
        for change in [dict(kind='合同'), dict(orders=['SIM-99']), dict(invoices=['0023']),
                       dict(batch='批次B'), dict(file=upload(name='新文件.txt')),
                       dict(file=upload(b'v2', '收集记录.txt'))]:
            self.call('bundle', items=[dict(source, **change)])
        self.assertEqual(len(self.call('list')['items']), 8)
        other = self.call('bundle', actor='乙', items=[source])['items'][0]
        self.assertNotEqual(other['id'], first[0]['id'])

    def test_invalid_bundle_rolls_back_binary_metadata_and_history(self):
        source = dict(title='原件', kind='开票资料', batch='A', file=upload())
        for items in [[], [source] * 41, [source, dict(source, batch='B')],
                      [source, dict(source, batch='')], [source, dict(source, file=None)],
                      [source, dict(source, id=1)], [source, dict(source, expected='1')],
                      [source, dict(source, file=upload(name='无效.pdf'))]]:
            with self.assertRaises(ValueError):
                self.call('bundle', items=items)
        self.assertEqual(self.call('list')['items'], [])
        with closing(sqlite3.connect(self.path)) as db:
            for table in ['versions', 'objects', 'events']:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)

    def test_corruption_is_reported_instead_of_silent_download(self):
        doc = self.create(file=upload())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE objects SET body=X'00'")
        with self.assertRaisesRegex(ValueError, '完整性'):
            self.call('read', id=doc['id'], version=1, purpose='download')


if __name__ == '__main__':
    unittest.main()

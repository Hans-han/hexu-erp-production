"""Offline, actor-scoped document storage. No network, OCR, or filesystem paths from clients."""
import base64
import binascii
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import unicodedata
from xml.etree import ElementTree
import zipfile
import zlib

MAX_FILE = 12 * 1024 * 1024
_MAX_FIELDS = {'brand':180, 'month':7, 'title': 180, 'kind': 40, 'party': 180, 'batch': 120, 'note': 3000}
_FIELDS = set(_MAX_FIELDS) | {'orders', 'invoices'}
_ACTIONS = {
    'list': {'q'}, 'bundle': {'items'}, 'detail': {'id'}, 'read': {'id', 'version', 'purpose'},
    'save': _FIELDS | {'id', 'file', 'expected','fromReport'}, 'archive': {'id', 'archived', 'expected'}
}
_MIME = {
    'pdf': 'application/pdf', 'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
    'webp': 'image/webp', 'txt': 'text/plain', 'csv': 'text/csv',
    'doc': 'application/msword', 'xls': 'application/vnd.ms-excel', 'ppt': 'application/vnd.ms-powerpoint',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}
_PARTS = {'docx': 'word/document.xml', 'xlsx': 'xl/workbook.xml', 'pptx': 'ppt/presentation.xml'}
_OLE = {'doc': ('WordDocument',), 'xls': ('Workbook', 'Book'), 'ppt': ('PowerPoint Document',)}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY, actor TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL,
    party TEXT NOT NULL, orders TEXT NOT NULL, invoices TEXT NOT NULL, batch TEXT NOT NULL,
    note TEXT NOT NULL, updated TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS docs_actor ON documents(actor,updated);
CREATE INDEX IF NOT EXISTS docs_batch ON documents(actor,batch);
CREATE TABLE IF NOT EXISTS document_labels (
    document INTEGER PRIMARY KEY REFERENCES documents(id), brand TEXT NOT NULL, month TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS objects (
    digest TEXT PRIMARY KEY, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS versions (
    document INTEGER REFERENCES documents(id), version INTEGER NOT NULL, filename TEXT NOT NULL,
    size INTEGER NOT NULL, mime TEXT NOT NULL, digest TEXT REFERENCES objects(digest),
    actor TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(document,version));
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, document INTEGER REFERENCES documents(id),
    actor TEXT NOT NULL, created TEXT NOT NULL, action TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_document ON events(document,id);
"""
_SELECT = """
SELECT d.*, l.brand,l.month,COALESCE(v.filename,'') AS filename, COALESCE(v.size,0) AS size
FROM documents d LEFT JOIN document_labels l ON l.document=d.id LEFT JOIN versions v ON v.document=d.id AND v.version=d.version
WHERE d.actor=?
"""


def _private_db(root):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077
            or (hasattr(os, 'getuid') and info.st_uid != os.getuid())):
        raise ValueError('请为资料空间选择当前用户独享的本机目录')
    target = root / 'archive.sqlite3'
    # Create with private permissions regardless of the web server's umask.
    for suffix in ('', '-journal', '-wal', '-shm'):
        file = root / (target.name + suffix)
        try:
            info = file.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077
                or (hasattr(os, 'getuid') and info.st_uid != os.getuid())):
            raise ValueError('资料库文件或权限异常，请检查本机资料目录')
    if not target.exists():
        try:
            target.touch(mode=0o600, exist_ok=False)
        except FileExistsError:  # Concurrent first-use creation.
            return _private_db(root)
    return target


def _stamp(last=''):
    now = datetime.now(timezone(timedelta(hours=8)))
    if last:
        now = max(now, datetime.fromisoformat(last) + timedelta(microseconds=1))
    return now.isoformat(timespec='microseconds')


def _text(val, limit, *, multiline=False):
    if not isinstance(val, str) or len(val) > limit:
        raise ValueError(f'资料字段应为文字，最多 {limit} 字')
    for c in val:
        if not c.isprintable() and c != '　' and not (multiline and c in '\r\n\t'):
            raise ValueError('资料字段含不可见字符，请检查后重试')
    return val.strip()


def _references(values):
    if not isinstance(values, list) or len(values) > 200:
        raise ValueError('请分别填写订单号和票号，每项最多关联 200 个')
    keys = [_text(v, 120) for v in values]
    if '' in keys:
        raise ValueError('关联编号不能为空')
    return list(dict.fromkeys(keys))


def _number(value):
    if type(value) is not int or not 0 < value < 2**53:
        raise ValueError('资料编号或版本号无效')
    return value


def _office(raw, ext):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as pkg:
            entries = pkg.infolist()
            names = {p.filename for p in entries}
            if (len(entries) > 8000 or len(names) != len(entries) or
                    not {'[Content_Types].xml', _PARTS[ext]} <= names):
                return False
            for p in entries:
                if (p.flag_bits & 1 or p.compress_type not in (0, 8)
                        or p.filename.startswith('/') or '\\' in p.filename
                        or '..' in p.filename.split('/') or p.filename.lower().endswith('vbaproject.bin')):
                    return False
            for key in ('[Content_Types].xml', _PARTS[ext]):
                with pkg.open(key) as stream:
                    if b'<' not in stream.read(160):
                        return False
            return True
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError, zlib.error):
        return False


def _matches(raw, ext):
    if ext in _PARTS:
        return raw.startswith(b'PK\x03\x04') and _office(raw, ext)
    if ext in _OLE:
        return raw.startswith(bytes.fromhex('D0CF11E0A1B11AE1')) and any(
            name.encode('utf-16le') + b'\0\0' in raw for name in _OLE[ext])
    if ext == 'pdf':
        return raw.startswith(b'%PDF-') and b'%%EOF' in raw[-1024:]
    if ext in ('csv', 'txt'):
        for encoding in ('utf-8-sig', 'gb18030'):
            try:
                return '\0' not in raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return False
    from products import image_type
    try:
        return image_type(raw) == _MIME[ext]
    except ValueError:
        return False


def _file(value):
    if not isinstance(value, dict) or set(value) != {'name', 'content'}:
        raise ValueError('请提供文件名和原件内容')
    filename = _text(value['name'], 255)
    ext = Path(filename).suffix[1:].lower()
    if (ext not in _MIME or filename.startswith('.') or any(c in filename for c in '/\\:')
            or len(filename.encode()) > 255):
        raise ValueError('文件名或格式不支持，请使用文档、表格、常见图片或纯文本')
    encoded = value['content']
    if not isinstance(encoded, str) or not encoded or len(encoded) > 4 * ((MAX_FILE + 2) // 3):
        raise ValueError('原件不能为空，单个文件不能超过 12 MiB')
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('文件内容编码异常，请重新选择') from None
    if not raw or len(raw) > MAX_FILE or not _matches(raw, ext):
        raise ValueError('文件格式与扩展名不符，或原件不完整')
    return filename, raw, _MIME[ext], hashlib.sha256(raw).hexdigest()


def _preview_xlsx(raw):
    # Never execute formulas or resolve external references. Oversize workbooks
    # remain available for download; text previews are deliberately bounded.
    from invoice_import import _sheet_path, _text as cell_text, _xml, _zero_widths
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            if sum(p.file_size for p in book.infolist()) > 8 * 1024 * 1024:
                return []
            path = _sheet_path(book)
            strings = ([cell_text(x)[:140] for x in _xml(book, 'xl/sharedStrings.xml').findall('{*}si')]
                       if 'xl/sharedStrings.xml' in book.namelist() else [])
            widths = _zero_widths(book)
            sheet = _xml(book, path)
            hidden = set()
            for column in sheet.iterfind('{*}cols/{*}col'):
                if column.get('hidden') in ('1', 'true'):
                    start, end = int(column.get('min', '1')), int(column.get('max', '12'))
                    hidden.update(range(max(0, start - 1), min(end, 12)))
            rows = []
            for row in sheet.iterfind('{*}sheetData/{*}row'):
                if row.get('hidden') in ('1', 'true'):
                    continue
                data = []
                for cell in row.iterfind('{*}c'):
                    address = cell.get('r')
                    col = len(data)
                    if address:
                        if not re.fullmatch('[A-L][0-9]+', address):
                            continue
                        col = ord(address[0]) - 65
                    if col >= 12:
                        break
                    if col in hidden:
                        data.extend([''] * (col + 1 - len(data)))
                        continue
                    kind = cell.get('t', 'n')
                    text = cell.findtext('{*}v', '')
                    if cell.find('{*}f') is not None:
                        text = '（公式）'
                    elif kind == 's':
                        text = strings[int(text)] if text.isdecimal() else ''
                    elif kind == 'inlineStr':
                        node = cell.find('{*}is')
                        text = cell_text(node) if node is not None else ''
                    elif kind == 'n' and text.isdigit():
                        text = text.zfill(widths.get(cell.get('s'), 0))
                    data.extend([''] * (col + 1 - len(data)))
                    data[col] = text[:140]
                rows.append(data)
                if len(rows) >= 30:
                    break
            return rows
    except (KeyError, IndexError, ValueError, ElementTree.ParseError, OSError, LookupError,
            zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError):
        return []


def classify(meta,filename,stamp):
    name=meta['title']+' '+filename.rsplit('.',1)[0]
    for field,label in [('brand','品牌'),('party','客户|供应商')]:
        values=set(re.findall(r'(?:^|[ _，,;；【])(?:'+label+r')[:：=]([^ _，,;；】]{1,180})(?=$|[ _，,;；】])',name))
        if not meta.get(field):
            meta[field]=values.pop() if len(values)==1 else ''
    if not meta.get('month'):
        months={y+'-'+m.zfill(2) for y,m in re.findall(r'(?<!\d)(20\d{2})[-年./_]?(1[0-2]|0?[1-9])(?!\d)',name)}
        meta['month']=months.pop() if len(months)==1 else stamp[:7]
    if meta.get('kind') in ('其他','自动识别'):
        kinds={k for k,pat in [('进项发票','进项票|进项发票'),('销项发票','销项票|销项发票'),
            ('开票资料','开票核对稿|开票资料'),('合同','合同|协议书'),('回款凭证','回款凭证|银行回单'),
            ('物流单据','物流单|运单|快递单'),('商品资料','商品资料|商品档案'),
            ('系统生成报表','经营报告|销售订单 · 按|订单趋势')] if re.search(pat,name)}
        meta['kind']=kinds.pop() if len(kinds)==1 else '其他'


def _item(row):
    result = dict(row)
    if result['month'] is None:
        classify(result,result['filename'],result['updated'])
    for field in ('orders', 'invoices'):
        result[field] = json.loads(result[field])
    result['archived'] = bool(result['archived'])
    return result


def _get(db, actor, key):
    row = db.execute(_SELECT + ' AND d.id=?', (actor, _number(key))).fetchone()
    if row is None:
        raise ValueError('找不到资料或没有访问权限')
    return _item(row)


def _log(db, key, actor, action, when):
    db.execute('INSERT INTO events(document,actor,created,action) VALUES(?,?,?,?)',
               (key, actor, when, action))


def _metadata(payload, previous):
    meta = {k: _text(payload.get(k, previous.get(k, '')), limit, multiline=k == 'note')
            for k, limit in _MAX_FIELDS.items()}
    if meta['month'] and not re.fullmatch(r'20[0-9]{2}-(0[1-9]|1[0-2])',meta['month']):
        raise ValueError('月份格式应为 YYYY-MM')
    if not meta['title'] or not meta['kind']:
        raise ValueError('请填写资料名称和分类')
    for key in ('orders', 'invoices'):
        meta[key] = _references(payload.get(key, previous.get(key, [])))
    return meta


def _save(db, actor, old, meta, upload,from_report=False):
    previous = old or {}
    if not old:
        manual=meta['kind']=='其他'
        if from_report:
            meta['month']=meta['month'] or _stamp()[:7]
        else:classify(meta,upload[0] if upload else '',_stamp())
        if manual:meta['kind']='其他'
    elif not meta['month']:meta['month']=old['month']
    changed = any(previous.get(k) != v for k, v in meta.items())
    version = previous.get('version', 0)
    if upload and version:
        digest = db.execute('SELECT digest FROM versions WHERE document=? AND version=?',
                            (old['id'], version)).fetchone()[0]
        if digest == upload[3]:
            upload = None
    if not changed and not upload:
        return old
    if upload:
        version += 1
    when = _stamp(previous.get('updated'))
    data = (meta['title'], meta['kind'], meta['party'], json.dumps(meta['orders'], ensure_ascii=False),
            json.dumps(meta['invoices'], ensure_ascii=False), meta['batch'], meta['note'], when, version)
    if old:
        key = old['id']
        db.execute('''UPDATE documents SET title=?,kind=?,party=?,orders=?,invoices=?,batch=?,
                      note=?,updated=?,version=? WHERE id=? AND actor=?''', (*data, key, actor))
    else:
        key = db.execute('''INSERT INTO documents
            (title,kind,party,orders,invoices,batch,note,updated,version,actor)
            VALUES(?,?,?,?,?,?,?,?,?,?)''', (*data, actor)).lastrowid
    db.execute('INSERT OR REPLACE INTO document_labels(document,brand,month) VALUES(?,?,?)',
               (key,meta['brand'],meta['month']))
    if changed:
        _log(db, key, actor, '修改资料' if old else '新建资料', when)
    if upload:
        name, raw, mime, digest = upload
        db.execute('INSERT OR IGNORE INTO objects(digest,body) VALUES(?,?)', (digest, raw))
        db.execute('''INSERT INTO versions(document,version,filename,size,mime,digest,actor,created)
                      VALUES(?,?,?,?,?,?,?,?)''', (key, version, name, len(raw), mime, digest, actor, when))
        _log(db, key, actor, ('上传原件' if version == 1 else '更新原件') + f' · V{version}', when)
    return _get(db, actor, key)


def _bundle(db, actor, items):
    # Save each source and the output in the same write transaction. Retries
    # must not duplicate documents, including after manual edits to titles.
    if not isinstance(items, list) or not 1 <= len(items) <= 40:
        raise ValueError('每批应包含 1 至 40 份资料')
    batch, result = '', []
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict) or item.keys() - _FIELDS - {'file'} or 'file' not in item:
            raise ValueError(f'第 {i} 份资料应包含原件和资料信息')
        meta = _metadata(item, {})
        if not meta['batch'] or (batch and batch != meta['batch']):
            raise ValueError('资料批次不能为空，同次归档应属于同一批次')
        batch = meta['batch']
        upload = _file(item['file'])
        match = db.execute('''SELECT d.id FROM documents d JOIN versions v ON v.document=d.id
            WHERE d.actor=? AND d.batch=? AND d.kind=? AND d.orders=? AND d.invoices=?
            AND v.filename=? AND v.digest=? ORDER BY d.archived,d.id LIMIT 1''',
            (actor, batch, meta['kind'], json.dumps(meta['orders'], ensure_ascii=False),
             json.dumps(meta['invoices'], ensure_ascii=False), upload[0], upload[3])).fetchone()
        result.append(_get(db, actor, match[0]) if match else _save(db, actor, None, meta, upload))
    return {'items': result}


def _run(db, actor, action, payload, upload):
    if action == 'bundle':
        return _bundle(db, actor, payload.get('items'))
    if action == 'list':
        items = [_item(r) for r in db.execute(_SELECT + ' ORDER BY d.updated DESC,d.id DESC', (actor,))]
        q = unicodedata.normalize('NFKC', _text(payload.get('q', ''), 180)).casefold().split()
        if q:
            def matches(doc):
                text = ' '.join([doc[k] for k in _MAX_FIELDS] + [doc['filename']] + doc['orders'] + doc['invoices'])
                text = unicodedata.normalize('NFKC', text).casefold()
                return all(term in text for term in q)
            items = [d for d in items if matches(d)]
        return {'items': items}
    if action == 'save' and 'id' not in payload:
        if 'expected' in payload and payload['expected'] is not None:
            raise ValueError('请确认要修改的资料')
        return {'item': _save(db, actor, None, _metadata(payload, {}), upload,payload.get('fromReport') is True)}
    key = payload.get('id')
    doc = _get(db, actor, key)
    if action in ('save', 'archive'):
        if payload.get('expected') != doc['updated']:
            raise ValueError('资料已变化，请重新打开后再操作')
        if action == 'archive':
            flag = payload.get('archived')
            if type(flag) is not bool:
                raise ValueError('请指定归档或恢复')
            if doc['archived'] != flag:
                when = _stamp(doc['updated'])
                db.execute('UPDATE documents SET archived=?,updated=? WHERE id=? AND actor=?',
                           (flag, when, key, actor))
                _log(db, key, actor, '归档' if flag else '恢复', when)
            return {'item': _get(db, actor, key)}
        if doc['archived']:
            raise ValueError('请先恢复已归档的资料再修改')
        return {'item': _save(db, actor, doc, _metadata(payload, doc), upload)}
    if action == 'detail':
        versions = db.execute('''SELECT version,filename,size,created,actor FROM versions
            WHERE document=? AND actor=? ORDER BY version DESC''', (key, actor))
        events = db.execute('''SELECT action,actor,created FROM events
            WHERE document=? AND actor=? ORDER BY id DESC''', (key, actor))
        return {'item': doc, 'versions': [dict(r) for r in versions], 'events': [dict(r) for r in events]}
    version = _number(payload.get('version'))
    purpose = payload.get('purpose')
    if purpose not in ('preview', 'download'):
        raise ValueError('请指定预览或下载')
    row = db.execute('''SELECT v.filename, v.mime, v.digest, o.body FROM versions v
        JOIN objects o ON o.digest=v.digest WHERE v.document=? AND v.actor=? AND v.version=?''',
                     (key, actor, version)).fetchone()
    if not row:
        raise ValueError('没有找到该版本的附件')
    raw = row['body']
    if hashlib.sha256(raw).hexdigest() != row['digest']:
        raise ValueError('原件完整性检查失败，请核对本机备份')
    result = dict(filename=row['filename'], content=base64.b64encode(raw).decode('ascii'), mime=row['mime'])
    if purpose == 'preview' and row['mime'] == _MIME['xlsx']:
        result['rows'] = _preview_xlsx(raw)
    _log(db, key, actor, ('预览' if purpose == 'preview' else '下载') + f' · V{version}', _stamp())
    return result


@contextmanager
def _transaction(root, *, readonly=False, timeout=8):
    with closing(sqlite3.connect(_private_db(root), timeout=timeout)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        db.executescript(_SCHEMA)
        db.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
        yield db


def save_scheduled(root, actor, batch, fields, file):
    """Internal worker only. Commit the receipt and document atomically.

    A new export can have a different digest after a crash or snapshot update.
    Neither a renamed document nor a user-edited batch should duplicate it.
    """
    if not actor or actor != _text(actor,180) or not batch or batch != _text(batch,120):
        raise ValueError('请确认资料归属和报表批次')
    meta = _metadata(dict(fields, kind='系统生成报表', batch=batch), {})
    upload = _file(file)
    # Called while the worker holds a short-lived authorization lock. Defer
    # contention to the scheduler instead of blocking other ERP operations.
    with _transaction(root, timeout=0.1) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS scheduled_reports(
            actor TEXT NOT NULL,batch TEXT NOT NULL,document INTEGER REFERENCES documents(id),
            PRIMARY KEY(actor,batch))''')
        prior = db.execute('SELECT document FROM scheduled_reports WHERE actor=? AND batch=?',
                           (actor,batch)).fetchone()
        if prior:
            return _get(db,actor,prior[0])
        item = _save(db,actor,None,meta,upload,from_report=True)
        db.execute('INSERT INTO scheduled_reports VALUES(?,?,?)',(actor,batch,item['id']))
        return item


def handle(root: Path, actor: str, payload: dict) -> dict:
    """The caller supplies an authenticated local actor and a dedicated private directory."""
    if not isinstance(actor, str) or not actor or actor != _text(actor, 180):
        raise ValueError('请先登录本机账号')
    action = payload.get('action') if isinstance(payload, dict) else None
    if not isinstance(action, str) or action not in _ACTIONS or payload.keys() - _ACTIONS[action] - {'action'}:
        raise ValueError('本机资料操作无效')
    upload = _file(payload['file']) if action == 'save' and payload.get('file') is not None else None
    try:
        with _transaction(root,readonly=action in ('list','detail')) as db:
            return _run(db, actor, action, payload, upload)
    except (sqlite3.Error, OSError):
        raise ValueError('无法读写本机资料库，请检查目录权限、磁盘空间或稍后重试') from None

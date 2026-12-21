"""Private finance intake. No public download path, never use filenames as paths."""
import hashlib
import os

def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS finance_objects(
      id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE,
      body BLOB NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS finance_uploads(
      id INTEGER PRIMARY KEY, object_id INTEGER REFERENCES finance_objects(id),
      digest TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT NOT NULL,
      source TEXT NOT NULL, filename TEXT NOT NULL, size_bytes INTEGER NOT NULL,
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    CREATE INDEX IF NOT EXISTS finance_upload_time ON finance_uploads(created_at);
    """)

def record(db, who, kind, filename, source, raw):
    digest = hashlib.sha256(raw).hexdigest()
    limit = int(os.getenv('ERP_FINANCE_FILES_MIB','0'))
    # The caller owns the transaction. Take the write lock before counting bytes.
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    oid = None
    if limit > 0:
        row = db.execute('SELECT id FROM finance_objects WHERE digest=?',(digest,)).fetchone()
        if row:
            oid = row[0]
        else:
            used = db.execute('SELECT COALESCE(SUM(length(body)),0) FROM finance_objects').fetchone()[0]
            if used + len(raw) > limit * 1048576:
                raise ValueError('财务原件存储已满，请管理员检查归档与容量后重试')
            oid = db.execute('INSERT INTO finance_objects(digest,body) VALUES(?,?)',
                             (digest,raw)).lastrowid
    db.execute("""INSERT INTO finance_uploads(object_id,digest,kind,actor,source,filename,size_bytes)
                  VALUES(?,?,?,?,?,?,?)""",(oid,digest,kind,who['name'],source,filename,len(raw)))

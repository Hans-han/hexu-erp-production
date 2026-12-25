"""Display the exact sales-channel text from a verified local Jackyun order export."""
import json
import os
from pathlib import Path
import re
import stat

import order_snapshot as snap

SOURCE = 'orders-export.sqlite3'
FILE = 'orders-export-channels.json'
MAX_SIZE = 128_000
KEY = re.compile(r'JKY-[0-9a-f]{64}')


def fingerprint(path):
    p = Path(path)
    parent = p.parent.lstat()
    info = p.lstat()
    if (p.name != SOURCE or not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o077 or not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError('仅适用于本人私有的吉客云订单导出快照')
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def channel_key(label):
    return snap.source_key('jackyun.sale.export', 'channel', label)


def load(path, observed_at):
    """Do not reuse another export's metadata, or expose it in production."""
    if os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance' or not path or not observed_at:
        return {}
    try:
        p = Path(path)
        identity = fingerprint(p)
        fd = os.open(p.parent / FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as f:
            s = os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077 or s.st_nlink != 1 or s.st_size > MAX_SIZE:
                return {}
            raw = json.loads(f.read(MAX_SIZE + 1))
        labels = raw['labels']
        if (raw['observed_at'] != observed_at or raw['snapshot'] != identity or not isinstance(labels, dict)
                or not all(KEY.fullmatch(key) and isinstance(label, str) and 0 < len(label) <= 180
                           and label.isprintable() and label == label.strip() and channel_key(label) == key
                           for key, label in labels.items())):
            return {}
        return labels if identity == fingerprint(p) else {}
    except (OSError, ValueError, TypeError, KeyError):
        return {}

"""Issue a release manifest only after employee tests pass on the indexed files."""
import hashlib
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def forbid_private(path):
    # Git ignores are advisory. Refuse even a force-added local build or observations.
    name = path.casefold()
    if (name.startswith(('ui-preview/web-acceptance/', 'data/'))
            or name in ('qa/receipt_observations.py','qa/verified_channels.py','test_verified_channels.py')
            or Path(name).name.startswith(('fangzhou-material-','fangzhou-history-','fangzhou-promotions.'))
            or Path(name).name=='fangzhou-video-library-observation.json'
            or Path(name).name in ('verified-channels.json','quote-console-audit.json')
            or Path(name).name in ('paired-checks.json','paired-documents.json','receipt-api-review.json', 'receipt-observations.json', 'purchase-invoice-probe.json')):
        raise SystemExit('正式版本禁止纳入本机抽查文件、验收构建或私有数据')


def manifest():
    tree = git('write-tree').decode().strip()
    files = {}
    for row in git('ls-tree', '-rz', tree).split(b'\0'):
        if not row:
            continue
        meta, name = row.split(b'\t', 1)
        mode, kind, oid = meta.split()
        forbid_private(name.decode())
        file = ROOT / name.decode()
        if kind != b'blob' or mode not in (b'100644', b'100755') or file.is_symlink():
            raise SystemExit(f'不支持的文件类型 {file}')
        content = file.read_bytes()
        digest = hashlib.sha1(b'blob %d\0' % len(content) + content).hexdigest().encode()
        if digest != oid:
            raise SystemExit(f'请先核对未暂存的修改 {file}')
        files[name] = hashlib.sha256(content).digest()
    if git('ls-files', '--others', '--exclude-standard', '--', 'ui-preview'):
        raise SystemExit('预览目录含未纳入发布的文件，请先核对')
    signature = hashlib.sha256()
    for name in sorted(files):
        signature.update(name + b'\0' + files[name])
    return tree, len(files), signature.hexdigest()


if __name__ == '__main__':
    before = manifest()
    subprocess.run(['npm', 'run', 'verify:release'], cwd=ROOT/'ui-preview', check=True)
    subprocess.run(['python3', '-B', 'ui-preview/tests/invoice_e2e.py'], cwd=ROOT, check=True)
    if manifest() != before:
        raise SystemExit('验收期间文件已变化，需要重新检查')
    print('verified', *before)

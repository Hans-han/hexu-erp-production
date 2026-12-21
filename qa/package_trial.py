"""Build a disposable Mac sample from the local application and verified web assets only."""
import argparse
import ast
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[1]
FIXED=('qa/p0_check.py','qa/p0_wsgi.py','启动禾序ERP专项验收.command','一键检查五项P0.command',
       'docs/P0本机验收.md','qa/__init__.py','qa/WechatText.swift','启动禾序ERP全系统演练.command',
       '启动含AI选项的本地演练.command','启动微信收单.command',
       'docs/品名校对模板.csv','docs/交付验收_20261221.md','docs/全系统演练与交付.md')
TITLE='禾序ERP_P0本机验收'


def modules():
    todo=['qa/full_erp.py','server.py','dbtools.py']
    seen=set()
    while todo:
        name=todo.pop()
        if name in seen:
            continue
        if name.startswith(('test_', 'internal_trial.', 'company_deploy.')):
            raise ValueError('unexpected import '+name)
        seen.add(name)
        for node in ast.walk(ast.parse((ROOT/name).read_text(),filename=name)):
            if isinstance(node,ast.Import):
                targets=[alias.name for alias in node.names]
            elif isinstance(node,ast.ImportFrom) and node.module:
                targets=[node.module]
            else:
                continue
            for target in targets:
                local=target.split('.')[0]+'.py'
                if (ROOT/local).is_file():
                    todo.append(local)
    return seen


def create(path):
    files={name:name for name in modules().union(FIXED)}
    files['00_先读我.txt']='docs/本机演练须知.txt'
    static=subprocess.check_output(['git','ls-files','-z','--','static/'],cwd=ROOT).decode().split('\0')
    for name in filter(None,static):
        if Path(name).suffix not in ('.html','.js','.css','.svg','.ico'):
            raise ValueError(name)
        files[name]=name
    for src in (ROOT/'ui-preview/web').rglob('*'):
        if src.is_file():
            name=src.relative_to(ROOT).as_posix()
            if not re.fullmatch(r'ui-preview/web/(?:index.html|assets/index-[\w-]+\.(?:js|css))',name):
                raise ValueError(name)
            files[name]=name
    for required in ('bank_reconcile.py','qc_workbook.py','ad_monitor.py','jky_renewal.py',
                     'sales_price_sheet.py','p0_trial.py','ai_usage.py','invoice_name_ai.py','wechat_intake.py','assistant_collection.py',
                     'ui-preview/web/index.html','products.py','sales_desk.py'):
        if required not in files:
            raise ValueError('missing '+required)
    with tempfile.TemporaryDirectory(prefix='trial-qa-') as tmp:
        bundle=Path(tmp)/'trial.zip'
        hashes=[]
        with ZipFile(bundle,'x',compression=ZIP_DEFLATED,compresslevel=9) as archive:
            for name,source in sorted(files.items()):
                src=ROOT/source
                if src.is_symlink() or ROOT not in src.resolve().parents:
                    raise ValueError(source)
                data=src.read_bytes()
                if re.search(rb'(?<![\w-])sk-[a-zA-Z0-9_-]{24,}|-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|/Users/[^/\s]+/|(?<![\w.])(?:[1-9]\d{0,2}\.){3}[1-9]\d{0,2}(?![\w.])',data):
                    raise ValueError('unexpected content '+source)
                hashes.append(sha256(data).hexdigest()+'  '+name+'\n')
                archive.write(src,TITLE+'/'+name)
            archive.writestr(TITLE+'/SHA256SUMS',''.join(hashes))
        with ZipFile(bundle) as archive:
            assert not archive.testzip()
            archive.extractall(tmp)
        folder=Path(tmp)/TITLE
        for line in hashes:
            h,name=line.rstrip().split('  ',1)
            if sha256((folder/name).read_bytes()).hexdigest()!=h:
                raise ValueError(name)
        base=folder/'ui-preview/web'
        refs=set()
        for page in [base/'index.html',*(base/'assets').glob('*.js')]:
            refs.update(re.findall(r'index-[\w-]+\.(?:js|css)',page.read_text()))
        if not refs or refs != {p.name for p in (base/'assets').iterdir()}:
            raise ValueError('unmatched web assets '+str(refs ^ {p.name for p in (base/'assets').iterdir()}))
        subprocess.run([sys.executable,'-B','-E','-s','qa/full_erp.py','--check'],cwd=folder,check=True)
        subprocess.run([sys.executable,'-B','-E','-s','qa/full_erp.py','--p0','--check'],cwd=folder,check=True)
        with path.open('xb') as dest:
            dest.write(bundle.read_bytes())
        print('校验完成',len(files),'个文件，',len(refs),'项前端资源和一个入口。')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('destination',type=Path)
    create(parser.parse_args().destination)

"""Opt-in WSGI capability for the Mac launcher. Never installed by the hosted app."""
import os
import re
from pathlib import Path

def private_folder(*, reports=False):
    # Store private documents outside the project, shared Desktop, and cloud release bundles.
    return (Path.home() / 'Library' / 'Application Support' / 'HexuERP' /
            ('local-archive-reports' if reports else 'local-archive'))


def mount(app, folder, *, trial=False):
    root = Path(folder).absolute()
    if os.getenv('ERP_LOCAL_CONTEXT') not in ('sample', 'reports', 'acceptance'):
        raise RuntimeError('资料空间只能挂载到本机账套')

    def local(environ, start_response):
        # No forwarding or URL parameter can select a different folder or account.
        host = environ.get('HTTP_HOST', '')
        if (environ.get('REMOTE_ADDR') == '127.0.0.1'
                and re.fullmatch(r'127\.0\.0\.1:[1-9][0-9]{0,4}', host)
                and host == '127.0.0.1:' + str(environ.get('SERVER_PORT', ''))
                and not any(k in environ for k in (
                    'HTTP_FORWARDED', 'HTTP_X_FORWARDED_FOR', 'HTTP_X_FORWARDED_HOST', 'HTTP_X_REAL_IP'))
                and environ.get('HTTP_ORIGIN') in (None, 'http://' + host)
                and environ.get('HTTP_SEC_FETCH_SITE') not in ('cross-site', 'same-site')):
            environ['hexu.local_archive'] = (root, 'trial' if trial else 'private')
        return app(environ, start_response)
    return local

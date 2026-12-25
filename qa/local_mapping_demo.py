"""Local UI rehearsal with the disposable P0 fixture. No cloud or customer ledger."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
import webbrowser

ROOT = Path(__file__).resolve().parents[1]


class Preview(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        # An idle browser preconnection must not block this single-ledger server.
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def do_GET(self):
        address = f'127.0.0.1:{self.server.server_port}'
        if (self.headers.get('Host') != address
                or self.headers.get('Origin') not in (None, 'http://' + address)
                or self.headers.get('Sec-Fetch-Site') == 'cross-site' and self.path != '/'):
            return self.send_error(403)
        if self.path == '/map' and self.command == 'GET' and self.server.sales:
            page = ROOT / 'ui-preview/reference/ERP-Map.html'
            if page.is_symlink() or not page.is_file():
                return self.send_error(404)
            return self.reply(200, 'text/html; charset=utf-8', page.read_bytes())
        if self.path != '/' and not self.path.startswith(('/api/', '/static/')):
            return self.send_error(404)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            max_mib = 17 if self.path == '/api/local-archive' else 5
            if not 0 <= size <= max_mib * 1024 * 1024:
                return self.send_error(413)
            body = self.rfile.read(size).decode()
        except ValueError:
            return self.send_error(400)
        req = dict(path=self.path, method=self.command, body=body,
                   headers={k: v for k, v in self.headers.items()
                            if k.lower() in ('accept', 'content-type', 'x-csrf-token')})
        ledger = self.server.ledger
        ledger.stdin.write(json.dumps(req) + '\n')
        ledger.stdin.flush()
        reply = json.loads(ledger.stdout.readline())
        self.reply(reply['status'], reply['type'], reply['body'].encode())

    def reply(self, status, mime, data):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "connect-src 'self'")
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--volume',action='store_true',help='附加 3000 行模拟订单，演练跨页核价')
    parser.add_argument('--sales', action='store_true', help='演练销售订单、昨日业绩、应收提醒及批量开票，附本地功能地图')
    parser.add_argument('--tax', action='store_true', help='演练税局批量导出，模拟一张已完成进项复核的待开票申请')
    parser.add_argument('--tax-batch', action='store_true', help='演练多客户、多商品和混合票种的批量导出')
    parser.add_argument('--archive-demo', action='store_true', help='本机资料的临时演练，关服务清空，不会挂接正式本地文件')
    parser.add_argument('--open', action='store_true', help='打开本地演练页面')
    args = parser.parse_args()
    command = [sys.executable, '-B', 'qa/p0_wsgi.py']
    if args.volume:
        args.sales=True
        command.append('--volume')
    if args.archive_demo:
        command.append('--archive-demo')
    if args.sales:
        command.append('--sales')
    elif args.tax_batch:
        command.append('--tax-batch')
    elif args.tax:
        command.append('--tax')
    with HTTPServer(('127.0.0.1', args.port), Preview) as server:
        # Ctrl+C stops the parent. Its finally block closes stdin so the
        # disposable ledger exits normally and cleans up its own files.
        with subprocess.Popen(command, cwd=ROOT, start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as ledger:
            server.ledger = ledger
            server.sales = args.sales
            page = 'tax-export' if args.tax or args.tax_batch else 'invoice-names'
            if args.sales:
                page = 'pricing' if args.volume else 'orders'
            elif args.archive_demo:
                page = 'materials'
            url = f'http://127.0.0.1:{server.server_port}/#{page}'
            print(url, flush=True)
            if args.sales:
                print(f'领星功能地图 http://127.0.0.1:{server.server_port}/map', flush=True)
            try:
                if args.open:
                    print('这是本机模拟账套。演示期间请保留此窗口，按 Ctrl+C 结束演示。', flush=True)
                    webbrowser.open(url)
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                ledger.stdin.close()


if __name__ == '__main__':
    main()

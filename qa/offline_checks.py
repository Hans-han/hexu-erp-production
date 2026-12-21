"""Run the ERP tests without binding any ports, with real HTTP over socketpair.

Use python3 -B qa/offline_checks.py. Run browser and network tests separately. CLI tests call the same main() in process and relay tests
use a pre-connected pair. No ERP handler, database transaction or assertion is stubbed.
"""
import contextlib
import io
import http.client
from pathlib import Path
import os
import socket
import sys
import subprocess
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qa import accept_http
import erp_cli
import llm_provider
import test_report_wakeup
import test_business_channels, test_monitor, test_feishu_bot, test_erp_cli, test_llm_relay
from wsgiref.simple_server import WSGIServer


class Offline(WSGIServer):
    """Only test clients inside this process can request a connected pair."""
    current=None
    def serve_forever(self,*args):
        self.done.wait()
    def shutdown(self):
        self.done.set()
    def server_close(self):
        self.done.set()
        for worker in self.workers:
            worker.join(10)
        if Offline.current is self:
            Offline.current=None
        super().server_close()


def make_pair(host, port, app, handler_class):
    assert host=='127.0.0.1' and port==0
    server=Offline((host,0), handler_class, bind_and_activate=False)
    server.done=threading.Event()
    server.workers=[]
    server.server_name,server.server_port='localhost',18877
    server.setup_environ()
    server.set_app(app)
    Offline.current=server
    return server


def connect(client):
    server=Offline.current
    if not server or client.host!='127.0.0.1' or client.port!=server.server_port:
        raise ConnectionError('No test fixture for this destination')
    client.sock,peer=socket.socketpair()
    client.sock.settimeout(10)
    def serve():
        with peer:
            server.RequestHandlerClass(peer,('127.0.0.1',0),server)
            # Rejections can arrive before the request body. Allow the client to finish sending.
            with contextlib.suppress(OSError):
                peer.shutdown(socket.SHUT_WR)
                peer.settimeout(1)
                while peer.recv(8192):
                    pass
    t=threading.Thread(target=serve,daemon=True)
    server.workers.append(t)
    t.start()


class QueuePeer(contextlib.AbstractContextManager):
    """Drive the original RESP2 test peer without a TCP listener."""
    current=None
    server_address=('127.0.0.1',18879)
    def __init__(self,address,handler):
        assert address==('127.0.0.1',0)
        self.handler=handler
        self.done=threading.Event()
        self.workers=[]
        QueuePeer.current=self
    def serve_forever(self,poll_interval):
        self.done.wait()
    def shutdown(self):
        self.done.set()
    def __exit__(self,*args):
        self.shutdown()
        for t in self.workers:
            t.join(5)
        QueuePeer.current=None
    @classmethod
    def open(cls,address,timeout):
        server=cls.current
        if not server or address!=cls.server_address:
            raise ConnectionError('No queue fixture for this destination')
        local,peer=socket.socketpair()
        local.settimeout(timeout)
        def serve():
            with peer:
                server.handler(peer,('127.0.0.1',0),server)
        t=threading.Thread(target=serve,daemon=True)
        server.workers.append(t)
        t.start()
        return local


def cli_process(cmd,input,text,capture_output,timeout,env):
    assert cmd[1]==erp_cli.__file__ and text and capture_output
    output,err=io.StringIO(),io.StringIO()
    stdin=io.TextIOWrapper(io.BytesIO((input or '').encode()))
    with patch.object(erp_cli,'os',SimpleNamespace(getenv=env.get)), patch.object(sys,'stdin',stdin), \
            contextlib.redirect_stdout(output),contextlib.redirect_stderr(err):
        try:
            code=erp_cli.main(cmd[2:])
        except SystemExit as exc:
            code=exc.code
    return subprocess.CompletedProcess(cmd,code,output.getvalue(),err.getvalue())


def relay_pair(case,handler,provider='deepseek'):
    local,peer=socket.socketpair()
    class Paired:
        def __enter__(self): return self
        def __exit__(self,*args):local.close()
        def connect(self,path):case.assertEqual(path,'/test/relay.sock')
        def __getattr__(self,name):return getattr(local,name)
    with patch.dict(os.environ,ERP_LLM_SOCKET='/test/relay.sock'), \
            patch.object(llm_provider.socket,'socket',return_value=Paired()),ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(llm_provider.complete,**dict(test_llm_relay.REQUEST,provider=provider))
        with peer:
            handler(peer)
        return future.result(timeout=6)


if __name__=='__main__':
    os.chdir(ROOT)
    suite=unittest.defaultTestLoader.discover(str(ROOT)) if len(sys.argv)==1 else \
          unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:])
    with contextlib.ExitStack() as stack:
        for mod in (accept_http,test_business_channels,test_monitor,test_feishu_bot):
            stack.enter_context(patch.object(mod,'make_server',make_pair))
        stack.enter_context(patch.object(http.client.HTTPConnection,'connect',connect))
        stack.enter_context(patch.object(test_report_wakeup,'socketserver',SimpleNamespace(TCPServer=QueuePeer)))
        stack.enter_context(patch.object(test_report_wakeup.queue,'socket',SimpleNamespace(create_connection=QueuePeer.open)))
        stack.enter_context(patch.object(test_erp_cli,'subprocess',SimpleNamespace(run=cli_process)))
        stack.enter_context(patch.object(test_llm_relay.RelayTests,'exchange',relay_pair))
        result=unittest.TextTestRunner(verbosity=1).run(suite)
        print('Socketpair + WSGI checks. Skips:',result.skipped)
        sys.exit(not result.wasSuccessful())

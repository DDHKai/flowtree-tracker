"""Loopback HTTP and SSE adapters for FlowTree."""
import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
    from .store import Store, StoreError
except ImportError:
    from store import Store, StoreError


class FlowTreeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, store, port=18765, web_path=None):
        self.store = store if isinstance(store, Store) else Store(store)
        self.web_path = Path(web_path) if web_path else Path(__file__).resolve().parent.parent / 'web' / 'index.html'
        self.stopping = threading.Event()
        super().__init__(('127.0.0.1', port), Handler)

    def shutdown(self):
        self.stopping.set()
        super().shutdown()

    def server_close(self):
        self.stopping.set()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, value, content_type='application/json; charset=utf-8'):
        body = json.dumps(value, ensure_ascii=False).encode('utf-8') if content_type.startswith('application/json') else value
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        # Browser writes must originate from this loopback service; no wildcard CORS.
        origin = self.headers.get('Origin')
        expected = 'http://127.0.0.1:' + str(self.server.server_port)
        if origin is not None and origin != expected:
            raise StoreError('不允许跨来源写入')
        length = int(self.headers.get('Content-Length', '0'))
        if not 0 < length <= 1024 * 1024:
            raise StoreError('JSON 请求体须为 1 到 1048576 字节')
        value = json.loads(self.rfile.read(length).decode('utf-8'))
        if not isinstance(value, dict):
            raise StoreError('JSON 请求体必须是对象')
        return value

    def _dispatch(self):
        url = urlsplit(self.path)
        path = url.path
        store = self.server.store
        if self.command == 'GET':
            if path == '/':
                body = self.server.web_path.read_bytes() if self.server.web_path.is_file() else '<!doctype html><meta charset="utf-8"><title>FlowTree</title><h1>FlowTree 后端已启动</h1><p>看板正在准备中，请稍后刷新。</p>'.encode('utf-8')
                return self._send(200, body, 'text/html; charset=utf-8')
            if path == '/api/tree':
                return self._send(200, store.read())
            if path == '/api/events':
                return self._events()
        elif self.command == 'POST':
            if path == '/api/nodes':
                return self._send(201, store.add(**self._body()))
            if path == '/api/ack-new':
                return self._send(200, store.ack_new(**self._body()))
        elif path.startswith('/api/nodes/'):
            node_id = unquote(path[len('/api/nodes/'):])
            if self.command == 'PATCH':
                return self._send(200, store.update(node_id, **self._body()))
            if self.command == 'DELETE':
                origin = self.headers.get('Origin')
                if origin is not None and origin != 'http://127.0.0.1:' + str(self.server.server_port):
                    raise StoreError('不允许跨来源写入')
                return self._send(200, store.delete(node_id, parse_qs(url.query).get('cascade') == ['true']))
        self._send(404, {'error': '路由不存在'})

    def _handle(self):
        try:
            self._dispatch()
        except StoreError as exc:
            self._send(exc.code, {'error': str(exc)})
        except (ValueError, TypeError, UnicodeError) as exc:
            self._send(400, {'error': str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError:
            self._send(500, {'error': '本地文件操作失败'})

    do_GET = do_POST = do_PATCH = do_DELETE = _handle

    def _events(self):
        # Validate before sending headers, so missing/corrupt files return JSON errors.
        self.server.store.read()
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        self.connection.settimeout(5)
        previous = None
        heartbeat = time.monotonic()
        while not self.server.stopping.is_set():
            try:
                stat = self.server.store.path.stat()
                signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                if signature != previous:
                    data = self.server.store.read()
                    self.wfile.write(('event: tree_update\ndata: ' + json.dumps(data, ensure_ascii=False) + '\n\n').encode('utf-8'))
                    self.wfile.flush()
                    previous = signature
                if time.monotonic() - heartbeat >= 15:
                    self.wfile.write(b': keepalive\n\n')
                    self.wfile.flush()
                    heartbeat = time.monotonic()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                return
            except (StoreError, FileNotFoundError):
                pass  # An external editor may temporarily replace an invalid file.
            if self.server.stopping.wait(0.8):
                break


def serve(path='flowtree.json', port=18765, open_browser=False):
    server = FlowTreeServer(path, port)
    url = 'http://127.0.0.1:' + str(server.server_port)
    print('FlowTree: ' + url, flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

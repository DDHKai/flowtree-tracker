"""Loopback HTTP and SSE adapters for FlowTree."""
import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
    from .store import Store, StoreError, NotFound, Conflict
    from .registry import Registry, summarize, discover_local, resume_file
    from .dispatch import dispatch
    from .mcp_server import query_inbox
    from .runners import detect_runners
    from .bridge import process_inbox_once
    from .skills import SkillTracker
except ImportError:
    from store import Store, StoreError, NotFound, Conflict
    from registry import Registry, summarize, discover_local, resume_file
    from dispatch import dispatch
    from mcp_server import query_inbox
    from runners import detect_runners
    from bridge import process_inbox_once
    from skills import SkillTracker


class FlowTreeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, store='flowtree.json', port=18765, web_path=None, registry=None, skill_tracker=None):
        self.store = store if isinstance(store, Store) else Store(store)
        self.registry = registry if isinstance(registry, Registry) else Registry(registry) if registry is not None else None
        self.web_path = Path(web_path) if web_path else Path(__file__).resolve().parent.parent / 'web' / 'index.html'
        skill_base = self.registry.path.parent if self.registry is not None else self.store.path.parent
        self.skill_tracker = skill_tracker if isinstance(skill_tracker, SkillTracker) else SkillTracker(base_dir=skill_base)
        self.stopping = threading.Event()
        super().__init__(('127.0.0.1', port), Handler)
        if self.registry is not None:
            threading.Thread(target=self._bridge_loop, daemon=True).start()

    def _bridge_loop(self):
        while not self.stopping.is_set():
            try:
                process_inbox_once(self.registry, trigger_hud=False)
            except Exception:
                pass
            if self.stopping.wait(1.0):
                break

    def project_store(self, project_id=None):
        if self.registry is not None:
            return self.registry.get_store(project_id)
        if project_id not in (None, 'single'):
            raise NotFound('项目不存在: ' + project_id)
        return self.store

    def projects(self):
        if self.registry is not None:
            return self.registry.list_projects()
        tree = self.store.read()
        project = dict(id='single', name=tree['project_name'], file_path=str(self.store.path),
                       sync_enabled=True, archived=False, added_at=None)
        return dict(active_project_id='single', projects=[summarize(project)])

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

    def _check_origin(self):
        # Browser writes must originate from this loopback service; no wildcard CORS.
        origin = self.headers.get('Origin')
        expected = 'http://127.0.0.1:' + str(self.server.server_port)
        if origin is not None and origin != expected:
            raise StoreError('不允许跨来源写入')

    def _body(self):
        self._check_origin()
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
        query = parse_qs(url.query, keep_blank_values=True)
        project_ids = query.get('project', [None])
        if len(project_ids) != 1:
            raise StoreError('project 只能指定一次')
        if path == '/api/projects' or path.startswith('/api/projects/'):
            if self.command == 'GET' and path == '/api/projects':
                return self._send(200, self.server.projects())
            registry = self.server.registry
            if registry is None:
                raise Conflict('管理多个项目请以 --registry 模式启动')
            if self.command == 'POST' and path == '/api/projects':
                return self._send(201, summarize(registry.add(**self._body())))
            if path.startswith('/api/projects/'):
                project_id = unquote(path[len('/api/projects/'):])
                if self.command == 'PATCH':
                    return self._send(200, summarize(registry.update(project_id, **self._body())))
                if self.command == 'DELETE':
                    self._check_origin()
                    return self._send(200, registry.remove(project_id))
            return self._send(404, {'error': '路由不存在'})
        store = None
        if path in ('/api/tree', '/api/nodes', '/api/ack-new', '/api/dispatch') or path.startswith('/api/nodes/'):
            store = self.server.project_store(project_ids[0])
        if self.command == 'GET':
            if path == '/':
                body = self.server.web_path.read_bytes() if self.server.web_path.is_file() else '<!doctype html><meta charset="utf-8"><title>FlowTree</title><h1>FlowTree 后端已启动</h1><p>看板正在准备中，请稍后刷新。</p>'.encode('utf-8')
                return self._send(200, body, 'text/html; charset=utf-8')
            if path == '/api/discover':
                registered = self.server.projects().get('projects', [])
                return self._send(200, discover_local(registered))
            if path == '/api/runners':
                return self._send(200, detect_runners())
            if path == '/api/skills/report':
                days_raw = query.get('days', ['30'])[0]
                return self._send(200, self.server.skill_tracker.build_report(
                    days=days_raw,
                    ai=query.get('ai', [''])[0] or None,
                    state=query.get('state', ['all'])[0] or None,
                    scale=query.get('scale', ['all'])[0] or None,
                    deployment=query.get('deployment', ['all'])[0] or None,
                    q=query.get('q', [''])[0] or None,
                ))
            if path == '/api/inbox':
                ai_values = query.get('ai', [])
                if len(ai_values) != 1 or not ai_values[0].strip():
                    raise StoreError('ai 必填')
                if self.server.registry is None:
                    raise Conflict('查看跨项目收件箱请以 --registry 模式启动')
                return self._send(200, query_inbox(self.server.registry, ai_values[0]))
            if path == '/api/resume':
                keywords = query.get('q', [])
                ais = query.get('ai', [None])
                if len(keywords) != 1 or len(ais) != 1:
                    raise StoreError('必须提供唯一 q 和可选 ai')
                result = (self.server.registry.resume(keywords[0], ai=ais[0])
                          if self.server.registry is not None else
                          resume_file(self.server.store, keywords[0], ai=ais[0]))
                return self._send(200, result)
            if path == '/api/tree':
                return self._send(200, store.read())
            if path == '/api/events':
                return self._events()
        elif self.command == 'POST':
            if path == '/api/skills/log':
                self._check_origin()
                return self._send(201, self.server.skill_tracker.log_usage(**self._body()))
            if path == '/api/skills/override':
                self._check_origin()
                return self._send(200, self.server.skill_tracker.set_override(**self._body()))
            if path == '/api/dispatch':
                return self._send(200, dispatch(store, **self._body()))
            if path.startswith('/api/nodes/'):
                prefix, _, action = path.rpartition('/')
                if action in ('handoff', 'claim'):
                    node_id = unquote(prefix[len('/api/nodes/'):])
                    method = store.handoff if action == 'handoff' else store.claim
                    return self._send(200, method(node_id, **self._body()))
            if path == '/api/nodes':
                return self._send(201, store.add(**self._body()))
            if path == '/api/ack-new':
                return self._send(200, store.ack_new(**self._body()))
        elif path.startswith('/api/nodes/'):
            node_id = unquote(path[len('/api/nodes/'):])
            if self.command == 'PATCH':
                return self._send(200, store.update(node_id, **self._body()))
            if self.command == 'DELETE':
                self._check_origin()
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
        if self.server.registry is None:
            self.server.store.read()
        else:
            self.server.registry.read()
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        self.connection.settimeout(5)
        previous = None
        previous_files = {}
        heartbeat = time.monotonic()

        def signature(path):
            try:
                stat = Path(path).stat()
                return (str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino)
            except FileNotFoundError:
                return (str(path), None)

        def emit(event, data):
            self.wfile.write(('event: ' + event + '\ndata: ' + json.dumps(data, ensure_ascii=False) + '\n\n').encode('utf-8'))
            self.wfile.flush()

        while not self.server.stopping.is_set():
            try:
                registry = self.server.registry
                if registry is None:
                    current = signature(self.server.store.path)
                    if current != previous:
                        # Preserve v1 event order and payload exactly.
                        emit('tree_update', self.server.store.read())
                        previous = current
                else:
                    config = registry.read()
                    enabled = [p for p in config['projects'] if p['sync_enabled']]
                    files = {p['id']: signature(p['file_path']) for p in enabled}
                    current = (signature(registry.path), files)
                    if current != previous:
                        emit('projects_update', registry.list_projects())
                        for project in enabled:
                            project_id = project['id']
                            if files[project_id] != previous_files.get(project_id):
                                try:
                                    tree = Store(project['file_path']).read()
                                except (StoreError, OSError):
                                    continue
                                emit('tree_update', dict(tree, project_id=project_id))
                        previous = current
                        previous_files = files
                if time.monotonic() - heartbeat >= 15:
                    self.wfile.write(b': keepalive\n\n')
                    self.wfile.flush()
                    heartbeat = time.monotonic()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                return
            except (StoreError, OSError):
                pass
            if self.server.stopping.wait(0.8):
                break


def serve(path='flowtree.json', port=18765, open_browser=False, registry=None):
    server = FlowTreeServer(path, port, registry=registry)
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

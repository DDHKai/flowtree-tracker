import concurrent.futures
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.store import Store, StoreError, Conflict, NotFound, STATUSES
from backend.server import FlowTreeServer
from backend.registry import Registry
from backend import cli as flowtree_cli
import queue


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'flowtree.json'
        self.store = Store(self.path)
        self.store.init('测试项目', '让大家看懂进度')

    def add(self, **kwargs):
        return self.store.add('步骤', '告诉初学者为什么做', **kwargs)

    def test_init_and_fields(self):
        data = self.store.read()
        self.assertEqual(data['schema_version'], '1.0')
        self.assertTrue(data['updated_at'].endswith('+08:00'))
        with self.assertRaises(Conflict):
            self.store.init('覆盖', '不允许')
        self.assertEqual(data, self.store.read())

    def test_add_ids_defaults_and_custom(self):
        self.assertEqual(self.add()['id'], 'M1')
        self.assertEqual(self.add()['id'], 'M2')
        branch = self.add(track='branch', parent_id='M1')
        self.assertEqual(branch['id'], 'B1')
        self.assertTrue(branch['is_new'])
        self.assertEqual(branch['status'], 'todo')
        self.add(id='M20')
        self.assertEqual(self.add()['id'], 'M21')
        with self.assertRaises(Conflict):
            self.add(id='M1')

    def test_status_update_ack(self):
        self.add()
        for status in STATUSES:
            self.assertEqual(self.store.status('M1', status)['status'], status)
        n = self.store.update('M1', purpose='改成更好懂的话', owner_ai='Codex', issue_note='等待接口', order=5)
        self.assertEqual(n['owner_ai'], 'Codex')
        self.assertEqual(self.store.read()['history'][-2]['action'], 'status_change')
        self.assertFalse(self.store.ack_new(ids=['M1'])['nodes'][0]['is_new'])
        self.add()
        self.assertTrue(all(not n['is_new'] for n in self.store.ack_new(all=True)['nodes']))

    def test_validation_and_rollback(self):
        self.add()
        before = self.path.read_bytes()
        for fields in ({'status': 'invalid'}, {'purpose': ''}, {'title': None}, {'is_new': 1},
                       {'order': True}, {'track': 'other'}, {'owner_ai': 1}, {'unknown': 1},
                       {'parent_id': 'missing'}):
            with self.subTest(fields=fields), self.assertRaises(StoreError):
                self.store.update('M1', **fields)
            self.assertEqual(before, self.path.read_bytes())
        with self.assertRaises(StoreError):
            self.store.add('title', '')
        with self.assertRaises(StoreError):
            self.store.ack_new(ids=['M1', 'missing'])
        self.assertTrue(self.store.read()['nodes'][0]['is_new'])

    def test_cycles_and_delete(self):
        self.add()
        self.add(parent_id='M1', track='branch')
        self.add(parent_id='B1', track='branch')
        for parent in ('M1', 'B2'):
            with self.assertRaises(Conflict):
                self.store.update('M1', parent_id=parent)
        with self.assertRaises(Conflict):
            self.store.delete('M1')
        self.assertEqual(len(self.store.delete('M1', cascade=True)['deleted']), 3)
        self.assertEqual(self.store.read()['nodes'], [])

    def test_threads_independent_store_instances(self):
        def write(i):
            return Store(self.path).add(str(i), '并发写入不能丢失')['id']
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            ids = list(pool.map(write, range(80)))
        self.assertEqual(len(set(ids)), 80)
        self.assertEqual(len(self.store.read()['nodes']), 80)
        self.assertEqual(len(list(self.path.parent.glob('*.tmp'))), 0)

    def test_process_concurrency(self):
        command = [sys.executable, str(ROOT / 'backend/cli.py'), '--file', str(self.path), 'add', '--title', '并发', '--purpose', '保护跨进程数据']
        processes = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(8)]
        for p in processes:
            out, err = p.communicate(timeout=20)
            self.assertEqual(p.returncode, 0, err)
        self.assertEqual(len(self.store.read()['nodes']), 8)

    def test_history_limit(self):
        self.add()
        for i in range(205):
            self.store.update('M1', title=str(i))
        self.assertEqual(len(self.store.read()['history']), 200)
        self.assertEqual(self.store.read()['nodes'][0]['title'], '204')

    def test_atomic_failure_preserves_previous(self):
        self.add()
        before = self.path.read_bytes()
        with mock.patch('backend.store.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.store.update('M1', title='不可落盘')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list(self.path.parent.glob('*.tmp')))

    def test_corrupt_and_missing(self):
        self.path.write_text('{broken', encoding='utf-8')
        with self.assertRaises(StoreError):
            self.store.read()
        self.path.unlink()
        with self.assertRaises(NotFound):
            self.store.read()

    def test_cli_all_commands(self):
        def cli(*args):
            result = subprocess.run([sys.executable, str(ROOT / 'backend/cli.py'), '--file', str(self.path)] + list(args), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout
        self.path.unlink()
        cli('init', '--name', '项目', '--goal', '看清任务')
        cli('add', '--title', '标题', '--purpose', '方便理解')
        cli('status', 'M1', 'blocked', '--issue', '等前端', '--ai', 'Codex')
        cli('update', 'M1', '--title', '新标题')
        display = cli('show')
        self.assertIn('🔴', display)
        self.assertIn('[NEW]', display)
        self.assertIn('方便理解', display)
        cli('ack-new', 'M1')
        cli('ack-new', '--all')
        self.assertNotIn('[NEW]', cli('show'))


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'flowtree.json')
        self.store.init('HTTP', '检验接口')
        self.web = Path(self.tmp.name) / 'index.html'
        self.server = FlowTreeServer(self.store, port=0, web_path=self.web)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=4)
        try:
            c.request(method, path, json.dumps(body) if body is not None else None, headers or {})
            r = c.getresponse()
            return r.status, r.read(), r.getheader('Content-Type')
        finally:
            c.close()

    def test_crud_and_ack(self):
        status, raw, _ = self.request('POST', '/api/nodes', {'title': '主线', 'purpose': '解释目的'})
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(raw)['id'], 'M1')
        self.assertEqual(self.request('PATCH', '/api/nodes/M1', {'status': 'done'})[0], 200)
        self.assertEqual(self.request('POST', '/api/nodes', {'title': '分支', 'purpose': '拆解任务', 'parent_id': 'M1', 'track': 'branch'})[0], 201)
        self.assertEqual(self.request('POST', '/api/ack-new', {'ids': ['B1']})[0], 200)
        self.assertEqual(self.request('POST', '/api/ack-new', {'all': True})[0], 200)
        tree = json.loads(self.request('GET', '/api/tree')[1])
        self.assertEqual(len(tree['nodes']), 2)
        self.assertFalse(any(n['is_new'] for n in tree['nodes']))
        self.assertEqual(self.request('DELETE', '/api/nodes/M1')[0], 409)
        self.assertEqual(self.request('DELETE', '/api/nodes/M1?cascade=true')[0], 200)
        self.assertEqual(self.store.read()['nodes'], [])

    def test_errors_and_local_origin(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        for method, path, body, expected in [
            ('POST', '/api/nodes', {'title': '缺目的'}, 400),
            ('POST', '/api/nodes', [], 400),
            ('POST', '/api/ack-new', {}, 400),
            ('PATCH', '/api/nodes/missing', {'status': 'done'}, 404),
            ('GET', '/missing', None, 404),
        ]:
            self.assertEqual(self.request(method, path, body)[0], expected)
        self.assertEqual(self.request('POST', '/api/nodes', {'title': 'x', 'purpose': 'y'}, {'Origin': 'https://example.invalid'})[0], 400)

    def test_home_placeholder_and_real_html(self):
        status, body, content = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('text/html', content)
        self.assertIn('FlowTree', body.decode())
        self.web.write_text('<h1>本地看板</h1>', encoding='utf-8')
        self.assertEqual(self.request('GET', '/')[1].decode(), '<h1>本地看板</h1>')

    def test_sse_keepalive(self):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=20)
        self.addCleanup(c.close)
        c.request('GET', '/api/events')
        r = c.getresponse()
        self.assertEqual(r.readline(), b'event: tree_update\n')
        r.readline()
        r.readline()
        self.assertEqual(r.readline(), b': keepalive\n')
        self.assertEqual(r.readline(), b'\n')

    def test_sse_external_cli_change_does_not_block_http(self):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        self.addCleanup(c.close)
        c.request('GET', '/api/events')
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertTrue(r.getheader('Content-Type').startswith('text/event-stream'))
        def event():
            self.assertEqual(r.readline(), b'event: tree_update\n')
            data = json.loads(r.readline().decode()[6:])
            self.assertEqual(r.readline(), b'\n')
            return data
        self.assertEqual(event()['nodes'], [])
        self.assertEqual(self.request('GET', '/api/tree')[0], 200)
        p = subprocess.run([sys.executable, str(ROOT / 'backend/cli.py'), '--file', str(self.store.path), 'add', '--title', '外部变更', '--purpose', '验证实时更新'], capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(event()['nodes'][0]['title'], '外部变更')






class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = Registry(Path(self.tmp.name) / 'registry.json')

    def create(self, name='新项目'):
        return self.registry.add(create_new=True, name=name, goal='把任务分清楚')

    def test_create_register_summary_and_active_nodes(self):
        self.assertEqual(self.registry.list_projects()['projects'], [])
        first = self.create()
        self.assertEqual(Path(first['file_path']).parent, self.registry.path.parent / 'projects_data')
        store = self.registry.get_store(first['id'])
        for status in STATUSES:
            store.add(status, '说明目的', status=status, owner_ai='Codex', issue_note='说明卡点')
        p = self.registry.list_projects()['projects'][0]
        self.assertEqual(p['stats'], dict(done=1, in_progress=1, blocked=1, todo=1, new_count=4, total=4))
        self.assertEqual(p['project_goal'], '把任务分清楚')
        self.assertTrue(p['exists'])
        self.assertEqual(len(p['active_nodes']), 2)
        self.assertEqual(set(p['active_nodes'][0]), {'id', 'title', 'status', 'owner_ai', 'issue_note'})
        external = Path(self.tmp.name) / 'external.json'
        Store(external).init('外部', '挂载现有进度')
        second = self.registry.add(file_path=str(external))
        self.assertEqual(second['name'], '外部')
        self.assertEqual(self.registry.read()['active_project_id'], first['id'])
        with self.assertRaises(Conflict):
            self.registry.add(file_path=str(external))
        with self.assertRaises(Conflict):
            self.registry.add(file_path=str(self.registry.path))

    def test_update_switch_and_remove_preserves_data(self):
        a, b = self.create('A'), self.create('B')
        before = Path(b['file_path']).read_bytes()
        self.registry.update(b['id'], name='改名', archived=True, sync_enabled=False, set_active=True)
        self.assertEqual(self.registry.read()['active_project_id'], b['id'])
        self.assertEqual(self.registry.get_store().path, Path(b['file_path']))
        disabled = self.registry.read()['projects'][1]
        with mock.patch('backend.registry.Store.read', side_effect=AssertionError('禁读已关闭项目')):
            # summarize must not open a disabled project's JSON.
            from backend.registry import summarize
            p = summarize(disabled)
        self.assertEqual(p['stats']['total'], 0)
        self.registry.remove(b['id'])
        self.assertEqual(Path(b['file_path']).read_bytes(), before)
        self.assertEqual(self.registry.read()['active_project_id'], a['id'])
        self.registry.remove(a['id'])
        self.assertIsNone(self.registry.read()['active_project_id'])

    def test_disabled_missing_corrupt_do_not_break_list(self):
        a, b = self.create('A'), self.create('B')
        Path(a['file_path']).unlink()
        Path(b['file_path']).write_text('broken', encoding='utf-8')
        projects = self.registry.list_projects()['projects']
        self.assertFalse(projects[0]['exists'])
        self.assertIn('error', projects[1])
        self.registry.update(b['id'], sync_enabled=False)
        self.assertNotIn('error', self.registry.list_projects()['projects'][1])

    def test_validation_and_atomic_failure(self):
        a = self.create()
        before = self.registry.path.read_bytes()
        for fields in ({'name': ''}, {'archived': 1}, {'sync_enabled': 'false'}, {'set_active': 1}, {'file_path': '/other'}):
            with self.assertRaises(StoreError):
                self.registry.update(a['id'], **fields)
            self.assertEqual(self.registry.path.read_bytes(), before)
        with self.assertRaises(NotFound):
            self.registry.remove('missing')
        with self.assertRaises(StoreError):
            self.registry.add(create_new=True, name='缺目标')
        with mock.patch('backend.store.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.registry.update(a['id'], name='不落盘')
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertFalse(list(self.registry.path.parent.glob('*.tmp')))

    def test_concurrent_registry_updates(self):
        def add(i):
            r = Registry(self.registry.path)
            return r.add(create_new=True, name=str(i), goal='并发不丢项目')['id']
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(add, range(24)))
        self.assertEqual(len(set(ids)), 24)
        self.assertEqual(len(self.registry.read()['projects']), 24)

    def test_cli_serve_registry_option_positions(self):
        for args in (['--registry', str(self.registry.path), 'serve'],
                     ['serve', '--registry', str(self.registry.path)]):
            with mock.patch('backend.cli.serve') as serve:
                self.assertEqual(flowtree_cli.main(args), 0)
                self.assertEqual(serve.call_args.kwargs['registry'], str(self.registry.path))
        with mock.patch('backend.cli.serve') as serve:
            self.assertEqual(flowtree_cli.main(['--file', 'legacy.json', 'serve']), 0)
            self.assertIsNone(serve.call_args.kwargs['registry'])

    def test_cli_projects_group(self):
        external = Path(self.tmp.name) / 'external.json'
        Store(external).init('已有项目', '回读进度')
        def cli(*args):
            p = subprocess.run([sys.executable, str(ROOT / 'backend/cli.py')] + list(args), capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        p = cli('--registry', str(self.registry.path), 'projects', 'add', '--file', str(external), '--no-sync')
        self.assertFalse(p['sync_enabled'])
        cli('projects', '--registry', str(self.registry.path), 'sync', p['id'], '--on')
        self.assertTrue(cli('projects', 'list', '--registry', str(self.registry.path))['projects'][0]['sync_enabled'])
        cli('--registry', str(self.registry.path), 'projects', 'sync', p['id'], '--off')
        cli('--registry', str(self.registry.path), 'projects', 'remove', p['id'])
        self.assertTrue(external.exists())


class MultiHTTPTests(unittest.TestCase):
    request = HTTPTests.request
    cleanup = HTTPTests.cleanup

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.registry = Registry(Path(self.tmp.name) / 'registry.json')
        self.a = self.registry.add(create_new=True, name='A', goal='任务A')
        self.b = self.registry.add(create_new=True, name='B', goal='任务B')
        self.server = FlowTreeServer(port=0, registry=self.registry)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup)

    def test_project_management_api(self):
        status, raw, _ = self.request('GET', '/api/projects')
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)['projects']), 2)
        status, raw, _ = self.request('POST', '/api/projects', {'create_new': True, 'name': 'C', 'goal': '任务C', 'sync_enabled': False})
        self.assertEqual(status, 201)
        c = json.loads(raw)
        self.assertIn('stats', c)
        self.assertIn('active_nodes', c)
        target = '/api/projects/' + c['id']
        self.assertEqual(self.request('PATCH', target, {'name': '改名', 'set_active': True, 'archived': True, 'sync_enabled': True})[0], 200)
        self.assertEqual(self.registry.read()['active_project_id'], c['id'])
        self.assertEqual(self.request('DELETE', target)[0], 200)
        self.assertTrue(Path(c['file_path']).exists())
        status, raw, _ = self.request('POST', '/api/projects', {'file_path': c['file_path'], 'name': '重新挂载'})
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(raw)['file_path'], c['file_path'])
        self.assertEqual(self.request('POST', '/api/projects', {'file_path': c['file_path']})[0], 409)
        self.assertEqual(self.request('PATCH', '/api/projects/missing', {'name': 'x'})[0], 404)
        self.assertEqual(self.request('PATCH', '/api/projects/' + self.a['id'], {'sync_enabled': 1})[0], 400)

    def test_project_query_isolates_all_node_routes(self):
        for project in (self.a, self.b):
            q = '?project=' + project['id']
            status, raw, _ = self.request('POST', '/api/nodes' + q, {'title': project['name'], 'purpose': '不要改到别人的任务'})
            self.assertEqual(status, 201)
            self.assertEqual(json.loads(raw)['id'], 'M1')
        qb = '?project=' + self.b['id']
        self.assertEqual(self.request('PATCH', '/api/nodes/M1' + qb, {'status': 'done'})[0], 200)
        self.assertEqual(self.request('POST', '/api/ack-new' + qb, {'all': True})[0], 200)
        a = json.loads(self.request('GET', '/api/tree')[1])
        b = json.loads(self.request('GET', '/api/tree' + qb)[1])
        self.assertEqual(a['nodes'][0]['status'], 'todo')
        self.assertTrue(a['nodes'][0]['is_new'])
        self.assertEqual(b['nodes'][0]['status'], 'done')
        self.assertFalse(b['nodes'][0]['is_new'])
        self.registry.update(self.b['id'], set_active=True)
        self.assertEqual(json.loads(self.request('GET', '/api/tree')[1])['project_name'], 'B')
        self.assertEqual(self.request('DELETE', '/api/nodes/M1' + qb)[0], 200)
        self.assertEqual(len(self.registry.get_store(self.a['id']).read()['nodes']), 1)
        for route in ('/api/tree', '/api/nodes', '/api/ack-new', '/api/nodes/M1'):
            method = 'GET' if route == '/api/tree' else 'POST' if route in ('/api/nodes', '/api/ack-new') else 'DELETE'
            self.assertEqual(self.request(method, route + '?project=missing', {})[0], 404)

    def stream(self):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        self.addCleanup(c.close)
        c.request('GET', '/api/events')
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        events = queue.Queue()
        def read():
            try:
                while True:
                    line = r.readline()
                    if not line:
                        return
                    if line.startswith(b'event: '):
                        event = line.decode().strip()[7:]
                        payload = json.loads(r.readline().decode()[6:])
                        r.readline()
                        events.put((event, payload))
            except (OSError, ValueError):
                return
        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        self.addCleanup(lambda: thread.join(timeout=1))
        return events

    def test_sse_multiple_files_registry_and_sync_off(self):
        events = self.stream()
        self.assertEqual(events.get(timeout=4)[0], 'projects_update')
        initial = [events.get(timeout=4), events.get(timeout=4)]
        self.assertEqual({p['project_id'] for e, p in initial}, {self.a['id'], self.b['id']})
        Store(self.b['file_path']).add('B新增', '只刷新B')
        self.assertEqual(events.get(timeout=4)[0], 'projects_update')
        event, tree = events.get(timeout=4)
        self.assertEqual(event, 'tree_update')
        self.assertEqual(tree['project_id'], self.b['id'])
        self.assertEqual(tree['nodes'][0]['title'], 'B新增')
        self.registry.update(self.b['id'], sync_enabled=False)
        event, summary = events.get(timeout=4)
        self.assertEqual(event, 'projects_update')
        self.assertFalse(summary['projects'][1]['sync_enabled'])
        Store(self.b['file_path']).add('不推送', '已关闭同步')
        with self.assertRaises(queue.Empty):
            events.get(timeout=2)
        # Another enabled project still refreshes; disabled file changes stay invisible.
        Store(self.a['file_path']).add('A新增', '仍要刷新A')
        self.assertEqual(events.get(timeout=4)[0], 'projects_update')
        self.assertEqual(events.get(timeout=4)[1]['project_id'], self.a['id'])
        self.registry.update(self.b['id'], sync_enabled=True)
        self.assertEqual(events.get(timeout=4)[0], 'projects_update')
        self.assertEqual(len(events.get(timeout=4)[1]['nodes']), 2)
        self.registry.remove(self.b['id'])
        self.assertEqual(len(events.get(timeout=4)[1]['projects']), 1)
        Store(self.b['file_path']).add('移除后', '不推送也不删数据')
        with self.assertRaises(queue.Empty):
            events.get(timeout=2)


class SingleCompatibilityTests(unittest.TestCase):
    setUp = HTTPTests.setUp
    cleanup = HTTPTests.cleanup
    request = HTTPTests.request

    def test_projects_single_element_and_query(self):
        data = json.loads(self.request('GET', '/api/projects')[1])
        self.assertEqual(data['active_project_id'], 'single')
        self.assertEqual(len(data['projects']), 1)
        self.assertEqual(self.request('GET', '/api/tree?project=single')[0], 200)
        self.assertEqual(self.request('GET', '/api/tree?project=other')[0], 404)
        self.assertEqual(self.request('POST', '/api/projects', {'create_new': True, 'name': 'x', 'goal': 'y'})[0], 409)


if __name__ == '__main__':
    unittest.main()

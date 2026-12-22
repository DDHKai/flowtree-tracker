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
        self.assertEqual({key: p['stats'][key] for key in ('done', 'in_progress', 'blocked', 'todo', 'new_count', 'total')},
                         dict(done=1, in_progress=1, blocked=1, todo=1, new_count=4, total=4))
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





from backend.registry import resume_file
from backend.dispatch import dispatch
from urllib.parse import urlencode
import contextlib
import io
import os
import shlex


class HandoffStoreTests(unittest.TestCase):
    setUp = StoreTests.setUp
    add = StoreTests.add

    def test_legacy_missing_or_null_handoff_needs_no_migration(self):
        self.add()
        before = self.path.read_bytes()
        self.assertIsNone(self.store.read()['nodes'][0].get('handoff'))
        self.assertEqual(before, self.path.read_bytes())
        data = self.store.read()
        data['nodes'][0]['handoff'] = None
        self.path.write_text(json.dumps(data), encoding='utf-8')
        self.assertIsNone(self.store.update('M1', title='旧数据仍可用')['handoff'])
        self.assertEqual(self.store.claim('M1', 'Codex')['handoff']['state'], 'claimed')

    def test_handoff_roundtrip_history_and_copy(self):
        self.add()
        files = ['backend/有 空格.py', 'tests/test_flowtree.py']
        node = self.store.handoff('M1', 'Codex', '跑回归测试', from_ai='Antigravity',
                                  done_summary='已对齐字段', touched_files=files, pitfalls='保持旧接口')
        capsule = node['handoff']
        self.assertEqual(capsule['state'], 'pending')
        self.assertEqual(capsule['claimed_by'], '')
        self.assertTrue(capsule['dispatched_at'].endswith('+08:00'))
        self.assertEqual(self.store.read()['history'][-1]['action'], 'handoff')
        self.assertEqual(json.loads(self.store.read()['history'][-1]['detail']), capsule)
        files.append('external')
        node['handoff']['next_step'] = '不应改变原文件'
        saved = self.store.read()['nodes'][0]['handoff']
        self.assertEqual(saved['next_step'], '跑回归测试')
        self.assertEqual(len(saved['touched_files']), 2)

    def test_claim_conflict_force_and_complete(self):
        self.add(status='blocked')
        self.store.handoff('M1', 'Codex', '继续做')
        node = self.store.claim('M1', 'Codex')
        self.assertEqual((node['owner_ai'], node['status']), ('Codex', 'in_progress'))
        stamp = node['handoff']['claimed_at']
        self.assertTrue(stamp.endswith('+08:00'))
        before = self.path.read_bytes()
        with self.assertRaises(Conflict):
            self.store.claim('M1', 'Claude')
        self.assertEqual(self.path.read_bytes(), before)
        self.store.claim('M1', 'Codex')  # Same claimant may safely retry.
        node = self.store.claim('M1', 'Claude', force=True)
        self.assertEqual(node['handoff']['claimed_by'], 'Claude')
        self.assertEqual(self.store.read()['history'][-1]['action'], 'claim')
        self.assertEqual(self.store.status('M1', 'done')['handoff']['state'], 'completed')
        self.add()
        self.store.handoff('M2', 'Codex', '直接完成')
        self.assertEqual(self.store.update('M2', status='done')['handoff']['state'], 'completed')
        self.add(status='done')
        self.assertEqual(self.store.claim('M3', 'Codex')['status'], 'done')

    def test_claim_thread_race_has_one_winner(self):
        self.add()
        self.store.handoff('M1', 'Codex', '先认领再做')
        barrier = threading.Barrier(12)
        def claim(i):
            barrier.wait(timeout=5)
            try:
                return Store(self.path).claim('M1', 'AI-' + str(i))['owner_ai']
            except Conflict:
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            winners = [r for r in pool.map(claim, range(12)) if r]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.store.read()['nodes'][0]['owner_ai'], winners[0])
        self.assertEqual(sum(h['action'] == 'claim' for h in self.store.read()['history']), 1)

    def test_claim_process_race_cli_force(self):
        self.add()
        base = [sys.executable, str(ROOT / 'backend/cli.py'), '--file', str(self.path), 'claim', 'M1', '--ai']
        env = dict(os.environ, FLOWTREE_NO_AUTO_HUD='1', PYTHONDONTWRITEBYTECODE='1')
        processes = [subprocess.Popen(base + ['AI-' + str(i)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) for i in range(6)]
        results = []
        for process in processes:
            out, err = process.communicate(timeout=20)
            self.assertIn(process.returncode, (0, 1), err)
            results.append(process.returncode)
        self.assertEqual(results.count(0), 1)
        result = subprocess.run(base + ['Codex', '--force'], capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['owner_ai'], 'Codex')

    def test_bad_handoff_and_claim_arguments_leave_file_unchanged(self):
        self.add()
        before = self.path.read_bytes()
        for fields in ({'to_ai': ''}, {'next_step': ''}, {'from_ai': 2}, {'done_summary': None},
                       {'touched_files': 'wrong'}, {'touched_files': [1]}, {'pitfalls': []}):
            args = dict(to_ai='Codex', next_step='继续')
            args.update(fields)
            with self.subTest(fields=fields), self.assertRaises(StoreError):
                self.store.handoff('M1', **args)
            self.assertEqual(self.path.read_bytes(), before)
        for args in (dict(ai=''), dict(ai='Codex', force='true')):
            with self.assertRaises(StoreError):
                self.store.claim('M1', **args)
        for method, args in ((self.store.handoff, ('missing', 'Codex', '继续')),
                             (self.store.claim, ('missing', 'Codex'))):
            with self.assertRaises(NotFound):
                method(*args)
        self.assertEqual(self.path.read_bytes(), before)

    def test_atomic_failure_of_handoff_and_claim(self):
        self.add()
        for method, args in ((self.store.handoff, ('M1', 'Codex', '继续')),
                             (self.store.claim, ('M1', 'Codex'))):
            before = self.path.read_bytes()
            with mock.patch('backend.store.os.replace', side_effect=OSError('disk failure')):
                with self.assertRaises(OSError):
                    method(*args)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list(self.path.parent.glob('*.tmp')))

    def test_cli_handoff_resume_and_hud_trigger(self):
        self.add()
        def cli(*args):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), mock.patch('backend.cli._maybe_launch_hud') as hud:
                self.assertEqual(flowtree_cli.main(['--file', str(self.path)] + list(args)), 0)
                hud.assert_called_once()
            return json.loads(stdout.getvalue())
        node = cli('handoff', 'M1', '--to', 'Codex', '--next', '关键词继续', '--from', 'Antigravity',
                   '--done', '上一步完成', '--files', 'a.py, b.py', '--pitfalls', '保留旧字段')
        self.assertEqual(node['handoff']['touched_files'], ['a.py', 'b.py'])
        result = cli('resume', '关键词', '--ai', 'Codex', '--claim')
        self.assertEqual(result['claimed_node']['owner_ai'], 'Codex')
        self.assertIn('上一步完成', result['brief_text'])
        cli('claim', 'M1', '--ai', 'Claude', '--force')


class ResumeTests(unittest.TestCase):
    setUp = RegistryTests.setUp
    create = RegistryTests.create

    def test_pending_summary_disabled_and_completion(self):
        a = self.create()
        store = self.registry.get_store(a['id'])
        store.add('待接棒', '让下一位知道怎么继续')
        store.handoff('M1', 'Codex', '继续实现', from_ai='Antigravity')
        p = self.registry.list_projects()['projects'][0]
        self.assertEqual(p['stats']['pending_handoffs'], 1)
        self.assertEqual(set(p['pending_handoffs'][0]), {'id', 'title', 'from_ai', 'to_ai', 'next_step', 'dispatched_at'})
        store.claim('M1', 'Codex')
        self.assertEqual(self.registry.list_projects()['projects'][0]['pending_handoffs'], [])
        store.handoff('M1', 'Codex', '继续')
        self.registry.update(a['id'], sync_enabled=False)
        p = self.registry.list_projects()['projects'][0]
        self.assertEqual(p['stats']['pending_handoffs'], 0)
        self.assertEqual(p['pending_handoffs'], [])

    def test_case_insensitive_match_all_required_fields(self):
        a = self.registry.add(create_new=True, name='ProjectKEY', goal='GoalKEY')
        store = self.registry.get_store(a['id'])
        store.add('TitleKEY', 'PurposeKEY')
        store.handoff('M1', 'RecipientKEY', 'NextKEY')
        for keyword in ('projectkey', 'GOALkey', 'TITLEkey', 'purposekey', 'recipientkey', 'nextkey'):
            result = self.registry.resume(keyword)
            self.assertEqual(result['project_id'], a['id'])
            self.assertEqual(result['matched_nodes'][0]['id'], 'M1')
        before = Path(a['file_path']).read_bytes()
        self.registry.resume('ProjectKEY', ai='Codex')
        self.assertEqual(Path(a['file_path']).read_bytes(), before)
        self.assertIsNone(self.registry.resume('no-match')['project_id'])
        for keyword in ('', '   ', None):
            with self.assertRaises(StoreError):
                self.registry.resume(keyword)

    def test_best_project_candidate_ai_preference_and_claim(self):
        old, preferred = self.create('Common 已完成'), self.create('Common 待接棒')
        self.registry.get_store(old['id']).add('Common 旧任务', '已做完', status='done')
        store = self.registry.get_store(preferred['id'])
        store.add('Common 阻塞', '先前卡住', status='blocked')
        store.add('Common 待接棒', '接着做')
        store.handoff('M2', 'Codex', '把剩余任务做完', from_ai='Antigravity',
                      done_summary='已准备输入', touched_files=['a.py'], pitfalls='保留旧接口')
        result = self.registry.resume('COMMON', ai='Codex', claim=True)
        self.assertEqual(result['project_id'], preferred['id'])
        self.assertEqual(result['preferred_node_id'], 'M2')
        self.assertEqual(result['claimed_node']['handoff']['state'], 'claimed')
        self.assertEqual(store.read()['nodes'][0]['owner_ai'], '')
        self.assertIn('a.py', result['brief_text'])
        self.assertIn('保留旧接口', result['brief_text'])
        self.assertIn('已准备输入', result['brief_text'])
        with self.assertRaises(Conflict):
            self.registry.resume('Common 待接棒', ai='Claude', claim=True)
        self.assertEqual(self.registry.resume('Common 待接棒', ai='Claude', claim=True, force=True)['claimed_node']['owner_ai'], 'Claude')
        with self.assertRaises(StoreError):
            self.registry.resume('Common', claim=True)

    def test_sync_filter_missing_corrupt_and_no_nodes(self):
        off = self.create('OnlyDisabled')
        self.registry.get_store(off['id']).add('OnlyDisabled', '不用读关闭的项目')
        self.registry.update(off['id'], sync_enabled=False)
        missing, corrupt = self.create('Missing'), self.create('Corrupt')
        Path(missing['file_path']).unlink()
        Path(corrupt['file_path']).write_text('invalid', encoding='utf-8')
        self.assertEqual(self.registry.resume('OnlyDisabled')['matched_nodes'], [])
        empty = self.create('Empty')
        self.assertEqual(self.registry.resume('Empty')['project_id'], empty['id'])
        with self.assertRaises(NotFound):
            self.registry.resume('Empty', ai='Codex', claim=True)

    def test_registry_cli_resume_claim_and_ai_tie(self):
        a = self.create('接棒项目')
        store = self.registry.get_store(a['id'])
        store.add('关键词一', '供第一位接棒')
        store.add('关键词二', '供第二位接棒')
        store.handoff('M1', 'Claude', '继续')
        store.handoff('M2', 'Codex', '继续')
        self.assertEqual(self.registry.resume('关键词', ai='Codex')['preferred_node_id'], 'M2')
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch('backend.cli._maybe_launch_hud') as hud:
            self.assertEqual(flowtree_cli.main(['--registry', str(self.registry.path), 'resume', '关键词', '--ai', 'Codex', '--claim']), 0)
        hud.assert_called_once_with(a['file_path'])
        self.assertEqual(json.loads(output.getvalue())['claimed_node']['id'], 'M2')


class HandoffHTTPTests(unittest.TestCase):
    setUp = HTTPTests.setUp
    cleanup = HTTPTests.cleanup
    request = HTTPTests.request

    def setUp(self):
        HTTPTests.setUp(self)
        self.store.add('接棒关键词', '告诉下一位任务目的')

    def test_handoff_claim_conflict_force_and_done_api(self):
        status, raw, _ = self.request('POST', '/api/nodes/M1/handoff', {'to_ai': 'Codex', 'next_step': '继续关键词', 'from_ai': 'Antigravity'})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['handoff']['state'], 'pending')
        barrier = threading.Barrier(2)
        def claim(ai):
            barrier.wait(timeout=5)
            return self.request('POST', '/api/nodes/M1/claim', {'ai': ai})[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(claim, ('Codex', 'Claude'))), [200, 409])
        status, raw, _ = self.request('POST', '/api/nodes/M1/claim', {'ai': 'Cursor', 'force': True})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['owner_ai'], 'Cursor')
        status, raw, _ = self.request('PATCH', '/api/nodes/M1', {'status': 'done'})
        self.assertEqual(json.loads(raw)['handoff']['state'], 'completed')

    def test_dispatch_card_has_no_desktop_side_effects(self):
        with mock.patch('backend.dispatch.subprocess.run') as run:
            status, raw, _ = self.request('POST', '/api/dispatch', {
                'node_id': 'M1', 'to_ai': 'Codex', 'next_step': '继续验证', 'from_ai': 'Antigravity',
                'done_summary': '接口已备好', 'touched_files': ['backend/含 空格.py'],
                'pitfalls': '别动前端', 'copy_clipboard': False, 'activate_app': False})
            run.assert_not_called()
        self.assertEqual(status, 200)
        result = json.loads(raw)
        self.assertFalse(result['clipboard_copied'])
        self.assertFalse(result['app_activated'])
        for text in ('《接棒派单卡》', 'HTTP', 'M1', '关键词', '接口已备好', '继续验证', '别动前端', 'backend/含 空格.py', 'cli.py', 'claim'):
            self.assertIn(text, result['prompt_text'])
        self.assertEqual(result['node']['handoff']['state'], 'pending')
        self.assertEqual(self.store.read()['history'][-1]['action'], 'handoff')

    def test_resume_get_is_read_only_and_validates_query(self):
        self.store.handoff('M1', 'Codex', '继续关键词')
        before = self.store.path.read_bytes()
        status, raw, _ = self.request('GET', '/api/resume?' + urlencode({'q': '关键词', 'ai': 'Codex', 'claim': 'true'}))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['matched_nodes'][0]['id'], 'M1')
        self.assertEqual(before, self.store.path.read_bytes())
        self.assertEqual(self.request('GET', '/api/resume')[0], 400)
        self.assertEqual(self.request('GET', '/api/resume?q=')[0], 400)
        self.assertEqual(self.request('GET', '/api/resume?q=x&q=y')[0], 400)
        self.assertEqual(self.request('GET', '/api/resume?q=no-match')[0], 200)

    def test_new_writes_reject_foreign_origin_bad_args_and_unknown_nodes(self):
        before = self.store.path.read_bytes()
        for path, body in (
            ('/api/nodes/M1/handoff', {'to_ai': 'Codex', 'next_step': '继续'}),
            ('/api/nodes/M1/claim', {'ai': 'Codex'}),
            ('/api/dispatch', {'node_id': 'M1', 'to_ai': 'Codex', 'next_step': '继续', 'copy_clipboard': False}),
        ):
            self.assertEqual(self.request('POST', path, body, {'Origin': 'https://foreign.invalid'})[0], 400)
            self.assertEqual(before, self.store.path.read_bytes())
        self.assertEqual(self.request('POST', '/api/nodes/M1/claim', {'ai': 'Codex', 'force': 'true'})[0], 400)
        self.assertEqual(self.request('POST', '/api/dispatch', {'node_id': 'M1', 'to_ai': 'Codex', 'next_step': '继续', 'copy_clipboard': 'false'})[0], 400)
        self.assertEqual(self.request('POST', '/api/nodes/missing/claim', {'ai': 'Codex'})[0], 404)
        self.assertEqual(self.request('POST', '/api/nodes/missing/handoff', {'to_ai': 'Codex', 'next_step': '继续'})[0], 404)
        self.assertEqual(before, self.store.path.read_bytes())
        origin = 'http://127.0.0.1:' + str(self.server.server_port)
        self.assertEqual(self.request('POST', '/api/nodes/M1/claim', {'ai': 'Codex'}, {'Origin': origin})[0], 200)


class HandoffMultiHTTPTests(unittest.TestCase):
    setUp = MultiHTTPTests.setUp
    cleanup = HTTPTests.cleanup
    request = HTTPTests.request
    stream = MultiHTTPTests.stream

    def test_project_isolation_dispatch_and_cross_project_resume(self):
        for project in (self.a, self.b):
            self.registry.get_store(project['id']).add(project['name'], '项目隔离关键词')
        qb = '?project=' + self.b['id']
        status, raw, _ = self.request('POST', '/api/dispatch' + qb, {'node_id': 'M1', 'to_ai': 'Codex', 'next_step': '继续关键词', 'copy_clipboard': False, 'activate_app': False})
        self.assertEqual(status, 200)
        self.assertIsNone(self.registry.get_store(self.a['id']).read()['nodes'][0].get('handoff'))
        status, raw, _ = self.request('GET', '/api/resume?' + urlencode({'q': '关键词', 'ai': 'Codex'}))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['project_id'], self.b['id'])
        self.assertEqual(self.request('POST', '/api/nodes/M1/claim' + qb, {'ai': 'Codex'})[0], 200)
        self.assertEqual(self.registry.get_store(self.a['id']).read()['nodes'][0]['owner_ai'], '')
        self.assertEqual(self.request('POST', '/api/nodes/M1/handoff?project=missing', {'to_ai': 'Codex', 'next_step': '继续'})[0], 404)

    def test_handoff_and_claim_refresh_existing_sse_and_summary(self):
        self.registry.get_store(self.a['id']).add('接棒', '让大家看到接棒状态')
        events = self.stream()
        for _ in range(3):
            events.get(timeout=4)
        qa = '?project=' + self.a['id']
        self.assertEqual(self.request('POST', '/api/nodes/M1/handoff' + qa, {'to_ai': 'Codex', 'next_step': '继续验证'})[0], 200)
        event, summary = events.get(timeout=4)
        self.assertEqual(event, 'projects_update')
        self.assertEqual(summary['projects'][0]['stats']['pending_handoffs'], 1)
        self.assertEqual(events.get(timeout=4)[1]['nodes'][0]['handoff']['state'], 'pending')
        self.assertEqual(self.request('POST', '/api/nodes/M1/claim' + qa, {'ai': 'Codex'})[0], 200)
        self.assertEqual(events.get(timeout=4)[1]['projects'][0]['stats']['pending_handoffs'], 0)
        self.assertEqual(events.get(timeout=4)[1]['nodes'][0]['handoff']['state'], 'claimed')


class DispatchIntegrationTests(unittest.TestCase):
    setUp = StoreTests.setUp
    add = StoreTests.add

    def test_mac_whitelist_uses_fixed_argv_and_clipboard_stdin(self):
        self.add()
        for ai, app in (('Antigravity', 'Antigravity.app'), ('Claude', 'Claude.app'), ('Cursor', 'Cursor.app')):
            with mock.patch('backend.dispatch.sys.platform', 'darwin'), mock.patch('backend.dispatch.subprocess.run') as run:
                result = dispatch(self.store, 'M1', ai, '继续', copy_clipboard=True, activate_app=True)
                self.assertTrue(result['clipboard_copied'])
                self.assertTrue(result['app_activated'])
                self.assertEqual(run.call_args_list[0].args[0], ['/usr/bin/pbcopy'])
                self.assertEqual(run.call_args_list[0].kwargs['input'], result['prompt_text'])
                self.assertEqual(run.call_args_list[1].args[0], ['/usr/bin/open', '-a', app])
                for call in run.call_args_list:
                    self.assertNotIn('shell', call.kwargs)

    def test_unknown_target_non_mac_and_desktop_failure(self):
        self.add()
        with mock.patch('backend.dispatch.sys.platform', 'darwin'), mock.patch('backend.dispatch.subprocess.run') as run:
            result = dispatch(self.store, 'M1', 'Cursor; touch /tmp/forbidden', '继续', copy_clipboard=False, activate_app=True)
            run.assert_not_called()
            self.assertFalse(result['app_activated'])
        with mock.patch('backend.dispatch.sys.platform', 'linux'), mock.patch('backend.dispatch.subprocess.run') as run:
            result = dispatch(self.store, 'M1', 'Claude', '继续', copy_clipboard=True, activate_app=True)
            run.assert_not_called()
            self.assertFalse(result['clipboard_copied'])
        with mock.patch('backend.dispatch.sys.platform', 'darwin'), mock.patch('backend.dispatch.subprocess.run', side_effect=OSError('unavailable')):
            result = dispatch(self.store, 'M1', 'Claude', '继续', copy_clipboard=True, activate_app=True)
            self.assertFalse(result['clipboard_copied'])
            self.assertFalse(result['app_activated'])
            self.assertEqual(self.store.read()['nodes'][0]['handoff']['state'], 'pending')

    def test_card_claim_command_quotes_paths_and_arguments(self):
        odd = Path(self.tmp.name) / "项目 ' 引号 空格.json"
        store = Store(odd)
        store.init('测试项目', '检查命令可用')
        store.add('命令', '命令可以复制到终端', id='custom;id')
        result = dispatch(store, 'custom;id', 'AI name;literal', '继续', copy_clipboard=False, activate_app=False)
        command = shlex.split(result['prompt_text'].splitlines()[-1])
        self.assertEqual(command[0], 'python3')
        command[0] = sys.executable
        p = subprocess.run(command, capture_output=True, text=True,
                           env=dict(os.environ, FLOWTREE_NO_AUTO_HUD='1', PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)['owner_ai'], 'AI name;literal')


if __name__ == '__main__':
    unittest.main()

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


if __name__ == '__main__':
    unittest.main()

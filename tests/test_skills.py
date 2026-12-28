"""Unit tests for FlowTree Skill effectiveness tracker (backend/skills.py + API + CLI + MCP + Bridge)."""
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib import request as urlreq

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.skills import SkillTracker, parse_skills_ledger
from backend.store import Store, StoreError
from backend.registry import Registry
from backend.server import FlowTreeServer
from backend.mcp_server import handle_rpc
from backend.bridge import bridge_dirs, process_inbox_once
from backend import cli


SAMPLE_LEDGER = """# Test Skills Ledger

## 一、已安装 CLI 工具与运行时（可直接调用）

| 工具 / 运行时 | 版本 | 实际安装路径 | 可直接调用的命令 | 核心作用与适用场景 | 卸载方式 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FFmpeg & ffprobe** | `v9.1` | `~/.local/bin/ffmpeg` | `ffmpeg`, `ffprobe` | 视频转码与抽帧 | 删软链 |
| **BrowserSkill (`bsk` CLI)** | `v0.5.0` | `~/.local/bin/bsk` | `bsk` | 浏览器隔离自动化 | 删软链 |

## 二、已部署的大型工程套件（独立隔离，随时可删）

| 套件名称 | 适用规模 | 来源与星数 | 源码与运行目录 | 运行环境状态 | 核心作用 | 卸载方式 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Diagram Design** | `[个人用]` `[多人用（团队）]` | repo | `04/diagram-design/` | **100% 就绪** | 生成架构图与流程图 | 删目录 |
| **Cold Pack（整仓冷归档）** | `[个人用]` `[企业级]` | repo | `90/cold-pack/` | **整仓只读归档**：刻意不挂载进默认列表 | 偶尔按需单读 | 删目录 |

## 三、给其他 AI 智能体的快速调取示例

- `ffmpeg -i a.mp4 b.wav`

## 四、已评估暂缓部署的候选方案（按需可一键启用）

| 候选项目 / Skill | 适用规模 | 来源与星数 | 核心功能与适用场景 | 暂缓部署原因 | 方案 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **DeferredTool** | `[企业级]` | repo | 重型企业方案 | 暂缓 | 后续 |
"""

SAMPLE_README = """# Skills

## 已部署 Skills 台账

| Skill 名称 | 分类目录 | 来源仓库 | 状态 | 部署时间 |
| :--- | :--- | :--- | :--- | :--- |
| `diagram-design` | `04/diagram-design/` | repo | 已审计 | 2026-10-01 |
| `fresh-skill` | `01/fresh-skill/` | repo | 已审计 | 2026-12-20 |
| `old-unused` | `01/old-unused/` | repo | 已审计 | 2026-10-15 |
"""


class SkillTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.skills_dir = self.root / 'skills_docs'
        self.skills_dir.mkdir()
        self.ledger = self.skills_dir / '01_本机已安装工具与运行时总台账.md'
        self.ledger.write_text(SAMPLE_LEDGER, encoding='utf-8')
        (self.skills_dir / 'README.md').write_text(SAMPLE_README, encoding='utf-8')
        self.tracker = SkillTracker(base_dir=self.root, ledger_path=self.ledger)
        self.ref_time = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_ledger_skips_deferred_and_detects_cold_archive(self):
        items = parse_skills_ledger(self.ledger)
        by_id = {i['id']: i for i in items}
        self.assertIn('diagram-design', by_id)
        self.assertIn('cold-pack', by_id)
        self.assertIn('bsk', by_id)
        self.assertIn('fresh-skill', by_id)
        self.assertIn('old-unused', by_id)
        # Section 4 deferred candidates must NOT be parsed as deployed
        self.assertNotIn('deferredtool', by_id)
        self.assertEqual(by_id['cold-pack']['deployment_status'], 'cold_archive')
        self.assertIn('[企业级]', by_id['cold-pack']['scales'])
        self.assertEqual(by_id['diagram-design']['installed_at'], '2026-10-01')

    def test_secret_pattern_rejection(self):
        with self.assertRaises(StoreError):
            self.tracker.log_usage('Antigravity', 'bsk', 'success', note='used sk-1234567890abcdef123456')
        with self.assertRaises(StoreError):
            self.tracker.log_usage('Antigravity', 'bsk', 'success', note='password=supersecretvalue')
        with self.assertRaises(StoreError):
            self.tracker.set_override('bsk', 'keep', note='ghp_1234567890abcdefghij12345')

    def test_four_color_classification_and_overrides(self):
        ts_recent = (self.ref_time - timedelta(days=2)).isoformat()
        # Core: 4 calls, 4 success -> core
        for i in range(4):
            self.tracker.log_usage('Antigravity', 'diagram-design', 'success', note=f'出图稳 #{i}', project='Demo', timestamp=ts_recent)
        # Useful: 1 call, 1 success -> useful
        self.tracker.log_usage('Codex', 'bsk', 'success', note='抓取顺畅', timestamp=ts_recent)
        # Abnormal: 2 failed, 1 success -> abnormal
        self.tracker.log_usage('Codex', 'flaky-tool', 'failed', note='经常超时', timestamp=ts_recent)
        self.tracker.log_usage('Codex', 'flaky-tool', 'failed', note='报错', timestamp=ts_recent)
        self.tracker.log_usage('Codex', 'flaky-tool', 'success', note='偶尔成功', timestamp=ts_recent)

        report = self.tracker.build_report(days=30, reference_time=self.ref_time)
        by_id = {i['id']: i for i in report['items']}

        self.assertEqual(by_id['diagram-design']['state'], 'core')
        self.assertEqual(by_id['diagram-design']['success_rate'], 100.0)
        self.assertEqual(by_id['bsk']['state'], 'useful')
        self.assertEqual(by_id['flaky-tool']['state'], 'abnormal')
        self.assertEqual(by_id['old-unused']['state'], 'dormant')
        self.assertEqual(by_id['fresh-skill']['state'], 'new_watch')
        self.assertEqual(by_id['cold-pack']['state'], 'cold_archive')

        # Manual override: mark old-unused as keep -> useful
        self.tracker.set_override('old-unused', 'keep', note='季度复盘才用，保留')
        report2 = self.tracker.build_report(days=30, reference_time=self.ref_time)
        by_id2 = {i['id']: i for i in report2['items']}
        self.assertEqual(by_id2['old-unused']['state'], 'useful')
        self.assertEqual(by_id2['old-unused']['auto_state'], 'dormant')
        self.assertEqual(by_id2['old-unused']['override']['action'], 'keep')

        # Clear override -> back to dormant
        self.tracker.set_override('old-unused', 'clear')
        report3 = self.tracker.build_report(days=30, reference_time=self.ref_time)
        by_id3 = {i['id']: i for i in report3['items']}
        self.assertEqual(by_id3['old-unused']['state'], 'dormant')
        self.assertIsNone(by_id3['old-unused']['override'])

    def test_cli_http_mcp_and_bridge_integration(self):
        reg_path = self.root / 'registry.json'
        tree_path = self.root / 'flowtree.json'
        Store(tree_path).init('TestProj', 'TestGoal')
        reg = Registry(reg_path)
        reg.add(str(tree_path), name='TestProj')

        # 1. CLI log + report + override
        buf = io.StringIO()
        old_out = sys.stdout
        try:
            sys.stdout = buf
            rc = cli.main(['--registry', str(reg_path), 'skill', 'log', '--ai', 'Antigravity', '--skill', 'diagram-design', '--status', 'success', '--note', 'CLI实测'])
            self.assertEqual(rc, 0)
            buf.truncate(0); buf.seek(0)
            rc = cli.main(['--registry', str(reg_path), 'skill', 'override', 'diagram-design', '--action', 'keep', '--note', '主力保留'])
            self.assertEqual(rc, 0)
            buf.truncate(0); buf.seek(0)
            rc = cli.main(['--registry', str(reg_path), 'skill', 'report', '--ledger', str(self.ledger), '--days', '30'])
            self.assertEqual(rc, 0)
            rep = json.loads(buf.getvalue())
            self.assertTrue(rep['ledger_loaded'])
        finally:
            sys.stdout = old_out

        # 2. MCP flowtree_skill_log & flowtree_skill_report
        resp = handle_rpc(reg, {
            'jsonrpc': '2.0', 'id': 11, 'method': 'tools/call',
            'params': {'name': 'flowtree_skill_log', 'arguments': {'ai': 'Codex', 'skill': 'bsk', 'status': 'partial', 'note': 'MCP实测'}}
        })
        self.assertFalse(resp['result']['isError'])

        # 3. Local file bridge skill_log
        inbox, processed = bridge_dirs(reg_path)
        (inbox / 'req_skill.json').write_text(json.dumps({
            'action': 'skill_log',
            'ai': 'RemoteAgent',
            'skill': 'diagram-design',
            'status': 'success',
            'note': 'Bridge实测',
        }), encoding='utf-8')
        results = process_inbox_once(reg, trigger_hud=False)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['ok'])
        self.assertTrue((processed / 'req_skill.result.json').is_file())

        # 4. HTTP API /api/skills/log, /api/skills/override, /api/skills/report
        tracker = SkillTracker(base_dir=self.root, ledger_path=self.ledger)
        server = FlowTreeServer(store=tree_path, port=0, registry=reg, skill_tracker=tracker)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            origin = f'http://127.0.0.1:{port}'
            req = urlreq.Request(
                f'{origin}/api/skills/log',
                data=json.dumps({'ai': 'Antigravity', 'skill': 'diagram-design', 'status': 'success', 'note': 'HTTP实测'}).encode('utf-8'),
                headers={'Content-Type': 'application/json', 'Origin': origin},
                method='POST',
            )
            with urlreq.urlopen(req) as r:
                self.assertEqual(r.status, 201)

            with urlreq.urlopen(f'{origin}/api/skills/report?days=30') as r:
                self.assertEqual(r.status, 200)
                data = json.loads(r.read().decode('utf-8'))
                dd = next(i for i in data['items'] if i['id'] == 'diagram-design')
                self.assertEqual(dd['calls'], 3)
                self.assertEqual(dd['state'], 'core')
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()

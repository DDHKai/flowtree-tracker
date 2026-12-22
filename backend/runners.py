"""Hybrid runner detection & safe opt-in execution (Antigravity API / CLI / Desktop+MCP)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import urllib.error
import urllib.request

DESKTOP_APPS = {
    'Antigravity': 'Antigravity.app',
    'Claude': 'Claude.app',
    'Cursor': 'Cursor.app',
}

CLI_RUNNERS = {
    'Codex': ('codex', ['exec']),
    'Claude': ('claude', ['-p']),
}


def detect_runners(project_root=None):
    """Inspect locally available dispatch capabilities (read-only, zero side effects)."""
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent
    mcp_script = str(root / 'backend' / 'mcp_server.py')
    reg_path = str(root / 'registry.json')

    agy_api = bool(os.environ.get('ANTIGRAVITY_LS_ADDRESS') and os.environ.get('ANTIGRAVITY_CSRF_TOKEN'))
    runners = []

    # 1. Antigravity
    agy_app = Path('/Applications/Antigravity.app').exists()
    runners.append({
        'ai': 'Antigravity',
        'mode': 'direct_api' if agy_api else ('desktop_mcp' if agy_app else 'mcp_only'),
        'auto_exec_ready': agy_api,
        'desktop_ready': agy_app,
        'mcp_ready': True,
        'summary': '原生 ConversationService 直连自动开干' if agy_api else '唤起桌面端 + MCP 收件箱领单',
    })

    # 2. Codex / Claude CLI
    for ai, (binary, _flags) in CLI_RUNNERS.items():
        found = shutil.which(binary)
        runners.append({
            'ai': ai,
            'mode': 'cli_runner' if found else 'mcp_only',
            'auto_exec_ready': bool(found),
            'desktop_ready': Path('/Applications/' + DESKTOP_APPS.get(ai, '__none__')).exists(),
            'mcp_ready': True,
            'binary': found or '',
            'summary': f'检测到本地 {binary} CLI，支持一键无头开跑' if found else f'未装全局 {binary} CLI，走 MCP 收件箱 / 剪贴板接棒',
        })

    # 3. Claude / Cursor
    for ai in ('Cursor',):
        app_ok = Path('/Applications/' + DESKTOP_APPS[ai]).exists()
        runners.append({
            'ai': ai,
            'mode': 'desktop_mcp' if app_ok else 'mcp_only',
            'auto_exec_ready': False,
            'desktop_ready': app_ok,
            'mcp_ready': True,
            'summary': '唤起桌面端 + MCP 收件箱（支持定时巡检自动领单）' if app_ok else 'MCP 收件箱领单',
        })

    mcp_config = {
        'mcpServers': {
            'flowtree-tracker': {
                'command': 'python3',
                'args': [mcp_script, '--registry', reg_path],
            }
        }
    }
    return {
        'runners': runners,
        'mcp_script': mcp_script,
        'registry_path': reg_path,
        'mcp_config': mcp_config,
    }


def try_auto_execute(to_ai, title, prompt_text, work_dir=None):
    """Safely launch an eligible direct runner when explicitly requested (auto_execute=True)."""
    # 通道 1：Antigravity 原生 ConversationService HTTP+JSON
    if to_ai == 'Antigravity':
        addr = os.environ.get('ANTIGRAVITY_LS_ADDRESS')
        token = os.environ.get('ANTIGRAVITY_CSRF_TOKEN')
        if not (addr and token):
            return {'launched': False, 'mode': 'none', 'detail': '未检测到 Antigravity 本地会话令牌，已自动回退唤起/MCP 模式'}
        url = f'http://{addr}/product.v1.ConversationService/CreateConversation'
        body = {'title': f'[FlowTree] {title}', 'prompt': [{'text': prompt_text}]}
        if os.environ.get('ANTIGRAVITY_PROJECT_ID'):
            body['projectId'] = os.environ['ANTIGRAVITY_PROJECT_ID']
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
            headers={
                'Content-Type': 'application/json',
                'Connect-Protocol-Version': '1',
                'x-antigravity-csrf-token': token,
            },
            method='POST',
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return {'launched': True, 'mode': 'direct_api', 'detail': f'已直连创建 Antigravity 新对话 (HTTP {resp.status})'}
        except (urllib.error.URLError, OSError) as exc:
            return {'launched': False, 'mode': 'direct_api', 'detail': f'Antigravity API 调用失败: {exc}'}

    # 通道 2：白名单官方 CLI（如 codex exec / claude -p）
    if to_ai in CLI_RUNNERS:
        binary, flags = CLI_RUNNERS[to_ai]
        found = shutil.which(binary)
        if not found:
            return {'launched': False, 'mode': 'none', 'detail': f'本机未检测到 {binary} CLI，已自动回退 MCP 收件箱模式'}
        log_dir = Path(work_dir or Path(__file__).resolve().parent.parent) / 'runner_logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f'{to_ai.lower()}_{int(time.time())}.log'
        try:
            with open(log_file, 'w', encoding='utf-8') as lf:
                subprocess.Popen(
                    [found, *flags, prompt_text],
                    cwd=str(work_dir) if work_dir else None,
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                )
            return {'launched': True, 'mode': 'cli_runner', 'detail': f'已拉起 {binary} CLI 后台执行，日志: {log_file.name}'}
        except OSError as exc:
            return {'launched': False, 'mode': 'cli_runner', 'detail': f'拉起 {binary} 失败: {exc}'}

    return {'launched': False, 'mode': 'desktop_mcp', 'detail': f'{to_ai} 暂无公开无头执行 API，已写入待接棒收件箱（MCP 可自动领单）'}

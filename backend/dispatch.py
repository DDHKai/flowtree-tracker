"""Local dispatch cards and optional macOS integrations; never run a shell."""
from pathlib import Path
import shlex
import subprocess
import sys

try:
    from .store import StoreError
    from .runners import try_auto_execute
except ImportError:
    from store import StoreError
    from runners import try_auto_execute

APP_WHITELIST = {
    'Antigravity': 'Antigravity.app',
    'Claude': 'Claude.app',
    'Cursor': 'Cursor.app',
}


def dispatch(store, node_id, to_ai, next_step, from_ai='', done_summary='',
             touched_files=None, pitfalls='', copy_clipboard=True, activate_app=False,
             auto_execute=False):
    for key, value in (('copy_clipboard', copy_clipboard), ('activate_app', activate_app), ('auto_execute', auto_execute)):
        if type(value) is not bool:
            raise StoreError(key + ' 必须为 bool')
    project_name = store.read()['project_name']
    node = store.handoff(node_id, to_ai, next_step, from_ai=from_ai, done_summary=done_summary,
                         touched_files=touched_files, pitfalls=pitfalls)
    capsule = node['handoff']
    cli_path = str(Path(__file__).resolve().parent / 'cli.py')
    command = shlex.join(['python3', cli_path, '--file', str(store.path), 'claim', node['id'], '--ai', to_ai])
    prompt_text = '\n'.join([
        '《接棒派单卡》', '项目：' + project_name, '节点：' + node['id'] + ' ' + node['title'],
        '关键词：' + node['title'], '交接：' + from_ai + ' -> ' + to_ai,
        '目的：' + node['purpose'], '已完成：' + done_summary, '下一步：' + next_step,
        '涉及文件：' + ', '.join(capsule['touched_files']), '避坑：' + pitfalls,
        '先执行原子认领，成功后再开始；409 表示已被其他 AI 认领：', command,
    ])
    copied, activated = False, False
    if sys.platform == 'darwin':
        if copy_clipboard:
            try:
                subprocess.run(['/usr/bin/pbcopy'], input=prompt_text, text=True, encoding='utf-8',
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=True)
                copied = True
            except (OSError, subprocess.SubprocessError):
                pass  # Handoff is durable even if a desktop integration is unavailable.
        if activate_app and to_ai in APP_WHITELIST:
            try:
                subprocess.run(['/usr/bin/open', '-a', APP_WHITELIST[to_ai]],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=True)
                activated = True
            except (OSError, subprocess.SubprocessError):
                pass
    auto_exec = {'launched': False, 'mode': 'none', 'detail': ''}
    if auto_execute:
        auto_exec = try_auto_execute(to_ai, node['title'], prompt_text, work_dir=store.path.parent)
    return dict(node=node, prompt_text=prompt_text, clipboard_copied=copied, app_activated=activated, auto_execute=auto_exec)

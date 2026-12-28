"""Run as python3 backend/cli.py [--file PATH] COMMAND."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

try:
    from .store import Store, StoreError, STATUSES
    from .server import serve
    from .registry import Registry, resume_file
    from .skills import SkillTracker, USAGE_STATUSES, OVERRIDE_ACTIONS
except ImportError:
    from store import Store, StoreError, STATUSES
    from server import serve
    from registry import Registry, resume_file
    from skills import SkillTracker, USAGE_STATUSES, OVERRIDE_ACTIONS


def _maybe_launch_hud(target_path):
    """Auto-launch native macOS FlowTree HUD.app when an AI writes task progress."""
    if sys.platform != 'darwin':
        return
    if os.environ.get('FLOWTREE_NO_AUTO_HUD') == '1' or os.environ.get('CI') == '1' or 'unittest' in sys.modules:
        return
    try:
        resolved = str(Path(target_path).expanduser().resolve())
        tmp_root = str(Path(tempfile.gettempdir()).resolve())
        if resolved.startswith(tmp_root) or resolved.startswith('/tmp/') or resolved.startswith('/private/tmp/'):
            return
        project_root = Path(__file__).resolve().parent.parent
        hud_app = project_root / 'FlowTree HUD.app'
        if not hud_app.is_dir():
            return
        # 1. 写入触发标记文件，供 macOS launchd WatchPaths 在沙盒外拉起 HUD（穿透 AI 沙盒）
        try:
            (project_root / '.hud_trigger').write_text(resolved + '\n', encoding='utf-8')
        except OSError:
            pass
        # 2. 若当前非沙盒环境，也直接尝试后台拉起（不抢焦点）
        running = subprocess.run(['pgrep', '-x', 'FlowTreeHUD'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if running.returncode == 0:
            return
        subprocess.Popen(['open', '-g', '-a', str(hud_app)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def parser():
    p = argparse.ArgumentParser(description='FlowTree 本地多 AI 进度追踪')
    p.add_argument('--file', default='./flowtree.json')
    p.add_argument('--registry')
    commands = p.add_subparsers(dest='command', required=True)
    for name in ('init', 'add', 'status', 'update', 'ack-new', 'show', 'serve', 'projects', 'handoff', 'claim', 'resume', 'skill'):
        c = commands.add_parser(name)
        c.add_argument('--file', default=argparse.SUPPRESS)
        c.add_argument('--registry', default=argparse.SUPPRESS)
        if name == 'skill':
            sub = c.add_subparsers(dest='skill_command', required=True)
            for action in ('log', 'report', 'override'):
                item = sub.add_parser(action)
                item.add_argument('--registry', default=argparse.SUPPRESS)
                item.add_argument('--ledger', dest='ledger_path', default=None)
                if action == 'log':
                    item.add_argument('--ai', required=True)
                    item.add_argument('--skill', required=True)
                    item.add_argument('--status', choices=USAGE_STATUSES, default='success')
                    item.add_argument('--note', default='')
                    item.add_argument('--project', default='')
                elif action == 'report':
                    item.add_argument('--days', type=int, default=30)
                    item.add_argument('--ai')
                    item.add_argument('--state')
                    item.add_argument('--scale')
                    item.add_argument('--deployment')
                    item.add_argument('--q')
                elif action == 'override':
                    item.add_argument('skill')
                    item.add_argument('--action', choices=OVERRIDE_ACTIONS, required=True)
                    item.add_argument('--note', default='')
        elif name == 'handoff':
            c.add_argument('id')
            c.add_argument('--to', dest='to_ai', required=True)
            c.add_argument('--next', dest='next_step', required=True)
            c.add_argument('--from', dest='from_ai', default='')
            c.add_argument('--done', dest='done_summary', default='')
            c.add_argument('--files', default='')
            c.add_argument('--pitfalls', default='')
        elif name == 'claim':
            c.add_argument('id')
            c.add_argument('--ai', required=True)
            c.add_argument('--force', action='store_true')
        elif name == 'resume':
            c.add_argument('keyword')
            c.add_argument('--ai')
            c.add_argument('--claim', action='store_true')
            c.add_argument('--force', action='store_true')
        elif name == 'projects':
            sub = c.add_subparsers(dest='project_command', required=True)
            for action in ('list', 'add', 'sync', 'archive', 'unarchive', 'remove'):
                item = sub.add_parser(action)
                item.add_argument('--registry', default=argparse.SUPPRESS)
                if action == 'add':
                    item.add_argument('--file', dest='project_file', required=True)
                    item.add_argument('--name')
                    item.add_argument('--no-sync', action='store_true')
                elif action in ('sync', 'archive', 'unarchive', 'remove'):
                    item.add_argument('project_id')
                    if action == 'sync':
                        group = item.add_mutually_exclusive_group(required=True)
                        group.add_argument('--on', dest='sync_enabled', action='store_true')
                        group.add_argument('--off', dest='sync_enabled', action='store_false')
        elif name == 'init':
            c.add_argument('--name', required=True)
            c.add_argument('--goal', required=True)
        elif name in ('add', 'update'):
            if name == 'update':
                c.add_argument('id')
            c.add_argument('--title', required=name == 'add')
            c.add_argument('--purpose', required=name == 'add')
            c.add_argument('--track', choices=('main', 'branch'))
            c.add_argument('--parent', dest='parent_id')
            c.add_argument('--ai', dest='owner_ai')
            c.add_argument('--issue', dest='issue_note')
            c.add_argument('--order', type=int)
            if name == 'add':
                c.add_argument('--id')
                c.add_argument('--status', choices=STATUSES)
        elif name == 'status':
            c.add_argument('id')
            c.add_argument('status', choices=STATUSES)
            c.add_argument('--issue', dest='issue_note')
            c.add_argument('--ai', dest='owner_ai')
        elif name == 'ack-new':
            group = c.add_mutually_exclusive_group(required=True)
            group.add_argument('id', nargs='?')
            group.add_argument('--all', action='store_true')
        elif name == 'serve':
            c.add_argument('--port', type=int, default=18765)
            c.add_argument('--open', action='store_true')
    return p


def show(data):
    print(data['project_name'] + '\n目标：' + data['project_goal'])
    children = {}
    for node in data['nodes']:
        children.setdefault(node['parent_id'], []).append(node)
    pending = [(n, 0) for n in reversed(sorted(children.get(None, []), key=lambda n: n.get('order', 0)))]
    lights = dict(done='🟢', in_progress='🟡', blocked='🔴', todo='⚪')
    while pending:
        n, depth = pending.pop()
        print('  ' * depth + lights[n['status']] + ' ' + n['id'] + ' ' + n['title'] + (' [NEW]' if n['is_new'] else '') + ' (' + n.get('owner_ai', '') + ')')
        print('  ' * depth + '  目的：' + n['purpose'])
        if n.get('issue_note'):
            print('  ' * depth + '  问题：' + n['issue_note'])
        pending.extend((child, depth + 1) for child in reversed(sorted(children.get(n['id'], []), key=lambda n: n.get('order', 0))))


def main(argv=None):
    args = vars(parser().parse_args(argv))
    store = Store(args.pop('file'))
    command = args.pop('command')
    registry_path = args.pop('registry')
    try:
        if command == 'skill':
            base_dir = Path(registry_path).expanduser().resolve().parent if registry_path else Path(__file__).resolve().parent.parent
            tracker = SkillTracker(base_dir=base_dir, ledger_path=args.get('ledger_path'))
            action = args['skill_command']
            if action == 'log':
                result = tracker.log_usage(
                    ai=args['ai'],
                    skill=args['skill'],
                    status=args['status'],
                    note=args['note'],
                    project=args['project'],
                )
            elif action == 'override':
                result = tracker.set_override(
                    skill=args['skill'],
                    action=args['action'],
                    note=args['note'],
                )
            else:
                result = tracker.build_report(
                    days=args['days'],
                    ai=args.get('ai'),
                    state=args.get('state'),
                    scale=args.get('scale'),
                    deployment=args.get('deployment'),
                    q=args.get('q'),
                )
        elif command == 'handoff':
            node_id = args.pop('id')
            files = args.pop('files')
            result = store.handoff(node_id, touched_files=[f.strip() for f in files.split(',') if f.strip()], **args)
            _maybe_launch_hud(store.path)
        elif command == 'claim':
            node_id = args.pop('id')
            result = store.claim(node_id, **args)
            _maybe_launch_hud(store.path)
        elif command == 'resume':
            result = Registry(registry_path).resume(**args) if registry_path else resume_file(store, **args)
            if result['file_path']:
                _maybe_launch_hud(result['file_path'])
        elif command == 'projects':
            registry = Registry(registry_path or './registry.json')
            action = args['project_command']
            if action == 'list':
                result = registry.list_projects()
            elif action == 'add':
                result = registry.add(file_path=args['project_file'], name=args['name'], sync_enabled=not args['no_sync'])
                _maybe_launch_hud(args['project_file'])
            elif action == 'sync':
                result = registry.update(args['project_id'], sync_enabled=args['sync_enabled'])
                if args['sync_enabled']:
                    _maybe_launch_hud(registry.path)
            elif action == 'archive':
                result = registry.update(args['project_id'], archived=True)
            elif action == 'unarchive':
                result = registry.update(args['project_id'], archived=False)
            else:
                result = registry.remove(args['project_id'])
        elif command == 'init':
            result = store.init(args['name'], args['goal'])
            _maybe_launch_hud(store.path)
        elif command in ('add', 'update', 'status'):
            fields = {k: v for k, v in args.items() if v is not None}
            if command == 'add':
                result = store.add(**fields)
            else:
                node_id = fields.pop('id')
                result = store.update(node_id, **fields)
            _maybe_launch_hud(store.path)
        elif command == 'ack-new':
            result = store.ack_new(all=True) if args['all'] else store.ack_new(ids=[args['id']])
        elif command == 'show':
            show(store.read())
            return 0
        else:
            serve(store.path, args['port'], args['open'], registry=registry_path)
            return 0
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (StoreError, OSError) as exc:
        print('错误：' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

"""Run as python3 backend/cli.py [--file PATH] COMMAND."""
import argparse
import json
import sys

try:
    from .store import Store, StoreError, STATUSES
    from .server import serve
except ImportError:
    from store import Store, StoreError, STATUSES
    from server import serve


def parser():
    p = argparse.ArgumentParser(description='FlowTree 本地多 AI 进度追踪')
    p.add_argument('--file', default='./flowtree.json')
    commands = p.add_subparsers(dest='command', required=True)
    for name in ('init', 'add', 'status', 'update', 'ack-new', 'show', 'serve'):
        c = commands.add_parser(name)
        c.add_argument('--file', default=argparse.SUPPRESS)
        if name == 'init':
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
    try:
        if command == 'init':
            result = store.init(args['name'], args['goal'])
        elif command in ('add', 'update', 'status'):
            fields = {k: v for k, v in args.items() if v is not None}
            if command == 'add':
                result = store.add(**fields)
            else:
                node_id = fields.pop('id')
                result = store.update(node_id, **fields)
        elif command == 'ack-new':
            result = store.ack_new(all=True) if args['all'] else store.ack_new(ids=[args['id']])
        elif command == 'show':
            show(store.read())
            return 0
        else:
            serve(store.path, args['port'], args['open'])
            return 0
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (StoreError, OSError) as exc:
        print('错误：' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

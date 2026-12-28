#!/usr/bin/env python3
"""Zero-dependency MCP (Model Context Protocol) stdio server for FlowTree.

Exposes FlowTree multi-project inbox, atomic claim, keyword resume, handoff,
and status updates to any MCP-compatible AI client (Antigravity, Codex,
Claude Code, Cursor, etc.).
"""
import argparse
import json
from pathlib import Path
import sys

try:
    from .registry import Registry
    from .store import StoreError
    from .skills import SkillTracker
except ImportError:
    from registry import Registry
    from store import StoreError
    from skills import SkillTracker

PROTOCOL_VERSION = '2024-11-05'
SERVER_INFO = {'name': 'flowtree-tracker', 'version': '3.3.0'}

TOOLS = [
    {
        'name': 'flowtree_inbox',
        'description': 'Check pending FlowTree handoff tasks assigned to a specific AI agent across all synced projects.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'ai': {'type': 'string', 'description': 'Target AI agent name, e.g. Codex, Antigravity, Claude, Cursor.'},
            },
            'required': ['ai'],
        },
    },
    {
        'name': 'flowtree_claim',
        'description': 'Atomically claim a FlowTree task node (prevents double-work with 409 conflict protection) and light it amber (in_progress).',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'project_id': {'type': 'string', 'description': 'Project ID from flowtree_inbox or flowtree_list_projects.'},
                'node_id': {'type': 'string', 'description': 'Node ID to claim, e.g. M2 or B68.'},
                'ai': {'type': 'string', 'description': 'Claiming AI agent name.'},
                'force': {'type': 'boolean', 'description': 'Optional force takeover if already claimed by another AI.', 'default': False},
            },
            'required': ['project_id', 'node_id', 'ai'],
        },
    },
    {
        'name': 'flowtree_resume',
        'description': 'Search synced FlowTree projects by keyword and return a compact handoff brief; optionally claim the top matched node.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'keyword': {'type': 'string', 'description': 'Project or task keyword to search.'},
                'ai': {'type': 'string', 'description': 'AI agent name for optional claiming.'},
                'claim': {'type': 'boolean', 'description': 'Set true to atomically claim the matched node.', 'default': False},
                'force': {'type': 'boolean', 'default': False},
            },
            'required': ['keyword'],
        },
    },
    {
        'name': 'flowtree_update_status',
        'description': 'Update a node status light (todo/in_progress/done/blocked) and optional issue_note.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'project_id': {'type': 'string'},
                'node_id': {'type': 'string'},
                'status': {'type': 'string', 'enum': ['todo', 'in_progress', 'done', 'blocked']},
                'ai': {'type': 'string'},
                'issue_note': {'type': 'string'},
            },
            'required': ['project_id', 'node_id', 'status'],
        },
    },
    {
        'name': 'flowtree_handoff',
        'description': 'Create a structured handoff capsule on a node to dispatch it to another AI agent.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'project_id': {'type': 'string'},
                'node_id': {'type': 'string'},
                'to_ai': {'type': 'string'},
                'next_step': {'type': 'string'},
                'from_ai': {'type': 'string'},
                'done_summary': {'type': 'string'},
                'touched_files': {'type': 'array', 'items': {'type': 'string'}},
                'pitfalls': {'type': 'string'},
            },
            'required': ['project_id', 'node_id', 'to_ai', 'next_step'],
        },
    },
    {
        'name': 'flowtree_list_projects',
        'description': 'List all synced FlowTree projects with 4-color light counts, completion stats, and pending handoff counts.',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'flowtree_skill_log',
        'description': 'Record one sanitized Skill/tool invocation (timestamp, ai, skill, status, short note, optional project) into local skill_usage.jsonl.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'ai': {'type': 'string', 'description': 'Calling AI agent name, e.g. Codex, Claude, Antigravity.'},
                'skill': {'type': 'string', 'description': 'Skill or CLI tool name invoked.'},
                'status': {'type': 'string', 'enum': ['success', 'partial', 'failed'], 'default': 'success'},
                'note': {'type': 'string', 'description': 'Optional 1-sentence sanitized effectiveness note (no secrets/business data).'},
                'project': {'type': 'string', 'description': 'Optional FlowTree project name.'},
            },
            'required': ['ai', 'skill'],
        },
    },
    {
        'name': 'flowtree_skill_report',
        'description': 'Return the 4-color Skill effectiveness health report aligned with the local Skills ledger.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'days': {'type': 'integer', 'default': 30},
                'ai': {'type': 'string'},
                'state': {'type': 'string', 'enum': ['all', 'core', 'useful', 'dormant', 'abnormal', 'cold_archive', 'new_watch']},
            },
        },
    },
]


def query_inbox(registry, ai):
    target = (ai or '').strip().lower()
    if not target:
        raise StoreError('ai 不能为空')
    listing = registry.list_projects()
    items = []
    for proj in listing['projects']:
        if not proj.get('sync_enabled') or not proj.get('exists') or proj.get('archived'):
            continue
        for ph in proj.get('pending_handoffs', []):
            if (ph.get('to_ai') or '').strip().lower() == target:
                store = registry.get_store(proj['id'])
                tree = store.read()
                node = next((n for n in tree['nodes'] if n['id'] == ph['id']), None)
                h = (node or {}).get('handoff') or {}
                items.append({
                    'project_id': proj['id'],
                    'project_name': proj['name'],
                    'file_path': proj['file_path'],
                    'node_id': ph['id'],
                    'title': ph['title'],
                    'purpose': (node or {}).get('purpose', ''),
                    'from_ai': h.get('from_ai', ''),
                    'to_ai': h.get('to_ai', ''),
                    'done_summary': h.get('done_summary', ''),
                    'next_step': h.get('next_step', ''),
                    'touched_files': h.get('touched_files', []),
                    'pitfalls': h.get('pitfalls', ''),
                    'dispatched_at': h.get('dispatched_at', ''),
                })
    return {'ai': ai, 'count': len(items), 'items': items}


def call_tool(registry, name, arguments):
    args = arguments or {}
    if name == 'flowtree_inbox':
        return query_inbox(registry, args.get('ai', ''))
    if name == 'flowtree_list_projects':
        return registry.list_projects()
    if name == 'flowtree_claim':
        store = registry.get_store(args['project_id'])
        return store.claim(args['node_id'], args['ai'], force=bool(args.get('force', False)))
    if name == 'flowtree_resume':
        return registry.resume(
            args['keyword'],
            ai=args.get('ai'),
            claim=bool(args.get('claim', False)),
            force=bool(args.get('force', False)),
        )
    if name == 'flowtree_update_status':
        store = registry.get_store(args['project_id'])
        fields = {'status': args['status']}
        if args.get('ai') is not None:
            fields['owner_ai'] = args['ai']
        if args.get('issue_note') is not None:
            fields['issue_note'] = args['issue_note']
        return store.update(args['node_id'], **fields)
    if name == 'flowtree_handoff':
        store = registry.get_store(args['project_id'])
        return store.handoff(
            args['node_id'],
            args['to_ai'],
            args['next_step'],
            from_ai=args.get('from_ai', ''),
            done_summary=args.get('done_summary', ''),
            touched_files=args.get('touched_files'),
            pitfalls=args.get('pitfalls', ''),
        )
    if name == 'flowtree_skill_log':
        tracker = SkillTracker(base_dir=registry.path.parent)
        return tracker.log_usage(
            ai=args['ai'],
            skill=args['skill'],
            status=args.get('status', 'success'),
            note=args.get('note', ''),
            project=args.get('project', ''),
        )
    if name == 'flowtree_skill_report':
        tracker = SkillTracker(base_dir=registry.path.parent)
        return tracker.build_report(
            days=args.get('days', 30),
            ai=args.get('ai'),
            state=args.get('state'),
        )
    raise StoreError('未知工具: ' + str(name))


def handle_rpc(registry, request):
    method = request.get('method')
    req_id = request.get('id')
    params = request.get('params') or {}

    if method == 'notifications/initialized':
        return None
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {}}
    if method == 'initialize':
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'result': {
                'protocolVersion': PROTOCOL_VERSION,
                'capabilities': {'tools': {}},
                'serverInfo': SERVER_INFO,
            },
        }
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': TOOLS}}
    if method == 'tools/call':
        tool_name = params.get('name')
        tool_args = params.get('arguments') or {}
        try:
            data = call_tool(registry, tool_name, tool_args)
            return {
                'jsonrpc': '2.0',
                'id': req_id,
                'result': {
                    'content': [{'type': 'text', 'text': json.dumps(data, ensure_ascii=False, indent=2)}],
                    'isError': False,
                },
            }
        except (StoreError, KeyError, TypeError, ValueError, OSError) as exc:
            return {
                'jsonrpc': '2.0',
                'id': req_id,
                'result': {
                    'content': [{'type': 'text', 'text': '错误: ' + str(exc)}],
                    'isError': True,
                },
            }
    return {
        'jsonrpc': '2.0',
        'id': req_id,
        'error': {'code': -32601, 'message': 'Method not found: ' + str(method)},
    }


def main(argv=None):
    p = argparse.ArgumentParser(description='FlowTree MCP stdio server')
    default_reg = str(Path(__file__).resolve().parent.parent / 'registry.json')
    p.add_argument('--registry', default=default_reg)
    args = p.parse_args(argv)
    registry = Registry(args.registry)

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': str(exc)}}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + '\n')
            sys.stdout.flush()
            continue
        resp = handle_rpc(registry, req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    main()

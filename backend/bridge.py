#!/usr/bin/env python3
"""Zero-network local file bridge for sandboxed/cloud AI agents (e.g. CloudAgent).

External agents with file-only access drop JSON request files into:
  <project_root>/bridge/inbox/<req_id>.json
FlowTree validates each request against an explicit action whitelist and
registered project_id (never arbitrary file paths), applies it via locked
Store/Registry APIs, moves the request into bridge/processed/, and writes
<req_id>.result.json for read-back verification.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

try:
    from .registry import Registry
    from .store import StoreError, now
    from .skills import SkillTracker
except ImportError:
    from registry import Registry
    from store import StoreError, now
    from skills import SkillTracker

ALLOWED_ACTIONS = {'claim', 'status', 'add', 'handoff', 'ack_new', 'skill_log'}


def bridge_dirs(registry_path):
    root = Path(registry_path).expanduser().resolve().parent / 'bridge'
    inbox = root / 'inbox'
    processed = root / 'processed'
    inbox.mkdir(parents=True, exist_ok=True)
    processed.mkdir(parents=True, exist_ok=True)
    return inbox, processed


def _atomic_write_json(path, payload):
    tmp = path.parent / ('.' + path.name + '.tmp.' + str(os.getpid()))
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + '\n'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _execute_request(registry, req):
    if not isinstance(req, dict):
        raise StoreError('请求必须是 JSON 对象')
    action = req.get('action')
    if action not in ALLOWED_ACTIONS:
        raise StoreError('不支持的 action，仅允许: ' + ', '.join(sorted(ALLOWED_ACTIONS)))
    ai = req.get('ai', '')
    if not isinstance(ai, str) or not ai.strip():
        raise StoreError('ai 身份必填（例如 CloudAgent）')
    ai = ai.strip()

    if action == 'skill_log':
        tracker = SkillTracker(base_dir=registry.path.parent)
        return tracker.log_usage(
            ai=ai,
            skill=req.get('skill', ''),
            status=req.get('status', 'success'),
            note=req.get('note', ''),
            project=req.get('project', ''),
        )

    project_id = req.get('project_id')
    if not isinstance(project_id, str) or not project_id.strip():
        raise StoreError('project_id 必填（必须为 registry.json 中已注册的项目 ID）')

    store = registry.get_store(project_id.strip())

    if action == 'claim':
        node_id = req.get('node_id')
        if not isinstance(node_id, str) or not node_id.strip():
            raise StoreError('node_id 必填')
        return store.claim(node_id.strip(), ai, force=bool(req.get('force', False)))

    if action == 'status':
        node_id = req.get('node_id')
        status = req.get('status')
        if not isinstance(node_id, str) or not node_id.strip():
            raise StoreError('node_id 必填')
        if not isinstance(status, str) or not status.strip():
            raise StoreError('status 必填')
        fields = {'status': status.strip(), 'owner_ai': ai}
        if 'issue_note' in req and req['issue_note'] is not None:
            fields['issue_note'] = str(req['issue_note'])
        return store.update(node_id.strip(), **fields)

    if action == 'add':
        kwargs = {
            'title': req.get('title', ''),
            'purpose': req.get('purpose', ''),
            'owner_ai': ai,
        }
        for key in ('parent_id', 'track', 'status', 'issue_note', 'id', 'order'):
            if req.get(key) is not None:
                kwargs[key] = req[key]
        return store.add(**kwargs)

    if action == 'handoff':
        node_id = req.get('node_id')
        to_ai = req.get('to_ai')
        next_step = req.get('next_step')
        if not isinstance(node_id, str) or not node_id.strip():
            raise StoreError('node_id 必填')
        return store.handoff(
            node_id.strip(),
            to_ai,
            next_step,
            from_ai=req.get('from_ai') or ai,
            done_summary=req.get('done_summary', ''),
            touched_files=req.get('touched_files'),
            pitfalls=req.get('pitfalls', ''),
        )

    if action == 'ack_new':
        if req.get('all'):
            return store.ack_new(all=True)
        return store.ack_new(ids=req.get('ids') or [])

    raise StoreError('未知 action')


def process_inbox_once(registry, trigger_hud=True):
    """Consume all *.json files in bridge/inbox/ (ignoring dot/tmp files)."""
    inbox, processed = bridge_dirs(registry.path)
    files = sorted(p for p in inbox.iterdir() if p.is_file() and p.name.endswith('.json') and not p.name.startswith('.'))
    results = []
    for req_file in files:
        receipt = {
            'request_file': req_file.name,
            'processed_at': now(),
            'ok': False,
        }
        try:
            raw = req_file.read_text('utf-8')
            req_obj = json.loads(raw)
            res = _execute_request(registry, req_obj)
            receipt['ok'] = True
            receipt['action'] = req_obj.get('action')
            receipt['project_id'] = req_obj.get('project_id')
            receipt['result'] = res
        except (StoreError, json.JSONDecodeError, ValueError, TypeError, OSError) as exc:
            receipt['ok'] = False
            receipt['error'] = str(exc)

        archived_req = processed / req_file.name
        receipt_path = processed / (req_file.stem + '.result.json')
        try:
            shutil.move(str(req_file), str(archived_req))
        except OSError:
            pass
        _atomic_write_json(receipt_path, receipt)
        results.append(receipt)

    if results and trigger_hud:
        try:
            from .cli import _maybe_launch_hud
        except ImportError:
            from cli import _maybe_launch_hud
        _maybe_launch_hud(registry.path)
    return results


def main(argv=None):
    p = argparse.ArgumentParser(description='Process FlowTree local file bridge inbox')
    default_reg = str(Path(__file__).resolve().parent.parent / 'registry.json')
    p.add_argument('--registry', default=default_reg)
    p.add_argument('--once', action='store_true', default=True)
    args = p.parse_args(argv)
    registry = Registry(args.registry)
    results = process_inbox_once(registry, trigger_hud=True)
    print(json.dumps({'processed': len(results), 'results': results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())

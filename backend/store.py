"""Transactional, standard-library-only FlowTree storage.

The stable .lock sidecar must never be deleted while clients are running:
locking the JSON inode itself would be unsafe across os.replace().
"""
import copy
import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

STATUSES = ('todo', 'in_progress', 'done', 'blocked')
HANDOFF_STATES = ('none', 'pending', 'claimed', 'completed')


class StoreError(ValueError):
    code = 400


class NotFound(StoreError):
    code = 404


class Conflict(StoreError):
    code = 409


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


class Store:
    def __init__(self, path='flowtree.json'):
        self.path = Path(path).expanduser().resolve()

    @contextmanager
    def _lock(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(self.path) + '.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _read(self):
        try:
            with self.path.open(encoding='utf-8') as stream:
                data = json.load(stream)
        except FileNotFoundError:
            raise NotFound('项目尚未初始化，请先运行 init')
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise StoreError('flowtree.json 无效: ' + str(exc))
        self._validate(data)
        return data

    def read(self):
        with self._lock():
            return self._read()

    @staticmethod
    def _text(value, field, required=False):
        if not isinstance(value, str) or (required and not value.strip()):
            raise StoreError(field + ' 必须是' + ('非空' if required else '') + '字符串')

    def _validate(self, data):
        if not isinstance(data, dict) or data.get('schema_version') != '1.0':
            raise StoreError('schema_version 必须是 1.0')
        for key in ('project_name', 'project_goal', 'updated_at'):
            self._text(data.get(key), key, True)
        if not isinstance(data.get('nodes'), list) or not isinstance(data.get('history'), list):
            raise StoreError('nodes/history 必须是数组')
        ids = {}
        for node in data['nodes']:
            if not isinstance(node, dict):
                raise StoreError('节点必须是对象')
            for key in ('id', 'title', 'purpose', 'created_at', 'updated_at'):
                self._text(node.get(key), key, True)
            for key in ('owner_ai', 'issue_note'):
                self._text(node.get(key, ''), key)
            if node['id'] in ids:
                raise Conflict('重复 ID: ' + node['id'])
            ids[node['id']] = node
            if node.get('status') not in STATUSES:
                raise StoreError('status 必须为 ' + '/'.join(STATUSES))
            if node.get('track') not in ('main', 'branch'):
                raise StoreError('track 必须为 main/branch')
            if type(node.get('is_new')) is not bool or type(node.get('order', 0)) is not int:
                raise StoreError('is_new 必须是 bool，order 必须是 int')
            if 'parent_id' not in node or (node['parent_id'] is not None and not isinstance(node['parent_id'], str)):
                raise StoreError('parent_id 必须是字符串或 null')
            self._validate_handoff(node.get('handoff'))
        for node in ids.values():
            seen = {node['id']}
            parent = node['parent_id']
            while parent is not None:
                if parent in seen:
                    raise Conflict('parent_id 造成循环引用')
                if parent not in ids:
                    raise NotFound('父节点不存在: ' + parent)
                seen.add(parent)
                parent = ids[parent]['parent_id']

    @classmethod
    def _validate_handoff(cls, capsule):
        if capsule is None:
            return
        if not isinstance(capsule, dict) or capsule.get('state') not in HANDOFF_STATES:
            raise StoreError('handoff.state 必须为 none/pending/claimed/completed')
        for key in ('from_ai', 'to_ai', 'done_summary', 'next_step', 'pitfalls',
                    'dispatched_at', 'claimed_by', 'claimed_at'):
            cls._text(capsule.get(key), 'handoff.' + key)
        files = capsule.get('touched_files')
        if not isinstance(files, list) or any(not isinstance(f, str) for f in files):
            raise StoreError('handoff.touched_files 必须为字符串数组')

    @staticmethod
    def _empty_handoff():
        return dict(from_ai='', to_ai='', state='none', done_summary='', next_step='',
                    touched_files=[], pitfalls='', dispatched_at='', claimed_by='', claimed_at='')

    def _write(self, data):
        self._validate(data)
        fd, name = tempfile.mkstemp(prefix='.' + self.path.name, suffix='.tmp', dir=str(self.path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    @staticmethod
    def _record(data, action, node_id=None, actor='', detail=''):
        data['updated_at'] = now()
        data['history'].append(dict(time=data['updated_at'], actor=actor, action=action, node_id=node_id, detail=detail))
        data['history'] = data['history'][-200:]

    def init(self, name, goal):
        with self._lock():
            if self.path.exists():
                raise Conflict('项目文件已存在，不会覆盖')
            data = dict(schema_version='1.0', project_name=name, project_goal=goal,
                        updated_at=now(), nodes=[], history=[])
            self._record(data, 'init')
            self._write(data)
            return data

    @staticmethod
    def _find(data, node_id):
        for node in data['nodes']:
            if node['id'] == node_id:
                return node
        raise NotFound('节点不存在: ' + str(node_id))

    def add(self, title, purpose, parent_id=None, track='main', status='todo',
            owner_ai='', issue_note='', id=None, order=None):
        with self._lock():
            data = self._read()
            prefix = 'M' if track == 'main' else 'B'
            if id is None:
                numbers = [int(n['id'][1:]) for n in data['nodes'] if re.fullmatch(prefix + r'\d+', n['id'])]
                id = prefix + str(max(numbers, default=0) + 1)
            stamp = now()
            if order is None:
                order = max((n.get('order', 0) for n in data['nodes'] if n['parent_id'] == parent_id), default=0) + 1
            node = dict(id=id, parent_id=parent_id, track=track, title=title, purpose=purpose,
                        status=status, is_new=True, owner_ai=owner_ai, issue_note=issue_note,
                        order=order, created_at=stamp, updated_at=stamp)
            data['nodes'].append(node)
            self._record(data, 'add', id, owner_ai)
            self._write(data)
            return copy.deepcopy(node)

    def update(self, node_id, **fields):
        allowed = {'parent_id', 'track', 'title', 'purpose', 'status', 'is_new', 'owner_ai', 'issue_note', 'order'}
        if set(fields) - allowed:
            raise StoreError('不支持的字段: ' + ', '.join(sorted(set(fields) - allowed)))
        with self._lock():
            data = self._read()
            node = self._find(data, node_id)
            old = node['status']
            node.update(fields)
            capsule = node.get('handoff')
            if fields.get('status') == 'done' and capsule and capsule['state'] in ('pending', 'claimed'):
                capsule['state'] = 'completed'
            node['updated_at'] = now()
            self._record(data, 'status_change' if old != node['status'] else 'update', node_id,
                         node.get('owner_ai', ''), old + ' -> ' + str(node['status']) if old != node['status'] else ', '.join(sorted(fields)))
            self._write(data)
            return copy.deepcopy(node)

    def status(self, node_id, status, **fields):
        return self.update(node_id, status=status, **fields)

    def handoff(self, node_id, to_ai, next_step, from_ai='', done_summary='',
                touched_files=None, pitfalls=''):
        self._text(to_ai, 'to_ai', True)
        self._text(next_step, 'next_step', True)
        capsule = self._empty_handoff()
        capsule.update(from_ai=from_ai, to_ai=to_ai, state='pending',
                       done_summary=done_summary, next_step=next_step,
                       touched_files=[] if touched_files is None else copy.deepcopy(touched_files),
                       pitfalls=pitfalls, dispatched_at=now())
        self._validate_handoff(capsule)
        with self._lock():
            data = self._read()
            node = self._find(data, node_id)
            node['handoff'] = capsule
            node['updated_at'] = now()
            self._record(data, 'handoff', node_id, from_ai,
                         json.dumps(capsule, ensure_ascii=False))
            self._write(data)
            return copy.deepcopy(node)

    def claim(self, node_id, ai, force=False):
        self._text(ai, 'ai', True)
        if type(force) is not bool:
            raise StoreError('force 必须为 bool')
        # Read, test ownership, and commit within the same cross-process lock.
        with self._lock():
            data = self._read()
            node = self._find(data, node_id)
            capsule = node.get('handoff') or self._empty_handoff()
            previous = capsule['claimed_by']
            if capsule['state'] == 'claimed' and previous != ai and not force:
                raise Conflict('节点已由 ' + previous + ' 认领，请协商后使用 force')
            capsule.update(state='claimed', claimed_by=ai, claimed_at=now())
            node['handoff'] = capsule
            node['owner_ai'] = ai
            if node['status'] in ('todo', 'blocked'):
                node['status'] = 'in_progress'
            node['updated_at'] = now()
            self._record(data, 'claim', node_id, ai,
                         json.dumps(dict(previous_claimed_by=previous, claimed_by=ai, force=force), ensure_ascii=False))
            self._write(data)
            return copy.deepcopy(node)

    def ack_new(self, ids=None, all=False):
        if type(all) is not bool or (all and ids is not None) or (not all and (not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids))):
            raise StoreError('请提供 all=true 或非空 ids 数组')
        with self._lock():
            data = self._read()
            targets = data['nodes'] if all else [self._find(data, i) for i in dict.fromkeys(ids)]
            for node in targets:
                node['is_new'] = False
                node['updated_at'] = now()
            self._record(data, 'ack_new', detail=', '.join(n['id'] for n in targets))
            self._write(data)
            return data

    def delete(self, node_id, cascade=False):
        with self._lock():
            data = self._read()
            self._find(data, node_id)
            removed = {node_id}
            while True:
                descendants = {n['id'] for n in data['nodes'] if n['parent_id'] in removed}
                if descendants <= removed:
                    break
                removed |= descendants
            if len(removed) > 1 and not cascade:
                raise Conflict('节点有子节点，请使用 cascade=true')
            data['nodes'] = [n for n in data['nodes'] if n['id'] not in removed]
            self._record(data, 'delete', node_id, detail=', '.join(sorted(removed)))
            self._write(data)
            return {'deleted': sorted(removed)}


FlowTreeStore = Store

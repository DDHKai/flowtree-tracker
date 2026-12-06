"""Multi-project index; project data retains the v1 Store format."""
import copy
import os
from pathlib import Path
import uuid
try:
    from .store import Store, StoreError, NotFound, Conflict, STATUSES, now
except ImportError:
    from store import Store, StoreError, NotFound, Conflict, STATUSES, now

PRUNE_DIRS = {
    '.git', 'node_modules', '.venv', 'venv', '__pycache__', '.Trash',
    'examples', 'tests', 'flowtree-tracker-public',
    'Library', '.gemini', '.codex'
}


def discover_local(registered_projects=None, search_roots=None, max_depth=5):
    """Read-only scan of common local workspaces for flowtree.json task files."""
    registered_map = {}
    for p in (registered_projects or []):
        try:
            registered_map[str(Path(p['file_path']).resolve())] = p
        except OSError:
            pass

    if search_roots is None:
        home = Path.home()
        candidates = [home / 'Documents', home / 'Desktop']
        roots = []
        seen_roots = set()
        for c in candidates:
            if c.is_dir():
                rc = str(c.resolve())
                if rc not in seen_roots:
                    seen_roots.add(rc)
                    roots.append(c)
    else:
        roots = [Path(r) for r in search_roots if Path(r).is_dir()]

    found = {}
    for root in roots:
        root_depth = len(root.resolve().parts)
        try:
            for dirpath, dirnames, filenames in os.walk(str(root), onerror=lambda _: None):
                cur_depth = len(Path(dirpath).resolve().parts) - root_depth
                if cur_depth >= max_depth:
                    dirnames[:] = []
                else:
                    dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS and not d.startswith('.')]
                if 'flowtree.json' in filenames:
                    fp = (Path(dirpath) / 'flowtree.json').resolve()
                    key = str(fp)
                    if key in found:
                        continue
                    try:
                        tree = Store(fp).read()
                    except (StoreError, OSError):
                        continue
                    stats = dict.fromkeys(STATUSES + ('new_count', 'total'), 0)
                    active_nodes = []
                    for node in tree['nodes']:
                        stats[node['status']] += 1
                        stats['total'] += 1
                        stats['new_count'] += int(node['is_new'])
                        if node['status'] in ('in_progress', 'blocked'):
                            active_nodes.append({k: node.get(k, '') for k in ('id', 'title', 'status', 'owner_ai', 'issue_note')})
                    reg = registered_map.get(key)
                    is_active_task = (stats['in_progress'] > 0 or stats['blocked'] > 0 or stats['todo'] > 0)
                    found[key] = {
                        'file_path': key,
                        'name': tree['project_name'],
                        'project_goal': tree['project_goal'],
                        'updated_at': tree['updated_at'],
                        'stats': stats,
                        'active_nodes': active_nodes,
                        'is_active_task': is_active_task,
                        'already_registered': reg is not None,
                        'registered_id': reg['id'] if reg else None,
                        'sync_enabled': reg['sync_enabled'] if reg else False,
                    }
        except OSError:
            continue

    items = list(found.values())
    items.sort(key=lambda x: (
        x['already_registered'],          # 未注册的排前面
        not x['is_active_task'],          # 进行中/未完成的排前面
        -(x['stats']['in_progress'] + x['stats']['blocked']),
        x['updated_at'] or ''
    ))
    return {'items': items, 'scanned_roots': [str(r) for r in roots]}


def summarize(project):
    """Disabled projects have empty live fields rather than stale counts."""
    result = dict(project)
    path = Path(project['file_path'])
    result.update(exists=path.is_file(), project_goal='', updated_at=None,
                  stats=dict.fromkeys(STATUSES + ('new_count', 'total'), 0), active_nodes=[])
    if not project['sync_enabled'] or not result['exists']:
        return result
    try:
        tree = Store(path).read()
    except (StoreError, OSError) as exc:
        result['error'] = str(exc)
        return result
    result['project_goal'] = tree['project_goal']
    result['updated_at'] = tree['updated_at']
    for node in tree['nodes']:
        result['stats'][node['status']] += 1
        result['stats']['total'] += 1
        result['stats']['new_count'] += int(node['is_new'])
        if node['status'] in ('in_progress', 'blocked'):
            result['active_nodes'].append({key: node.get(key, '') for key in
                                           ('id', 'title', 'status', 'owner_ai', 'issue_note')})
    return result


class Registry(Store):
    """Reuse the stable flock sidecar and fsync + os.replace writer."""
    def __init__(self, path='registry.json'):
        super().__init__(path)

    def _read(self):
        if not self.path.exists():
            return dict(schema_version='2.0', active_project_id=None, projects=[])
        return super()._read()

    def _validate(self, data):
        if not isinstance(data, dict) or data.get('schema_version') != '2.0' or not isinstance(data.get('projects'), list):
            raise StoreError('registry 必须使用 schema_version 2.0 和 projects 数组')
        ids, paths = set(), set()
        for p in data['projects']:
            if not isinstance(p, dict):
                raise StoreError('项目必须是对象')
            for key in ('id', 'name', 'file_path', 'added_at'):
                self._text(p.get(key), key, True)
            if type(p.get('sync_enabled')) is not bool or type(p.get('archived')) is not bool:
                raise StoreError('sync_enabled/archived 必须为 bool')
            path = Path(p['file_path'])
            if not path.is_absolute() or path.resolve() == self.path:
                raise StoreError('项目文件必须是绝对路径且不能是 registry 本身')
            canonical = str(path.resolve())
            if p['id'] in ids or canonical in paths:
                raise Conflict('项目 ID 或路径重复')
            ids.add(p['id'])
            paths.add(canonical)
        active = data.get('active_project_id')
        if 'active_project_id' not in data or (active is not None and (not isinstance(active, str) or active not in ids)):
            raise StoreError('active_project_id 必须引用已注册项目或为 null')

    @staticmethod
    def _find_project(data, project_id):
        for project in data['projects']:
            if project['id'] == project_id:
                return project
        raise NotFound('项目不存在: ' + str(project_id))

    def list_projects(self):
        data = self.read()
        return dict(active_project_id=data['active_project_id'],
                    projects=[summarize(p) for p in data['projects']])

    def get_store(self, project_id=None):
        data = self.read()
        project = self._find_project(data, data['active_project_id'] if project_id is None else project_id)
        return Store(project['file_path'])

    def add(self, file_path=None, name=None, sync_enabled=True, create_new=False, goal=None):
        if type(sync_enabled) is not bool or type(create_new) is not bool:
            raise StoreError('sync_enabled/create_new 必须为 bool')
        if create_new:
            if file_path is not None:
                raise StoreError('新建项目不能同时指定 file_path')
            self._text(name, 'name', True)
            self._text(goal, 'goal', True)
        else:
            self._text(file_path, 'file_path', True)
            if goal is not None:
                raise StoreError('挂载已有项目不接受 goal')
        if name is not None:
            self._text(name, 'name', True)
        with self._lock():
            data = self._read()
            project_id = 'P' + uuid.uuid4().hex[:12]
            while any(p['id'] == project_id for p in data['projects']):
                project_id = 'P' + uuid.uuid4().hex[:12]
            path = (self.path.parent / 'projects_data' / (project_id + '.json')) if create_new else Path(file_path).expanduser().resolve()
            if path == self.path or any(Path(p['file_path']).resolve() == path for p in data['projects']):
                raise Conflict('文件路径已注册或指向 registry')
            tree = Store(path).init(name, goal) if create_new else Store(path).read()
            project = dict(id=project_id, name=name if name is not None else tree['project_name'],
                           file_path=str(path), sync_enabled=sync_enabled, archived=False, added_at=now())
            data['projects'].append(project)
            if data['active_project_id'] is None:
                data['active_project_id'] = project_id
            self._write(data)
            return copy.deepcopy(project)

    def update(self, project_id, **fields):
        if set(fields) - {'name', 'sync_enabled', 'archived', 'set_active'}:
            raise StoreError('不支持的项目字段')
        for key in ('sync_enabled', 'archived', 'set_active'):
            if key in fields and type(fields[key]) is not bool:
                raise StoreError(key + ' 必须为 bool')
        if 'name' in fields:
            self._text(fields['name'], 'name', True)
        with self._lock():
            data = self._read()
            project = self._find_project(data, project_id)
            if fields.pop('set_active', False):
                data['active_project_id'] = project_id
            project.update(fields)
            self._write(data)
            return copy.deepcopy(project)

    def remove(self, project_id):
        with self._lock():
            data = self._read()
            self._find_project(data, project_id)
            data['projects'] = [p for p in data['projects'] if p['id'] != project_id]
            if data['active_project_id'] == project_id:
                data['active_project_id'] = data['projects'][0]['id'] if data['projects'] else None
            self._write(data)
            return {'removed': project_id}

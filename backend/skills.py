"""Skill effectiveness telemetry, ledger alignment, and health report engine.

Zero external dependencies. Pure local storage:
  - skill_usage.jsonl      : append-only sanitized usage log (flock-protected)
  - skill_overrides.json   : atomic manual review overrides
Read-only ledger alignment:
  - Parses deployed CLI tools / suites from a Skills Markdown ledger (skipping
    deferred/candidate sections) and optional README deployment dates.
"""
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re

try:
    from .store import StoreError, now
except ImportError:
    from store import StoreError, now

USAGE_STATUSES = ('success', 'partial', 'failed')
OVERRIDE_ACTIONS = ('keep', 'archive', 'uninstall', 'bad', 'clear')
KNOWN_SCALES = ('[个人用]', '[手机用]', '[多人用（团队）]', '[企业级]')

_SECRET_PATTERNS = (
    re.compile(r'sk-[A-Za-z0-9_-]{16,}'),
    re.compile(r'ghp_[A-Za-z0-9]{20,}'),
    re.compile(r'github_pat_[A-Za-z0-9_]{20,}'),
    re.compile(r'AIza[0-9A-Za-z_-]{20,}'),
    re.compile(r'(?i)bearer\s+[A-Za-z0-9._-]{16,}'),
    re.compile(r'(?i)(?:password|passwd|api[_-]?key|secret[_-]?key|access[_-]?token)\s*[:=]\s*\S{6,}'),
)

_SCALE_RE = re.compile(r'\[(个人用|手机用|多人用（团队）|企业级)\]')
_DATE_RE = re.compile(r'\b(20\d{2}-\d{2}-\d{2})\b')
_BACKTICK_RE = re.compile(r'`([^`]+)`')


def _clean_text(value, field, required=False, max_len=160):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise StoreError(field + ' 必须是字符串')
    text = ' '.join(value.replace('\r', ' ').replace('\n', ' ').split()).strip()
    if required and not text:
        raise StoreError(field + ' 不能为空')
    if len(text) > max_len:
        text = text[:max_len]
    for pat in _SECRET_PATTERNS:
        if pat.search(text):
            raise StoreError(field + ' 检测到疑似密钥或敏感凭据，已拒绝写入')
    return text


def _normalize_key(name):
    text = (name or '').strip().lower()
    text = re.sub(r'[（(].*?[）)]', '', text)
    text = re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '-', text).strip('-')
    return text


def _strip_md(cell):
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cell or '')
    text = text.replace('**', '').replace('`', '')
    return ' '.join(text.split()).strip()


def _parse_iso(ts):
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo or timezone.utc)
        return dt
    except ValueError:
        return None


def _parse_date(date_str):
    if not date_str:
        return None
    m = _DATE_RE.search(str(date_str))
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), '%Y-%m-%d').replace(
            tzinfo=datetime.now().astimezone().tzinfo or timezone.utc
        )
    except ValueError:
        return None


def _extract_aliases(raw_name, extra_text=''):
    aliases = set()
    clean = _strip_md(raw_name)
    if clean:
        aliases.add(_normalize_key(clean))
    for token in _BACKTICK_RE.findall(raw_name or ''):
        for part in re.split(r'[,，、\s]+', token):
            if '/' in part or part.startswith('--') or part.startswith('http'):
                continue
            k = _normalize_key(part)
            if k and len(k) >= 2 and not k.isdigit():
                aliases.add(k)
    for token in _BACKTICK_RE.findall(extra_text or ''):
        for part in re.split(r'[,，、\s]+', token):
            if part.startswith('--') or part.startswith('http'):
                continue
            if '/' in part:
                # Extract only the leaf skill folder name, never numeric category prefixes like 01/04/90
                leaf = part.rstrip('/').rsplit('/', 1)[-1]
                if not leaf or '{' in leaf or '*' in leaf or '.' in leaf:
                    continue
                part = leaf
            k = _normalize_key(part)
            if k and len(k) >= 2 and not k.isdigit():
                aliases.add(k)
    head = re.split(r'[（(]', clean)[0].strip()
    if head:
        k = _normalize_key(head)
        if k and len(k) >= 2 and not k.isdigit():
            aliases.add(k)
    return {a for a in aliases if a and not a.isdigit()}


def _split_md_row(line):
    stripped = line.strip()
    if not (stripped.startswith('|') and stripped.endswith('|')):
        return None
    parts = [p.strip() for p in stripped[1:-1].split('|')]
    if all(re.fullmatch(r':?-+:?', p.replace(' ', '')) for p in parts if p):
        return None
    return parts


def default_ledger_path():
    env_path = os.environ.get('FLOWTREE_SKILLS_LEDGER', '').strip()
    if env_path:
        return Path(env_path).expanduser()
    candidate = Path.home() / 'Desktop' / 'Skills' / '01_本机已安装工具与运行时总台账.md'
    return candidate


def _parse_readme_dates(readme_path):
    """Optional read-only helper: read deployed Skill names & install dates from README.md."""
    entries = []
    if not readme_path or not readme_path.is_file():
        return entries
    try:
        lines = readme_path.read_text('utf-8').splitlines()
    except OSError:
        return entries

    in_deployed = False
    headers = None
    for line in lines:
        if line.startswith('## '):
            in_deployed = '已部署' in line and 'Skill' in line
            headers = None
            continue
        if not in_deployed:
            continue
        row = _split_md_row(line)
        if not row:
            continue
        if headers is None:
            headers = row
            continue
        if len(row) < 2:
            continue
        raw_name = row[0]
        dir_col = row[1] if len(row) > 1 else ''
        date_col = row[-1] if len(row) >= 4 else ''
        date_match = _DATE_RE.search(date_col)
        installed_at = date_match.group(1) if date_match else ''

        # Handle bundled rows like `superpowers`（精简 6 核心：`brainstorming`、...）
        bt_tokens = _BACKTICK_RE.findall(raw_name)
        primary = bt_tokens[0] if bt_tokens else _strip_md(raw_name)
        aliases = _extract_aliases(raw_name, dir_col)
        entries.append({
            'id': _normalize_key(primary) or _normalize_key(raw_name),
            'name': _strip_md(raw_name),
            'primary': primary,
            'aliases': aliases,
            'category': '已部署 Skill',
            'scales': ['[个人用]'],
            'deployment_status': 'active',
            'installed_at': installed_at,
            'summary': _strip_md(row[3]) if len(row) > 3 else '',
            'source': 'readme',
        })
    return entries


def parse_skills_ledger(ledger_path):
    """Read-only parser for the Skills deployment ledger Markdown.

    Parses Section 1 (CLI tools/runtimes) and Section 2 (Deployed suites),
    explicitly skipping Section 3 (examples) and Section 4 (deferred candidates).
    Optionally enriches deployment dates from sibling README.md.
    """
    path = Path(ledger_path).expanduser() if ledger_path else None
    if not path or not path.is_file():
        return []
    try:
        lines = path.read_text('utf-8').splitlines()
    except OSError:
        return []

    items = []
    section = None
    headers = None

    for line in lines:
        if line.startswith('## '):
            heading = line[3:].strip()
            headers = None
            if '一、' in heading or 'CLI' in heading or '运行时' in heading:
                section = 'cli'
            elif '二、' in heading or '已部署' in heading:
                section = 'suite'
            else:
                # Skip Section 3 (examples) and Section 4 (deferred/candidates)
                section = None
            continue
        if section is None:
            continue
        row = _split_md_row(line)
        if not row:
            continue
        if headers is None:
            headers = row
            continue
        if len(row) < 4:
            continue

        raw_name = row[0]
        clean_name = _strip_md(raw_name)
        if not clean_name:
            continue

        if section == 'cli':
            cmd_col = row[3] if len(row) > 3 else ''
            summary = _strip_md(row[4]) if len(row) > 4 else ''
            scales = ['[个人用]']
            combined_status = clean_name + ' ' + summary
            deployment_status = 'cold_archive' if ('冷归档' in combined_status or '只读归档' in combined_status) else 'active'
            aliases = _extract_aliases(raw_name, cmd_col)
            category = 'CLI 工具与运行时'
        else:
            scale_col = row[1] if len(row) > 1 else ''
            scales = ['[' + m + ']' for m in _SCALE_RE.findall(scale_col)] or ['[个人用]']
            env_col = row[4] if len(row) > 4 else ''
            summary = _strip_md(row[5]) if len(row) > 5 else ''
            combined_status = clean_name + ' ' + env_col
            is_cold = ('整仓冷归档' in combined_status or '整仓只读归档' in combined_status or '刻意不挂载' in combined_status)
            deployment_status = 'cold_archive' if is_cold else 'active'
            aliases = _extract_aliases(raw_name, row[3] if len(row) > 3 else '')
            category = '已部署工程套件'

        # Pick stable canonical skill key
        bt = _BACKTICK_RE.findall(raw_name)
        canonical_base = bt[0] if bt else re.split(r'[（(]', clean_name)[0].strip()
        key = _normalize_key(canonical_base) or _normalize_key(clean_name)
        if not key:
            continue
        aliases.add(key)

        items.append({
            'id': key,
            'name': clean_name,
            'aliases': aliases,
            'category': category,
            'scales': list(dict.fromkeys(scales)),
            'deployment_status': deployment_status,
            'installed_at': '',
            'summary': summary[:180],
            'source': 'ledger',
        })

    # Merge sibling README.md deployed Skills (adds deployment dates & individual skills)
    readme_entries = _parse_readme_dates(path.parent / 'README.md')
    for entry in readme_entries:
        matched = None
        for existing in items:
            if existing['id'] == entry['id'] or (existing['aliases'] & entry['aliases']):
                matched = existing
                break
        if matched is not None:
            if not matched['installed_at'] and entry['installed_at']:
                matched['installed_at'] = entry['installed_at']
            matched['aliases'].update(entry['aliases'])
        else:
            items.append({
                'id': entry['id'],
                'name': entry['name'],
                'aliases': set(entry['aliases']) | {entry['id']},
                'category': entry['category'],
                'scales': entry['scales'],
                'deployment_status': entry['deployment_status'],
                'installed_at': entry['installed_at'],
                'summary': entry['summary'][:180],
                'source': 'readme',
            })

    # Final deduplication by id
    dedup = {}
    for item in items:
        if item['id'] in dedup:
            prev = dedup[item['id']]
            prev['aliases'].update(item['aliases'])
            prev['scales'] = list(dict.fromkeys(prev['scales'] + item['scales']))
            if not prev['installed_at'] and item['installed_at']:
                prev['installed_at'] = item['installed_at']
        else:
            dedup[item['id']] = item
    return list(dedup.values())


class SkillTracker:
    def __init__(self, base_dir=None, usage_path=None, overrides_path=None, ledger_path=None):
        root = Path(base_dir).expanduser().resolve() if base_dir else Path(__file__).resolve().parent.parent
        self.base_dir = root
        self.usage_path = Path(usage_path).expanduser() if usage_path else (root / 'skill_usage.jsonl')
        self.overrides_path = Path(overrides_path).expanduser() if overrides_path else (root / 'skill_overrides.json')
        self.ledger_path = Path(ledger_path).expanduser() if ledger_path is not None else default_ledger_path()

    def _lock_path(self, target):
        return target.parent / (target.name + '.lock')

    def log_usage(self, ai, skill, status='success', note='', project='', timestamp=None):
        ai_clean = _clean_text(ai, 'ai', required=True, max_len=40)
        skill_clean = _clean_text(skill, 'skill', required=True, max_len=80)
        if status not in USAGE_STATUSES:
            raise StoreError('status 必须是 ' + '/'.join(USAGE_STATUSES))
        note_clean = _clean_text(note, 'note', required=False, max_len=160)
        project_clean = _clean_text(project, 'project', required=False, max_len=80)
        ts = timestamp if isinstance(timestamp, str) and _parse_iso(timestamp) else now()

        record = {
            'timestamp': ts,
            'ai': ai_clean,
            'skill': skill_clean,
            'status': status,
            'note': note_clean,
            'project': project_clean,
        }

        self.usage_path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = self._lock_path(self.usage_path)
        with open(lock_file, 'a+', encoding='utf-8') as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                line = json.dumps(record, ensure_ascii=False) + '\n'
                with open(self.usage_path, 'a', encoding='utf-8') as f:
                    f.write(line)
                    f.flush()
                    os.fsync(f.fileno())
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
        return record

    def read_logs(self):
        if not self.usage_path.is_file():
            return []
        records = []
        try:
            with open(self.usage_path, 'r', encoding='utf-8') as f:
                for raw in f:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict) and obj.get('skill'):
                            records.append(obj)
                    except json.JSONDecodeError:
                        continue
        except OSError:
            return []
        return records

    def read_overrides(self):
        if not self.overrides_path.is_file():
            return {}
        try:
            data = json.loads(self.overrides_path.read_text('utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_overrides(self, data):
        self.overrides_path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = self._lock_path(self.overrides_path)
        with open(lock_file, 'a+', encoding='utf-8') as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                tmp = self.overrides_path.parent / ('.' + self.overrides_path.name + '.tmp.' + str(os.getpid()))
                raw = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
                with open(tmp, 'w', encoding='utf-8') as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.overrides_path)
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    def set_override(self, skill, action, note=''):
        skill_clean = _clean_text(skill, 'skill', required=True, max_len=80)
        if action not in OVERRIDE_ACTIONS:
            raise StoreError('action 必须是 ' + '/'.join(OVERRIDE_ACTIONS))
        note_clean = _clean_text(note, 'note', required=False, max_len=160)
        key = _normalize_key(skill_clean) or skill_clean.lower()

        data = self.read_overrides()
        if action == 'clear':
            removed = data.pop(key, None) or data.pop(skill_clean, None)
            self._write_overrides(data)
            return {'skill': skill_clean, 'key': key, 'action': 'clear', 'cleared': removed is not None}

        entry = {
            'skill': skill_clean,
            'action': action,
            'note': note_clean,
            'updated_at': now(),
        }
        data[key] = entry
        self._write_overrides(data)
        return entry

    def build_report(self, days=30, ai=None, state=None, scale=None, deployment=None, q=None, reference_time=None):
        try:
            window_days = int(days)
        except (TypeError, ValueError):
            raise StoreError('days 必须是整数')
        if window_days < 0:
            raise StoreError('days 不能为负数')

        ref_dt = _parse_iso(reference_time) if isinstance(reference_time, str) else reference_time
        if ref_dt is None:
            ref_dt = datetime.now().astimezone()
        cutoff = (ref_dt - timedelta(days=window_days)) if window_days > 0 else None

        ledger_exists = bool(self.ledger_path and self.ledger_path.is_file())
        ledger_items = parse_skills_ledger(self.ledger_path) if ledger_exists else []
        logs = self.read_logs()
        overrides = self.read_overrides()

        # Build lookup index from normalized alias -> canonical item
        catalog = {}
        alias_map = {}
        for item in ledger_items:
            cid = item['id']
            catalog[cid] = {
                'id': cid,
                'name': item['name'],
                'category': item['category'],
                'scales': list(item['scales']),
                'deployment_status': item['deployment_status'],
                'installed_at': item['installed_at'],
                'summary': item['summary'],
                'in_ledger': True,
            }
            for al in item['aliases']:
                alias_map.setdefault(al, cid)

        def resolve_skill_id(raw_skill):
            k = _normalize_key(raw_skill)
            if k in catalog:
                return k
            if k in alias_map:
                return alias_map[k]
            return k or raw_skill.strip().lower()

        ai_filter = (ai or '').strip().lower() or None
        available_ais = set()
        per_skill = {}

        for cid, meta in catalog.items():
            per_skill[cid] = {
                **meta,
                'calls': 0,
                'total_calls_all_time': 0,
                'success_count': 0,
                'partial_count': 0,
                'failed_count': 0,
                'last_used_at': '',
                'last_used_any_at': '',
                'ai_breakdown': {},
                'recent_notes': [],
                'projects': set(),
            }

        for rec in logs:
            rec_ai = (rec.get('ai') or '').strip()
            if rec_ai:
                available_ais.add(rec_ai)
            rec_skill = (rec.get('skill') or '').strip()
            if not rec_skill:
                continue
            cid = resolve_skill_id(rec_skill)
            if cid not in per_skill:
                per_skill[cid] = {
                    'id': cid,
                    'name': rec_skill,
                    'category': '未登记 Skill / 工具',
                    'scales': ['[个人用]'],
                    'deployment_status': 'unlisted',
                    'installed_at': '',
                    'summary': '',
                    'in_ledger': False,
                    'calls': 0,
                    'total_calls_all_time': 0,
                    'success_count': 0,
                    'partial_count': 0,
                    'failed_count': 0,
                    'last_used_at': '',
                    'last_used_any_at': '',
                    'ai_breakdown': {},
                    'recent_notes': [],
                    'projects': set(),
                }
            bucket = per_skill[cid]
            ts_str = rec.get('timestamp') or ''
            ts_dt = _parse_iso(ts_str)

            # Track all-time stats regardless of window
            bucket['total_calls_all_time'] += 1
            if ts_str and (not bucket['last_used_any_at'] or ts_str > bucket['last_used_any_at']):
                bucket['last_used_any_at'] = ts_str

            # Apply AI and time window filters
            if ai_filter and rec_ai.lower() != ai_filter:
                continue
            if cutoff is not None and ts_dt is not None and ts_dt < cutoff:
                continue

            status = rec.get('status', 'success')
            bucket['calls'] += 1
            if status == 'success':
                bucket['success_count'] += 1
            elif status == 'partial':
                bucket['partial_count'] += 1
            elif status == 'failed':
                bucket['failed_count'] += 1

            if ts_str and (not bucket['last_used_at'] or ts_str > bucket['last_used_at']):
                bucket['last_used_at'] = ts_str
            if rec_ai:
                bucket['ai_breakdown'][rec_ai] = bucket['ai_breakdown'].get(rec_ai, 0) + 1
            note = (rec.get('note') or '').strip()
            if note:
                bucket['recent_notes'].append((ts_str, rec_ai, status, note))
            proj = (rec.get('project') or '').strip()
            if proj:
                bucket['projects'].add(proj)

        # Evaluate 4-color health state + apply overrides
        all_rows = []
        available_scales = set(KNOWN_SCALES)
        for cid, b in per_skill.items():
            for sc in b['scales']:
                available_scales.add(sc)

            installed_dt = _parse_date(b['installed_at'])
            installed_days = max(0, (ref_dt - installed_dt).days) if installed_dt else None

            calls = b['calls']
            success_rate = round(b['success_count'] / calls * 100.0, 1) if calls > 0 else None
            effective_rate = round((b['success_count'] + b['partial_count']) / calls * 100.0, 1) if calls > 0 else None
            failed_rate = (b['failed_count'] / calls) if calls > 0 else 0.0

            if calls > 0:
                if failed_rate >= 0.4 or (b['failed_count'] >= 2 and (success_rate or 0.0) < 60.0):
                    auto_state = 'abnormal'
                elif calls >= 3 and (success_rate or 0.0) >= 75.0:
                    auto_state = 'core'
                else:
                    auto_state = 'useful'
            else:
                if b['deployment_status'] == 'cold_archive':
                    auto_state = 'cold_archive'
                elif installed_days is not None and installed_days < 30:
                    auto_state = 'new_watch'
                else:
                    auto_state = 'dormant'

            override = overrides.get(cid)
            effective_state = auto_state
            if override:
                act = override.get('action')
                if act in ('bad', 'uninstall'):
                    effective_state = 'abnormal'
                elif act == 'archive':
                    effective_state = 'dormant'
                elif act == 'keep' and auto_state != 'core':
                    effective_state = 'useful'

            b['recent_notes'].sort(key=lambda x: x[0], reverse=True)
            notes_out = [
                {'timestamp': t, 'ai': a, 'status': s, 'note': n}
                for t, a, s, n in b['recent_notes'][:3]
            ]

            all_rows.append({
                'id': cid,
                'name': b['name'],
                'category': b['category'],
                'scales': b['scales'],
                'deployment_status': b['deployment_status'],
                'in_ledger': b['in_ledger'],
                'installed_at': b['installed_at'],
                'installed_days': installed_days,
                'summary': b['summary'],
                'calls': calls,
                'total_calls_all_time': b['total_calls_all_time'],
                'success_count': b['success_count'],
                'partial_count': b['partial_count'],
                'failed_count': b['failed_count'],
                'success_rate': success_rate,
                'effective_rate': effective_rate,
                'last_used_at': b['last_used_at'],
                'last_used_any_at': b['last_used_any_at'],
                'ai_breakdown': b['ai_breakdown'],
                'recent_notes': notes_out,
                'latest_note': notes_out[0]['note'] if notes_out else '',
                'projects': sorted(b['projects']),
                'auto_state': auto_state,
                'state': effective_state,
                'override': override,
            })

        # Compute summary before state/q filter so top capsules stay informative
        summary = {
            'total': len(all_rows),
            'core': sum(1 for r in all_rows if r['state'] == 'core'),
            'useful': sum(1 for r in all_rows if r['state'] == 'useful'),
            'dormant': sum(1 for r in all_rows if r['state'] == 'dormant'),
            'abnormal': sum(1 for r in all_rows if r['state'] == 'abnormal'),
            'cold_archive': sum(1 for r in all_rows if r['state'] == 'cold_archive'),
            'new_watch': sum(1 for r in all_rows if r['state'] == 'new_watch'),
            'total_calls': sum(r['calls'] for r in all_rows),
        }

        # Apply display filters
        filtered = all_rows
        if state and state != 'all':
            filtered = [r for r in filtered if r['state'] == state]
        if scale and scale != 'all':
            filtered = [r for r in filtered if scale in r['scales']]
        if deployment and deployment != 'all':
            filtered = [r for r in filtered if r['deployment_status'] == deployment]
        if q and q.strip():
            kw = q.strip().lower()
            filtered = [
                r for r in filtered
                if kw in r['name'].lower()
                or kw in r['id'].lower()
                or kw in r['summary'].lower()
                or kw in r['latest_note'].lower()
                or kw in r['category'].lower()
                or any(kw in p.lower() for p in r['projects'])
                or any(kw in a.lower() for a in r['ai_breakdown'])
            ]

        state_rank = {
            'abnormal': 0,
            'core': 1,
            'useful': 2,
            'dormant': 3,
            'new_watch': 4,
            'cold_archive': 5,
        }
        filtered.sort(key=lambda r: (
            state_rank.get(r['state'], 9),
            -r['calls'],
            -(r['installed_days'] if r['installed_days'] is not None else -1),
            r['name'].lower(),
        ))

        return {
            'generated_at': ref_dt.isoformat(timespec='seconds'),
            'window_days': window_days,
            'filters': {
                'ai': ai or '',
                'state': state or 'all',
                'scale': scale or 'all',
                'deployment': deployment or 'all',
                'q': q or '',
            },
            'ledger_loaded': ledger_exists,
            'summary': summary,
            'available_ais': sorted(available_ais),
            'available_scales': [s for s in KNOWN_SCALES if s in available_scales],
            'items': filtered,
        }

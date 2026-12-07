"""消息读写、系统消息、禁言、会话文件浏览与消息转发（O(log N) 分页 + O(1) 缓存）。"""
from datetime import datetime
import time, uuid
from . import attachments, groups, permissions, plugin_manager, state, users

MUTE_MIN_SECONDS, MUTE_MAX_SECONDS = 1, 86400
DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT = 200, 500
DEFAULT_FILES_LIMIT, MAX_FILES_LIMIT = 40, 200
_mute_cache = {}


class MuteError(Exception):
    def __init__(self, muted_until):
        self.muted_until = muted_until
        super().__init__('您已被禁言')


def get_current_time(): return time.strftime('%Y:%m:%d:%H:%M', time.localtime())
def clear_mute_cache(): _mute_cache.clear()
def set_mute_cache(username, record): _mute_cache[username] = record


def get_mute_record(username):
    now = time.time()
    if username in _mute_cache:
        rec = _mute_cache[username]
        if rec is None: return None
        if float(rec.get('muted_until', 0) or 0) > now: return rec
        _mute_cache[username] = None
        state.mutes.delete_one({'username': username})
        return None
    rec = state.mutes.find_one({'username': username})
    if not rec or float(rec.get('muted_until', 0) or 0) <= now:
        if rec: state.mutes.delete_one({'username': username})
        _mute_cache[username] = None
        return None
    _mute_cache[username] = rec
    return rec


def mute_state(username):
    rec = get_mute_record(username)
    until = float(rec.get('muted_until', 0)) if rec else 0
    return {'muted': until > time.time(), 'muted_until': until}


def ensure_not_muted(username):
    rec = get_mute_record(username)
    if rec: raise MuteError(float(rec.get('muted_until', 0)))


def infer_message_type(content, stored_type=None, user=None):
    c = '' if content is None else str(content)
    if user == 'system' or c == 'clear': return 'system'
    for pfx, kind in (('::img::', 'image'), ('::wav::', 'audio'), ('::emoji::', 'emoji'), ('::file::', 'file')):
        if c.startswith(pfx): return kind
    return str(stored_type) if stored_type else 'text'


def legacy_message_id(doc, index=0):
    return str(doc['id']) if doc.get('id') else ('legacy-' + str(doc['_id'] if doc.get('_id') is not None else index))


def parse_legacy_timestamp(value):
    try: return datetime.strptime(str(value), '%Y:%m:%d:%H:%M').timestamp() if value else 0
    except (TypeError, ValueError, OverflowError): return 0


def serialize_message(doc, index=0):
    content, user, mtime = str(doc.get('content', doc.get('chat', '')) or ''), str(doc.get('user', '')), str(doc.get('time', ''))
    ca = doc.get('created_at', doc.get('timestamp', parse_legacy_timestamp(mtime)))
    try: ca = float(ca or 0)
    except (TypeError, ValueError): ca = 0
    res = {
        'id': legacy_message_id(doc, index), 'room_id': groups.normalize_room_id(doc.get('room_id')),
        'user': user, 'color': doc.get('color') or users.get_user_color(user),
        'time': mtime, 'timestamp': ca, 'content': content,
        'type': infer_message_type(content, doc.get('type'), user),
        'recalled': bool(doc.get('recalled', doc.get('revoked', False))),
        'reply_to': str(doc['reply_to']) if doc.get('reply_to') else None,
        'file_hash': str(doc['file_hash']) if doc.get('file_hash') else None,
        'file_size': doc.get('file_size'),
    }
    if doc.get('forwarded_from'): res['forwarded_from'] = doc['forwarded_from']
    return res


def _clamp_int(val, default, lo, hi):
    try: n = int(default if val is None else val)
    except (TypeError, ValueError): n = default
    return max(lo, min(n, hi))


def iter_message_docs(room_id=None):
    rid = groups.normalize_room_id(room_id)
    return state.database.room_docs(rid) if hasattr(state.database, 'room_docs') \
        else state.database.find(groups.room_message_query(rid)).sort('_id', 1)


def message_count(room_id=None):
    rid = groups.normalize_room_id(room_id)
    return state.database.room_count(rid) if hasattr(state.database, 'room_count') \
        else state.database.count_documents({'$and': [{'user': {'$exists': True, '$ne': ''}}, groups.room_message_query(rid)]})


def get_message_page(limit=None, before_id=None, after_id=None, room_id=None):
    lim, rid = _clamp_int(limit, DEFAULT_PAGE_LIMIT, 1, MAX_PAGE_LIMIT), groups.normalize_room_id(room_id)
    docs, has_more, _, skip = state.database.room_page(rid, lim, before_id=before_id, after_id=after_id)
    return [serialize_message(d, skip + i) for i, d in enumerate(docs) if d.get('user')], has_more


def get_messages(room_id=None):
    return [serialize_message(d, i) for i, d in enumerate(iter_message_docs(room_id)) if d.get('user')]


def get_data():
    ms = get_messages()
    return [[m[k] for m in ms] for k in ('content', 'user', 'color', 'time')]


def find_message(message_id):
    mid = str(message_id or '')
    return state.database.find_by_id(mid) if hasattr(state.database, 'find_by_id') else state.database.find_one({'id': mid})


def get_room_files_page(room_id, file_type=None, search=None, limit=None, offset=0):
    rid = groups.normalize_room_id(room_id)
    lim, off = _clamp_int(limit, DEFAULT_FILES_LIMIT, 1, MAX_FILES_LIMIT), _clamp_int(offset, 0, 0, 10**9)
    wanted, kw = str(file_type or 'all').strip().lower(), str(search or '').strip().lower()
    matched = []
    for i, doc in enumerate(state.database.room_files(rid) if hasattr(state.database, 'room_files') else []):
        msg = serialize_message(doc, i)
        if msg['recalled'] or msg['type'] not in ('file', 'image', 'audio'): continue
        if wanted in ('file', 'image', 'audio') and msg['type'] != wanted: continue
        if kw and kw not in msg['content'].lower() and kw not in msg['user'].lower(): continue
        fn = attachments.attachment_filename(doc)
        if not fn: continue
        matched.append({'id': msg['id'], 'room_id': rid, 'filename': fn, 'type': msg['type'],
                        'content': msg['content'], 'user': msg['user'], 'color': msg['color'],
                        'time': msg['time'], 'timestamp': msg['timestamp'],
                        'file_hash': msg['file_hash'], 'file_size': msg['file_size'],
                        'forwarded_from': msg.get('forwarded_from')})
    total = len(matched)
    page = matched[off:off + lim]
    return page, total, (off + len(page)) < total


def get_room_files(room_id, file_type=None, search=None):
    return get_room_files_page(room_id, file_type=file_type, search=search, limit=MAX_FILES_LIMIT)[0]


def add_system_message(content, room_id=None):
    doc = {'id': uuid.uuid4().hex, 'room_id': groups.normalize_room_id(room_id),
           'chat': content, 'content': content, 'user': 'system', 'color': '#888888',
           'time': get_current_time(), 'created_at': time.time(),
           'type': 'system', 'recalled': False, 'reply_to': None}
    state.database.insert_one(doc)
    return serialize_message(doc)


def add_chat(username, value, d_time=None, reply_to=None, message_type=None,
             check_mute=True, extra=None, room_id=None, allow_commands=True):
    if check_mute: ensure_not_muted(username)
    rid, value, d_time = groups.normalize_room_id(room_id), ('' if value is None else str(value)), d_time or get_current_time()
    state.logger.info('用户：%s 在会话 %s 上传了信息：%s', username, rid, value)
    command_info = None
    if allow_commands and value.startswith('command: '):
        from . import commands
        info = commands.resolve(username, value, d_time, room_id=rid)
        if info['status'] == 'executed' and info['message'] is not None:
            info['message']['command'] = {'name': info['name'], 'status': 'executed'}
            return info['message']
        command_info = {'name': info['name'], 'status': info['status']}
    if reply_to:
        tdoc = find_message(reply_to)
        if not tdoc or groups.normalize_room_id(tdoc.get('room_id')) != rid: reply_to = None
    doc = {'id': uuid.uuid4().hex, 'room_id': rid, 'chat': value, 'content': value,
           'user': username, 'color': users.get_user_color(username), 'time': d_time,
           'created_at': time.time(), 'type': message_type or infer_message_type(value),
           'recalled': False, 'reply_to': str(reply_to) if reply_to else None}
    if extra: doc.update(extra)
    if not plugin_manager.emit('message_send', document=doc, username=username): return None
    state.database.insert_one(doc)
    msg = serialize_message(doc)
    if command_info: msg['command'] = command_info
    return msg


def forward_message(username, message_id, target_room_ids):
    ensure_not_muted(username)
    src_doc = find_message(message_id)
    if not src_doc: return None, '原消息不存在', 404
    src = serialize_message(src_doc)
    if src['recalled']: return None, '已撤回的消息无法转发', 400
    if src['type'] == 'system': return None, '系统消息无法转发', 400
    ok, src_room, err = groups.can_access_room(username, src['room_id'])
    if not ok: return None, err or '无权访问原消息所在会话', 403
    if isinstance(target_room_ids, str): target_room_ids = [target_room_ids]
    targets, seen = [], set()
    for raw in (target_room_ids or []):
        tid = groups.normalize_room_id(raw)
        if tid in seen: continue
        seen.add(tid)
        t_ok, _, t_err = groups.can_access_room(username, tid)
        if not t_ok: return None, t_err or '无权转发到目标会话', 403
        targets.append(tid)
    if not targets: return None, '请选择至少一个转发目标', 400
    rt = src_room.get('type')
    label = groups.PUBLIC_ROOM_NAME if rt == 'public' else ('私信' if rt == 'dm' else str(src_room.get('name') or '群组'))
    extra = {'forwarded_from': {'room_id': src['room_id'], 'room_name': label, 'user': src['user']}}
    if src.get('file_hash'): extra['file_hash'] = src['file_hash']
    if src.get('file_size') is not None: extra['file_size'] = src['file_size']
    created = [m for tid in targets if (m := add_chat(
        username, src['content'], get_current_time(), message_type=src['type'],
        check_mute=False, extra=dict(extra), room_id=tid, allow_commands=False)) is not None]
    return (created, None, 200) if created else (None, '消息被插件拦截', 400)


def message_for_recall(message_id, username):
    doc = find_message(message_id)
    if not doc: return None, '消息不存在'
    msg = serialize_message(doc)
    if msg['type'] == 'system': return None, '系统消息不可撤回'
    if msg['recalled']: return None, '消息已经撤回'
    ok, room, err = groups.can_access_room(username, msg['room_id'])
    if not ok: return None, err or '无权操作该会话消息'
    can_any = permissions.has_permission(username, 'message.recall.any') or (
        bool(room) and room.get('type') == 'group' and groups.is_group_admin(room, username))
    if not can_any and msg['user'] != username: return None, '只能撤回自己的消息'
    if not can_any and (not msg.get('timestamp') or time.time() - msg['timestamp'] > 120): return None, '只能撤回两分钟内的消息'
    return doc, None

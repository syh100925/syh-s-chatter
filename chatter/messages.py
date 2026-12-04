"""消息读写、系统消息、禁言、会话文件浏览与消息转发。"""
import re
import time
import uuid
from datetime import datetime

from . import attachments, auth, groups, permissions, plugin_manager, state, users

MUTE_MIN_SECONDS = 1
MUTE_MAX_SECONDS = 86400

DEFAULT_PAGE_LIMIT = 200
MAX_PAGE_LIMIT = 500


class MuteError(Exception):
    def __init__(self, muted_until):
        self.muted_until = muted_until
        super().__init__('您已被禁言')


def get_current_time():
    return time.strftime('%Y:%m:%d:%H:%M', time.localtime())


# ---------------- 禁言 ----------------

def get_mute_record(username):
    record = state.mutes.find_one({'username': username})
    if not record:
        return None
    muted_until = float(record.get('muted_until', 0) or 0)
    if muted_until <= time.time():
        try:
            state.mutes.delete_one({'_id': record['_id']})
        except (KeyError, TypeError):
            state.mutes.delete_one({'username': username})
        return None
    return record


def mute_state(username):
    record = get_mute_record(username)
    until = float(record.get('muted_until', 0)) if record else 0
    return {'muted': until > time.time(), 'muted_until': until}


def ensure_not_muted(username):
    record = get_mute_record(username)
    if record:
        raise MuteError(float(record.get('muted_until', 0)))


# ---------------- 消息序列化 ----------------

def infer_message_type(content, stored_type=None, user=None):
    content = '' if content is None else str(content)
    # 内容标记用于修复早期以 text 类型存储的记录
    if user == 'system' or content == 'clear':
        return 'system'
    if content.startswith('::img::'):
        return 'image'
    if content.startswith('::wav::'):
        return 'audio'
    if content.startswith('::emoji::'):
        return 'emoji'
    if content.startswith('::file::'):
        return 'file'
    if stored_type:
        return str(stored_type)
    return 'text'


def legacy_message_id(doc, index=0):
    if doc.get('id'):
        return str(doc['id'])
    if doc.get('_id') is not None:
        return 'legacy-' + str(doc['_id'])
    return 'legacy-' + str(index)


def parse_legacy_timestamp(value):
    if not value:
        return 0
    try:
        return datetime.strptime(str(value), '%Y:%m:%d:%H:%M').timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0


def serialize_message(doc, index=0):
    content = doc.get('content', doc.get('chat', ''))
    if content is None:
        content = ''
    content = str(content)
    user = str(doc.get('user', ''))
    message_time = str(doc.get('time', ''))
    created_at = doc.get('created_at', doc.get('timestamp', parse_legacy_timestamp(message_time)))
    try:
        created_at = float(created_at or 0)
    except (TypeError, ValueError):
        created_at = 0
    result = {
        'id': legacy_message_id(doc, index),
        'room_id': groups.normalize_room_id(doc.get('room_id')),
        'user': user,
        'color': doc.get('color') or users.get_user_color(user),
        'time': message_time,
        'timestamp': created_at,
        'content': content,
        'type': infer_message_type(content, doc.get('type'), user),
        'recalled': bool(doc.get('recalled', doc.get('revoked', False))),
        'reply_to': str(doc['reply_to']) if doc.get('reply_to') else None,
        'file_hash': str(doc['file_hash']) if doc.get('file_hash') else None,
        'file_size': doc.get('file_size'),
    }
    if doc.get('forwarded_from'):
        result['forwarded_from'] = doc['forwarded_from']
    return result


# ---------------- 消息查询 ----------------

def _room_user_query(room_id=None):
    return {'$and': [
        {'user': {'$exists': True, '$ne': ''}},
        groups.room_message_query(room_id),
    ]}


def _with_filter(base_query, extra_filter):
    return {'$and': [base_query, extra_filter]}


def iter_message_docs(room_id=None):
    if room_id is None:
        return state.database.find(groups.room_message_query(groups.PUBLIC_ROOM_ID)).sort('_id', 1)
    return state.database.find(groups.room_message_query(room_id)).sort('_id', 1)


def message_count(room_id=None):
    return state.database.count_documents(_room_user_query(room_id))


def _to_float(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0


def _anchor_cursor(message_id, room_id=None):
    """将公开消息 id 解析为分页游标 (created_at, _id)；找不到或不属于该会话返回 None。

    created_at 可能为 None：表示该消息的 created_at 缺失/为空，排序时位于 null 组
    （所有数值之前），由 _position 单独处理。
    """
    message_id = str(message_id or '')
    document = state.database.find_one({'id': message_id})
    if not document and message_id.startswith('legacy-'):
        # 遗留消息的公开 id 由 _id 派生（legacy-<ObjectId>），并不存在对应的 'id' 字段
        try:
            from bson import ObjectId
            document = state.database.find_one({'_id': ObjectId(message_id[len('legacy-'):])})
        except Exception:
            document = None
    if not document or document.get('_id') is None:
        return None
    if groups.normalize_room_id(document.get('room_id')) != groups.normalize_room_id(room_id):
        return None
    created_at = document.get('created_at', document.get('timestamp'))
    if created_at is None:
        return None, document['_id']
    return _to_float(created_at), document['_id']


def _tie_docs(created_at, user_query):
    """与 created_at 相同的全部文档（用于补齐同刻消息，_id 比较在 Python 侧完成）。"""
    docs = list(state.database.find(_with_filter(user_query, {'created_at': created_at})))
    return [doc for doc in docs if doc.get('_id') is not None]


def _position(user_query, created_at, anchor_id):
    """锚点在 (created_at, _id) 复合排序中的绝对位置（其前有多少条消息）。

    排序规则（BSON 顺序）：created_at 缺失/为空的文档（null 组）排在最前，
    null 组内部按 _id 升序；随后才是数值升序。$lt/$gt 不会命中 null 组，
    因此需要单独统计。
    """
    if created_at is None:
        # 锚点本身属于 null 组：位置 = 同组中 _id 更小的文档数
        return sum(1 for doc in state.database.find(_with_filter(user_query, {'created_at': None}))
                   if doc.get('_id') is not None and doc['_id'] < anchor_id)
    null_before = state.database.count_documents(_with_filter(user_query, {'created_at': None}))
    before_ts = state.database.count_documents(
        _with_filter(user_query, {'created_at': {'$lt': created_at}}))
    ties_before = sum(1 for doc in _tie_docs(created_at, user_query)
                      if doc['_id'] < anchor_id)
    return null_before + before_ts + ties_before


def get_message_page(limit=None, before_id=None, after_id=None, room_id=None):
    """按游标分页返回指定会话的升序消息列表。

    - 无任何游标（默认）：返回最近 limit 条；
    - after_id：返回该消息之后（更新）的 limit 条，用于增量轮询；
    - before_id：返回该消息之前（更早）的 limit 条，用于加载更早消息。
    返回 (messages, has_more)，has_more 表示是否还存在比返回页首更早的消息。
    """
    if limit is None:
        limit = DEFAULT_PAGE_LIMIT
    else:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = DEFAULT_PAGE_LIMIT
    limit = max(1, min(limit, MAX_PAGE_LIMIT))

    rid = groups.normalize_room_id(room_id)
    user_query = _room_user_query(rid)
    total = state.database.count_documents(user_query)
    anchor = (_anchor_cursor(after_id, rid) if after_id
              else _anchor_cursor(before_id, rid) if before_id else None)
    if anchor is None:
        skip = max(0, total - limit)
        take = min(limit, total)
        has_more = total > limit
    elif after_id:
        skip = _position(user_query, anchor[0], anchor[1]) + 1
        take = min(limit, max(0, total - skip))
        has_more = skip > 1
    else:  # before_id
        pos = _position(user_query, anchor[0], anchor[1])
        skip = max(0, pos - limit)
        take = min(limit, pos)
        has_more = skip > 0

    if take <= 0:
        # pymongo/mongomock 中 limit(0) 表示“不限制”，会返回全部文档
        return [], has_more

    docs = list(state.database.find(user_query)
                .sort([('created_at', 1), ('_id', 1)])
                .skip(skip).limit(take))

    messages = []
    for index, doc in enumerate(docs):
        if not doc.get('user'):
            continue
        messages.append(serialize_message(doc, skip + index))
    return messages, has_more


def get_messages(room_id=None):
    """返回指定会话（默认公屏）全部消息（兼容旧调用方；新代码请使用 get_message_page）。"""
    messages = []
    for index, doc in enumerate(iter_message_docs(room_id)):
        if not doc.get('user'):
            continue
        messages.append(serialize_message(doc, index))
    return messages


def get_data():
    """Legacy 四列表访问器，为旧集成保留。"""
    messages = get_messages()
    return [
        [message['content'] for message in messages],
        [message['user'] for message in messages],
        [message['color'] for message in messages],
        [message['time'] for message in messages],
    ]


def find_message(message_id):
    message_id = str(message_id or '')
    doc = state.database.find_one({'id': message_id})
    if doc:
        return doc
    if message_id.startswith('legacy-'):
        try:
            from bson import ObjectId
            doc = state.database.find_one({'_id': ObjectId(message_id[len('legacy-'):])})
            if doc:
                return doc
        except Exception:
            pass
    for index, candidate in enumerate(state.database.find().sort('_id', 1)):
        if legacy_message_id(candidate, index) == message_id:
            return candidate
    return None


DEFAULT_FILES_LIMIT = 40
MAX_FILES_LIMIT = 200


def _room_files_query(room_id, file_type=None, search=None):
    rid = groups.normalize_room_id(room_id)
    wanted_type = str(file_type or 'all').strip().lower()
    clauses = [
        _room_user_query(rid),
        {'recalled': {'$ne': True}},
    ]
    if wanted_type == 'file':
        clauses.append({'$or': [
            {'type': 'file'},
            {'content': {'$regex': '^::file::'}},
            {'chat': {'$regex': '^::file::'}},
        ]})
    elif wanted_type == 'image':
        clauses.append({'$or': [
            {'type': 'image'},
            {'content': {'$regex': '^::img::'}},
            {'chat': {'$regex': '^::img::'}},
        ]})
    elif wanted_type == 'audio':
        clauses.append({'$or': [
            {'type': 'audio'},
            {'content': {'$regex': '^::wav::'}},
            {'chat': {'$regex': '^::wav::'}},
        ]})
    else:
        clauses.append({'$or': [
            {'type': {'$in': ['file', 'image', 'audio']}},
            {'content': {'$regex': '^::(file|img|wav)::'}},
            {'chat': {'$regex': '^::(file|img|wav)::'}},
        ]})
    keyword = str(search or '').strip()
    if keyword:
        pattern = re.escape(keyword)
        clauses.append({'$or': [
            {'content': {'$regex': pattern, '$options': 'i'}},
            {'chat': {'$regex': pattern, '$options': 'i'}},
            {'user': {'$regex': pattern, '$options': 'i'}},
        ]})
    return {'$and': clauses}


def get_room_files_page(room_id, file_type=None, search=None, limit=None, offset=0):
    """分页返回指定会话内发送的未撤回文件/图片/音频消息（Mongo 层过滤 + 跳过文本消息）。"""
    rid = groups.normalize_room_id(room_id)
    if limit is None:
        limit = DEFAULT_FILES_LIMIT
    else:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = DEFAULT_FILES_LIMIT
    limit = max(1, min(limit, MAX_FILES_LIMIT))
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0

    query = _room_files_query(rid, file_type=file_type, search=search)
    total = state.database.count_documents(query)
    if offset >= total:
        return [], total, False

    docs = list(state.database.find(query)
                .sort([('created_at', -1), ('_id', -1)])
                .skip(offset).limit(limit + 1))
    has_more = len(docs) > limit
    if has_more:
        docs = docs[:limit]

    items = []
    for index, doc in enumerate(docs):
        msg = serialize_message(doc, offset + index)
        if msg['recalled'] or msg['type'] not in ('file', 'image', 'audio'):
            continue
        filename = attachments.attachment_filename(doc)
        if not filename:
            continue
        items.append({
            'id': msg['id'],
            'room_id': rid,
            'filename': filename,
            'type': msg['type'],
            'content': msg['content'],
            'user': msg['user'],
            'color': msg['color'],
            'time': msg['time'],
            'timestamp': msg['timestamp'],
            'file_hash': msg['file_hash'],
            'file_size': msg['file_size'],
            'forwarded_from': msg.get('forwarded_from'),
        })
    return items, total, has_more


def get_room_files(room_id, file_type=None, search=None):
    """兼容旧调用方：返回当前页文件列表。"""
    items, _, _ = get_room_files_page(room_id, file_type=file_type, search=search, limit=MAX_FILES_LIMIT, offset=0)
    return items


# ---------------- 写入 ----------------

def add_system_message(content, room_id=None):
    rid = groups.normalize_room_id(room_id)
    now = time.time()
    document = {
        'id': uuid.uuid4().hex,
        'room_id': rid,
        'chat': content,
        'content': content,
        'user': 'system',
        'color': '#888888',
        'time': get_current_time(),
        'created_at': now,
        'type': 'system',
        'recalled': False,
        'reply_to': None,
    }
    state.database.insert_one(document)
    return serialize_message(document)


def add_chat(username, value, d_time=None, reply_to=None, message_type=None,
             check_mute=True, extra=None, room_id=None):
    if check_mute:
        ensure_not_muted(username)
    rid = groups.normalize_room_id(room_id)
    value = '' if value is None else str(value)
    d_time = d_time or get_current_time()
    state.logger.info('用户：%s 在会话 %s 上传了信息：%s', username, rid, value)

    if value.startswith('command: '):
        from . import commands  # 延迟导入，避免循环依赖
        info = commands.resolve(username, value, d_time, room_id=rid)
        if info['status'] == 'executed' and info['message'] is not None:
            result = info['message']
            result['command'] = {'name': info['name'], 'status': 'executed'}
            return result
        command_info = {'name': info['name'], 'status': info['status']}
    else:
        command_info = None

    if reply_to:
        target_doc = find_message(reply_to)
        if not target_doc or groups.normalize_room_id(target_doc.get('room_id')) != rid:
            reply_to = None

    document = {
        'id': uuid.uuid4().hex,
        'room_id': rid,
        'chat': value,
        'content': value,
        'user': username,
        'color': users.get_user_color(username),
        'time': d_time,
        'created_at': time.time(),
        'type': message_type or infer_message_type(value),
        'recalled': False,
        'reply_to': str(reply_to) if reply_to else None,
    }
    if extra:
        document.update(extra)
    if not plugin_manager.emit('message_send', document=document, username=username):
        return None  # 被插件拦截
    state.database.insert_one(document)
    message = serialize_message(document)
    if command_info:
        message['command'] = command_info
    return message


def forward_message(username, message_id, target_room_ids):
    """将指定消息（尤其是文件/图片/音频）转发到一个或多个目标会话。"""
    ensure_not_muted(username)
    source_doc = find_message(message_id)
    if not source_doc:
        return None, '原消息不存在', 404
    source_msg = serialize_message(source_doc)
    if source_msg['recalled']:
        return None, '已撤回的消息无法转发', 400
    if source_msg['type'] == 'system':
        return None, '系统消息无法转发', 400

    src_room_id = source_msg['room_id']
    ok, src_room, err = groups.can_access_room(username, src_room_id)
    if not ok:
        return None, err or '无权访问原消息所在会话', 403

    if isinstance(target_room_ids, str):
        target_room_ids = [target_room_ids]
    targets = []
    seen = set()
    for raw in (target_room_ids or []):
        tid = groups.normalize_room_id(raw)
        if tid in seen:
            continue
        seen.add(tid)
        t_ok, _, t_err = groups.can_access_room(username, tid)
        if not t_ok:
            return None, t_err or '无权转发到目标会话', 403
        targets.append(tid)
    if not targets:
        return None, '请选择至少一个转发目标', 400

    if src_room.get('type') == 'public':
        src_label = groups.PUBLIC_ROOM_NAME
    elif src_room.get('type') == 'dm':
        src_label = '私信'
    else:
        src_label = str(src_room.get('name') or '群组')

    forwarded_meta = {
        'room_id': src_room_id,
        'room_name': src_label,
        'user': source_msg['user'],
    }
    extra = {'forwarded_from': forwarded_meta}
    if source_msg.get('file_hash'):
        extra['file_hash'] = source_msg['file_hash']
    if source_msg.get('file_size') is not None:
        extra['file_size'] = source_msg['file_size']

    created = []
    for tid in targets:
        sent = add_chat(
            username,
            source_msg['content'],
            get_current_time(),
            message_type=source_msg['type'],
            check_mute=False,
            extra=dict(extra),
            room_id=tid,
        )
        if sent is not None:
            created.append(sent)
    if not created:
        return None, '消息被插件拦截', 400
    return created, None, 200


# ---------------- 撤回 ----------------

def message_for_recall(message_id, username):
    document = find_message(message_id)
    if not document:
        return None, '消息不存在'
    message = serialize_message(document)
    if message['type'] == 'system':
        return None, '系统消息不可撤回'
    if message['recalled']:
        return None, '消息已经撤回'
    rid = message['room_id']
    ok, room, err = groups.can_access_room(username, rid)
    if not ok:
        return None, err or '无权操作该会话消息'
    can_recall_any = permissions.has_permission(username, 'message.recall.any')
    if room and room.get('type') == 'group' and groups.is_group_admin(room, username):
        can_recall_any = True
    if not can_recall_any and message['user'] != username:
        return None, '只能撤回自己的消息'
    if not can_recall_any:
        created_at = message.get('timestamp') or 0
        if not created_at or time.time() - created_at > 120:
            return None, '只能撤回两分钟内的消息'
    return document, None

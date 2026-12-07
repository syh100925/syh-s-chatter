"""聊天室 JSON API 路由（含群组、私信、会话文件浏览与转发）。"""
import os, time
from flask import jsonify, request, send_from_directory
from .. import attachments, auth, groups, messages, permissions, plugin_manager, state
from ..state import logger
from . import make_blueprint

bp = make_blueprint('chat')
_req_room = lambda p=None: groups.normalize_room_id((p if p is not None else auth.request_payload()).get('room_id') or request.args.get('room_id'))
_parse_ms = lambda v: [m.strip() for m in v.split(',') if m.strip()] if isinstance(v, str) else v
_room_resp = lambda room, err, st: auth.json_error(err, st) if err else jsonify({'ok': True, 'room': room})


@bp.route('/chattss', methods=['POST'])
@auth.require_auth
def chats(username):
    auth.touch_presence(username)
    mstate, p = messages.mute_state(username), auth.request_payload()
    rid = _req_room(p)
    ok, _, err = groups.can_access_room(username, rid)
    if not ok: return auth.json_error(err or '无权访问该会话', 403)
    raw_lim = p.get('limit') if p.get('limit') is not None else request.args.get('limit')
    mlist, has_more = messages.get_message_page(
        limit=raw_lim, before_id=p.get('before') or request.args.get('before'),
        after_id=p.get('after') or request.args.get('after'), room_id=rid)
    resp = {'ok': True, 'room_id': rid, 'messages': mlist, 'has_more': has_more,
            'total': messages.message_count(room_id=rid), 'current_user': username,
            'is_admin': permissions.is_admin(username), 'permissions': permissions.expanded_permissions(username),
            'muted': mstate['muted'], 'muted_until': mstate['muted_until'], 'server_time': time.time()}
    plugin_manager.emit('chat_data', payload=resp, username=username)
    return jsonify(resp)


@bp.route('/chatts_file', methods=['POST'])
@auth.require_auth
def chat_file(username):
    try: messages.ensure_not_muted(username)
    except messages.MuteError as exc: return auth.json_error('您已被禁言', 403, muted_until=exc.muted_until)
    p = auth.request_payload(); rid = _req_room(p)
    ok, _, err = groups.can_access_room(username, rid)
    if not ok: return auth.json_error(err or '无权在该会话发送文件', 403)
    up = request.files.get('file')
    if not up or not up.filename: return auth.json_error('没有选择文件', 400)
    udir, orig = attachments.safe_upload_path(up.filename)
    if not udir: return auth.json_error('文件名无效', 400)
    final_name = attachments.unique_upload_name(udir, orig)
    fpath = os.path.join(udir, final_name)
    up.save(fpath)
    ext = os.path.splitext(final_name)[1].lower().lstrip('.')
    mtype, pfx = (('image', '::img::') if ext in attachments.IMAGE_EXTENSIONS
                  else ('audio', '::wav::') if ext in attachments.AUDIO_EXTENSIONS else ('file', '::file::'))
    try:
        msg = messages.add_chat(username, pfx + final_name, messages.get_current_time(),
                                reply_to=p.get('reply_to'), message_type=mtype, check_mute=False,
                                extra={'file_hash': attachments.hash_file(fpath), 'file_size': os.path.getsize(fpath)},
                                room_id=rid)
    except Exception:
        if os.path.exists(fpath): os.remove(fpath)
        raise
    if msg is None:
        if os.path.exists(fpath): os.remove(fpath)
        return auth.json_error('消息被插件拦截', 400)
    return jsonify({'ok': True, 'update': auth.request_token(), 'message': msg})


@bp.route('/get_online', methods=['GET', 'POST'])
@auth.require_auth
def get_online(username):
    auth.touch_presence(username)
    return ','.join(e['username'] for e in state.loginings if e['username'] != username)


@bp.route('/username-list', methods=['GET'])
def online_list(): return '||'.join(state.usernames)


@bp.route('/chatts-new', methods=['POST', 'GET'])
@auth.require_auth
def chat_new(username):
    p = auth.request_payload(); rid = _req_room(p)
    ok, _, err = groups.can_access_room(username, rid)
    if not ok: return auth.json_error(err or '无权在该会话发消息', 403)
    val = str(p.get('upload_value') or '')
    if not val: return auth.json_error('消息不能为空', 400)
    try:
        msg = messages.add_chat(username, val, messages.get_current_time(), reply_to=p.get('reply_to'),
                                message_type='emoji' if val.startswith('::emoji::') else 'text', room_id=rid)
    except messages.MuteError as exc: return auth.json_error('您已被禁言', 403, muted_until=exc.muted_until)
    return auth.json_error('消息被插件拦截', 400) if msg is None else jsonify({'ok': True, 'update': auth.request_token(), 'message': msg})


@bp.route('/api/rooms', methods=['GET', 'POST'])
@auth.require_auth
def list_rooms(u):
    auth.touch_presence(u)
    return jsonify({'ok': True, 'rooms': groups.list_user_rooms(u), 'current_user': u})


@bp.route('/api/rooms/group', methods=['POST'])
@auth.require_auth
def create_group_room(u):
    p = auth.request_payload()
    rm, err = groups.create_group(u, p.get('name', ''), members=_parse_ms(p.get('members')))
    return _room_resp(rm, err, 400)


@bp.route('/api/rooms/dm', methods=['POST'])
@auth.require_auth
def open_dm_room(u):
    p = auth.request_payload()
    target = (p.get('target') or p.get('username') or '').strip()
    if target == u: return auth.json_error('不能给自己发私信', 400)
    rm, err = groups.get_or_create_dm(u, target)
    return _room_resp(rm, err, 404 if (err and '不存在' in err) else 400)


@bp.route('/api/rooms/<room_id>', methods=['GET', 'POST'])
@auth.require_auth
def room_detail(u, room_id):
    ok, rm, err = groups.can_access_room(u, room_id)
    return auth.json_error(err or '无权访问该会话', 403) if not ok else jsonify({'ok': True, 'room': groups.serialize_room(rm, u, include_members=True)})


@bp.route('/api/rooms/<room_id>/members/add', methods=['POST'])
@auth.require_auth
def room_add_members(u, room_id):
    p = auth.request_payload()
    ms = p.get('members') if p.get('members') is not None else ([p.get('target')] if p.get('target') else None)
    return _room_resp(*groups.add_members(room_id, u, _parse_ms(ms)))


@bp.route('/api/rooms/<room_id>/members/remove', methods=['POST'])
@auth.require_auth
def room_remove_member(u, room_id):
    return _room_resp(*groups.remove_member(room_id, u, (auth.request_payload().get('target') or '').strip()))


@bp.route('/api/rooms/<room_id>/leave', methods=['POST'])
@auth.require_auth
def room_leave(u, room_id):
    ok, err, st = groups.leave_group(room_id, u)
    return auth.json_error(err, st) if not ok else jsonify({'ok': True, 'room_id': room_id})


@bp.route('/api/rooms/<room_id>/admins', methods=['POST'])
@auth.require_auth
def room_set_admin(u, room_id):
    p = auth.request_payload(); ma = p.get('is_admin', True)
    if isinstance(ma, str): ma = ma.strip().lower() in ('1', 'true', 'yes', 'on')
    return _room_resp(*groups.set_group_admin(room_id, u, (p.get('target') or '').strip(), bool(ma)))


@bp.route('/api/rooms/<room_id>/transfer', methods=['POST'])
@auth.require_auth
def room_transfer(u, room_id):
    p = auth.request_payload()
    return _room_resp(*groups.transfer_group(room_id, u, (p.get('target') or p.get('new_owner') or '').strip()))


@bp.route('/api/rooms/<room_id>/rename', methods=['POST'])
@auth.require_auth
def room_rename(u, room_id):
    return _room_resp(*groups.rename_group(room_id, u, auth.request_payload().get('name', '')))


@bp.route('/api/rooms/<room_id>/dissolve', methods=['POST'])
@auth.require_auth
def room_dissolve(u, room_id):
    ok, err, st = groups.dissolve_group(room_id, u)
    return auth.json_error(err, st) if not ok else jsonify({'ok': True, 'room_id': room_id})


@bp.route('/api/rooms/<room_id>/files', methods=['GET', 'POST'])
@auth.require_auth
def room_files(u, room_id):
    ok, _, err = groups.can_access_room(u, room_id)
    if not ok: return auth.json_error(err or '无权访问该会话文件', 403)
    p = auth.request_payload()
    raw_lim = p.get('limit') if p.get('limit') is not None else request.args.get('limit')
    off = messages._clamp_int(p.get('offset') if p.get('offset') is not None else request.args.get('offset'), 0, 0, 10**9)
    items, total, has_more = messages.get_room_files_page(
        room_id, file_type=p.get('type') or request.args.get('type') or 'all',
        search=p.get('q') or request.args.get('q') or '', limit=raw_lim, offset=off)
    return jsonify({'ok': True, 'room_id': groups.normalize_room_id(room_id),
                    'files': items, 'total': total, 'has_more': has_more, 'next_offset': off + len(items)})


@bp.route('/api/messages/forward', methods=['POST'])
@auth.require_auth
def forward_message_route(u):
    p = auth.request_payload()
    mid = (p.get('message_id') or p.get('id') or '').strip()
    targets = p.get('target_room_ids') if p.get('target_room_ids') is not None else ([p.get('target_room_id')] if p.get('target_room_id') else None)
    try: created, err, st = messages.forward_message(u, mid, targets)
    except messages.MuteError as exc: return auth.json_error('您已被禁言', 403, muted_until=exc.muted_until)
    return auth.json_error(err, st) if err else jsonify({'ok': True, 'messages': created, 'count': len(created)})


@bp.route('/api/messages/<message_id>/recall', methods=['POST'])
@bp.route('/api/recall', methods=['POST'])
@bp.route('/chatts-recall', methods=['POST'])
@bp.route('/recall', methods=['POST'])
@auth.require_auth
def recall_message(u, message_id=None):
    if message_id is None:
        p = auth.request_payload(); message_id = p.get('id') or p.get('message_id')
    doc, err = messages.message_for_recall(message_id, u)
    if err: return auth.json_error(err, 403 if ('只能' in err or '无权' in err) else 404)
    filt = {'_id': doc['_id']} if doc.get('_id') is not None else {'id': doc['id']}
    state.database.update_one(filt, {'$set': {'recalled': True, 'recalled_at': time.time()}})
    attachments.delete_attachment(doc)
    plugin_manager.emit('message_recall', message_id=str(message_id), username=u)
    return jsonify({'ok': True, 'id': str(message_id)})


def _mute_target():
    p = auth.request_payload()
    try: dur = int(p.get('duration', 60))
    except (TypeError, ValueError): dur = 60
    return (p.get('target') or p.get('username') or '').strip(), dur


@bp.route('/api/mute', methods=['POST'])
@bp.route('/chat/mute', methods=['POST'])
@bp.route('/mute', methods=['POST'])
@auth.require_auth
def mute_user(actor):
    if not permissions.has_permission(actor, 'moderation.mute'): return auth.json_error('没有禁言权限', 403)
    target, dur = _mute_target()
    if target not in state.usernames: return auth.json_error('用户不存在', 404)
    if permissions.is_admin(target): return auth.json_error('管理员不能被禁言', 403)
    if not messages.MUTE_MIN_SECONDS <= dur <= messages.MUTE_MAX_SECONDS: return auth.json_error('禁言时长必须为 1-86400 秒', 400)
    ex = messages.get_mute_record(target)
    if ex: return auth.json_error('该用户已经处于禁言状态', 409, muted_until=float(ex['muted_until']))
    until = time.time() + dur
    rec = {'username': target, 'muted_until': until, 'muted_by': actor, 'created_at': time.time()}
    state.mutes.update_one({'username': target}, {'$set': rec}, upsert=True)
    messages.set_mute_cache(target, rec)
    messages.add_system_message('%s 将 %s 禁言 %s 秒' % (actor, target, dur))
    return jsonify({'ok': True, 'username': target, 'muted_until': until})


@bp.route('/api/unmute', methods=['POST'])
@bp.route('/chat/unmute', methods=['POST'])
@bp.route('/unmute', methods=['POST'])
@auth.require_auth
def unmute_user(actor):
    if not permissions.has_permission(actor, 'moderation.unmute'): return auth.json_error('没有解除禁言权限', 403)
    target, _ = _mute_target()
    if target not in state.usernames: return auth.json_error('用户不存在', 404)
    if not messages.get_mute_record(target): return auth.json_error('该用户当前未被禁言', 404)
    state.mutes.delete_one({'username': target}); messages.set_mute_cache(target, None)
    messages.add_system_message('%s 解除了 %s 的禁言' % (actor, target))
    return jsonify({'ok': True, 'username': target, 'muted_until': 0})


@bp.route('/api/cpp-preview', methods=['GET', 'POST'])
@bp.route('/cpp-preview', methods=['GET', 'POST'])
@bp.route('/chat/cpp-preview', methods=['GET', 'POST'])
@auth.require_auth
def cpp_preview(u):
    path = attachments.cpp_path(auth.request_payload().get('filename') or request.args.get('filename'))
    if not path or not os.path.isfile(path): return auth.json_error('文件不存在或不是 .cpp 文件', 404)
    if os.path.getsize(path) > attachments.CPP_PREVIEW_LIMIT: return auth.json_error('文件超过 1MB', 413)
    try:
        content, enc = attachments.decode_cpp(open(path, 'rb').read(), label=os.path.basename(path))
    except Exception as exc:
        logger.warning('C++ 文件预览解析失败：%s（%s）', os.path.basename(path), exc)
        return auth.json_error('文件解析失败', 500)
    return jsonify({'ok': True, 'filename': os.path.basename(path), 'content': content, 'encoding': enc})


@bp.route('/chat/emoji/list/<username>', methods=['GET'])
def emoji_list(username):
    actor = auth.authenticate_request()
    if actor != username and not permissions.is_admin(actor or ''): return auth.json_error('没有权限', 403)
    d = attachments.emoji_directory(username)
    return jsonify(sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)))) if (d and os.path.isdir(d)) else jsonify([])


@bp.route('/chat/emoji/static/<username>/<filename>', methods=['GET'])
def emoji_static(username, filename):
    d, safe = attachments.emoji_directory(username), attachments.safe_filename(filename)
    return send_from_directory(d, safe) if (d and safe and safe == filename) else auth.json_error('文件不存在', 404)


@bp.route('/chat/emoji/upload', methods=['POST'])
@auth.require_auth
def emoji_upload(actor):
    try: messages.ensure_not_muted(actor)
    except messages.MuteError as exc: return auth.json_error('您已被禁言', 403, muted_until=exc.muted_until)
    up, d = request.files.get('file'), attachments.emoji_directory(actor)
    if not up or not up.filename: return auth.json_error('没有选择文件', 400)
    if not d: return auth.json_error('用户名无效', 400)
    os.makedirs(d, exist_ok=True); fn = attachments.safe_filename(up.filename)
    up.save(os.path.join(d, fn))
    return jsonify({'success': True, 'filename': fn})


@bp.route('/chat/emoji/delete', methods=['POST'])
@auth.require_auth
def emoji_delete(actor):
    p = auth.request_payload(); target = p.get('username') or actor
    if target != actor and not permissions.is_admin(actor): return auth.json_error('没有权限', 403)
    d, fn = attachments.emoji_directory(target), attachments.safe_filename(p.get('filename', ''))
    path = os.path.join(d, fn) if d and fn else ''
    if not path or not os.path.isfile(path): return auth.json_error('文件不存在', 404)
    os.remove(path)
    return jsonify({'success': True})

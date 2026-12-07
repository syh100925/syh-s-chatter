"""群组与私信会话管理（O(1) 末条消息预览 + 成员/群主不变量维护）。"""
import hashlib, time, uuid
from . import permissions, state, users

PUBLIC_ROOM_ID, PUBLIC_ROOM_NAME, MAX_GROUP_NAME_LENGTH = 'public', '公屏', 40


def normalize_room_id(room_id):
    v = str(room_id or '').strip()
    return v if v else PUBLIC_ROOM_ID


def is_public_room(room_id): return normalize_room_id(room_id) == PUBLIC_ROOM_ID


def room_message_query(room_id=None):
    rid = normalize_room_id(room_id)
    return {'$or': [{'room_id': {'$exists': False}}, {'room_id': None}, {'room_id': ''}, {'room_id': PUBLIC_ROOM_ID}]} \
        if rid == PUBLIC_ROOM_ID else {'room_id': rid}


def _col():
    if state.groups is None and state.db is not None: state.groups = state.db['groups']
    return state.groups


def get_room(room_id):
    rid = normalize_room_id(room_id)
    if rid == PUBLIC_ROOM_ID:
        return {'id': PUBLIC_ROOM_ID, 'type': 'public', 'name': PUBLIC_ROOM_NAME, 'owner': None, 'admins': [], 'members': []}
    col = _col()
    return col.find_one({'id': rid}) if col is not None else None


def is_group_owner(room, u): return bool(room and room.get('type') == 'group' and room.get('owner') == u)
def is_group_admin(room, u): return bool(room and room.get('type') == 'group' and (room.get('owner') == u or u in (room.get('admins') or [])))
def is_site_admin(u): return bool(u and permissions.is_admin(u))


def can_access_room(username, room_id):
    rid = normalize_room_id(room_id)
    if rid == PUBLIC_ROOM_ID: return True, get_room(PUBLIC_ROOM_ID), None
    room = get_room(rid)
    if not room: return False, None, '会话不存在'
    return (True, room, None) if (username in (room.get('members') or []) or is_site_admin(username)) else (False, None, '您不是该会话成员')


def room_display_name(room, viewer):
    if not room or room.get('type') == 'public' or room.get('id') == PUBLIC_ROOM_ID: return PUBLIC_ROOM_NAME
    if room.get('type') == 'dm':
        ms = list(room.get('members') or [])
        if viewer and viewer in ms:
            others = [m for m in ms if m != viewer]
            return others[0] if others else (ms[0] if ms else '私信')
        return ('%s ↔ %s' % (ms[0], ms[1])) if len(ms) >= 2 else (ms[0] if ms else '私信')
    return str(room.get('name') or '未命名群组')


def _last_message_meta(room_id):
    doc = state.database.room_last(room_id) if (state.database is not None and hasattr(state.database, 'room_last')) else None
    if not doc: return None
    c = str(doc.get('content', doc.get('chat', '')) or '')
    if doc.get('recalled') or doc.get('revoked'): pv = '消息已撤回'
    elif c.startswith('::img::'): pv = '[图片] ' + c[7:].strip()
    elif c.startswith('::wav::'): pv = '[音频] ' + c[7:].strip()
    elif c.startswith('::file::'): pv = '[文件] ' + c[8:].strip()
    elif c.startswith('::emoji::'): pv = '[表情]'
    else: pv = c
    if len(pv) > 36: pv = pv[:36] + '…'
    try: ca = float(doc.get('created_at', doc.get('timestamp', 0)) or 0)
    except (TypeError, ValueError): ca = 0.0
    return {'last_message_id': str(doc.get('id') or ('legacy-' + str(doc.get('_id', '')))),
            'last_message_at': ca, 'last_message_user': str(doc.get('user', '')),
            'last_message_preview': pv, 'has_messages': True}


def serialize_room(room, viewer, include_members=False, include_message_count=False):
    rid = room.get('id') or PUBLIC_ROOM_ID
    rtype = room.get('type') or ('public' if rid == PUBLIC_ROOM_ID else 'group')
    ms, ads, owner = list(room.get('members') or []), list(room.get('admins') or []), room.get('owner')
    is_mem, is_sa = (rtype == 'public') or (viewer in ms), is_site_admin(viewer)
    if rtype == 'public': role, mcount = ('site_admin' if is_sa else 'member'), len(state.usernames)
    elif rtype == 'dm': role, mcount = ('member' if is_mem else ('site_admin' if is_sa else 'guest')), len(ms)
    else:
        role = ('owner' if owner == viewer else 'admin' if viewer in ads else 'member' if viewer in ms else 'site_admin' if is_sa else 'guest')
        mcount = len(ms)
    meta = _last_message_meta(rid) or {'last_message_id': None, 'last_message_at': float(room.get('created_at') or 0),
                                        'last_message_user': '', 'last_message_preview': '', 'has_messages': False}
    data = {'id': rid, 'type': rtype, 'name': room_display_name(room, viewer), 'owner': owner, 'admins': ads,
            'member_count': mcount, 'role': role, 'is_public': rtype == 'public', 'is_member': is_mem,
            'admin_view': bool(rtype != 'public' and not is_mem and is_sa),
            'created_at': float(room.get('created_at') or 0), **meta}
    if include_message_count and state.database is not None:
        data['message_count'] = state.database.room_count(rid) if hasattr(state.database, 'room_count') else 0
    if rtype == 'dm':
        peer = next((m for m in ms if m != viewer), viewer) if viewer in ms else data['name']
        pcol = users.get_user_color(peer if viewer in ms else (ms[0] if ms else ''))
        data.update(peer=peer, peer_color=pcol)
    if include_members:
        online = {e['username'] for e in state.loginings}
        data['members'] = [{'username': m, 'color': users.get_user_color(m),
                            'role': 'owner' if m == owner else ('admin' if m in ads else 'member'),
                            'online': m in online} for m in ms]
    else:
        data['members'] = ms
    return data


def list_user_rooms(username):
    rooms, col = [serialize_room(get_room(PUBLIC_ROOM_ID), username)], _col()
    if col is None: return rooms
    ser = [serialize_room(d, username) for d in col.find({} if is_site_admin(username) else {'members': username})]
    k = lambda r: (r['last_message_at'], r['created_at'])
    return rooms + sorted((r for r in ser if r['type'] == 'group'), key=k, reverse=True) \
        + sorted((r for r in ser if r['type'] == 'dm'), key=k, reverse=True)


def list_all_rooms_admin(viewer):
    col = _col()
    if col is None: return []
    return sorted((serialize_room(d, viewer, include_message_count=True) for d in col.find({})),
                  key=lambda r: (r['last_message_at'], r['created_at']), reverse=True)


def create_group(owner, name, members=None):
    name = str(name or '').strip()
    if not name: return None, '群组名称不能为空'
    if len(name) > MAX_GROUP_NAME_LENGTH: return None, '群组名称不能超过 %d 个字符' % MAX_GROUP_NAME_LENGTH
    if owner not in state.usernames: return None, '创建者不存在'
    valid, seen, mlist = set(state.usernames), set(), []
    for raw in [owner] + list(members or []):
        u = str(raw or '').strip()
        if u and u in valid and u not in seen: seen.add(u); mlist.append(u)
    doc = {'id': 'grp_' + uuid.uuid4().hex[:12], 'type': 'group', 'name': name, 'owner': owner,
           'admins': [], 'members': mlist, 'created_at': time.time(), 'created_by': owner}
    _col().insert_one(doc)
    from . import messages
    messages.add_system_message('%s 创建了群组「%s」' % (owner, name), room_id=doc['id'])
    return serialize_room(doc, owner, include_members=True), None


def dm_room_id(a, b):
    return 'dm_' + hashlib.sha256('\0'.join(sorted([str(a), str(b)])).encode('utf-8')).hexdigest()[:16]


def get_or_create_dm(user_a, user_b):
    user_b = str(user_b or '').strip()
    if not user_b or user_b not in state.usernames: return None, '目标用户不存在'
    if user_a == user_b: return None, '不能给自己发私信'
    rid, col = dm_room_id(user_a, user_b), _col()
    doc = col.find_one({'id': rid})
    if not doc:
        doc = {'id': rid, 'type': 'dm', 'name': '', 'owner': None, 'admins': [],
               'members': sorted([user_a, user_b]), 'created_at': time.time(), 'created_by': user_a}
        col.insert_one(doc)
    return serialize_room(doc, user_a, include_members=True), None


def _req_grp(room_id, actor, label, owner=False, admin=False):
    ok, room, err = can_access_room(actor, room_id)
    if not ok: return None, err, 403
    if room.get('type') != 'group': return None, '仅群组支持' + label, 400
    if owner and not is_group_owner(room, actor) and not is_site_admin(actor): return None, '只有群主可以' + label, 403
    if admin and not is_group_admin(room, actor) and not is_site_admin(actor): return None, '只有群主或群管理员可以' + label, 403
    return room, None, 200


def _upd(room, updates, notice=None, actor=None):
    _col().update_one({'id': room['id']}, {'$set': updates})
    room.update(updates)
    if notice:
        from . import messages
        messages.add_system_message(notice, room_id=room['id'])
    return serialize_room(room, actor, include_members=True) if actor else None


def add_members(room_id, actor, new_members):
    room, err, st = _req_grp(room_id, actor, '添加成员', admin=True)
    if err: return None, err, st
    cur, valid, added = list(room.get('members') or []), set(state.usernames), []
    for raw in (new_members or []):
        u = str(raw or '').strip()
        if u and u in valid and u not in cur and u not in added: added.append(u)
    if not added: return None, '没有可添加的新成员', 400
    return _upd(room, {'members': cur + added}, '%s 邀请了 %s 加入群组' % (actor, '、'.join(added)), actor), None, 200


def remove_member(room_id, actor, target):
    room, err, st = _req_grp(room_id, actor, '移出成员')
    if err: return None, err, st
    target, ms, ads = str(target or '').strip(), list(room.get('members') or []), list(room.get('admins') or [])
    if target not in ms: return None, '该用户不在群组中', 404
    if target == room.get('owner'): return None, '不能移出群主', 403
    if target == actor: return None, '请使用退出群组功能', 400
    if not is_group_owner(room, actor) and not is_site_admin(actor):
        if not is_group_admin(room, actor): return None, '没有移出成员的权限', 403
        if target in ads: return None, '群管理员不能移出其他群管理员', 403
    return _upd(room, {'members': [m for m in ms if m != target], 'admins': [a for a in ads if a != target]},
                '%s 将 %s 移出了群组' % (actor, target), actor), None, 200


def leave_group(room_id, username):
    room, err, st = _req_grp(room_id, username, '退出')
    if err: return False, err, st
    if username not in (room.get('members') or []): return False, '您不在该群组中', 400
    if is_group_owner(room, username): return False, '群主不能直接退出群组，请先转让群主或解散群组', 400
    _upd(room, {'members': [m for m in room['members'] if m != username],
                'admins': [a for a in (room.get('admins') or []) if a != username]}, '%s 退出了群组' % username)
    return True, None, 200


def set_group_admin(room_id, actor, target, make_admin):
    room, err, st = _req_grp(room_id, actor, '设置管理员', owner=True)
    if err: return None, err, st
    target = str(target or '').strip()
    if target not in (room.get('members') or []): return None, '该用户不在群组中', 404
    if target == room.get('owner'): return None, '群主已拥有最高管理权限', 400
    ads, ma, notice = list(room.get('admins') or []), bool(make_admin), None
    if ma and target not in ads: ads.append(target); notice = '%s 将 %s 设为群管理员' % (actor, target)
    elif not ma and target in ads: ads = [a for a in ads if a != target]; notice = '%s 取消了 %s 的群管理员身份' % (actor, target)
    return _upd(room, {'admins': ads}, notice, actor), None, 200


def transfer_group(room_id, actor, new_owner):
    room, err, st = _req_grp(room_id, actor, '转让群组', owner=True)
    if err: return None, err, st
    new_owner = str(new_owner or '').strip()
    if new_owner not in (room.get('members') or []): return None, '目标用户不在群组中', 404
    if new_owner == room.get('owner'): return None, '该用户已经是群主', 400
    return _upd(room, {'owner': new_owner, 'admins': [a for a in (room.get('admins') or []) if a != new_owner]},
                '%s 将群主转让给了 %s' % (actor, new_owner), actor), None, 200


def rename_group(room_id, actor, new_name):
    room, err, st = _req_grp(room_id, actor, '修改名称', admin=True)
    if err: return None, err, st
    new_name = str(new_name or '').strip()
    if not new_name: return None, '群组名称不能为空', 400
    if len(new_name) > MAX_GROUP_NAME_LENGTH: return None, '群组名称不能超过 %d 个字符' % MAX_GROUP_NAME_LENGTH
    return _upd(room, {'name': new_name}, '%s 将群名称修改为「%s」' % (actor, new_name), actor), None, 200


def dissolve_group(room_id, actor):
    room, err, st = _req_grp(room_id, actor, '解散群组', owner=True)
    if err: return False, err, st
    _col().delete_one({'id': room['id']})
    return True, None, 200


def on_user_deleted(username):
    col = _col()
    if col is None: return
    for doc in list(col.find({'members': username})):
        ms = [m for m in (doc.get('members') or []) if m != username]
        ads = [a for a in (doc.get('admins') or []) if a != username]
        if doc.get('type') == 'group' and not ms: col.delete_one({'id': doc['id']}); continue
        upd = {'members': ms, 'admins': ads}
        if doc.get('type') == 'group' and doc.get('owner') == username:
            new_owner = ads[0] if ads else ms[0]
            upd.update(owner=new_owner, admins=[a for a in ads if a != new_owner])
        col.update_one({'id': doc['id']}, {'$set': upd})


def on_user_renamed(old_name, new_name):
    col = _col()
    if col is None: return
    for doc in list(col.find({'members': old_name})):
        upd = {'members': [new_name if m == old_name else m for m in (doc.get('members') or [])],
               'admins': [new_name if a == old_name else a for a in (doc.get('admins') or [])]}
        if doc.get('owner') == old_name: upd['owner'] = new_name
        col.update_one({'id': doc['id']}, {'$set': upd})

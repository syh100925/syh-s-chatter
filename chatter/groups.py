"""群组与私信会话管理（静默兼容无 room_id 的旧版消息数据库）。"""
import hashlib
import time
import uuid

from . import permissions, state, users

PUBLIC_ROOM_ID = 'public'
PUBLIC_ROOM_NAME = '公屏'
MAX_GROUP_NAME_LENGTH = 40


def normalize_room_id(room_id):
    value = str(room_id or '').strip()
    return value if value else PUBLIC_ROOM_ID


def is_public_room(room_id):
    return normalize_room_id(room_id) == PUBLIC_ROOM_ID


def room_message_query(room_id=None):
    """构造按会话过滤消息的 Mongo 查询条件。

    公屏静默匹配无 room_id / room_id 为 None / 空串 / 'public' 的所有记录，
    确保旧版数据库中的历史消息无需迁移即可直接出现在公屏。
    """
    rid = normalize_room_id(room_id)
    if rid == PUBLIC_ROOM_ID:
        return {'$or': [
            {'room_id': {'$exists': False}},
            {'room_id': None},
            {'room_id': ''},
            {'room_id': PUBLIC_ROOM_ID},
        ]}
    return {'room_id': rid}


def _groups_collection():
    if state.groups is None and state.db is not None:
        state.groups = state.db['groups']
    return state.groups


def get_room(room_id):
    rid = normalize_room_id(room_id)
    if rid == PUBLIC_ROOM_ID:
        return {
            'id': PUBLIC_ROOM_ID,
            'type': 'public',
            'name': PUBLIC_ROOM_NAME,
            'owner': None,
            'admins': [],
            'members': [],
        }
    col = _groups_collection()
    if col is None:
        return None
    return col.find_one({'id': rid})


def is_group_owner(room, username):
    return bool(room and room.get('type') == 'group' and room.get('owner') == username)


def is_group_admin(room, username):
    if not room or room.get('type') != 'group':
        return False
    if room.get('owner') == username:
        return True
    return username in (room.get('admins') or [])


def is_site_admin(username):
    return bool(username and permissions.is_admin(username))


def can_access_room(username, room_id):
    """检查用户是否有权访问指定会话，返回 (ok, room_doc, error_message)。

    站点管理员可直接访问所有群组与私信会话以便正常 UI 审核。
    """
    rid = normalize_room_id(room_id)
    if rid == PUBLIC_ROOM_ID:
        return True, get_room(PUBLIC_ROOM_ID), None
    room = get_room(rid)
    if not room:
        return False, None, '会话不存在'
    if username in (room.get('members') or []) or is_site_admin(username):
        return True, room, None
    return False, None, '您不是该会话成员'


def room_display_name(room, viewer):
    if not room:
        return PUBLIC_ROOM_NAME
    if room.get('type') == 'public' or room.get('id') == PUBLIC_ROOM_ID:
        return PUBLIC_ROOM_NAME
    if room.get('type') == 'dm':
        members = list(room.get('members') or [])
        if viewer and viewer in members:
            others = [m for m in members if m != viewer]
            return others[0] if others else (members[0] if members else '私信')
        if len(members) >= 2:
            return '%s ↔ %s' % (members[0], members[1])
        return members[0] if members else '私信'
    return str(room.get('name') or '未命名群组')


def _last_message_meta(room_id):
    if state.database is None:
        return None
    query = {'$and': [
        {'user': {'$exists': True, '$ne': ''}},
        room_message_query(room_id),
    ]}
    cursor = state.database.find(query).sort([('created_at', -1), ('_id', -1)]).limit(1)
    docs = list(cursor)
    if not docs:
        return None
    doc = docs[0]
    content = str(doc.get('content', doc.get('chat', '')) or '')
    recalled = bool(doc.get('recalled', doc.get('revoked', False)))
    if recalled:
        preview = '消息已撤回'
    elif content.startswith('::img::'):
        preview = '[图片] ' + content[7:].strip()
    elif content.startswith('::wav::'):
        preview = '[音频] ' + content[7:].strip()
    elif content.startswith('::file::'):
        preview = '[文件] ' + content[8:].strip()
    elif content.startswith('::emoji::'):
        preview = '[表情]'
    else:
        preview = content
    if len(preview) > 36:
        preview = preview[:36] + '…'
    created_at = doc.get('created_at', doc.get('timestamp', 0)) or 0
    try:
        created_at = float(created_at)
    except (TypeError, ValueError):
        created_at = 0
    msg_id = str(doc.get('id') or ('legacy-' + str(doc.get('_id', ''))))
    return {
        'last_message_id': msg_id,
        'last_message_at': created_at,
        'last_message_user': str(doc.get('user', '')),
        'last_message_preview': preview,
        'has_messages': True,
    }


def serialize_room(room, viewer, include_members=False, include_message_count=False):
    rid = room.get('id') or PUBLIC_ROOM_ID
    rtype = room.get('type') or ('public' if rid == PUBLIC_ROOM_ID else 'group')
    members = list(room.get('members') or [])
    admins = list(room.get('admins') or [])
    owner = room.get('owner')
    viewer_is_member = (rtype == 'public') or (viewer in members)
    viewer_is_site_admin = is_site_admin(viewer)

    if rtype == 'public':
        role = 'site_admin' if viewer_is_site_admin else 'member'
        member_count = len(state.usernames)
    elif rtype == 'dm':
        role = 'member' if viewer_is_member else ('site_admin' if viewer_is_site_admin else 'guest')
        member_count = len(members)
    else:
        if owner == viewer:
            role = 'owner'
        elif viewer in admins:
            role = 'admin'
        elif viewer in members:
            role = 'member'
        elif viewer_is_site_admin:
            role = 'site_admin'
        else:
            role = 'guest'
        member_count = len(members)

    meta = _last_message_meta(rid) or {
        'last_message_id': None,
        'last_message_at': float(room.get('created_at') or 0),
        'last_message_user': '',
        'last_message_preview': '',
        'has_messages': False,
    }
    data = {
        'id': rid,
        'type': rtype,
        'name': room_display_name(room, viewer),
        'owner': owner,
        'admins': admins,
        'member_count': member_count,
        'role': role,
        'is_public': rtype == 'public',
        'is_member': viewer_is_member,
        'admin_view': bool(rtype != 'public' and not viewer_is_member and viewer_is_site_admin),
        'created_at': float(room.get('created_at') or 0),
    }
    data.update(meta)
    if include_message_count and state.database is not None:
        data['message_count'] = state.database.count_documents({'$and': [
            {'user': {'$exists': True, '$ne': ''}},
            room_message_query(rid),
        ]})
    if rtype == 'dm':
        if viewer in members:
            others = [m for m in members if m != viewer]
            peer = others[0] if others else viewer
            data['peer'] = peer
            data['peer_color'] = users.get_user_color(peer)
        else:
            data['peer'] = room_display_name(room, viewer)
            data['peer_color'] = users.get_user_color(members[0]) if members else '#808080'
    if include_members:
        online_set = {entry['username'] for entry in state.loginings}
        member_items = []
        for m in members:
            m_role = 'owner' if m == owner else ('admin' if m in admins else 'member')
            member_items.append({
                'username': m,
                'color': users.get_user_color(m),
                'role': m_role,
                'online': m in online_set,
            })
        data['members'] = member_items
    else:
        data['members'] = members
    return data


def list_user_rooms(username):
    """返回当前用户可见的全部会话：公屏固定首位，其后为群组和私信。

    站点管理员可见系统内的全部群组与全部私信。
    """
    rooms = [serialize_room(get_room(PUBLIC_ROOM_ID), username)]
    col = _groups_collection()
    if col is None:
        return rooms
    query = {} if is_site_admin(username) else {'members': username}
    docs = list(col.find(query))
    serialized = [serialize_room(doc, username) for doc in docs]
    groups_list = [r for r in serialized if r['type'] == 'group']
    dms_list = [r for r in serialized if r['type'] == 'dm']
    groups_list.sort(key=lambda r: (r['last_message_at'], r['created_at']), reverse=True)
    dms_list.sort(key=lambda r: (r['last_message_at'], r['created_at']), reverse=True)
    return rooms + groups_list + dms_list


def list_all_rooms_admin(viewer):
    """供管理面板展示全部群组与私信（含消息数统计）。"""
    col = _groups_collection()
    if col is None:
        return []
    docs = list(col.find({}))
    items = [serialize_room(doc, viewer, include_message_count=True) for doc in docs]
    items.sort(key=lambda r: (r['last_message_at'], r['created_at']), reverse=True)
    return items


def _dedupe_valid_users(raw_members, extra_include=None):
    seen = set()
    result = []
    valid = set(state.usernames)
    items = list(extra_include or []) + list(raw_members or [])
    for item in items:
        name = str(item or '').strip()
        if not name or name in seen or name not in valid:
            continue
        seen.add(name)
        result.append(name)
    return result


def create_group(owner, name, members=None):
    name = str(name or '').strip()
    if not name:
        return None, '群组名称不能为空'
    if len(name) > MAX_GROUP_NAME_LENGTH:
        return None, '群组名称不能超过 %d 个字符' % MAX_GROUP_NAME_LENGTH
    if owner not in state.usernames:
        return None, '创建者不存在'
    member_list = _dedupe_valid_users(members, extra_include=[owner])
    now = time.time()
    doc = {
        'id': 'grp_' + uuid.uuid4().hex[:12],
        'type': 'group',
        'name': name,
        'owner': owner,
        'admins': [],
        'members': member_list,
        'created_at': now,
        'created_by': owner,
    }
    _groups_collection().insert_one(doc)
    from . import messages
    messages.add_system_message('%s 创建了群组「%s」' % (owner, name), room_id=doc['id'])
    return serialize_room(doc, owner, include_members=True), None


def dm_room_id(user_a, user_b):
    pair = sorted([str(user_a), str(user_b)])
    digest = hashlib.sha256('\0'.join(pair).encode('utf-8')).hexdigest()[:16]
    return 'dm_' + digest


def get_or_create_dm(user_a, user_b):
    user_b = str(user_b or '').strip()
    if not user_b or user_b not in state.usernames:
        return None, '目标用户不存在'
    if user_a == user_b:
        return None, '不能给自己发私信'
    rid = dm_room_id(user_a, user_b)
    col = _groups_collection()
    doc = col.find_one({'id': rid})
    if not doc:
        pair = sorted([user_a, user_b])
        doc = {
            'id': rid,
            'type': 'dm',
            'name': '',
            'owner': None,
            'admins': [],
            'members': pair,
            'created_at': time.time(),
            'created_by': user_a,
        }
        col.insert_one(doc)
    return serialize_room(doc, user_a, include_members=True), None


def add_members(room_id, actor, new_members):
    ok, room, err = can_access_room(actor, room_id)
    if not ok:
        return None, err, 403 if room_id != PUBLIC_ROOM_ID else 400
    if room.get('type') != 'group':
        return None, '仅群组支持添加成员', 400
    if not is_group_admin(room, actor) and not is_site_admin(actor):
        return None, '只有群主或群管理员可以邀请成员', 403
    current = list(room.get('members') or [])
    valid = set(state.usernames)
    added = []
    for raw in (new_members or []):
        name = str(raw or '').strip()
        if not name or name not in valid or name in current or name in added:
            continue
        added.append(name)
    if not added:
        return None, '没有可添加的新成员', 400
    updated_members = current + added
    _groups_collection().update_one({'id': room['id']}, {'$set': {'members': updated_members}})
    room['members'] = updated_members
    from . import messages
    messages.add_system_message('%s 邀请了 %s 加入群组' % (actor, '、'.join(added)), room_id=room['id'])
    return serialize_room(room, actor, include_members=True), None, 200


def remove_member(room_id, actor, target):
    ok, room, err = can_access_room(actor, room_id)
    if not ok:
        return None, err, 403
    if room.get('type') != 'group':
        return None, '仅群组支持移出成员', 400
    target = str(target or '').strip()
    members = list(room.get('members') or [])
    admins = list(room.get('admins') or [])
    if target not in members:
        return None, '该用户不在群组中', 404
    if target == room.get('owner'):
        return None, '不能移出群主', 403
    if target == actor:
        return None, '请使用退出群组功能', 400
    if not is_group_owner(room, actor) and not is_site_admin(actor):
        if not is_group_admin(room, actor):
            return None, '没有移出成员的权限', 403
        if target in admins:
            return None, '群管理员不能移出其他群管理员', 403
    new_members = [m for m in members if m != target]
    new_admins = [a for a in admins if a != target]
    _groups_collection().update_one(
        {'id': room['id']},
        {'$set': {'members': new_members, 'admins': new_admins}},
    )
    room['members'] = new_members
    room['admins'] = new_admins
    from . import messages
    messages.add_system_message('%s 将 %s 移出了群组' % (actor, target), room_id=room['id'])
    return serialize_room(room, actor, include_members=True), None, 200


def leave_group(room_id, username):
    ok, room, err = can_access_room(username, room_id)
    if not ok:
        return False, err, 403
    if room.get('type') != 'group':
        return False, '仅群组支持退出', 400
    if username not in (room.get('members') or []):
        return False, '您不在该群组中', 400
    if is_group_owner(room, username):
        return False, '群主不能直接退出群组，请先转让群主或解散群组', 400
    new_members = [m for m in (room.get('members') or []) if m != username]
    new_admins = [a for a in (room.get('admins') or []) if a != username]
    _groups_collection().update_one(
        {'id': room['id']},
        {'$set': {'members': new_members, 'admins': new_admins}},
    )
    from . import messages
    messages.add_system_message('%s 退出了群组' % username, room_id=room['id'])
    return True, None, 200


def set_group_admin(room_id, actor, target, make_admin):
    ok, room, err = can_access_room(actor, room_id)
    if not ok:
        return None, err, 403
    if room.get('type') != 'group':
        return None, '仅群组支持设置管理员', 400
    if not is_group_owner(room, actor) and not is_site_admin(actor):
        return None, '只有群主可以设定群组内管理员', 403
    target = str(target or '').strip()
    members = list(room.get('members') or [])
    if target not in members:
        return None, '该用户不在群组中', 404
    if target == room.get('owner'):
        return None, '群主已拥有最高管理权限', 400
    admins = list(room.get('admins') or [])
    make_admin = bool(make_admin)
    if make_admin:
        if target not in admins:
            admins.append(target)
            notice = '%s 将 %s 设为群管理员' % (actor, target)
        else:
            notice = None
    else:
        if target in admins:
            admins = [a for a in admins if a != target]
            notice = '%s 取消了 %s 的群管理员身份' % (actor, target)
        else:
            notice = None
    _groups_collection().update_one({'id': room['id']}, {'$set': {'admins': admins}})
    room['admins'] = admins
    if notice:
        from . import messages
        messages.add_system_message(notice, room_id=room['id'])
    return serialize_room(room, actor, include_members=True), None, 200


def transfer_group(room_id, actor, new_owner):
    ok, room, err = can_access_room(actor, room_id)
    if not ok:
        return None, err, 403
    if room.get('type') != 'group':
        return None, '仅群组支持转让', 400
    if not is_group_owner(room, actor) and not is_site_admin(actor):
        return None, '只有群主可以转让群组', 403
    new_owner = str(new_owner or '').strip()
    members = list(room.get('members') or [])
    if new_owner not in members:
        return None, '目标用户不在群组中', 404
    if new_owner == room.get('owner'):
        return None, '该用户已经是群主', 400
    admins = [a for a in (room.get('admins') or []) if a != new_owner]
    _groups_collection().update_one(
        {'id': room['id']},
        {'$set': {'owner': new_owner, 'admins': admins}},
    )
    room['owner'] = new_owner
    room['admins'] = admins
    from . import messages
    messages.add_system_message('%s 将群主转让给了 %s' % (actor, new_owner), room_id=room['id'])
    return serialize_room(room, actor, include_members=True), None, 200


def rename_group(room_id, actor, new_name):
    ok, room, err = can_access_room(actor, room_id)
    if not ok:
        return None, err, 403
    if room.get('type') != 'group':
        return None, '仅群组支持修改名称', 400
    if not is_group_admin(room, actor) and not is_site_admin(actor):
        return None, '只有群主或群管理员可以修改群名称', 403
    new_name = str(new_name or '').strip()
    if not new_name:
        return None, '群组名称不能为空', 400
    if len(new_name) > MAX_GROUP_NAME_LENGTH:
        return None, '群组名称不能超过 %d 个字符' % MAX_GROUP_NAME_LENGTH
    _groups_collection().update_one({'id': room['id']}, {'$set': {'name': new_name}})
    room['name'] = new_name
    from . import messages
    messages.add_system_message('%s 将群名称修改为「%s」' % (actor, new_name), room_id=room['id'])
    return serialize_room(room, actor, include_members=True), None, 200


def dissolve_group(room_id, actor):
    ok, room, err = can_access_room(actor, room_id)
    if not ok:
        return False, err, 403
    if room.get('type') != 'group':
        return False, '仅群组支持解散', 400
    if not is_group_owner(room, actor) and not is_site_admin(actor):
        return False, '只有群主可以解散群组', 403
    _groups_collection().delete_one({'id': room['id']})
    return True, None, 200

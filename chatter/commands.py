"""聊天室命令注册表。"""
from . import groups, messages, permissions, state, users

COMMANDS = {}


def register_command(name, permission='admin', description=''):
    def decorator(fn):
        COMMANDS[name] = {'fn': fn, 'permission': permission, 'description': description}
        return fn
    return decorator


def resolve(username, command_str, d_time, room_id=None):
    parts = command_str[9:].split()
    if not parts:
        return {'name': '', 'status': 'unknown', 'message': None}
    name = parts[0]
    entry = COMMANDS.get(name)
    if entry is None:
        return {'name': name, 'status': 'unknown', 'message': None}
    if not permissions.can_execute_command(username, entry['permission']):
        return {'name': name, 'status': 'permission_denied', 'message': None}
    fn = entry['fn']
    try:
        res = fn(username, parts, d_time, command_str, room_id=room_id)
    except TypeError:
        res = fn(username, parts, d_time, command_str)
    return {'name': name, 'status': 'executed', 'message': res}


def dispatch(username, command_str, d_time, room_id=None):
    info = resolve(username, command_str, d_time, room_id=room_id)
    return info['message'] if info['status'] == 'executed' else None


def post_raw_message(username, command_str, d_time, room_id=None):
    return messages.add_chat(username, command_str, d_time, check_mute=False,
                             room_id=room_id, allow_commands=False)


@register_command('clear', permission='chat.clear', description='清空当前会话聊天记录')
def cmd_clear(username, parts, d_time, command_str, room_id=None):
    rid = groups.normalize_room_id(room_id)
    state.database.delete_many(groups.room_message_query(rid))
    return messages.add_system_message('管理员清除了聊天记录', room_id=rid)


@register_command('change_color', permission='chat.change_color',
                  description='修改用户颜色：change_color 用户名 颜色')
def cmd_change_color(username, parts, d_time, command_str, room_id=None):
    if len(parts) < 3 or parts[1] not in state.usernames:
        return None
    users.set_user_color(parts[1], parts[2])
    state.logger.info('管理员将用户 %s 的颜色改为 %s', parts[1], parts[2])
    return messages.add_system_message('管理员已更新 %s 的头像颜色' % parts[1], room_id=room_id)


@register_command('delete', permission='chat.delete',
                  description='删除当前会话最后 N 条消息：delete N')
def cmd_delete(username, parts, d_time, command_str, room_id=None):
    try:
        count = int(parts[1]) if len(parts) >= 2 else 0
    except ValueError:
        count = 0
    if count <= 0:
        return None
    rid = groups.normalize_room_id(room_id)
    docs = list(messages.iter_message_docs(rid))
    ids = [d['_id'] for d in docs[-count:] if '_id' in d]
    if ids:
        state.database.delete_many({'_id': {'$in': ids}})
    return messages.add_system_message('管理员删除了最后 %s 条消息' % count, room_id=rid)

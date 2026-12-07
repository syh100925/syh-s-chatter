"""权限组与权限检查。"""
from functools import wraps

from . import auth, state

_BASE_POINTS = (
    'message.send', 'message.recall.any',
    'chat.clear', 'chat.delete', 'chat.change_color',
    'moderation.mute', 'moderation.unmute',
    'admin.panel', 'admin.users', 'admin.groups', 'admin.plugins',
    'admin.traffic', 'admin.database', 'admin.settings', 'admin.tools',
    'admin.uploads',
)


def _group_of(username):
    return (state.settings.get('user_groups') or {}).get(username) \
        or state.settings.get('default_group') or 'user'


def _group_permissions(group):
    return list((state.settings.get('permission_groups') or {}).get(group) or [])


def _matches(rule, perm):
    return rule == '*' or rule == perm or (rule.endswith('.*') and perm.startswith(rule[:-1]))


def all_groups():
    return state.settings.get('permission_groups') or {}


def all_permission_points():
    from . import commands, plugin_manager
    pts = set(_BASE_POINTS)
    pts.update(e['permission'] for e in commands.COMMANDS.values() if e.get('permission'))
    pts.update(plugin_manager.known_permissions())
    return sorted(pts)


def user_permissions(username):
    return ['*'] if username in state.admins else _group_permissions(_group_of(username))


def expanded_permissions(username):
    all_pts = all_permission_points()
    if username in state.admins:
        return all_pts
    rules = _group_permissions(_group_of(username))
    if '*' in rules:
        return all_pts
    res = set()
    for rule in rules:
        if rule.endswith('.*'):
            prefix = rule[:-1]
            res.update(p for p in all_pts if p.startswith(prefix))
        else:
            res.add(rule)
    return sorted(res)


def group_grants(group, permission):
    return any(_matches(r, permission) for r in _group_permissions(group))


def has_permission(username, permission):
    if permission == '*' or username in state.admins:
        return True
    return any(_matches(r, permission) for r in _group_permissions(_group_of(username)))


def can_execute_command(username, permission):
    return True if not permission else has_permission(username, permission)


def is_admin(username):
    if username in state.admins:
        return True
    return 'admin' in all_groups() and _group_of(username) == 'admin'


def require_perm(permission):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            u = auth.authenticate_request()
            if not u:
                return auth.json_error('认证数据错误', 401)
            if not has_permission(u, permission):
                return auth.json_error('没有管理权限', 403)
            return fn(u, *args, **kwargs)
        return wrapper
    return decorator

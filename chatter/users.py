"""用户文件存取与 O(1) 颜色查找。"""
import os

from . import state

_index = {}   # username -> index
_colors = {}  # username -> color


def _rebuild_maps():
    _index.clear()
    _colors.clear()
    for i, u in enumerate(state.usernames):
        _index[u] = i
        c = state.user_colors[i] if i < len(state.user_colors) and state.user_colors[i] else '#808080'
        _colors[u] = c


def reload_users():
    state.usernames = state.read_lines('usernames.list')
    state.passwords = state.read_lines('passwords.list')
    state.user_colors = state.read_lines('colors.list')
    _rebuild_maps()


def get_user_color(username):
    if username in _colors:
        return _colors[username]
    if username in state.usernames:
        _rebuild_maps()
        return _colors.get(username, '#808080')
    return '#808080'


def _write_list(filename, items):
    with open(os.path.join(state.DATA_DIR, filename), 'w', encoding='utf-8') as f:
        f.write('\n'.join(items) + ('\n' if items else ''))


def _write_all():
    _write_list('usernames.list', state.usernames)
    _write_list('passwords.list', state.passwords)
    _write_list('colors.list', state.user_colors)


def set_user_color(username, color):
    idx = _index.get(username)
    if idx is None or idx >= len(state.usernames) or state.usernames[idx] != username:
        if username not in state.usernames:
            return False
        _rebuild_maps()
        idx = _index[username]
    while len(state.user_colors) <= idx:
        state.user_colors.append('#808080')
    state.user_colors[idx] = color
    _colors[username] = color or '#808080'
    _write_list('colors.list', state.user_colors)
    return True


def append_user(username, hashed_password, color):
    for fn, val in (('usernames.list', username), ('passwords.list', hashed_password), ('colors.list', color)):
        with open(os.path.join(state.DATA_DIR, fn), 'a', encoding='utf-8') as f:
            f.write(val + '\n')
    _index[username] = len(state.usernames)
    _colors[username] = color or '#808080'
    state.usernames.append(username)
    state.passwords.append(hashed_password)
    state.user_colors.append(color)


def rename_user(old_name, new_name):
    if old_name not in state.usernames or new_name in state.usernames:
        return False
    state.usernames[state.usernames.index(old_name)] = new_name
    _rebuild_maps()
    _write_all()
    return True


def change_password(username, hashed_password):
    if username not in state.usernames:
        return False
    state.passwords[state.usernames.index(username)] = hashed_password
    _write_all()
    return True


def delete_user(username):
    if username not in state.usernames:
        return False
    idx = state.usernames.index(username)
    del state.usernames[idx]
    if idx < len(state.passwords):
        del state.passwords[idx]
    if idx < len(state.user_colors):
        del state.user_colors[idx]
    _rebuild_maps()
    _write_all()
    return True

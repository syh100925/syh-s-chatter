"""config.json 读写与默认设置。"""
import json
import os

from . import state


def config_path():
    return os.path.join(state.DATA_DIR, 'config.json')


def load_config():
    path = config_path()
    if not os.path.exists(path):
        return {}
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_config(cfg):
    with open(config_path(), 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def default_settings():
    return {
        'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': '',
        'server_ip': '', 'port': 5000, 'admins': [], 'base_path': '',
        'site_title': "syh's chatter", 'poll_interval': 1000, 'mute_default_seconds': 60,
        'permission_groups': {
            'admin': ['*'],
            'moderator': ['message.send', 'message.recall.any', 'chat.delete',
                          'moderation.mute', 'moderation.unmute'],
            'user': ['message.send'],
        },
        'user_groups': {}, 'default_group': 'user',
        'plugin_states': {}, 'custom_tool_links': [],
    }


def normalize_base_path(value):
    value = (value or '').strip().rstrip('/')
    return ('/' + value) if value and not value.startswith('/') else value


def apply_settings(cfg):
    state.settings = cfg
    state.server_ip = cfg.get('server_ip', '')
    state.base_path = normalize_base_path(cfg.get('base_path'))
    state.admins = list(cfg.get('admins') or [])
    return cfg


def load_settings():
    cfg = default_settings()
    cfg.update(load_config())
    return apply_settings(cfg)


_init_cache = (None, None, None, False)


def _stat_sig(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def is_initialized():
    global _init_cache
    c_sig = _stat_sig(config_path())
    u_path = os.path.join(state.DATA_DIR, 'usernames.list')
    u_sig = _stat_sig(u_path)
    if _init_cache[:3] == (state.DATA_DIR, c_sig, u_sig):
        return _init_cache[3]
    ok = False
    if c_sig is not None and u_sig is not None and u_sig[1] > 0:
        with open(u_path, 'r', encoding='utf-8') as f:
            ok = bool(f.read().strip())
    _init_cache = (state.DATA_DIR, c_sig, u_sig, ok)
    return ok

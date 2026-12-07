"""会话、CSPRNG token 认证、缓存与在线状态。"""
from functools import wraps
import os
import secrets
import time

from flask import jsonify, request

from . import state

_cache_key = None       # (data_dir, u_mtime, p_mtime)
_sessions = {}          # user -> token
_token_to_user = {}     # token -> user


def _session_paths():
    return (os.path.join(state.DATA_DIR, 'login_users.txt'),
            os.path.join(state.DATA_DIR, 'login_passes.txt'))


def _stat_mtime(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _sync_cache():
    global _cache_key
    up, pp = _session_paths()
    key = (state.DATA_DIR, _stat_mtime(up), _stat_mtime(pp))
    if key == _cache_key:
        return
    _sessions.clear()
    _token_to_user.clear()
    try:
        with open(up, 'r', encoding='utf-8') as f:
            us = f.read().splitlines()
        with open(pp, 'r', encoding='utf-8') as f:
            ts = f.read().splitlines()
        for u, t in zip(us, ts):
            if u and t:
                _sessions[u] = t
                _token_to_user[t] = u
    except FileNotFoundError:
        pass
    _cache_key = key


def load_sessions():
    _sync_cache()
    return dict(_sessions)


def save_sessions(sessions):
    global _cache_key
    up, pp = _session_paths()
    clean = {str(u): str(t) for u, t in sessions.items() if u and t}
    with open(up, 'w', encoding='utf-8') as f:
        f.write('\n'.join(clean.keys()))
    with open(pp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(clean.values()))
    _sessions.clear()
    _sessions.update(clean)
    _token_to_user.clear()
    for u, t in clean.items():
        _token_to_user[t] = u
    _cache_key = (state.DATA_DIR, _stat_mtime(up), _stat_mtime(pp))


def authenticate_token(token, username=None):
    token = '' if token is None else str(token)
    if not token:
        return None
    _sync_cache()
    owner = _token_to_user.get(token)
    if owner is None or (username is not None and owner != username):
        return None
    return owner


def request_payload():
    p = request.get_json(silent=True)
    return p if isinstance(p, dict) else request.form


def request_token():
    p = request_payload()
    return request.args.get('update') or p.get('update') or request.headers.get('X-Chat-Token')


def authenticate_request():
    return authenticate_token(request_token())


def json_error(message, status=400, **extra):
    body = {'ok': False, 'error': message}
    body.update(extra)
    return jsonify(body), status


def require_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        u = authenticate_request()
        if not u:
            return json_error('认证数据错误', 401)
        return fn(u, *args, **kwargs)
    return wrapper


def touch_presence(username):
    now = time.time()
    state.loginings[:] = [e for e in state.loginings if now - e['time'] <= 10]
    for e in state.loginings:
        if e['username'] == username:
            e['time'] = now
            return
    state.loginings.append({'username': username, 'time': now})


def save_login(username):
    sessions = load_sessions()
    used = set(sessions.values())
    token = str(secrets.randbelow(9 * 10**15) + 10**15)
    while token in used:
        token = str(secrets.randbelow(9 * 10**15) + 10**15)
    sessions[username] = token
    save_sessions(sessions)
    touch_presence(username)
    return token


def remove_login(username):
    sessions = load_sessions()
    sessions.pop(username, None)
    save_sessions(sessions)

"""管理面板 JSON API（全部接口需登录且具备对应 admin.* 权限）。"""
import json, os, secrets, string
from flask import jsonify, request
from werkzeug.security import generate_password_hash
from .. import attachments, auth, config, groups, messages, permissions, plugin_manager, state, traffic, users
from ..state import logger
from . import make_blueprint

bp = make_blueprint('admin_api')
_ALPHABET = string.ascii_uppercase + string.digits
_UPLOAD_BATCH_LIMIT, _UPLOAD_MAX_SIZE, _TOOL_LINK_LIMIT = 20, 200 * 1024 * 1024, 50
_SETTINGS_KEYS = ('site_title', 'server_ip', 'port', 'poll_interval', 'mute_default_seconds', 'base_path', 'admins')


def _initial_admin(): return str(config.load_config().get('initial_admin') or '')
def _save_and_reload(cfg): config.save_config(cfg); config.load_settings()


def format_bytes(n):
    v = float(n)
    for u in ('B', 'KB', 'MB', 'GB', 'TB'):
        if v < 1024 or u == 'TB': return ('%d %s' % (v, u)) if u == 'B' else ('%.1f %s' % (v, u))
        v /= 1024


@bp.route('/admin/api/users', methods=['GET'])
@permissions.require_perm('admin.users')
def api_users(actor):
    ug, dg = state.settings.get('user_groups') or {}, state.settings.get('default_group', 'user')
    return jsonify({'ok': True, 'actor': actor, 'initial_admin': _initial_admin(),
                    'users': [{'username': n, 'color': users.get_user_color(n), 'group': ug.get(n, dg),
                               'is_admin': permissions.is_admin(n)} for n in state.usernames]})


@bp.route('/admin/api/users/rename', methods=['POST'])
@permissions.require_perm('admin.users')
def api_user_rename(actor):
    p = auth.request_payload()
    old, new = (p.get('username') or '').strip(), (p.get('new_name') or '').strip()
    if not old or not new: return auth.json_error('参数不完整', 400)
    if old == actor: return auth.json_error('不能修改自己的用户名', 400)
    if new == 'system': return auth.json_error('该用户名被系统保留', 400)
    if not users.rename_user(old, new): return auth.json_error('用户不存在或新用户名已存在', 400)
    cfg, dirty = config.load_config(), False
    ug = dict(state.settings.get('user_groups') or {})
    if old in ug: ug[new] = ug.pop(old); cfg['user_groups'], dirty = ug, True
    admins = list(cfg.get('admins') or state.admins)
    if old in admins: cfg['admins'], dirty = [new if a == old else a for a in admins], True
    if cfg.get('initial_admin') == old: cfg['initial_admin'], dirty = new, True
    if dirty: _save_and_reload(cfg)
    sessions = auth.load_sessions()
    if old in sessions: sessions[new] = sessions.pop(old); auth.save_sessions(sessions)
    groups.on_user_renamed(old, new)
    return jsonify({'ok': True})


@bp.route('/admin/api/users/password', methods=['POST'])
@permissions.require_perm('admin.users')
def api_user_password(actor):
    p = auth.request_payload(); u, pw = (p.get('username') or '').strip(), p.get('new_password') or ''
    if not u or not pw: return auth.json_error('参数不完整', 400)
    return jsonify({'ok': True}) if users.change_password(u, generate_password_hash(pw)) else auth.json_error('用户不存在', 404)


@bp.route('/admin/api/users/color', methods=['POST'])
@permissions.require_perm('admin.users')
def api_user_color(actor):
    p = auth.request_payload(); u, col = (p.get('username') or '').strip(), (p.get('color') or '').strip()
    if not u or not col: return auth.json_error('参数不完整', 400)
    return jsonify({'ok': True}) if users.set_user_color(u, col) else auth.json_error('用户不存在', 404)


@bp.route('/admin/api/users/delete', methods=['POST'])
@permissions.require_perm('admin.users')
def api_user_delete(actor):
    u = (auth.request_payload().get('username') or '').strip()
    if not u: return auth.json_error('参数不完整', 400)
    if u == actor: return auth.json_error('不能删除自己', 400)
    if u in state.admins: return auth.json_error('管理员用户不能被删除，请先从管理员列表移除', 400)
    if not users.delete_user(u): return auth.json_error('用户不存在', 404)
    s = auth.load_sessions(); s.pop(u, None); auth.save_sessions(s)
    state.mutes.delete_many({'username': u}); messages.set_mute_cache(u, None); groups.on_user_deleted(u)
    ug = dict(state.settings.get('user_groups') or {})
    if u in ug:
        ug.pop(u, None); cfg = config.load_config(); cfg['user_groups'] = ug; _save_and_reload(cfg)
    logger.info('管理员 %s 删除了用户 %s', actor, u)
    return jsonify({'ok': True})


@bp.route('/admin/api/users/group', methods=['POST'])
@permissions.require_perm('admin.groups')
def api_user_group(actor):
    p = auth.request_payload(); u, grp = (p.get('username') or '').strip(), (p.get('group') or '').strip()
    if u not in state.usernames: return auth.json_error('用户不存在', 404)
    if grp and grp not in permissions.all_groups(): return auth.json_error('权限组不存在', 404)
    target = grp or state.settings.get('default_group', 'user')
    if u == _initial_admin() and not permissions.group_grants(target, 'admin.panel'): return auth.json_error('初始管理员不可被移出管理员组', 400)
    if u == actor and permissions.is_admin(actor) and not permissions.group_grants(target, 'admin.panel'): return auth.json_error('不能移除自己的管理员权限', 400)
    cfg, ug = config.load_config(), dict(state.settings.get('user_groups') or {})
    if grp and grp != state.settings.get('default_group'): ug[u] = grp
    else: ug.pop(u, None)
    cfg['user_groups'] = ug; _save_and_reload(cfg)
    return jsonify({'ok': True})


@bp.route('/admin/api/invites', methods=['POST'])
@permissions.require_perm('admin.users')
def api_invites(actor):
    cnt = messages._clamp_int(auth.request_payload().get('count'), 1, 1, 50)
    existing, gen = set(state.read_lines('invite_code.txt')), []
    for _ in range(cnt):
        c = ''.join(secrets.choice(_ALPHABET) for _ in range(8)); existing.add(c); gen.append(c)
    open(os.path.join(state.DATA_DIR, 'invite_code.txt'), 'w', encoding='utf-8').write('\n'.join(sorted(existing)) + '\n')
    return jsonify({'ok': True, 'codes': gen})


@bp.route('/admin/api/groups', methods=['GET'])
@permissions.require_perm('admin.groups')
def api_groups(actor):
    return jsonify({'ok': True, 'groups': permissions.all_groups(), 'points': permissions.all_permission_points(),
                    'default_group': state.settings.get('default_group', 'user')})


@bp.route('/admin/api/groups/save', methods=['POST'])
@permissions.require_perm('admin.groups')
def api_groups_save(actor):
    raw = auth.request_payload().get('groups')
    if not isinstance(raw, dict): return auth.json_error('参数错误', 400)
    cleaned = {str(k).strip(): [str(p).strip() for p in ([v] if isinstance(v, str) else (v or [])) if str(p).strip()]
               for k, v in raw.items() if str(k).strip()}
    if 'admin' not in cleaned or '*' not in cleaned['admin']: cleaned['admin'] = ['*']
    cfg = config.load_config(); cfg['permission_groups'] = cleaned; _save_and_reload(cfg)
    return jsonify({'ok': True})


@bp.route('/admin/api/groups/default', methods=['POST'])
@permissions.require_perm('admin.groups')
def api_groups_default(actor):
    grp = (auth.request_payload().get('group') or '').strip()
    if grp and grp not in permissions.all_groups(): return auth.json_error('权限组不存在', 404)
    cfg = config.load_config(); cfg['default_group'] = grp or 'user'; _save_and_reload(cfg)
    return jsonify({'ok': True})


@bp.route('/admin/api/plugins', methods=['GET'])
@permissions.require_perm('admin.plugins')
def api_plugins(actor): return jsonify({'ok': True, 'plugins': plugin_manager.list_plugins()})


@bp.route('/admin/api/plugins/<name>/toggle', methods=['POST'])
@permissions.require_perm('admin.plugins')
def api_plugin_toggle(actor, name):
    en = bool(auth.request_payload().get('enabled'))
    plugin_manager.set_enabled(name, en)
    return jsonify({'ok': True, 'enabled': en, 'loaded': plugin_manager.is_loaded(name)})


@bp.route('/admin/api/plugins/<name>/reload', methods=['POST'])
@permissions.require_perm('admin.plugins')
def api_plugin_reload(actor, name):
    ok, msg = plugin_manager.reload_plugin(name)
    return auth.json_error(msg or '重载失败', 400) if not ok else jsonify({'ok': True, 'loaded': plugin_manager.is_loaded(name)})


@bp.route('/admin/api/plugins/reload', methods=['POST'])
@permissions.require_perm('admin.plugins')
def api_plugins_reload(actor): plugin_manager.reload_plugins(state.app); return jsonify({'ok': True})


@bp.route('/admin/api/plugins/<name>/config', methods=['GET', 'POST'])
@permissions.require_perm('admin.plugins')
def api_plugin_config(actor, name):
    ctx = plugin_manager._by_name.get(name)
    if ctx is None: return auth.json_error('插件未加载', 404)
    if request.method == 'GET': return jsonify({'ok': True, 'config': ctx.get_config()})
    data = auth.request_payload().get('config')
    if not isinstance(data, dict): return auth.json_error('配置必须是 JSON 对象', 400)
    json.dump(data, open(ctx.config_path(), 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
    return jsonify({'ok': True, 'config': data})


@bp.route('/admin/api/traffic', methods=['GET'])
@permissions.require_perm('admin.traffic')
def api_traffic(actor): return jsonify({'ok': True, 'traffic': traffic.summary()})


@bp.route('/admin/api/rooms', methods=['GET'])
@permissions.require_perm('admin.panel')
def api_admin_rooms(actor):
    items = groups.list_all_rooms_admin(actor)
    return jsonify({'ok': True, 'rooms': items, 'group_count': sum(1 for r in items if r['type'] == 'group'),
                    'dm_count': sum(1 for r in items if r['type'] == 'dm')})


@bp.route('/admin/api/rooms/<room_id>/dissolve', methods=['POST'])
@permissions.require_perm('admin.panel')
def api_admin_room_dissolve(actor, room_id):
    ok, err, st = groups.dissolve_group(room_id, actor)
    return auth.json_error(err or '解散失败', st) if not ok else jsonify({'ok': True, 'room_id': room_id})


@bp.route('/admin/api/database/stats', methods=['GET'])
@permissions.require_perm('admin.database')
def api_database_stats(actor):
    try: mcount = state.database.count_documents({})
    except Exception as exc: return auth.json_error('数据库不可用: %s' % exc, 500)
    try: cols = state.db.list_collection_names()
    except Exception: cols = [state.database.name or 'chatter']
    try: db_stats = state.db.command('dbstats')
    except Exception: db_stats = {}
    gc = state.groups.count_documents({'type': 'group'}) if state.groups is not None else 0
    dc = state.groups.count_documents({'type': 'dm'}) if state.groups is not None else 0
    return jsonify({'ok': True, 'stats': {'message_count': mcount, 'group_count': gc, 'dm_count': dc, 'collections': cols, 'db_stats': db_stats}})


@bp.route('/admin/api/database/messages', methods=['GET'])
@permissions.require_perm('admin.database')
def api_database_messages(actor):
    u, lim = request.args.get('user') or '', messages._clamp_int(request.args.get('limit'), 20, 1, 200)
    docs = list(state.database.find({'user': u} if u else {}).sort('_id', -1).limit(lim)); docs.reverse()
    rcache, out = {groups.PUBLIC_ROOM_ID: groups.PUBLIC_ROOM_NAME}, []
    for i, d in enumerate(docs):
        item = messages.serialize_message(d, i); rid = item['room_id']
        if rid not in rcache:
            rdoc = groups.get_room(rid)
            rcache[rid] = (('私信: ' if rdoc.get('type') == 'dm' else '群: ') + groups.room_display_name(rdoc, None)) if rdoc else rid
        item['room_name'] = rcache[rid]; out.append(item)
    return jsonify({'ok': True, 'messages': out})


@bp.route('/admin/api/database/delete-user', methods=['POST'])
@permissions.require_perm('admin.database')
def api_database_delete_user(actor):
    u = (auth.request_payload().get('username') or '').strip()
    if not u: return auth.json_error('参数不完整', 400)
    res = state.database.delete_many({'user': u})
    messages.add_system_message('管理员清除了用户 %s 的全部消息' % u)
    return jsonify({'ok': True, 'deleted': res.deleted_count})


@bp.route('/admin/api/database/clear', methods=['POST'])
@permissions.require_perm('admin.database')
def api_database_clear(actor):
    state.database.delete_many({}); messages.add_system_message('管理员清除了聊天记录')
    return jsonify({'ok': True})


@bp.route('/admin/api/uploads', methods=['GET'])
@permissions.require_perm('admin.uploads')
def api_uploads_list(actor):
    kw = (request.args.get('q') or '').strip().lower()
    lim, off = messages._clamp_int(request.args.get('limit'), 50, 1, 500), messages._clamp_int(request.args.get('offset'), 0, 0, 10**9)
    root, items, total_cnt, total_sz = os.path.abspath(attachments.upload_dir()), [], 0, 0
    if os.path.isdir(root):
        for e in os.scandir(root):
            try:
                if not e.is_file(): continue
                st = e.stat()
            except OSError: continue
            total_cnt += 1; total_sz += st.st_size
            if not kw or kw in e.name.lower(): items.append({'name': e.name, 'size': st.st_size, 'mtime': int(st.st_mtime)})
    items.sort(key=lambda x: x['mtime'], reverse=True)
    page = items[off:off + lim]
    return jsonify({'ok': True, 'files': page, 'total': total_cnt, 'filtered_total': len(items),
                    'total_size': total_sz, 'has_more': off + len(page) < len(items), 'next_offset': off + len(page)})


@bp.route('/admin/api/uploads/batch', methods=['POST'])
@permissions.require_perm('admin.uploads')
def api_uploads_batch(actor):
    files = request.files.getlist('files')
    if not files: return auth.json_error('没有选择文件', 400)
    if len(files) > _UPLOAD_BATCH_LIMIT: return auth.json_error('单次最多上传 %d 个文件' % _UPLOAD_BATCH_LIMIT, 400)
    os.makedirs(attachments.upload_dir(), exist_ok=True); saved, failed = [], []
    for up in files:
        orig = (up.filename or '').strip() if up is not None else ''
        try:
            if not orig: raise ValueError('空文件')
            udir, sname = attachments.safe_upload_path(orig)
            if not udir: raise ValueError('文件名无效')
            fname = attachments.unique_upload_name(udir, sname); fpath = os.path.join(udir, fname)
            up.save(fpath); sz = os.path.getsize(fpath)
            if sz > _UPLOAD_MAX_SIZE: os.remove(fpath); raise ValueError('文件超过大小限制（%s）' % format_bytes(_UPLOAD_MAX_SIZE))
            saved.append({'name': fname, 'size': sz})
        except Exception as exc: failed.append({'name': orig, 'error': str(exc)})
    return jsonify({'ok': True, 'saved': saved, 'failed': failed})


@bp.route('/admin/api/uploads/delete', methods=['POST'])
@permissions.require_perm('admin.uploads')
def api_uploads_delete(actor):
    name = str(auth.request_payload().get('name') or '').strip()
    if not name or os.path.basename(name) != name or name in {'.', '..'} or '/' in name or '\\' in name:
        return auth.json_error('非法路径', 400)
    root = os.path.abspath(attachments.upload_dir()); target = os.path.abspath(os.path.join(root, name))
    if os.path.dirname(target) != root: return auth.json_error('非法路径', 400)
    if not os.path.isfile(target): return auth.json_error('文件不存在', 404)
    os.remove(target); return jsonify({'ok': True})


def _clean_tool_links(value):
    if not isinstance(value, list): return None
    out = []
    for item in value:
        if not isinstance(item, dict) or len(out) >= _TOOL_LINK_LIMIT: continue
        title, url = str(item.get('title') or '').strip(), str(item.get('url') or '').strip()
        if not title or not url: continue
        entry = {'title': title[:100], 'url': url[:500], 'enabled': bool(item.get('enabled', True))}
        icon = str(item.get('icon') or '').strip()[:32]
        if icon: entry['icon'] = icon
        if item.get('plugin') and item.get('key'):
            entry['plugin'], entry['key'] = str(item['plugin']).strip()[:64], str(item['key']).strip()[:200]
        out.append(entry)
    return out


@bp.route('/admin/api/tool-links', methods=['GET'])
@permissions.require_perm('admin.tools')
def api_tool_links(actor): return jsonify({'ok': True, 'links': plugin_manager.tool_links()})


@bp.route('/admin/api/tool-links', methods=['POST'])
@permissions.require_perm('admin.tools')
def api_tool_links_save(actor):
    p = auth.request_payload(); cleaned = _clean_tool_links(p.get('links'))
    if cleaned is None: return auth.json_error('links 必须是数组', 400)
    cfg = config.load_config(); cfg['custom_tool_links'] = cleaned
    present = {e['key'] for e in cleaned if e.get('key')}
    sub_rm = {str(k)[:200] for k in p.get('removed') if str(k).strip()} if isinstance(p.get('removed'), list) else set()
    cfg['removed_plugin_links'] = sorted((set(cfg.get('removed_plugin_links') or []) | sub_rm) - present)
    _save_and_reload(cfg)
    return jsonify({'ok': True, 'links': plugin_manager.tool_links()})


@bp.route('/admin/api/settings', methods=['GET'])
@permissions.require_perm('admin.settings')
def api_settings(actor):
    vis = {k: state.settings.get(k) for k in _SETTINGS_KEYS}; vis['base_path'] = state.base_path
    return jsonify({'ok': True, 'settings': vis})


@bp.route('/admin/api/settings', methods=['POST'])
@permissions.require_perm('admin.settings')
def api_settings_save(actor):
    changes = auth.request_payload().get('settings')
    if not isinstance(changes, dict): return auth.json_error('参数错误', 400)
    cfg = config.load_config()
    for k in _SETTINGS_KEYS:
        if k not in changes: continue
        v = changes[k]
        if k == 'admins':
            if not isinstance(v, list): continue
            v = [str(x).strip() for x in v if str(x).strip()]
            init_adm = str(cfg.get('initial_admin') or '')
            if (actor in state.admins and actor not in v) or (init_adm and init_adm not in v) or not any(permissions.is_admin(u) for u in v):
                continue
        elif k == 'base_path': v = config.normalize_base_path(v)
        elif k in ('port', 'poll_interval', 'mute_default_seconds'):
            try: v = int(v)
            except (TypeError, ValueError): continue
        else: v = str(v or '')
        cfg[k] = v
    _save_and_reload(cfg)
    return jsonify({'ok': True, 'settings': {k: state.settings.get(k) for k in _SETTINGS_KEYS}})

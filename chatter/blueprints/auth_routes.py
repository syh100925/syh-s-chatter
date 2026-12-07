"""认证与页面路由：登录、登出、注册、错误页、聊天室主页。"""
import os

from flask import jsonify, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .. import auth, messages, permissions, plugin_manager, state, users
from ..state import logger
from . import make_blueprint

bp = make_blueprint('auth')


def _verify_credentials(username, password):
    if not username or username not in state.usernames:
        return False
    try:
        return check_password_hash(state.passwords[state.usernames.index(username)], password)
    except (IndexError, ValueError, TypeError):
        return False


@bp.route('/')
def normal():
    return render_template('login.html', registered=request.args.get('registered'))


@bp.route('/logout')
def logout():
    u = auth.authenticate_token(auth.request_token())
    if u:
        auth.remove_login(u)
        plugin_manager.emit('logout', username=u)
    return redirect(url_for('auth.normal'))


@bp.route('/error')
def error():
    return render_template('login_error.html')


@bp.route('/login', methods=['POST'])
def login_api():
    users.reload_users()
    p = request.get_json(silent=True) or {}
    u = (p.get('username') or '').strip()
    if not _verify_credentials(u, p.get('password') or ''):
        return auth.json_error('用户名或密码错误', 401)
    return jsonify({'ok': True, 'update': auth.save_login(u)})


@bp.route('/chatts', methods=['GET', 'POST'])
def chat():
    users.reload_users()
    token = request.args.get('update')
    u = auth.authenticate_token(token) if token else None
    if u and u in state.usernames:
        e_update = token
    else:
        u = (request.form.get('username') or '').strip()
        if not _verify_credentials(u, request.form.get('password') or ''):
            return redirect(url_for('auth.error'))
        e_update = auth.save_login(u)
    logger.info('用户：%s 登入聊天室', u)
    plugin_manager.emit('login', username=u)
    return render_template(
        'chat.html', text=str(request.args.get('text') or ''), username=u, update=e_update,
        self_ip=state.server_ip,
        jump_ip='http://' + state.server_ip + state.base_path + '/chatts?update=' + str(e_update),
        is_admin=permissions.is_admin(u), permissions=permissions.expanded_permissions(u),
        mute_until=messages.mute_state(u)['muted_until'],
    )


@bp.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'GET':
        return render_template('register.html')
    u = request.form.get('username', '').strip()
    pw = request.form.get('password', '').strip()
    code = request.form.get('invite_code', '').strip()
    color = request.form.get('color', '#808080').strip()
    err = lambda msg: render_template('register.html', error=msg, username=u, color=color, invite_code=code)
    if not u or not pw or not code:
        return err('所有字段都必须填写')
    if u in state.read_lines('usernames.list'):
        return err('用户名已存在，请选择其他名称')
    if u == 'system':
        return err('该用户名被系统保留，请选择其他名称')
    codes = state.read_lines('invite_code.txt')
    if code not in codes:
        return err('无效的邀请码')
    codes.remove(code)
    with open(os.path.join(state.DATA_DIR, 'invite_code.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(codes) + ('\n' if codes else ''))
    users.append_user(u, generate_password_hash(pw), color)
    users.reload_users()
    logger.info('新用户注册：%s，颜色：%s', u, color)
    plugin_manager.emit('register', username=u)
    return redirect(url_for('auth.normal', registered='true'))

"""初始化路由：/init、/init/ping 与 /init/status。"""
import os
import secrets
import string

from flask import jsonify, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from .. import config, database, messages, state, users
from ..state import logger
from . import make_blueprint

bp = make_blueprint('init')
_ALPHABET = string.ascii_uppercase + string.digits


@bp.route('/init', methods=['GET', 'POST'])
def init_page():
    if config.is_initialized():
        return redirect(url_for('auth.normal'))
    if request.method == 'GET':
        cfg = config.load_config()
        return render_template('init.html', db_ip=cfg.get('db_ip', '127.0.0.1'),
                               db_port=cfg.get('db_port', '27017'), db_user=cfg.get('db_user', ''),
                               db_pass=cfg.get('db_pass', ''), server_ip=cfg.get('server_ip', ''),
                               base_path_value=state.base_path, port=cfg.get('port', 5000),
                               admin_user='admin', error=None)
    f = request.form
    db_ip, db_port = f.get('db_ip', '').strip(), f.get('db_port', '').strip()
    db_user, db_pass = f.get('db_user', '').strip(), f.get('db_pass', '').strip()
    new_server_ip = f.get('server_ip', '').strip()
    new_bp = config.normalize_base_path(f.get('base_path'))
    raw_port = f.get('port', '5000').strip()
    admin_u, admin_p, admin_pc = f.get('admin_user', '').strip(), f.get('admin_pass', '').strip(), f.get('admin_pass_confirm', '').strip()
    raw_cnt = f.get('invite_count', '5').strip()

    re_render = lambda msg: render_template(
        'init.html', error=msg, db_ip=db_ip, db_port=db_port, db_user=db_user, db_pass=db_pass,
        server_ip=new_server_ip, base_path_value=new_bp, port=raw_port, admin_user=admin_u, invite_count=raw_cnt)
    if not db_ip or not db_port or not admin_u or not admin_p:
        return re_render('所有必填字段不能为空')
    if admin_p != admin_pc:
        return re_render('管理员密码不一致')
    try:
        new_port = int(raw_port)
        if not 1 <= new_port <= 65535:
            return re_render('端口必须在 1-65535 之间')
    except ValueError:
        return re_render('端口必须是数字')
    try:
        invite_cnt = max(1, int(raw_cnt))
    except ValueError:
        invite_cnt = 5

    old_bp, old_port = state.base_path, state.settings.get('port', 5000)
    if admin_u in state.read_lines('usernames.list'):
        return re_render('管理员用户名已存在，请更换')

    cfg = config.load_config()
    ug = dict(cfg.get('user_groups') or {})
    ug[admin_u] = 'admin'
    cfg.update(db_ip=db_ip, db_port=db_port, db_user=db_user, db_pass=db_pass,
               server_ip=new_server_ip, base_path=new_bp, port=new_port,
               admins=[admin_u], initial_admin=admin_u, user_groups=ug)
    config.save_config(cfg)
    config.load_settings()

    users.append_user(admin_u, generate_password_hash(admin_p), '#ffffff')
    codes = set(state.read_lines('invite_code.txt'))
    for _ in range(invite_cnt):
        codes.add(''.join(secrets.choice(_ALPHABET) for _ in range(8)))
    with open(os.path.join(state.DATA_DIR, 'invite_code.txt'), 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(sorted(codes)) + '\n')

    database.init_database(config.load_settings())
    messages.add_system_message('系统初始化完成，管理员 %s 已创建' % admin_u)
    logger.info('系统初始化完成，管理员：%s', admin_u)
    return render_template('init_complete.html', admin_user=admin_u,
                           invite_codes=state.read_lines('invite_code.txt'), db_ip=db_ip,
                           server_ip=new_server_ip, live_base_path=old_bp, saved_base_path=new_bp,
                           saved_port=new_port, restart_required=(new_bp != old_bp or new_port != old_port))


@bp.route('/init/ping', methods=['POST'])
def init_ping():
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': '缺少请求数据'}), 400
    if not data.get('db_ip', '').strip() or not data.get('db_port', '').strip():
        return jsonify({'success': False, 'message': '数据库IP和端口不能为空'}), 400
    try:
        from pymongo import MongoClient
        MongoClient(database.make_uri(data), serverSelectionTimeoutMS=500).admin.command('ping')
        return jsonify({'success': True, 'message': '连接成功'})
    except Exception as e:
        return jsonify({'success': False, 'message': '连接失败: %s' % e})


@bp.route('/init/status', methods=['GET'])
def init_status():
    return jsonify({'initialized': config.is_initialized()})

"""syh's chatter —— 可嵌入的 Flask 聊天室应用。"""
import os

from flask import Flask, redirect, request

from . import config, database, plugin_manager, state, traffic, users
from .blueprints import (TEMPLATE_DIR, bp_admin_api, bp_admin_page, bp_auth,
                         bp_chat, bp_init, make_static_blueprint)

def register_into(app, settings=None, data_dir=None, base_path=None):
    state.app = app
    if data_dir:
        state.DATA_DIR = data_dir
    state.setup_logger()

    cfg = config.load_settings() if settings is None else config.apply_settings(dict(settings))
    if base_path is not None:
        cfg['base_path'] = base_path
        config.apply_settings(cfg)

    for fn in ('login_users.txt', 'login_passes.txt'):
        open(os.path.join(state.DATA_DIR, fn), 'a', encoding='utf-8').close()

    database.init_database()
    users.reload_users()
    app.config['MAX_CONTENT_LENGTH'] = 64 * 1024 * 1024

    for bp in (make_static_blueprint(), bp_init, bp_auth, bp_chat, bp_admin_page, bp_admin_api):
        app.register_blueprint(bp, url_prefix=state.base_path)

    core_bps = {'auth', 'chat', 'init', 'admin_page', 'admin_api'}
    cursor_style = "<style>*{cursor:url('%s/static/cur-default.png'),auto;}</style>" % state.base_path

    @app.after_request
    def apply_chatroom_cursor(resp):
        if resp.mimetype == 'text/html' and request.blueprint in core_bps:
            html = resp.get_data(as_text=True)
            if '<head>' in html:
                resp.set_data(html.replace('<head>', '<head>' + cursor_style, 1))
            elif '</body>' in html:
                resp.set_data(html.replace('</body>', cursor_style + '</body>', 1))
        return resp

    @app.before_request
    def check_initialized():
        bp = state.base_path
        p = request.path
        if p.startswith(bp + '/static') or p in (bp + '/init', bp + '/init/ping', bp + '/init/status', '/favicon.ico'):
            return
        if not config.is_initialized():
            return redirect(bp + '/init')

    @app.before_request
    def record_traffic():
        traffic.record()

    @app.context_processor
    def inject_globals():
        inj = plugin_manager.head_injections()
        links = [{'title': str(l.get('title') or '').strip(), 'url': str(l.get('url') or '').strip(),
                  'icon': str(l.get('icon') or '').strip() or None}
                 for l in plugin_manager.tool_links()
                 if l.get('enabled', True) and str(l.get('title') or '').strip() and str(l.get('url') or '').strip()]
        return {
            'base_path': state.base_path,
            'site_title': state.settings.get('site_title', "syh's chatter"),
            'plugin_css': '\n'.join(inj['css']),
            'plugin_js': '\n'.join(inj['js']),
            'tool_links': links,
            'poll_interval': int(state.settings.get('poll_interval', 1000)),
        }

    plugin_manager.init(app)
    return app


def create_app(settings=None, data_dir=None, base_path=None):
    app = Flask(__name__, template_folder=TEMPLATE_DIR, static_folder=None)
    register_into(app, settings=settings, data_dir=data_dir, base_path=base_path)
    if state.base_path:
        @app.route('/')
        def root_redirect():
            return redirect(state.base_path + '/')

        @app.route(state.base_path)
        def base_path_redirect():
            return redirect(state.base_path + '/')
    return app

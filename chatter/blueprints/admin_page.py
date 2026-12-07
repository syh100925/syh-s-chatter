"""管理面板页面：独立页 /admin 与聊天室弹窗内容片段 /admin/content。"""
from flask import redirect, render_template, request

from .. import auth, permissions, state
from . import make_blueprint

bp = make_blueprint('admin_page')


@bp.route('/admin')
def admin_page():
    u = auth.authenticate_request()
    if not u or not permissions.has_permission(u, 'admin.panel'):
        return redirect(state.base_path + '/')
    return render_template('admin.html', username=u, update=request.args.get('update') or '',
                           is_admin=permissions.is_admin(u), permissions=permissions.expanded_permissions(u))


@bp.route('/admin/content')
@auth.require_auth
def admin_content(username):
    return render_template('admin_content.html', update=request.args.get('update') or '').strip()

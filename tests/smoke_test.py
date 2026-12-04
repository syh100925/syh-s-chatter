"""冒烟测试：初始化 → 注册 → 登录 → 发消息 → 命令 → 撤回 → 禁言 → 权限组。

用法：python -m tests.smoke_test  （无需真实 MongoDB，使用 mongomock 回退）
"""
import json
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chatter import create_app, state  # noqa: E402


def extract_token(html):
    match = re.search(r'update: "(\d+)"', html)
    if not match:
        raise AssertionError('未在 chat.html 中找到 update token')
    return match.group(1)


def main():
    tmp = tempfile.mkdtemp(prefix='chatter_test_')
    try:
        app = create_app(data_dir=tmp)
        client = app.test_client()

        # 1. 未初始化 → 重定向到 /init
        r = client.get('/')
        assert r.status_code == 302 and r.headers['Location'].endswith('/init'), '未初始化应跳转 /init'

        # 2. 初始化
        r = client.post('/init', data={
            'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': '',
            'server_ip': '127.0.0.1:5000',
            'admin_user': 'admin', 'admin_pass': 'admin123', 'admin_pass_confirm': 'admin123',
            'invite_count': '2',
        })
        assert r.status_code == 200, '初始化应成功'
        codes = state.read_lines('invite_code.txt')
        assert len(codes) == 2, '应生成 2 个邀请码'

        # 3. 初始化后根路径 → 登录页
        r = client.get('/')
        assert r.status_code == 200 and b'login' in r.data.lower(), '应返回登录页'
        assert b"cursor:url('/static/cur-default.png')" in r.data, \
            '聊天室页面应注入自定义鼠标指针'
        # 登录页应内嵌 fetch 登录 + Retry 重试入口（不再依赖跳 /error）
        assert b'id="brandWords"' in r.data, '登录页应保留品牌词'
        assert b'id="retryBtn"' in r.data, '登录页应提供 Retry 按钮'
        assert b'LOCKED' not in r.data, '登录页不应再有 LOCKED 大字'
        assert b'error-animation-text' not in r.data, '登录页不应再有 LOCKED 故障动画样式'
        assert b'/login' in r.data, '登录页脚本应指向 /login 接口'

        # 4. 注册新用户
        r = client.post('/register', data={
            'username': 'alice', 'password': 'alice123', 'invite_code': codes[0],
            'color': '#ff0000',
        })
        assert r.status_code == 302, '注册应成功'
        assert 'alice' in state.usernames

        # 5. 管理员登录
        r = client.post('/chatts', data={'username': 'admin', 'password': 'admin123'})
        assert r.status_code == 200, '管理员登录失败'
        admin_token = extract_token(r.data.decode('utf-8'))

        # 5b. /login JSON 接口（登录页 fetch 无刷新换档用）
        r = client.post('/login', json={'username': 'admin', 'password': 'wrong-pass'})
        assert r.status_code == 401, '错误密码应返回 401 而非跳转'
        body = r.get_json()
        assert body['ok'] is False and body['error'], '错误密码应返回 JSON 错误体'

        r = client.post('/login', json={'username': 'no-such-user', 'password': 'x'})
        assert r.status_code == 401 and r.get_json()['ok'] is False, '未知用户应返回 401'

        r = client.post('/login', json={'username': 'admin', 'password': 'admin123'})
        assert r.status_code == 200 and r.get_json()['ok'], '正确密码应登录成功'
        json_token = r.get_json()['update']
        # 返回的 token 可直接用于无刷新换档的目标页，且与页面内嵌 token 一致
        r = client.get('/chatts?update=' + json_token)
        assert r.status_code == 200, '用 /login 的 token 访问 /chatts 应成功'
        assert extract_token(r.data.decode('utf-8')) == json_token, '页面 token 应与接口一致'

        # 5c. 无 JS 兜底：表单 POST 失败仍维持 302 → /error
        r = client.post('/chatts', data={'username': 'admin', 'password': 'wrong-pass'})
        assert r.status_code == 302 and r.headers['Location'].endswith('/error'), \
            '表单提交失败应仍跳转 /error（无 JS 兜底）'
        r = client.get('/error')
        assert r.status_code == 200, '/error 页应仍可访问'

        # 5d. auth.save_login 每次登录都会轮换该用户的 token（覆盖旧值），因此 5b/5c
        # 里对 admin 的多次登录已使第 5 步取得的 admin_token 失效。
        # 这里重新登录并把后续用例使用的 admin_token 刷新为最新值。
        r = client.post('/chatts', data={'username': 'admin', 'password': 'admin123'})
        assert r.status_code == 200, '表单登录应成功'
        admin_token = extract_token(r.data.decode('utf-8'))

        # 6. 管理员发消息
        r = client.post('/chatts-new', json={
            'username': 'admin', 'update': admin_token, 'upload_value': 'hello world'})
        assert r.status_code == 200 and r.get_json()['ok'], '发消息失败'
        r = client.post('/chatts-new', json={
            'username': 'admin', 'update': admin_token, 'upload_value': 'second message'})
        assert r.status_code == 200 and r.get_json()['ok'], '发消息失败'

        # 7. 拉取消息
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token})
        data = r.get_json()
        assert data['ok'] and data['is_admin'], 'chattss 响应异常'
        assert any(m['content'] == 'hello world' for m in data['messages']), '消息未返回'
        assert 'chat.clear' in data['permissions'], '管理员应拥有全部权限'
        assert b'cur-default' not in r.data, 'JSON 接口不应注入鼠标指针样式'

        # 7b. 插件页面不应注入鼠标指针（仅聊天室路由生效）
        r = client.get('/plugins/hello_world/about')
        assert r.status_code == 200, '插件页面应可访问'
        assert b'cur-default' not in r.data, '插件页面不应注入鼠标指针'

        # 8. 撤回消息（hello world）
        target_id = None
        for m in data['messages']:
            if m['content'] == 'hello world':
                target_id = m['id']
        r = client.post('/api/messages/%s/recall' % target_id, json={
            'username': 'admin', 'update': admin_token})
        assert r.status_code == 200, '撤回失败'

        # 9. 管理员执行命令（delete 1）
        r = client.post('/chatts-new', json={
            'username': 'admin', 'update': admin_token, 'upload_value': 'command: delete 1'})
        assert r.status_code == 200, '命令执行失败'
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token})
        data = r.get_json()
        assert any(m['user'] == 'system' for m in data['messages']), '应产生系统消息'

        # 10. 普通用户登录并发送命令（应作为普通消息，不执行）
        r = client.post('/chatts', data={'username': 'alice', 'password': 'alice123'})
        assert r.status_code == 200, 'alice 登录失败'
        alice_token = extract_token(r.data.decode('utf-8'))
        r = client.post('/chatts-new', json={
            'username': 'alice', 'update': alice_token, 'upload_value': 'command: delete 1'})
        assert r.status_code == 200
        r = client.post('/chattss', json={'username': 'alice', 'update': alice_token})
        alice_data = r.get_json()
        assert 'chat.clear' not in alice_data['permissions'] and 'admin.panel' not in alice_data['permissions'], \
            'alice 不应有管理权限'
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token})
        data = r.get_json()
        assert any(m['user'] == 'alice' and m['content'] == 'command: delete 1'
                   for m in data['messages']), '无权限命令应作为普通消息发送'

        # 10b. 撤回鉴权：普通用户只能撤回自己的消息，管理员可撤回任意消息
        assert 'message.recall.any' not in alice_data['permissions'], \
            '普通用户不应拥有 message.recall.any 权限'
        r = client.post('/chatts-new', json={
            'username': 'admin', 'update': admin_token, 'upload_value': 'recall target'})
        assert r.status_code == 200, '发消息失败'
        recall_target = r.get_json()['message']['id']
        r = client.post('/api/messages/%s/recall' % recall_target, json={
            'username': 'alice', 'update': alice_token})
        assert r.status_code == 403, '普通用户撤回他人消息应被拒绝'
        r = client.post('/api/messages/%s/recall' % recall_target, json={
            'username': 'admin', 'update': admin_token})
        assert r.status_code == 200, '管理员应可撤回他人消息'
        r = client.post('/chattss', json={'username': 'alice', 'update': alice_token})
        own_data = r.get_json()
        own_target = next((m['id'] for m in own_data['messages']
                           if m['user'] == 'alice'), None)
        assert own_target, '应能找到 alice 自己的消息'
        r = client.post('/api/messages/%s/recall' % own_target, json={
            'username': 'alice', 'update': alice_token})
        assert r.status_code == 200, '普通用户应能撤回自己的消息'

        # ============ 分段传输：分页查询 ============
        import uuid as _uuid
        import time as _time
        from chatter import messages as _messages
        # 直插 210 条消息，验证默认只返回最近部分（避免逐条走 HTTP）
        for i in range(210):
            state.database.insert_one({
                'id': _uuid.uuid4().hex, 'chat': 'bulk-%d' % i, 'content': 'bulk-%d' % i,
                'user': 'bulkuser', 'color': '#123456', 'time': _messages.get_current_time(),
                'created_at': _time.time(), 'type': 'text', 'recalled': False, 'reply_to': None,
            })
        base_total = 5 + 210  # 此前 5 条 + 批量 210 条

        # 默认（不填分页参数）：只返回最近 200 条
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token})
        data = r.get_json()
        assert data['ok'], 'chattss 响应异常'
        assert len(data['messages']) == _messages.DEFAULT_PAGE_LIMIT, \
            '默认应只返回最近 %d 条：%d' % (_messages.DEFAULT_PAGE_LIMIT, len(data['messages']))
        assert data['has_more'] is True, '存在更早消息时 has_more 应为 True'
        assert data['total'] == base_total, 'total 应为消息总数：%s' % data['total']
        assert data['messages'][0]['content'] == 'bulk-10', '默认页应从最近窗口开头'
        assert data['messages'][-1]['content'] == 'bulk-209', '默认页应以最新消息结尾'
        default_page = data['messages']

        # limit 参数生效
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token, 'limit': 3})
        data = r.get_json()
        assert [m['content'] for m in data['messages']] == ['bulk-207', 'bulk-208', 'bulk-209'], \
            'limit=3 应只返回最近 3 条'
        assert data['has_more'] is True and data['total'] == base_total

        # 非法/越界 limit 回退：非数字按默认处理，0 下限为 1
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token, 'limit': 'abc'})
        assert len(r.get_json()['messages']) == _messages.DEFAULT_PAGE_LIMIT, '非法 limit 应回退默认'
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token, 'limit': 0})
        assert len(r.get_json()['messages']) == 1, 'limit=0 应回退为 1'

        # after：只返回该消息之后（更新）的消息
        anchor_id = default_page[-2]['id']  # bulk-208
        r = client.post('/chattss', json={
            'username': 'admin', 'update': admin_token, 'after': anchor_id, 'limit': 10})
        data = r.get_json()
        assert [m['content'] for m in data['messages']] == ['bulk-209'], 'after 应只返回更新的消息'

        # before：返回该消息之前（更早）的消息，升序且不含锚点
        r = client.post('/chattss', json={
            'username': 'admin', 'update': admin_token, 'before': anchor_id, 'limit': 3})
        data = r.get_json()
        assert [m['content'] for m in data['messages']] == ['bulk-205', 'bulk-206', 'bulk-207'], \
            'before 应返回更早消息且升序'
        assert data['has_more'] is True

        # before 到最早边界：has_more 应为 False
        oldest_id = default_page[0]['id']  # bulk-10
        r = client.post('/chattss', json={
            'username': 'admin', 'update': admin_token, 'before': oldest_id, 'limit': 200})
        data = r.get_json()
        assert len(data['messages']) == 15, '更早消息应为 15 条：%d' % len(data['messages'])
        assert data['messages'][-1]['content'] == 'bulk-9', '更早窗口应以 bulk-9 结尾'
        assert data['has_more'] is False, '到达最早消息时 has_more 应为 False'

        # 未知游标：回退为默认最近窗口
        r = client.post('/chattss', json={
            'username': 'admin', 'update': admin_token, 'before': 'no-such-id', 'limit': 3})
        assert [m['content'] for m in r.get_json()['messages']] == ['bulk-207', 'bulk-208', 'bulk-209'], \
            '未知游标应回退为最近窗口'

        # 清理批量消息，避免影响后续场景
        state.database.delete_many({'user': 'bulkuser'})
        r = client.post('/chattss', json={'username': 'admin', 'update': admin_token})
        assert r.get_json()['total'] == 5, '清理后 total 应恢复为 5'

        # 11. 禁言 + 禁言后发消息被拒
        r = client.post('/api/mute', json={
            'username': 'admin', 'update': admin_token, 'target': 'alice', 'duration': 60})
        assert r.status_code == 200, '禁言失败'
        r = client.post('/chatts-new', json={
            'username': 'alice', 'update': alice_token, 'upload_value': 'muted test'})
        assert r.status_code == 403, '被禁言用户发消息应被拒绝'
        r = client.post('/api/unmute', json={
            'username': 'admin', 'update': admin_token, 'target': 'alice'})
        assert r.status_code == 200, '解除禁言失败'

        # 12. 普通用户禁言他人 → 403
        r = client.post('/api/mute', json={
            'username': 'alice', 'update': alice_token, 'target': 'bob', 'duration': 60})
        assert r.status_code == 403, '普通用户禁言应被拒绝'

        # 12b. 账户保护：初始管理员不可被删除/降级，管理员不可移除自己的权限
        r = client.get('/admin/api/users?update=' + admin_token)
        users_data = r.get_json()
        assert users_data['ok'] and users_data['initial_admin'] == 'admin', '应回传初始管理员标记'
        assert users_data['actor'] == 'admin', '应回传当前操作者'
        # 删除初始管理员（自己）→ 拒绝
        r = client.post('/admin/api/users/delete', json={
            'username': 'admin', 'update': admin_token, 'username': 'admin'})
        assert r.status_code == 400, '删除初始管理员应被拒绝'
        # 通过设置移除自己的 admin 权限 → 拒绝（admins 保持原样）
        r = client.post('/admin/api/settings', json={
            'username': 'admin', 'update': admin_token,
            'settings': {'admins': ['alice']}})
        settings_data = r.get_json()
        assert 'admin' in settings_data['settings']['admins'], \
            '初始管理员不可被移出管理员列表'
        # 通过权限组把初始管理员降级 → 拒绝
        r = client.post('/admin/api/users/group', json={
            'username': 'admin', 'update': admin_token, 'username': 'admin', 'group': 'user'})
        assert r.status_code == 400, '把初始管理员移出管理员组应被拒绝'
        assert 'admin' in state.admins, '初始管理员应仍保留在管理员列表'
        # 删除普通用户 → 允许
        r = client.post('/register', data={
            'username': 'bob', 'password': 'bob123', 'invite_code': codes[1],
            'color': '#00ff00'})
        assert r.status_code == 302, 'bob 注册失败'
        r = client.post('/admin/api/users/delete', json={
            'username': 'admin', 'update': admin_token, 'username': 'bob'})
        assert r.status_code == 200, '删除普通用户应允许'

        # 13. 在线列表与用户名列表
        r = client.post('/get_online', json={'username': 'admin', 'update': admin_token})
        assert r.status_code == 200
        r = client.get('/username-list')
        assert 'admin' in r.data.decode('utf-8')

        # 14. 登出
        r = client.get('/logout?update=' + admin_token)
        assert r.status_code == 302

        # ============ 场景 A：带前缀（base_path='/chat'）初始化与路由 ============
        tmp2 = tempfile.mkdtemp(prefix='chatter_test_prefix_')
        try:
            app2 = create_app(data_dir=tmp2, base_path='/chat')
            client2 = app2.test_client()

            # 未初始化时，根路径经 before_request 跳转到前缀下的 /init
            r = client2.get('/')
            assert r.status_code == 302 and r.headers['Location'].endswith('/chat/init'), \
                '带前缀时根路径应跳转到 /chat/init'

            # 初始化页应在前缀下可访问，且 ping 请求 URL 带上前缀
            r = client2.get('/chat/init')
            assert r.status_code == 200, '带前缀时初始化页应可访问'
            assert b"fetch('/chat/init/ping'" in r.data, '初始化页 JS 应包含带前缀的 ping URL'

            # 数据库测试接口在前缀下应可用（修复前为 404）
            r = client2.post('/chat/init/ping', json={
                'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': ''})
            assert r.status_code == 200, '带前缀时 /init/ping 应返回 200'

            # 带前缀初始化
            r = client2.post('/chat/init', data={
                'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': '',
                'server_ip': '127.0.0.1:5000',
                'admin_user': 'admin', 'admin_pass': 'admin123',
                'admin_pass_confirm': 'admin123', 'invite_count': '1',
                'base_path': '/chat',
            })
            assert r.status_code == 200, '带前缀初始化应成功'
            cfg2 = json.load(open(os.path.join(tmp2, 'config.json'), encoding='utf-8'))
            assert cfg2.get('base_path') == '/chat', '初始化应保存 base_path=/chat'
            # 前缀未变更：完成页登录链接指向当前挂载，且无重启提示
            assert b'href="/chat/"' in r.data, '完成页登录链接应指向 /chat/'
            assert '重启服务' not in r.data.decode('utf-8'), '前缀未变更时不应提示重启'

            # 带前缀登录页
            r = client2.get('/chat/')
            assert r.status_code == 200 and b'login' in r.data.lower(), '应返回登录页'
            assert b"cursor:url('/chat/static/cur-default.png')" in r.data, \
                '带前缀时鼠标指针 URL 应带上前缀'

            # 裸前缀（无尾斜杠）应相对重定向到 /chat/（修复前为绝对 308 URL）
            r = client2.get('/chat')
            assert r.status_code == 302 and r.headers['Location'] == '/chat/', \
                'GET /chat 应 302 相对跳转到 /chat/'

            # ============ 场景 B：删掉 config.json 重新初始化，前缀应被清空 ============
            os.remove(os.path.join(tmp2, 'config.json'))
            # 服务未重启，state.settings 仍持有旧前缀 /chat（复现旧 bug 的条件）

            r = client2.get('/chat/init')
            assert r.status_code == 200, '删除 config.json 后初始化页仍应可访问'

            # base_path 留空提交（用户想从根路径重来）
            r = client2.post('/chat/init', data={
                'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': '',
                'server_ip': '127.0.0.1:5000',
                'admin_user': 'admin2', 'admin_pass': 'admin123',
                'admin_pass_confirm': 'admin123', 'invite_count': '1',
                'base_path': '',
            })
            assert r.status_code == 200, '重新初始化应成功'
            cfg2 = json.load(open(os.path.join(tmp2, 'config.json'), encoding='utf-8'))
            assert cfg2.get('base_path') == '', 'base_path 留空时不应回退到内存中的旧前缀（修复点）'
            # 前缀发生了变更（/chat -> ''）：完成页应提示重启，且登录链接指向当前实际挂载
            html2 = r.data.decode('utf-8')
            assert '重启服务' in html2, '前缀变更时应提示重启生效'
            assert 'href="/chat/"' in html2, '重启前登录链接应指向当前实际挂载 /chat/'
        finally:
            shutil.rmtree(tmp2, ignore_errors=True)

        # ============ 场景 C：前缀规范化与端口配置 ============
        tmp3 = tempfile.mkdtemp(prefix='chatter_test_norm_')
        try:
            app3 = create_app(data_dir=tmp3, base_path='/chat')
            client3 = app3.test_client()

            # 输入不带前导斜杠、带尾斜杠的前缀 + 自定义端口
            r = client3.post('/chat/init', data={
                'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': '',
                'server_ip': '127.0.0.1:9090',
                'admin_user': 'admin', 'admin_pass': 'admin123',
                'admin_pass_confirm': 'admin123', 'invite_count': '1',
                'base_path': 'chat/', 'port': '9090',
            })
            assert r.status_code == 200, '初始化（前缀+端口）应成功'
            cfg3 = json.load(open(os.path.join(tmp3, 'config.json'), encoding='utf-8'))
            assert cfg3.get('base_path') == '/chat', '"chat/" 应规范化为 "/chat"'
            assert cfg3.get('port') == 9090, '初始化应保存端口 9090'
            assert '9090' in r.data.decode('utf-8'), '完成页应展示保存的端口'

            # 裸前缀相对重定向
            r = client3.get('/chat')
            assert r.status_code == 302 and r.headers['Location'] == '/chat/', \
                '规范化前缀后 GET /chat 仍应相对跳转'
            assert client3.get('/chat/').status_code == 200, '前缀下页面应可访问'
        finally:
            shutil.rmtree(tmp3, ignore_errors=True)

        # ============ 场景 D：端口校验（非法端口不写库） ============
        tmp4 = tempfile.mkdtemp(prefix='chatter_test_port_')
        try:
            app4 = create_app(data_dir=tmp4)
            client4 = app4.test_client()
            r = client4.post('/init', data={
                'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': '',
                'server_ip': '127.0.0.1',
                'admin_user': 'admin', 'admin_pass': 'admin123',
                'admin_pass_confirm': 'admin123', 'invite_count': '1',
                'base_path': '', 'port': '99999',
            })
            assert r.status_code == 200 and '端口' in r.data.decode('utf-8'), \
                '非法端口应重新渲染并提示'
            assert not os.path.exists(os.path.join(tmp4, 'config.json')), \
                '非法端口不应写入配置'
        finally:
            shutil.rmtree(tmp4, ignore_errors=True)

        # ============ 场景 E：C++ 预览（GB18030 编码 + 重名去重后缀） ============
        import io as _io
        old_static_dir = state.STATIC_DIR
        tmp_static = os.path.join(tmp, 'static')
        try:
            state.STATIC_DIR = tmp_static
            app5 = create_app(data_dir=tmp)
            client5 = app5.test_client()
            r = client5.post('/chatts', data={'username': 'admin', 'password': 'admin123'})
            assert r.status_code == 200, '登录失败'
            token5 = extract_token(r.data.decode('utf-8'))
            cpp_bytes = ('#include <iostream>\n// 中文注释：你好世界\n'
                         'int main() { return 0; }\n').encode('gbk')
            names = []
            for _ in range(2):
                r = client5.post('/chatts_file', data={
                    'file': (_io.BytesIO(cpp_bytes), 'main.cpp'),
                    'username': 'admin', 'update': token5,
                }, content_type='multipart/form-data')
                assert r.status_code == 200, 'C++ 文件上传失败'
                names.append(r.get_json()['message']['content'].split('::file::')[1])
            assert names[1] == 'main (1).cpp', '重名上传应生成去重后缀'
            for name in names:
                r = client5.get('/api/cpp-preview?filename=%s&update=%s' % (name, token5))
                assert r.status_code == 200, 'C++ 预览失败：%s' % name
                assert '中文注释' in r.get_json()['content'], \
                    'GB18030 中文内容应正确解码：%s' % name
        finally:
            state.STATIC_DIR = old_static_dir

        # ============ 场景 F：中文文件名上传与访问 ============
        import io as _io6
        old_static_dir6 = state.STATIC_DIR
        tmp_static6 = os.path.join(tmp, 'static')
        try:
            state.STATIC_DIR = tmp_static6
            app6 = create_app(data_dir=tmp)
            client6 = app6.test_client()
            r = client6.post('/chatts', data={'username': 'admin', 'password': 'admin123'})
            assert r.status_code == 200, '登录失败'
            token6 = extract_token(r.data.decode('utf-8'))
            text_bytes = '中文内容：你好世界\n'.encode('utf-8')
            r = client6.post('/chatts_file', data={
                'file': (_io6.BytesIO(text_bytes), '测试文档.txt'),
                'username': 'admin', 'update': token6,
            }, content_type='multipart/form-data')
            assert r.status_code == 200, '中文文件名上传失败'
            name = r.get_json()['message']['content'].split('::file::')[1]
            assert name == '测试文档.txt', '中文文件名应被保留：%r' % name
            file_hash = r.get_json()['message'].get('file_hash')
            file_size = r.get_json()['message'].get('file_size')
            assert file_hash and re.match(r'^[0-9a-f]{64}$', file_hash), \
                'file_hash 应为 64 位十六进制 SHA-256：%r' % file_hash
            assert file_size == len(text_bytes), 'file_size 应等于文件字节数：%r' % file_size
            r = client6.get('/static/uploads/' + name)
            assert r.status_code == 200, '中文文件名静态访问失败'
            assert '你好世界' in r.data.decode('utf-8'), '中文文件内容应可下载'
            import hashlib as _hashlib
            same = _hashlib.sha256(text_bytes).hexdigest()
            assert file_hash == same, 'file_hash 应为文件 SHA-256：%r != %r' % (file_hash, same)
            r2 = client6.post('/chatts_file', data={
                'file': (_io6.BytesIO(text_bytes), '同名文档.txt'),
                'username': 'admin', 'update': token6,
            }, content_type='multipart/form-data')
            assert r2.status_code == 200, '重复内容上传失败'
            assert r2.get_json()['message'].get('file_hash') == same, \
                '相同内容两次上传 file_hash 应一致'
            r = client6.post('/chat/emoji/upload', data={
                'file': (_io6.BytesIO(b'x'), '表情包.png'),
                'username': 'admin', 'update': token6,
            }, content_type='multipart/form-data')
            assert r.status_code == 200, '中文表情包文件名上传失败'
            assert r.get_json()['filename'] == '表情包.png', '中文表情包名应被保留'
            r = client6.get('/chat/emoji/static/admin/表情包.png')
            assert r.status_code == 200, '中文表情包静态访问失败'
        finally:
            state.STATIC_DIR = old_static_dir6

        # ============ 场景 G：管理面板批量上传接口（列表/上传/删除/越权/路径穿越） ============
        old_static_dir7 = state.STATIC_DIR
        tmp_static7 = os.path.join(tmp, 'static')
        try:
            state.STATIC_DIR = tmp_static7
            app7 = create_app(data_dir=tmp)
            client7 = app7.test_client()
            r = client7.post('/chatts', data={'username': 'admin', 'password': 'admin123'})
            assert r.status_code == 200, '登录失败'
            token7 = extract_token(r.data.decode('utf-8'))

            # 未认证 → 401
            r = client7.get('/admin/api/uploads')
            assert r.status_code == 401, '未认证访问 uploads 列表应被拒绝'

            # 普通用户（alice 无 admin.*）→ 403
            r = client7.post('/chatts', data={'username': 'alice', 'password': 'alice123'})
            alice_token7 = extract_token(r.data.decode('utf-8'))
            r = client7.get('/admin/api/uploads?update=' + alice_token7)
            assert r.status_code == 403, '无 admin.uploads 权限应被拒绝'

            # 批量上传：2 个文件（含中文名）
            r = client7.post('/admin/api/uploads/batch?update=' + token7, data={
                'files': [
                    (_io6.BytesIO(b'alpha-content'), '报告A.txt'),
                    (_io6.BytesIO(b'beta-content'), 'beta.bin'),
                ],
            }, content_type='multipart/form-data')
            assert r.status_code == 200 and r.get_json()['ok'], '批量上传失败'
            body = r.get_json()
            assert len(body['saved']) == 2 and not body['failed'], \
                '应成功保存 2 个文件：%r' % body
            saved_names = {item['name'] for item in body['saved']}
            assert '报告A.txt' in saved_names and 'beta.bin' in saved_names, \
                '中文文件名应被保留：%r' % saved_names

            # 重名再传 → 自动去重后缀
            r = client7.post('/admin/api/uploads/batch?update=' + token7, data={
                'files': [(_io6.BytesIO(b'alpha-again'), '报告A.txt')],
            }, content_type='multipart/form-data')
            dup_name = r.get_json()['saved'][0]['name']
            assert dup_name == '报告A (1).txt', '重名应生成去重后缀：%r' % dup_name

            # 列表：应包含全部文件与总大小
            r = client7.get('/admin/api/uploads?update=' + token7)
            listing = r.get_json()
            names = {f['name'] for f in listing['files']}
            assert {'报告A.txt', 'beta.bin', '报告A (1).txt'} <= names, '列表应包含已上传文件'
            assert listing['total'] >= 3 and listing['total_size'] > 0, '列表统计异常'

            # 路径穿越 → 拒绝
            r = client7.post('/admin/api/uploads/delete', json={
                'username': 'admin', 'update': token7, 'name': '../../config.json'})
            assert r.status_code == 400, '路径穿越应被拒绝'

            # 不存在的文件 → 404
            r = client7.post('/admin/api/uploads/delete', json={
                'username': 'admin', 'update': token7, 'name': 'no-such-file.txt'})
            assert r.status_code == 404, '删除不存在文件应 404'

            # 正常删除 → 文件从磁盘消失
            r = client7.post('/admin/api/uploads/delete', json={
                'username': 'admin', 'update': token7, 'name': '报告A (1).txt'})
            assert r.status_code == 200, '删除文件失败'
            assert not os.path.exists(os.path.join(tmp_static7, 'uploads', '报告A (1).txt')), \
                '文件应从磁盘移除'
            r = client7.get('/admin/api/uploads?update=' + token7)
            assert '报告A (1).txt' not in {f['name'] for f in r.get_json()['files']}, \
                '删除后不应出现在列表中'

            # 空请求 → 400
            r = client7.post('/admin/api/uploads/batch?update=' + token7,
                             data={}, content_type='multipart/form-data')
            assert r.status_code == 400, '没有文件时应返回 400'
        finally:
            state.STATIC_DIR = old_static_dir7

        # ============ 场景 H：群组、私信、旧库静默兼容、群管理员、群转让、群文件浏览与转发 ============
        old_static_dir8 = state.STATIC_DIR
        tmp_static8 = os.path.join(tmp, 'static')
        try:
            state.STATIC_DIR = tmp_static8
            app8 = create_app(data_dir=tmp)
            client8 = app8.test_client()

            # 注册 charlie 和 bob（确保有 admin, alice, bob, charlie 四个用户）
            from chatter import users as _users
            from werkzeug.security import generate_password_hash as _gen_hash
            for uname, upass, ucol in (('bob', 'bob123', '#00aa88'), ('charlie', 'charlie123', '#3366ff')):
                if uname not in state.usernames:
                    _users.append_user(uname, _gen_hash(upass), ucol)

            def _login(u, p):
                resp = client8.post('/chatts', data={'username': u, 'password': p})
                assert resp.status_code == 200, '%s 登录失败' % u
                return extract_token(resp.data.decode('utf-8')), resp.data.decode('utf-8')

            tok_alice, html_alice = _login('alice', 'alice123')
            tok_bob, _ = _login('bob', 'bob123')
            tok_charlie, _ = _login('charlie', 'charlie123')

            # 前端左栏与群文件按钮结构检查
            for marker in ('id="roomRail"', 'id="publicRoomSlot"', 'id="groupRoomList"',
                           'id="dmRoomList"', 'id="createGroupBtn"', 'id="startDmBtn"',
                           'id="roomFilesBtn"', 'id="groupManageBtn"', 'data-action="forward"',
                           'data-action="dm"'):
                assert marker in html_alice, 'chat.html 缺少元素：%s' % marker

            # 1) 旧版数据库静默兼容：直插一条不含 room_id 的遗留消息，公屏应直接返回
            legacy_id = _uuid.uuid4().hex
            state.database.insert_one({
                'id': legacy_id, 'chat': 'legacy-public-msg', 'content': 'legacy-public-msg',
                'user': 'alice', 'color': '#ff0000', 'time': _messages.get_current_time(),
                'created_at': _time.time(), 'type': 'text', 'recalled': False, 'reply_to': None,
            })
            r = client8.post('/chattss', json={'username': 'alice', 'update': tok_alice})
            assert r.status_code == 200 and r.get_json()['room_id'] == 'public'
            assert any(m['id'] == legacy_id for m in r.get_json()['messages']), '公屏应静默兼容无 room_id 的旧库消息'

            # 2) 创建群组（alice 建群并拉入 bob）
            r = client8.post('/api/rooms/group', json={
                'username': 'alice', 'update': tok_alice,
                'name': '研发群', 'members': ['bob'],
            })
            assert r.status_code == 200 and r.get_json()['ok'], '建群失败'
            grp = r.get_json()['room']
            gid = grp['id']
            assert grp['owner'] == 'alice' and grp['role'] == 'owner'

            # 非成员 charlie 无权读取/发言/查文件
            assert client8.post('/chattss', json={'username': 'charlie', 'update': tok_charlie, 'room_id': gid}).status_code == 403
            assert client8.post('/chatts-new', json={'username': 'charlie', 'update': tok_charlie, 'room_id': gid, 'upload_value': 'hi'}).status_code == 403
            assert client8.post('/api/rooms/%s/files' % gid, json={'username': 'charlie', 'update': tok_charlie}).status_code == 403

            # 群内发消息与公屏隔离
            r = client8.post('/chatts-new', json={'username': 'alice', 'update': tok_alice, 'room_id': gid, 'upload_value': 'group-only-hello'})
            assert r.status_code == 200 and r.get_json()['message']['room_id'] == gid
            pub_msgs = client8.post('/chattss', json={'username': 'alice', 'update': tok_alice, 'room_id': 'public'}).get_json()['messages']
            assert not any(m['content'] == 'group-only-hello' for m in pub_msgs), '群消息不应泄露到公屏'
            grp_msgs = client8.post('/chattss', json={'username': 'bob', 'update': tok_bob, 'room_id': gid}).get_json()['messages']
            assert any(m['content'] == 'group-only-hello' for m in grp_msgs), '群成员应看到群消息'

            # 3) 设定群管理员：bob 非群主不可设定；alice 设 bob 为群管理员后，bob 可拉入 charlie 并撤回 charlie 消息
            assert client8.post('/api/rooms/%s/admins' % gid, json={
                'username': 'bob', 'update': tok_bob, 'target': 'bob', 'is_admin': True
            }).status_code == 403
            r = client8.post('/api/rooms/%s/admins' % gid, json={
                'username': 'alice', 'update': tok_alice, 'target': 'bob', 'is_admin': True
            })
            assert r.status_code == 200 and 'bob' in r.get_json()['room']['admins'], '设定群管理员失败'

            r = client8.post('/api/rooms/%s/members/add' % gid, json={
                'username': 'bob', 'update': tok_bob, 'members': ['charlie']
            })
            assert r.status_code == 200, '群管理员应可邀请新成员'

            r = client8.post('/chatts-new', json={
                'username': 'charlie', 'update': tok_charlie, 'room_id': gid, 'upload_value': 'charlie msg'
            })
            charlie_msg_id = r.get_json()['message']['id']
            assert client8.post('/api/messages/%s/recall' % charlie_msg_id, json={
                'username': 'bob', 'update': tok_bob
            }).status_code == 200, '群管理员应可撤回群内成员消息'

            # 4) 转让群主：非群主不可转让；alice 转让给 bob 后，bob 成为群主且 alice 变为普通成员可退出
            assert client8.post('/api/rooms/%s/transfer' % gid, json={
                'username': 'bob', 'update': tok_bob, 'target': 'charlie'
            }).status_code == 403
            r = client8.post('/api/rooms/%s/transfer' % gid, json={
                'username': 'alice', 'update': tok_alice, 'target': 'bob'
            })
            assert r.status_code == 200 and r.get_json()['room']['owner'] == 'bob', '转让群主失败'
            assert client8.post('/api/rooms/%s/admins' % gid, json={
                'username': 'alice', 'update': tok_alice, 'target': 'charlie', 'is_admin': True
            }).status_code == 403, '转让后原群主不应再有设管理员权限'
            assert client8.post('/api/rooms/%s/admins' % gid, json={
                'username': 'bob', 'update': tok_bob, 'target': 'charlie', 'is_admin': True
            }).status_code == 200, '新群主应可设定管理员'

            # 5) 私信：alice 与 bob 互开私信返回同一会话 ID，charlie 无权访问
            r1 = client8.post('/api/rooms/dm', json={'username': 'alice', 'update': tok_alice, 'target': 'bob'})
            r2 = client8.post('/api/rooms/dm', json={'username': 'bob', 'update': tok_bob, 'target': 'alice'})
            assert r1.status_code == 200 and r2.status_code == 200
            dm_id = r1.get_json()['room']['id']
            assert dm_id == r2.get_json()['room']['id'], '双方发起私信应命中同一会话'
            assert client8.post('/api/rooms/dm', json={'username': 'alice', 'update': tok_alice, 'target': 'alice'}).status_code == 400
            assert client8.post('/chattss', json={'username': 'charlie', 'update': tok_charlie, 'room_id': dm_id}).status_code == 403

            # 6) 群文件浏览与转发：上传文件到群 -> 列出群文件 -> 转发到公屏和私信 -> 撤回原消息后磁盘文件仍保留
            r_up = client8.post('/chatts_file', data={
                'file': (_io6.BytesIO(b'group-doc-body'), '群设计方案.txt'),
                'username': 'alice', 'update': tok_alice, 'room_id': gid,
            }, content_type='multipart/form-data')
            assert r_up.status_code == 200, '群内上传文件失败'
            file_msg = r_up.get_json()['message']
            stored_fname = file_msg['content'].split('::file::')[1]

            r_img = client8.post('/chatts_file', data={
                'file': (_io6.BytesIO(b'\x89PNG\r\n\x1a\nfake'), '架构图.png'),
                'username': 'bob', 'update': tok_bob, 'room_id': gid,
            }, content_type='multipart/form-data')
            assert r_img.status_code == 200, '群内上传图片失败'

            r_files = client8.post('/api/rooms/%s/files' % gid, json={'username': 'alice', 'update': tok_alice})
            assert r_files.status_code == 200 and r_files.get_json()['total'] == 2, '群文件列表数量异常'
            r_only_txt = client8.post('/api/rooms/%s/files' % gid, json={
                'username': 'alice', 'update': tok_alice, 'type': 'file', 'q': '设计方案'
            })
            assert r_only_txt.get_json()['total'] == 1, '按类型与关键词过滤群文件失败'

            # 转发到公屏与私信
            r_fwd = client8.post('/api/messages/forward', json={
                'username': 'alice', 'update': tok_alice,
                'message_id': file_msg['id'],
                'target_room_ids': ['public', dm_id],
            })
            assert r_fwd.status_code == 200 and r_fwd.get_json()['count'] == 2, '转发文件失败'
            dm_files = client8.post('/api/rooms/%s/files' % dm_id, json={'username': 'bob', 'update': tok_bob}).get_json()['files']
            assert any(f['filename'] == stored_fname and f.get('forwarded_from') for f in dm_files), '私信文件列表应包含转发来的文件'

            # 撤回群内原文件消息：因为公屏与私信仍有转发引用，磁盘文件不应被删除
            assert client8.post('/api/messages/%s/recall' % file_msg['id'], json={
                'username': 'alice', 'update': tok_alice
            }).status_code == 200
            assert os.path.exists(os.path.join(tmp_static8, 'uploads', stored_fname)),                 '原消息撤回后，仍被转发消息引用的磁盘文件不应被误删'

            # alice（已转让群主）现在可以退出群组
            assert client8.post('/api/rooms/%s/leave' % gid, json={
                'username': 'alice', 'update': tok_alice
            }).status_code == 200, '转让群主后原群主应可退出群组'
            assert client8.post('/chattss', json={'username': 'alice', 'update': tok_alice, 'room_id': gid}).status_code == 403
        finally:
            state.STATIC_DIR = old_static_dir8

        # ============ 场景 I：管理员全局查看/审核模式、管理面板会话页与文件分页性能 ============
        old_static_dir9 = state.STATIC_DIR
        tmp_static9 = os.path.join(tmp, 'static')
        try:
            state.STATIC_DIR = tmp_static9
            app9 = create_app(data_dir=tmp)
            client9 = app9.test_client()

            r_adm = client9.post('/chatts', data={'username': 'admin', 'password': 'admin123'})
            assert r_adm.status_code == 200
            adm_html = r_adm.data.decode('utf-8')
            tok_adm9 = extract_token(adm_html)

            r_ali = client9.post('/chatts', data={'username': 'alice', 'password': 'alice123'})
            ali_html = r_ali.data.decode('utf-8')
            tok_ali9 = extract_token(ali_html)

            # 管理员页面应渲染审核模式控件，普通用户不应渲染
            assert 'id="auditModeToggle"' in adm_html and 'id="auditRoomSection"' in adm_html, '管理员应可见审核模式入口'
            assert 'id="auditModeToggle"' not in ali_html, '普通用户不应可见审核模式入口'

            # 由普通用户 alice 创建与 bob 的群组和私信（不含 admin）
            assert client9.post('/api/rooms/group', json={
                'username': 'alice', 'update': tok_ali9, 'name': '秘密小组', 'members': ['bob']
            }).status_code == 200
            assert client9.post('/api/rooms/dm', json={
                'username': 'alice', 'update': tok_ali9, 'target': 'bob'
            }).status_code == 200

            # 管理员直接通过正常 UI 的 /api/rooms 应能看到 alice/bob 的群组与私信
            r_rooms = client9.post('/api/rooms', json={'username': 'admin', 'update': tok_adm9})
            assert r_rooms.status_code == 200
            adm_rooms = r_rooms.get_json()['rooms']
            other_groups = [rm for rm in adm_rooms if rm['type'] == 'group' and rm.get('admin_view')]
            other_dms = [rm for rm in adm_rooms if rm['type'] == 'dm' and rm.get('admin_view')]
            assert other_groups, '管理员应能在正常 UI 列表中看到非成员群组'
            assert other_dms and '↔' in other_dms[0]['name'], '管理员应能看到他人私信且名称显示双方用户名'

            # 管理员可直接进入查看他人私信消息与群文件
            target_dm = other_dms[0]['id']
            assert client9.post('/chattss', json={'username': 'admin', 'update': tok_adm9, 'room_id': target_dm}).status_code == 200

            # 群文件分页查询（向目标群再传 2 个文件，验证 limit=1 分页）
            target_grp = other_groups[0]['id']
            for idx in range(2):
                r_u = client9.post('/chatts_file', data={
                    'file': (_io6.BytesIO(('body-%d' % idx).encode('utf-8')), '分页测试_%d.txt' % idx),
                    'username': 'admin', 'update': tok_adm9, 'room_id': target_grp,
                }, content_type='multipart/form-data')
                assert r_u.status_code == 200
            p1 = client9.post('/api/rooms/%s/files' % target_grp, json={
                'username': 'admin', 'update': tok_adm9, 'type': 'file', 'limit': 1, 'offset': 0
            }).get_json()
            assert len(p1['files']) == 1 and p1['has_more'] is True and p1['total'] >= 2, '群文件第一页分页异常：%r' % p1
            p2 = client9.post('/api/rooms/%s/files' % target_grp, json={
                'username': 'admin', 'update': tok_adm9, 'type': 'file', 'limit': 1, 'offset': p1['next_offset']
            }).get_json()
            assert len(p2['files']) == 1 and p2['files'][0]['id'] != p1['files'][0]['id'], '群文件第二页不应重复第一页'

            # 管理面板：会话列表、数据库统计/消息会话名、上传分页
            r_ar = client9.get('/admin/api/rooms?update=' + tok_adm9)
            assert r_ar.status_code == 200 and r_ar.get_json()['group_count'] >= 1 and r_ar.get_json()['dm_count'] >= 1
            r_ds = client9.get('/admin/api/database/stats?update=' + tok_adm9)
            assert r_ds.status_code == 200 and r_ds.get_json()['stats']['group_count'] >= 1
            r_dm = client9.get('/admin/api/database/messages?limit=5&update=' + tok_adm9)
            assert r_dm.status_code == 200 and all('room_name' in m for m in r_dm.get_json()['messages'])
            r_up_page = client9.get('/admin/api/uploads?limit=1&offset=0&q=分页测试&update=' + tok_adm9)
            up_body = r_up_page.get_json()
            assert r_up_page.status_code == 200 and len(up_body['files']) == 1 and up_body['has_more'] is True
        finally:
            state.STATIC_DIR = old_static_dir9

        print('OK: 冒烟测试全部通过（15 项 + 场景 A~I 全部通过）')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())

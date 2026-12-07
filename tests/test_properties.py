"""属性测试套件：将已修复的 12 个真实 Bug 全部转化为 Hypothesis 属性测试 + 状态机不变量验证。

用法：pytest -v tests/test_properties.py
"""
import os
import shutil
import sys
import tempfile
import time
import uuid

from hypothesis import given, settings as h_settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, precondition
import pytest
from werkzeug.security import generate_password_hash

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chatter import attachments, auth, config, create_app, groups, messages, permissions, plugin_manager, state, traffic, users  # noqa: E402


def _make_initialized_app():
    tmp = tempfile.mkdtemp(prefix='chatter_prop_')
    app = create_app(data_dir=tmp)
    client = app.test_client()
    r = client.post('/init', data={
        'db_ip': '127.0.0.1', 'db_port': '27017', 'db_user': '', 'db_pass': '',
        'server_ip': '127.0.0.1:5000', 'admin_user': 'admin',
        'admin_pass': 'admin123', 'admin_pass_confirm': 'admin123', 'invite_count': '1',
    })
    assert r.status_code == 200
    tok = auth.save_login('admin')
    return tmp, app, client, tok


# ---------------- Bug #1: create_app(settings=..., base_path=...) ----------------

@h_settings(max_examples=20, deadline=None)
@given(seg=st.text(alphabet='abcdefghijklmnopqrstuvwxyz0123456789-_', min_size=0, max_size=12))
def test_prop_bug01_apply_settings_with_base_path(seg):
    tmp = tempfile.mkdtemp(prefix='prop_b1_')
    try:
        raw_bp = (seg + '/') if seg else ''
        create_app(settings={'site_title': 'T'}, data_dir=tmp, base_path=raw_bp)
        assert state.base_path == config.normalize_base_path(raw_bp)
        assert not state.base_path.endswith('/')
        if seg:
            assert state.base_path.startswith('/')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #2: plugin_manager.init idempotency ----------------

@h_settings(max_examples=10, deadline=None)
@given(reloads=st.integers(min_value=1, max_value=5))
def test_prop_bug02_plugin_init_idempotent(reloads):
    tmp = tempfile.mkdtemp(prefix='prop_b2_')
    try:
        app = None
        for _ in range(reloads):
            app = create_app(data_dir=tmp)
        names = [ctx.name for ctx in plugin_manager._contexts]
        assert len(names) == len(set(names)), f'重复加载插件: {names}'
        calls = []
        if plugin_manager._contexts:
            plugin_manager._contexts[0].on('_prop_ping', lambda **kw: calls.append(1))
            plugin_manager.emit('_prop_ping')
            assert len(calls) == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #3: traffic UTC+8 midnight boundary ----------------

@h_settings(max_examples=100, deadline=None)
@given(ts=st.floats(min_value=1_600_000_000.0, max_value=1_900_000_000.0, allow_nan=False, allow_infinity=False))
def test_prop_bug03_traffic_beijing_midnight_bucket(ts):
    start = traffic.bj_day_start(ts)
    assert start <= ts < start + 86400
    assert (start + 8 * 3600) % 86400 == 0
    # Record 1 hit at ts and 1 hit 24h earlier; today must equal 1
    traffic.reset()
    old_t = state.traffic
    state.traffic = object()
    try:
        traffic.record(path='/chattss', ip='1.1.1.1', ts=ts - 86400)
        traffic.record(path='/chattss', ip='1.1.1.1', ts=ts)
        s = traffic.summary(now=ts)
        assert s['total'] == 2
        assert s['today'] == 1, f'ts={ts} (UTC hour={(ts % 86400)/3600:.2f}) today={s["today"]}'
        assert s['recent_days'][-1]['count'] == 1
        assert s['recent_days'][-2]['count'] == 1
    finally:
        state.traffic = old_t


# ---------------- Bug #4: get_message_page(after_id) has_more ----------------

@h_settings(max_examples=30, deadline=None)
@given(n=st.integers(2, 20), idx_frac=st.floats(0.0, 0.999), limit=st.integers(1, 8))
def test_prop_bug04_after_id_has_more(n, idx_frac, limit):
    tmp, app, client, tok = _make_initialized_app()
    try:
        state.database.delete_many({})
        ids = []
        base = time.time()
        for i in range(n):
            mid = f'm_{i}'
            ids.append(mid)
            state.database.insert_one({
                'id': mid, 'room_id': 'public', 'chat': f'c{i}', 'content': f'c{i}',
                'user': 'admin', 'color': '#fff', 'time': '2026:12:07:12:00',
                'created_at': base + i, 'type': 'text', 'recalled': False, 'reply_to': None,
            })
        anchor_idx = min(n - 1, int(idx_frac * n))
        page, has_more = messages.get_message_page(limit=limit, after_id=ids[anchor_idx], room_id='public')
        assert [m['id'] for m in page] == ids[anchor_idx + 1: anchor_idx + 1 + limit]
        # At least (anchor_idx + 1) >= 1 message precedes the returned page
        assert has_more is True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #5: forward_message never executes commands ----------------

@h_settings(max_examples=12, deadline=None)
@given(cmd=st.sampled_from(['clear', 'delete 1', 'delete 5', 'change_color alice #000000']))
def test_prop_bug05_forward_never_executes_commands(cmd):
    tmp, app, client, admin_tok = _make_initialized_app()
    try:
        users.append_user('alice', generate_password_hash('pw'), '#112233')
        # Alice sends a command string (no permission -> stored as plain text)
        src_msg = messages.add_chat('alice', 'command: ' + cmd, room_id='public')
        assert src_msg is not None and src_msg['content'] == 'command: ' + cmd
        # Create target group with an existing message
        grp, _ = groups.create_group('admin', 'Target', members=['alice'])
        gid = grp['id']
        messages.add_chat('admin', 'keep-me', room_id=gid)
        before_count = messages.message_count(room_id=gid)
        # Admin forwards Alice's "command: ..." message into Target group
        created, err, st_code = messages.forward_message('admin', src_msg['id'], [gid])
        assert st_code == 200 and err is None and len(created) == 1
        assert created[0]['content'] == 'command: ' + cmd
        # Target group MUST NOT have been cleared/deleted; message count strictly increased by 1
        assert messages.message_count(room_id=gid) == before_count + 1
        assert any(m['content'] == 'keep-me' for m in messages.get_messages(room_id=gid))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #6: safe_filename truncation & extension preservation ----------------

@h_settings(max_examples=150, deadline=None)
@given(
    raw=st.text(min_size=0, max_size=260),
    ext=st.sampled_from(['', '.txt', '.cpp', '.png', '.mp3']),
)
def test_prop_bug06_safe_filename_invariants(raw, ext):
    full = raw + ext
    res = attachments.safe_filename(full)
    assert 1 <= len(res) <= attachments._MAX_FILENAME_LENGTH
    assert res not in {'.', '..'}
    assert '/' not in res and '\\' not in res
    assert not any(ord(c) < 32 or ord(c) == 127 for c in res)
    assert res == res.strip(' .'), f'Leading/trailing dot or space: {res!r}'
    # If stem has safe non-dot/space content, extension must be preserved
    cleaned_base = attachments._UNSAFE_CHARS.sub('_', os.path.basename(full.replace('\\', '/'))).strip(' .')
    if ext and cleaned_base.endswith(ext) and cleaned_base[:-len(ext)].strip(' .'):
        assert res.endswith(ext), f'Extension {ext!r} lost in {res!r}'


# ---------------- Bug #7: unique numeric CSPRNG tokens ----------------

@h_settings(max_examples=20, deadline=None)
@given(unames=st.lists(st.text(alphabet='abcdefghij', min_size=1, max_size=8), min_size=2, max_size=12, unique=True))
def test_prop_bug07_session_tokens_bijection(unames):
    tmp = tempfile.mkdtemp(prefix='prop_b7_')
    try:
        old_dir = state.DATA_DIR
        state.DATA_DIR = tmp
        tokens = {u: auth.save_login(u) for u in unames}
        assert len(set(tokens.values())) == len(unames)
        for u, t in tokens.items():
            assert t.isdigit() and len(t) >= 10
            assert auth.authenticate_token(t) == u
            assert auth.authenticate_token(t, username=u) == u
    finally:
        state.DATA_DIR = old_dir
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #8: delete_user preserves group ownership invariant ----------------

@h_settings(max_examples=20, deadline=None)
@given(extra=st.lists(st.sampled_from(['bob', 'charlie', 'dave']), min_size=0, max_size=3, unique=True))
def test_prop_bug08_delete_user_preserves_group_invariants(extra):
    tmp, app, client, admin_tok = _make_initialized_app()
    try:
        pw = generate_password_hash('pw')
        for u in ['alice'] + extra:
            users.append_user(u, pw, '#123456')
        grp, _ = groups.create_group('alice', 'Team', members=extra)
        gid = grp['id']
        r = client.post('/admin/api/users/delete', json={'update': admin_tok, 'username': 'alice'})
        assert r.status_code == 200
        doc = state.groups.find_one({'id': gid})
        if not extra:
            # Empty group must be dissolved
            assert doc is None
        else:
            assert doc is not None
            assert 'alice' not in doc['members']
            assert doc['owner'] in doc['members']
            assert doc['owner'] in state.usernames
            assert doc['owner'] not in doc['admins']
            assert set(doc['admins']).issubset(set(doc['members']))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #9: rename_user syncs admins & groups ----------------

@h_settings(max_examples=15, deadline=None)
@given(suffix=st.text(alphabet='abcdef0123456789', min_size=1, max_size=6))
def test_prop_bug09_rename_user_syncs_admins_and_groups(suffix):
    tmp, app, client, admin_tok = _make_initialized_app()
    try:
        old_u, new_u = 'alice', 'alice_' + suffix
        users.append_user(old_u, generate_password_hash('pw'), '#123456')
        # Promote alice to site admin and create a group owned by alice
        client.post('/admin/api/settings', json={'update': admin_tok, 'settings': {'admins': ['admin', old_u]}})
        grp, _ = groups.create_group(old_u, 'G', members=['admin'])
        gid = grp['id']
        r = client.post('/admin/api/users/rename', json={'update': admin_tok, 'username': old_u, 'new_name': new_u})
        assert r.status_code == 200
        assert new_u in state.admins and old_u not in state.admins
        doc = state.groups.find_one({'id': gid})
        assert doc['owner'] == new_u
        assert new_u in doc['members'] and old_u not in doc['members']
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #10: legacy timestamp-only cursor pagination ----------------

@h_settings(max_examples=25, deadline=None)
@given(n_legacy=st.integers(1, 5), n_modern=st.integers(1, 6), limit=st.integers(1, 4))
def test_prop_bug10_legacy_timestamp_only_pagination(n_legacy, n_modern, limit):
    tmp, app, client, admin_tok = _make_initialized_app()
    try:
        state.database.delete_many({})
        base = time.time()
        for i in range(n_legacy):
            state.database.insert_one({
                'id': f'leg_{i}', 'room_id': 'public', 'chat': f'L{i}', 'content': f'L{i}',
                'user': 'admin', 'color': '#fff', 'time': '2026:12:07:12:00',
                'timestamp': base + 1000 + i, 'type': 'text', 'recalled': False,
            })
        for i in range(n_modern):
            state.database.insert_one({
                'id': f'mod_{i}', 'room_id': 'public', 'chat': f'M{i}', 'content': f'M{i}',
                'user': 'admin', 'color': '#fff', 'time': '2026:12:07:12:00',
                'created_at': base + i, 'type': 'text', 'recalled': False,
            })
        full_ids = [m['id'] for m in messages.get_message_page(limit=100, room_id='public')[0]]
        assert len(full_ids) == n_legacy + n_modern
        # Walk backwards with before_id from the end — must reconstruct exact full_ids without dups/skips
        collected = []
        page, has_more = messages.get_message_page(limit=limit, room_id='public')
        collected = [m['id'] for m in page]
        while has_more:
            page, has_more = messages.get_message_page(limit=limit, before_id=collected[0], room_id='public')
            assert page, 'has_more=True must return non-empty page'
            collected = [m['id'] for m in page] + collected
        assert collected == full_ids
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #11: /admin/api/settings normalizes base_path ----------------

@h_settings(max_examples=20, deadline=None)
@given(seg=st.text(alphabet='abcdefghijklmnopqrstuvwxyz0123456789-_', min_size=1, max_size=10))
def test_prop_bug11_settings_normalizes_base_path(seg):
    tmp, app, client, admin_tok = _make_initialized_app()
    try:
        r = client.post('/admin/api/settings', json={'update': admin_tok, 'settings': {'base_path': seg + '/'}})
        assert r.status_code == 200
        saved_bp = r.get_json()['settings']['base_path']
        assert saved_bp == '/' + seg
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Bug #12: admin permission group cannot be deleted ----------------

@h_settings(max_examples=20, deadline=None)
@given(extra=st.dictionaries(
    st.text(alphabet='abcdef', min_size=1, max_size=6).filter(lambda s: s != 'admin'),
    st.lists(st.sampled_from(['message.send', 'chat.delete']), max_size=2),
    max_size=4,
))
def test_prop_bug12_admin_group_protected(extra):
    tmp, app, client, admin_tok = _make_initialized_app()
    try:
        r = client.post('/admin/api/groups/save', json={'update': admin_tok, 'groups': extra})
        assert r.status_code == 200
        all_g = permissions.all_groups()
        assert 'admin' in all_g and '*' in all_g['admin']
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Stateful Model Checking: System-Wide Invariants ----------------

class ChatterStateMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.tmp, self.app, self.client, self.admin_tok = _make_initialized_app()
        self.pool = ['alice', 'bob', 'charlie', 'dave']
        pw = generate_password_hash('pw')
        for u in self.pool:
            users.append_user(u, pw, '#336699')
        self.group_ids = []
        self.msg_ids = []

    def teardown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @rule(owner=st.sampled_from(['admin', 'alice', 'bob', 'charlie']),
          members=st.lists(st.sampled_from(['alice', 'bob', 'charlie', 'dave']), max_size=3))
    def create_group(self, owner, members):
        if owner not in state.usernames:
            return
        rm, err = groups.create_group(owner, 'G_' + uuid.uuid4().hex[:4], members=members)
        if rm:
            self.group_ids.append(rm['id'])

    @rule(u=st.sampled_from(['alice', 'bob', 'charlie', 'dave']),
          content=st.sampled_from(['hi', 'command: clear', '::file::a.txt']))
    def send_msg(self, u, content):
        if u not in state.usernames:
            return
        rid = self.group_ids[-1] if self.group_ids else 'public'
        ok, _, _ = groups.can_access_room(u, rid)
        if not ok:
            rid = 'public'
        m = messages.add_chat(u, content, room_id=rid)
        if m:
            self.msg_ids.append(m['id'])

    @rule(idx=st.integers(0, 10), target_user=st.sampled_from(['alice', 'bob', 'charlie', 'dave']))
    def set_admin(self, idx, target_user):
        if not self.group_ids:
            return
        gid = self.group_ids[idx % len(self.group_ids)]
        groups.set_group_admin(gid, 'admin', target_user, True)

    @rule(idx=st.integers(0, 10), target_user=st.sampled_from(['alice', 'bob', 'charlie', 'dave']))
    def transfer(self, idx, target_user):
        if not self.group_ids:
            return
        gid = self.group_ids[idx % len(self.group_ids)]
        groups.transfer_group(gid, 'admin', target_user)

    @rule(u=st.sampled_from(['alice', 'bob', 'charlie', 'dave']))
    def delete_user(self, u):
        if u in state.usernames and u not in state.admins:
            self.client.post('/admin/api/users/delete', json={'update': self.admin_tok, 'username': u})

    @invariant()
    def inv_parallel_user_arrays(self):
        assert len(state.usernames) == len(state.passwords) == len(state.user_colors)
        assert len(state.usernames) == len(set(state.usernames))

    @invariant()
    def inv_group_membership_and_ownership(self):
        valid = set(state.usernames)
        for doc in state.groups.find({'type': 'group'}):
            ms = doc['members']
            ads = doc['admins']
            assert doc['owner'] in ms, f'owner {doc["owner"]} not in members {ms}'
            assert doc['owner'] in valid, f'owner {doc["owner"]} not in users {valid}'
            assert doc['owner'] not in ads, f'owner in admins'
            assert set(ads).issubset(set(ms)), f'admins {ads} not subset of members {ms}'
            assert set(ms).issubset(valid), f'dangling members {set(ms) - valid}'
            assert len(ms) == len(set(ms)), f'duplicate members {ms}'

    @invariant()
    def inv_index_matches_db(self):
        for rid in ['public'] + self.group_ids:
            db_cnt = state.database._col.count_documents({'$and': [
                {'user': {'$exists': True, '$ne': ''}}, groups.room_message_query(rid)]})
            assert state.database.room_count(rid) == db_cnt


TestChatterStateMachine = ChatterStateMachine.TestCase
TestChatterStateMachine.settings = h_settings(max_examples=15, stateful_step_count=15, deadline=None)

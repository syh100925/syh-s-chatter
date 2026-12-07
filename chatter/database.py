"""MongoDB 客户端（快速探活 + mongomock 回退 + 透明写通内存索引）。"""
from bisect import bisect_left, insort
import socket
from . import state


def _norm_rid(rid):
    v = str(rid or '').strip()
    return v if v else 'public'


def _sort_key(doc):
    ca = doc.get('created_at')
    if ca is None:
        return (0, 0.0, doc['_id'])
    try:
        return (1, float(ca), doc['_id'])
    except (TypeError, ValueError):
        return (1, 0.0, doc['_id'])


def _is_media_doc(doc):
    if doc.get('recalled') or doc.get('revoked') or not doc.get('user'):
        return False
    c = str(doc.get('content', doc.get('chat', '')) or '')
    return doc.get('type') in ('file', 'image', 'audio') or c.startswith(('::file::', '::img::', '::wav::'))


class IndexedMessageCollection:
    """透明代理 pymongo/mongomock 集合，提供 O(log N) 分页与 O(1) 按 ID/会话查找。"""

    def __init__(self, col):
        self._col = col
        self._by_id, self._by_oid, self._rooms, self._room_keys, self._room_files = {}, {}, {}, {}, {}
        self.rebuild()

    def __getattr__(self, name):
        return getattr(self._col, name)

    def _index_doc(self, doc):
        oid = doc.get('_id')
        if oid is not None:
            self._by_oid[oid] = self._by_id['legacy-' + str(oid)] = doc
        if doc.get('id'):
            self._by_id[str(doc['id'])] = doc
        if not doc.get('user') or oid is None:
            return
        rid, key = _norm_rid(doc.get('room_id')), _sort_key(doc)
        rl, kl = self._rooms.setdefault(rid, []), self._room_keys.setdefault(rid, [])
        if not kl or key > kl[-1]:
            kl.append(key); rl.append((key, doc))
        else:
            i = bisect_left(kl, key); kl.insert(i, key); rl.insert(i, (key, doc))
        if _is_media_doc(doc):
            fl = self._room_files.setdefault(rid, [])
            fl.append((key, doc)) if (not fl or key > fl[-1][0]) else insort(fl, (key, doc))

    def rebuild(self):
        for d in (self._by_id, self._by_oid, self._rooms, self._room_keys, self._room_files):
            d.clear()
        for doc in self._col.find():
            self._index_doc(doc)

    def insert_one(self, doc, *a, **kw):
        res = self._col.insert_one(doc, *a, **kw)
        self._index_doc(doc)
        return res

    def update_one(self, filt, update, *a, **kw):
        res = self._col.update_one(filt, update, *a, **kw)
        if not (res.modified_count or res.matched_count):
            return res
        doc = self._by_oid.get(filt.get('_id')) if '_id' in filt else (
            self._by_id.get(str(filt.get('id'))) if 'id' in filt else None)
        if doc is None or '$set' not in update:
            self.rebuild(); return res
        was_media = _is_media_doc(doc)
        old_key = _sort_key(doc) if doc.get('_id') is not None else None
        doc.update(update['$set'])
        if 'created_at' in update['$set'] or 'room_id' in update['$set']:
            self.rebuild()
        elif was_media != _is_media_doc(doc):
            rid = _norm_rid(doc.get('room_id'))
            if was_media and old_key is not None and rid in self._room_files:
                self._room_files[rid] = [e for e in self._room_files[rid] if e[0] != old_key]
            elif _is_media_doc(doc):
                insort(self._room_files.setdefault(rid, []), (_sort_key(doc), doc))
        return res

    def delete_one(self, filt, *a, **kw):
        res = self._col.delete_one(filt, *a, **kw)
        if res.deleted_count:
            self.rebuild()
        return res

    def delete_many(self, filt, *a, **kw):
        res = self._col.delete_many(filt, *a, **kw)
        if not filt:
            for d in (self._by_id, self._by_oid, self._rooms, self._room_keys, self._room_files):
                d.clear()
        elif res.deleted_count:
            self.rebuild()
        return res

    def find_by_id(self, msg_id): return self._by_id.get(str(msg_id or ''))
    def room_count(self, rid): return len(self._rooms.get(_norm_rid(rid), ()))
    def room_last(self, rid): rl = self._rooms.get(_norm_rid(rid)); return rl[-1][1] if rl else None
    def room_docs(self, rid): return [d for _, d in self._rooms.get(_norm_rid(rid), ())]
    def room_files(self, rid): return [d for _, d in reversed(self._room_files.get(_norm_rid(rid), ()))]

    def room_page(self, rid, limit, before_id=None, after_id=None):
        rid = _norm_rid(rid)
        rl, kl = self._rooms.get(rid, ()), self._room_keys.get(rid, ())
        total, pos, aid = len(rl), None, after_id or before_id
        if aid:
            doc = self._by_id.get(str(aid))
            if doc and doc.get('user') and _norm_rid(doc.get('room_id')) == rid and doc.get('_id') is not None:
                k = _sort_key(doc)
                idx = bisect_left(kl, k)
                if idx < total and kl[idx] == k:
                    pos = idx
        if pos is None:
            skip, take, has_more = max(0, total - limit), min(limit, total), total > limit
        elif after_id:
            skip = pos + 1; take = min(limit, max(0, total - skip)); has_more = skip > 0
        else:
            skip = max(0, pos - limit); take = min(limit, pos); has_more = skip > 0
        return ([], has_more, total, skip) if take <= 0 else ([d for _, d in rl[skip:skip + take]], has_more, total, skip)


def make_uri(settings=None):
    s = settings or state.settings
    u, p = s.get('db_user', ''), s.get('db_pass', '')
    host = '%s:%s' % (s.get('db_ip', '127.0.0.1'), s.get('db_port', '27017'))
    return ('mongodb://%s:%s@%s' % (u, p, host)) if (u or p) else ('mongodb://' + host)


def create_database_client(settings=None):
    s = settings or state.settings
    host, port = s.get('db_ip', '127.0.0.1'), s.get('db_port', '27017')
    try:
        with socket.create_connection((host, int(port)), timeout=0.05):
            from pymongo import MongoClient
            mc = MongoClient(make_uri(s), serverSelectionTimeoutMS=500)
            mc.admin.command('ping')
            return mc
    except Exception:
        pass
    try:
        import mongomock
        return mongomock.MongoClient()
    except ImportError:
        from pymongo import MongoClient
        return MongoClient(make_uri(s), serverSelectionTimeoutMS=500)


def init_database(settings=None):
    from . import messages, traffic
    state.client = create_database_client(settings or state.settings)
    state.db = state.client['chats']
    state.database = IndexedMessageCollection(state.db['values'])
    state.mutes, state.traffic, state.groups = state.db['mutes'], state.db['traffic'], state.db['groups']
    messages.clear_mute_cache()
    traffic.reset()

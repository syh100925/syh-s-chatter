"""访问流量统计（O(1) 内存计数 + 精确 UTC+8 零点分桶）。"""
from collections import Counter
import time

from . import state

_TZ_OFFSET = 8 * 3600
_total = 0
_by_path = Counter()
_by_day = Counter()  # day_index (int((t + 8h) // 86400)) -> count
_ips = set()


def reset():
    global _total
    _total = 0
    _by_path.clear()
    _by_day.clear()
    _ips.clear()


def bj_day_start(ts=None):
    """返回时间戳 ts 所在北京时间（UTC+8）当天 00:00:00 的 Unix 时间戳。"""
    t = time.time() if ts is None else float(ts)
    return int((t + _TZ_OFFSET) // 86400) * 86400 - _TZ_OFFSET


def record(path=None, ip=None, ts=None):
    global _total
    if state.traffic is None:
        return
    if path is None:
        from flask import request
        path = request.path
        ip = request.remote_addr or ''
    if '/static/' in path or path.endswith(('.js', '.css')):
        return
    t = time.time() if ts is None else float(ts)
    _total += 1
    _by_path[path] += 1
    _by_day[int((t + _TZ_OFFSET) // 86400)] += 1
    _ips.add(ip or '')


def summary(now=None):
    if state.traffic is None:
        return {'total': 0, 'today': 0, 'top_paths': [], 'unique_ips': 0, 'recent_days': []}
    t = time.time() if now is None else float(now)
    today_idx = int((t + _TZ_OFFSET) // 86400)
    today_start = today_idx * 86400 - _TZ_OFFSET
    days = []
    for offset in range(6, -1, -1):
        d_idx = today_idx - offset
        d_start = today_start - offset * 86400
        days.append({
            'day': time.strftime('%m-%d', time.gmtime(d_start + _TZ_OFFSET)),
            'count': _by_day.get(d_idx, 0),
        })
    return {
        'total': _total,
        'today': _by_day.get(today_idx, 0),
        'top_paths': [{'path': p, 'count': c} for p, c in _by_path.most_common(10)],
        'unique_ips': len(_ips),
        'recent_days': days,
    }

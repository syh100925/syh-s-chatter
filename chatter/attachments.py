"""附件上传、C++ 预览与表情包目录。"""
import hashlib
import os
import re

from werkzeug.utils import secure_filename

from . import state

IMAGE_EXTENSIONS = {'jpg', 'jpeg', 'png', 'bmp', 'gif', 'webp', 'svg', 'ico'}
AUDIO_EXTENSIONS = {'mp3', 'wav', 'flac', 'ogg', 'm4a'}
CPP_PREVIEW_LIMIT = 1024 * 1024
_UNSAFE_CHARS = re.compile(r'[/\\\x00-\x1f\x7f]')
_MAX_FILENAME_LENGTH = 150


def safe_filename(filename):
    """保留 Unicode 字符的安全文件名：无路径穿越/控制字符、无首尾点空白、截断时保留扩展名。"""
    raw = str(filename or '').replace('\\', '/')
    name = _UNSAFE_CHARS.sub('_', os.path.basename(raw)).strip(' .')
    if len(name) > _MAX_FILENAME_LENGTH:
        stem, ext = os.path.splitext(name)
        ext = ext.rstrip(' .')
        if ext and len(ext) < _MAX_FILENAME_LENGTH:
            budget = _MAX_FILENAME_LENGTH - len(ext)
            name = stem[:budget].rstrip(' .') + ext
        else:
            name = name[:_MAX_FILENAME_LENGTH].rstrip(' .')
    name = name.strip(' .')
    return name if name and name not in {'.', '..'} else 'file'


def upload_dir():
    return os.path.join(state.STATIC_DIR, 'uploads')


def hash_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def safe_upload_path(filename):
    safe_name = safe_filename(filename)
    if not safe_name or safe_name in {'.', '..'}:
        return None, None
    d = upload_dir()
    os.makedirs(d, exist_ok=True)
    return d, safe_name


def unique_upload_name(directory, original_name):
    name, ext = os.path.splitext(original_name)
    final_name, counter = original_name, 1
    while os.path.exists(os.path.join(directory, final_name)):
        final_name = '%s (%d)%s' % (name, counter, ext)
        counter += 1
    return final_name


def attachment_filename(message):
    content = str(message.get('content', message.get('chat', '')) or '')
    for prefix in ('::img::', '::wav::', '::file::'):
        if content.startswith(prefix):
            return content[len(prefix):].strip()
    return None


def _is_attachment_referenced(filename, exclude_doc=None):
    if state.database is None or not filename:
        return False
    targets = {'::file::' + filename, '::img::' + filename, '::wav::' + filename}
    ex_oid = exclude_doc.get('_id') if exclude_doc else None
    ex_id = exclude_doc.get('id') if exclude_doc else None
    if hasattr(state.database, '_room_files'):
        for fl in state.database._room_files.values():
            for _, d in fl:
                if ex_oid is not None and d.get('_id') == ex_oid:
                    continue
                if ex_oid is None and ex_id and d.get('id') == ex_id:
                    continue
                if d.get('content') in targets or d.get('chat') in targets:
                    return True
        return False
    q = {'recalled': {'$ne': True}, '$or': [{'content': {'$in': list(targets)}}, {'chat': {'$in': list(targets)}}]}
    if ex_oid is not None:
        q['_id'] = {'$ne': ex_oid}
    elif ex_id:
        q['id'] = {'$ne': ex_id}
    return state.database.count_documents(q) > 0


def delete_attachment(message):
    filename = attachment_filename(message)
    if not filename or _is_attachment_referenced(filename, exclude_doc=message):
        return
    root = os.path.abspath(upload_dir())
    path = os.path.abspath(os.path.join(root, os.path.basename(filename)))
    if os.path.dirname(path) == root:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def decode_cpp(raw_bytes, label=''):
    detected = decoded = None
    try:
        from charset_normalizer import from_bytes
        match = from_bytes(raw_bytes).best()
        if match is not None:
            detected, decoded = (match.encoding or '').lower(), str(match)
    except Exception:
        pass
    if detected in {'big5', 'cp950', 'gbk', 'gb2312', 'gb18030', 'cp949'}:
        try:
            text = raw_bytes.decode('gb18030')
            if any('\u4e00' <= c <= '\u9fff' for c in text):
                return text, 'gb18030'
        except UnicodeDecodeError:
            pass
    if decoded is not None:
        return decoded, (detected or 'unknown')
    return raw_bytes.decode('utf-8', errors='replace'), 'utf-8'


def cpp_path(filename):
    if not filename or not filename.lower().endswith('.cpp'):
        return None
    root = os.path.abspath(upload_dir())
    path = os.path.abspath(os.path.join(root, os.path.basename(filename)))
    return path if os.path.dirname(path) == root else None


def emoji_directory(username):
    root = os.path.abspath(os.path.join(state.STATIC_DIR, 'emoji'))
    candidate = None
    for raw_name in (username, secure_filename(username or '')):
        if not raw_name:
            continue
        path = os.path.abspath(os.path.join(root, raw_name))
        if os.path.dirname(path) != root:
            continue
        candidate = candidate or path
        if os.path.isdir(path):
            return path
    return candidate

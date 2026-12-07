"""插件系统：发现、加载、钩子、命令、外观注入（带防重复加载与资源缓存）。"""
import importlib.util, json, os, sys, uuid
from . import commands, config, state

PLUGIN_DIR_NAME = 'plugins'
_contexts, _by_name, _head_cache = [], {}, None


def plugin_dir(): return os.path.join(state.PROJECT_ROOT, PLUGIN_DIR_NAME)
def known_permissions(): return sorted({c['permission'] for ctx in _contexts for c in ctx._commands if c.get('permission')})
def is_enabled(name): return (state.settings.get('plugin_states') or {}).get(name, True)
def is_loaded(name): return name in _by_name


class PluginContext:
    def __init__(self, name, module, directory, info):
        self.name, self.module, self.directory, self.enabled, self._module_name = name, module, directory, True, None
        self.version, self.author, self.description = info.get('version', '0.0.0'), info.get('author', ''), info.get('description', '')
        self._blueprints, self._commands, self._handlers, self._css, self._js, self._tool_links = [], [], {}, [], [], []

    def register_blueprint(self, bp, url_prefix=''): self._blueprints.append((bp, url_prefix, False))
    def register_blueprint_absolute(self, bp, url_prefix=''): self._blueprints.append((bp, url_prefix, True))
    def add_command(self, name, fn, permission=None, description=''): self._commands.append({'name': name, 'fn': fn, 'permission': permission, 'description': description or ''})
    def on(self, event, handler): self._handlers.setdefault(event, []).append(handler)
    def add_css(self, css): self._css.append(css)
    def add_js(self, js): self._js.append(js)
    def add_tool_link(self, title, url): self._tool_links.append((title, url))
    def config_path(self): return os.path.join(self.directory, 'config.json')

    def get_config(self, key=None, default=None):
        try:
            with open(self.config_path(), 'r', encoding='utf-8') as f: cfg = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError): cfg = {}
        return cfg.get(key, default) if key is not None else cfg

    def set_config(self, key, value):
        cfg = self.get_config(); cfg[key] = value
        with open(self.config_path(), 'w', encoding='utf-8') as f: json.dump(cfg, f, indent=2, ensure_ascii=False)
        return True


def discover():
    d = plugin_dir()
    if not os.path.isdir(d): return []
    found = []
    for entry in sorted(os.listdir(d)):
        p = os.path.join(d, entry)
        if os.path.isdir(p):
            mf = os.path.join(p, 'manifest.json')
            if not os.path.isfile(mf): continue
            try:
                with open(mf, 'r', encoding='utf-8') as f: info = json.load(f)
            except (json.JSONDecodeError, OSError): continue
            ep = os.path.join(p, info.get('entry', 'main.py'))
            if not os.path.isfile(ep): ep = os.path.join(p, 'main.py')
            if os.path.isfile(ep):
                found.append({'name': info.get('name') or entry, 'kind': 'folder', 'path': ep, 'info': info, 'dir': p})
        elif entry.endswith('.py'):
            found.append({'name': entry[:-3], 'kind': 'file', 'path': p, 'info': {'name': entry[:-3]}, 'dir': d})
    return found


def load_plugin(plugin):
    try:
        mname = 'chatter_plugin_%s_%s' % (plugin['name'], uuid.uuid4().hex[:8])
        spec = importlib.util.spec_from_file_location(mname, plugin['path'])
        mod = importlib.util.module_from_spec(spec); sys.modules[mname] = mod; spec.loader.exec_module(mod)
        info = dict(plugin['info'])
        if plugin['kind'] == 'file' and isinstance(getattr(mod, 'PLUGIN_INFO', None), dict): info.update(mod.PLUGIN_INFO)
        ctx = PluginContext(info.get('name', plugin['name']), mod, plugin['dir'], info)
        ctx._module_name, ctx.enabled = mname, is_enabled(ctx.name)
        on_load = getattr(mod, 'on_load', None)
        if on_load: on_load(ctx)
        return ctx
    except Exception:
        state.logger.exception('插件加载失败: %s', plugin['path'])
        return None


def register_ctx(ctx, app):
    global _head_cache
    if ctx.name in _by_name: unload_ctx(_by_name[ctx.name])
    for bp, prefix, absolute in ctx._blueprints:
        tf = bp.template_folder or 'templates'
        if os.path.isdir(os.path.join(ctx.directory, tf)):
            bp.template_folder = bp.template_folder or tf
            if not os.path.isdir(os.path.join(bp.root_path, bp.template_folder)): bp.root_path = ctx.directory
        up = (('/' + prefix.strip('/')).rstrip('/') if prefix else '') if absolute \
            else ((state.base_path + '/' + prefix.strip('/')).rstrip('/') if prefix else state.base_path)
        try: app.register_blueprint(bp, url_prefix=up)
        except ValueError:
            bp.name = '%s_r%s' % (bp.name, uuid.uuid4().hex[:4])
            try: app.register_blueprint(bp, url_prefix=up)
            except (AssertionError, ValueError): pass
    for cmd in ctx._commands: commands.COMMANDS[cmd['name']] = {**cmd, 'plugin': ctx.name}
    _contexts.append(ctx); _by_name[ctx.name] = ctx; _head_cache = None


def unload_ctx(ctx):
    global _head_cache
    for n in [k for k, v in list(commands.COMMANDS.items()) if v.get('plugin') == ctx.name]: del commands.COMMANDS[n]
    if ctx in _contexts: _contexts.remove(ctx)
    _by_name.pop(ctx.name, None); _head_cache = None


def stop_plugin(name):
    ctx = _by_name.get(name)
    if ctx is None: return False
    unload_ctx(ctx)
    if ctx._module_name: sys.modules.pop(ctx._module_name, None)
    return True


def init(app):
    for ctx in list(_contexts): stop_plugin(ctx.name)
    for p in discover():
        if is_enabled(p['name']):
            ctx = load_plugin(p)
            if ctx is not None: register_ctx(ctx, app)


def start_plugin(name):
    if name in _by_name: return True
    discovered = discover()
    for p in discovered:
        if p['name'] == name or p['info'].get('name') == name:
            ctx = load_plugin(p)
            if ctx is None: return False
            register_ctx(ctx, state.app); return True
    for p in discovered:
        ctx = load_plugin(p)
        if ctx and ctx.name == name: register_ctx(ctx, state.app); return True
        if ctx: unload_ctx(ctx)
    return False


def reload_plugin(name):
    if name in _by_name: stop_plugin(name)
    if not is_enabled(name): return False, '插件未启用，请先启用'
    return (True, '') if start_plugin(name) else (False, '插件加载失败（详见 log.txt）')


def reload_plugins(app): init(app)


def set_enabled(name, enabled):
    cfg = config.load_config(); cfg.setdefault('plugin_states', {})[name] = bool(enabled)
    config.save_config(cfg); config.load_settings()
    (start_plugin if enabled else stop_plugin)(name)
    return bool(enabled)


def emit(event, **kwargs):
    blocked = False
    for ctx in list(_contexts):
        for h in ctx._handlers.get(event, []):
            try:
                if h(**kwargs) is False: blocked = True
            except Exception: state.logger.exception('插件 %s 的 %s 钩子异常', ctx.name, event)
    return not blocked


def head_injections():
    global _head_cache
    if _head_cache is not None: return _head_cache
    css, js = [], []
    for ctx in _contexts:
        for items, ext, tag, out in ((ctx._css, '.css', 'style', css), (ctx._js, '.js', 'script', js)):
            for item in items:
                s = str(item).strip()
                if s.endswith(ext) and not s.startswith('<'):
                    p = os.path.join(ctx.directory, s)
                    if os.path.isfile(p):
                        try: s = open(p, 'r', encoding='utf-8').read()
                        except OSError: continue
                if s: out.append(s if s.lstrip().startswith('<') else '<%s>\n%s\n</%s>' % (tag, s, tag))
    _head_cache = {'css': css, 'js': js}
    return _head_cache


def tool_links():
    s = state.settings or {}
    custom, removed = list(s.get('custom_tool_links') or []), set(s.get('removed_plugin_links') or [])
    seen = {e['key'] for e in custom if e.get('key')}
    for ctx in _contexts:
        for title, url in ctx._tool_links:
            key = '%s|%s' % (ctx.name, url)
            if key not in removed and key not in seen:
                custom.append({'key': key, 'plugin': ctx.name, 'title': title, 'url': url, 'icon': None, 'enabled': True})
                seen.add(key)
    return custom


def list_plugins():
    res = []
    for p in discover():
        ctx = _by_name.get(p['name'])
        if ctx is not None:
            res.append({'name': ctx.name, 'kind': p['kind'], 'version': ctx.version, 'author': ctx.author,
                        'description': ctx.description, 'enabled': ctx.enabled, 'loaded': True,
                        'has_config': os.path.isfile(ctx.config_path())})
        else:
            res.append({'name': p['name'], 'kind': p['kind'], 'version': p['info'].get('version', ''),
                        'author': p['info'].get('author', ''), 'description': p['info'].get('description', ''),
                        'enabled': is_enabled(p['name']), 'loaded': False,
                        'has_config': os.path.isfile(os.path.join(p['dir'], 'config.json'))})
    return res

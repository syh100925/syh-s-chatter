# syh's chatter

一个基于 **Flask** 和 **MongoDB** 的轻量级聊天室应用，支持多用户实时交流、文件上传、邀请码注册、权限组、管理员控制面板、插件系统与主题切换动画。
**新特性**：可作为一个可嵌入的 Python 包（`chatter`）挂载到任意 Flask 应用中；首次启动提供 **Web 初始化向导**，一切通过界面完成。

![三栏工作台与群组/私信预览](preview.png)

![群文件浏览与跨会话转发](preview-group-files.png)

![管理员审核模式（按消息先后顺序排列待审会话）](preview-admin-audit.png)

![管理面板演示](preview-admin.gif)

![登录失败动画演示](preview-login.gif)

![登录成功动画演示](preview-login-success.gif)

---

## ✨ 功能特性

- 💬 **实时消息**：轮询刷新，近实时聊天体验
- 🖥 **三栏工作台**：左栏会话浏览（公屏 / 群组 / 私信）、中间对话主区、右侧常驻工具栏（主题 / 外观 / 工具 / 终端 / 管理入口 + 快捷指令）。整页恒等于一屏，消息区自动吃掉剩余高度；窄屏（≤1180px）左右栏均收为侧滑抽屉，所有入口均为常规流布局
- 👥 **群组与私信**：默认进入「公屏」并静默兼容旧版数据库；支持创建新群组、邀请/移出成员、设定/取消群管理员、转让群主、重命名与解散群组，以及一键发起私信；站点管理员可在正常 UI 中切换**审核模式**，按消息先后顺序审核全部群组与私信
- 🗂 **会话文件浏览与转发**：聊天顶部栏提供专门的「群文件 / 文件」按钮，支持数据库层按类型/关键词筛选、分页懒加载、预览、下载及跨会话转发
- 📜 **消息分段渲染**：仅渲染底部窗口（200 条），滚动到顶部自动/点击加载更早消息
- 🧩 **结构化消息**：JSON 消息 ID、回复引用、软撤回、系统公告与服务端禁言
- 👤 **用户系统**：自定义昵称与颜色，密码使用 `werkzeug` 哈希存储
- 🛡 **权限组**：细粒度权限点（消息、命令、管理、插件），可自定义权限组（见下文）
- ⚙️ **管理面板**：聊天室弹窗 + 独立页面，二级跳转布局（一级横向滚动菜单 → 二级分区内容 + 返回），复古终端风格（L 形四角开合动画）；管理用户 / 权限组 / 插件 / 文件上传 / 流量 / 数据库 / 设置；全部对话框为自研组件（焦点圈闭、ESC 关闭、动态内容零 HTML 注入）
- 🔌 **插件系统**：文件夹式与单文件式插件，支持命令、钩子、页面、CSS/JS 注入
- 📎 **文件上传**：自动识别图片、音频、普通文件（`::img::`、`::wav::`、`::file::` 标记）；多文件批量上传——拖拽/选择**追加并去重**（上限 20 个），发送时逐文件进度条；管理面板"上传"页支持批量上传与服务器文件管理
- 🗺 **挂载路径（base_path）**：聊天室可挂载到任意子路径（如 `/chat`），也可嵌入宿主 Flask 应用
- 👑 **管理员命令**：`command: clear` / `command: delete N` / `command: change_color 用户 颜色`
- 🔐 **安全注册**：邀请码注册，初始邀请码在初始化时自动生成
- 👥 **在线列表**：动态显示当前在线用户
- 💾 **MongoDB 持久化**：消息与流量统计入库（MongoDB 不可用时自动降级为 mongomock 内存存储）
- 🎬 **动画**：黑白主题切换的圆圈扩散动画（clip-path 从按钮中心扩散）、页面错峰出场动画、登录尝试动画（登录区收起 → 长方型窗口自中心缩放展开 → 主题色格子自左上角对角扩散铺满并带行列标号 → 请求在铺满之后才发出、结果切绿/红 → 停留片刻后格子逐个消失 → 两条状态色竖条自屏幕中点向两边拉开、其间显示状态文字 → 成功时竖条飞离并轮廓精确过渡为聊天室窗口 → 失败则原地定格在 ACCESS DENIED，并在其正下方给出 Retry 按钮，表单保持隐藏；点 Retry 还原表单并保留用户名）
- 📱 **手机端适配**：窄屏（≤768px）下所有弹窗（管理面板 / 外观设置 / 文件预览等）自动全屏页面化、关闭按钮加大触控目标；≤1180px 时右侧工具栏收为侧滑抽屉（点按钮或遮罩关闭，支持 ESC）

---

## 📦 环境要求

- Python 3.6+
- MongoDB（生产环境建议启动以持久化消息；无 MongoDB 时自动使用内存回退）
- pip

---

## 🚀 安装与配置

### 1. 克隆与安装依赖

```bash
git clone https://github.com/syh100925/syh-s-chatter.git
cd syh-s-chatter
pip install -r requirements.txt
```

> `werkzeug` 提供密码哈希；`charset-normalizer` 用于 `.cpp` 文件在线预览；无 MongoDB 时使用 `mongomock` 内存回退（重启后消息丢失）。

### 2. 启动与初始化

```bash
python server.py
```

访问 `http://<服务器IP>:5000`，自动跳转 `/init` 初始化向导，填写：

- **MongoDB 连接信息**（IP、端口、用户名、密码，可测试连接）
- **服务器地址**（生成跳转链接用，如 `192.168.1.100:5000`）
- **挂载路径**（可选，如 `/chat`，决定聊天室访问前缀）
- **管理员账号** 与 **初始邀请码数量**

初始化完成后页面展示邀请码，凭邀请码注册新用户。

### 3. Nginx 反向代理（可选）

将聊天室通过 nginx 对外提供（HTTPS / 子路径）时，按以下配置可避免跳转地址变成内网地址（如 `127.0.0.1:443`）：

```nginx
server {
    listen 443 ssl;
    server_name your-domain.com;
    # ... ssl 配置 ...

    # 裸前缀由 nginx 直接 301 到带斜杠路径，不进后端
    location = /chat {
        return 301 /chat/;
    }

    location /chat/ {
        proxy_pass http://127.0.0.1:5000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;                 # 传递原始 Host（不带 :443）
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;  # 告知后端实际为 https
        proxy_set_header X-Forwarded-Port $server_port;
    }
}
```

> 说明：
> - 跳转到 `127.0.0.1:443/sec/` 的根因是后端按 `Host` 头 + 默认 `http` 协议生成了绝对跳转地址；`proxy_set_header Host $host;` 与 `X-Forwarded-Proto` 可修正
> - `location = /sec` 精确匹配：斜杠跳转由 nginx 完成，后端永远收不到裸前缀请求
> - 若后端仍返回绝对跳转（旧版本），可追加 `proxy_redirect http://127.0.0.1:5000/ /;` 统一改写
> - 初始化页的"服务器地址"应填对外域名（或留空自动识别），不要填内网 `127.0.0.1:443`，否则生成的跳转链接同样会带错误地址

---

## 📦 自动发布（GitHub Release）

`.github/workflows/build-release.yml` 会自动构建 **自解压归档** `syh-s-chatter.run`（含完整项目 + 已打包的运行时依赖 + 启动脚本），通过冒烟测试后发布到 GitHub Releases。

### 产物说明

- **依赖已内置**（`deps/`，pip `--target` 安装的纯 Python 包，可跨解释器版本移植），目标机**无需** `pip install -r requirements.txt`
- **目标机需安装 python3**：为控制体积未打包 Python 解释器（可节省 30-80MB）
- 发布前工作流自动执行冒烟测试（解压 → 依赖导入 → 服务启动 5 秒），失败则不会发布

### 触发发布

**方式一：推送版本标签（推荐）**

```bash
git tag v1.0.0
git push origin v1.0.0
```

推送 `v*` 标签即触发构建；Release 版本号 = 标签名，变更日志自动生成（该标签起的提交）。

**方式二：手动触发（Actions 页面）**

1. 打开仓库 **Actions** → **Build Self-Extracting Release** → **Run workflow**
2. **Version tag** 输入框：填写版本号（如 `v1.1.0`）；留空则自动生成 `v<时间戳>`（如 `v20260807183815`）
3. 点击 **Run workflow** 等待构建完成

> ⚠️ 手动触发填写的 tag 若已存在（包括之前发布过的）会发布失败，每次请使用全新版本号。

### 使用产物

```bash
# 在 Release 页面 Assets 处下载 syh-s-chatter.run
chmod +x syh-s-chatter.run
./syh-s-chatter.run          # 解压到当前目录并直接启动服务
```

- 直接解压到**当前目录**并启动，首次访问 `http://<服务器IP>:5000` 进入初始化向导
- 旧版本更新时，在相同目录重新执行即可（同名文件被覆盖，`static/uploads/` 等数据保留）

### 编辑 Release 详细信息

发布后可在 Releases 页面继续完善：

| 操作 | 方法 |
| --- | --- |
| 补充标题 / 发布说明 | Release 右上角 **Edit**，填写版本亮点、更新日志、使用说明等 |
| 修改/覆盖自动生成的变更日志 | 同上，Body 中删除自动内容后手写 |
| 设为最新 / 置顶 | Edit 页勾选 **Set as latest release** |
| 删除发布 | **Delete**；已发布资产需先移除，随后在 **Tags** 页删除 tag（否则 tag 会残留） |

---

## 🧱 架构（v2 模块化）

代码组织为可嵌入的 `chatter` 包：

```
chatter/
├── __init__.py          # create_app() / register_into() 工厂
├── blueprints/          # init_routes / auth_routes / chat_routes / admin_page / admin_api
├── templates/           # chat.html（瘦模板）、admin.html、admin_content.html ...
├── config.py            # config.json 读写与默认设置
├── permissions.py       # 权限组、权限点、展开与检查
├── plugin_manager.py    # 插件发现/加载/钩子/注入
├── traffic.py           # 流量统计（MongoDB traffic 集合）
└── ...                  # auth / users / messages / attachments / commands / database / state
static/
├── css/chat.css         # 聊天室样式（已从模板抽出）
└── js/chat.js           # 聊天室脚本（已从模板抽出）
plugins/                 # 插件目录（文件夹式 + 单文件式）
tests/smoke_test.py      # 14 项冒烟测试
```

### 独立运行

```python
# server.py 实际内容即如此
from chatter import create_app
app = create_app()          # 支持 create_app(base_path='/chat', data_dir='./data')
```

### 嵌入宿主 Flask 应用

```python
from flask import Flask
from chatter import register_into

app = Flask(__name__)
register_into(app, base_path='/chat', data_dir='./data')
```

`register_into` 会注册全部蓝图、`before_request` 初始化检查（未初始化自动跳 `/init`）、流量记录、模板上下文（`base_path`、`site_title`、插件注入等）并加载插件。
若宿主与聊天室结构差异较大，也可用 `werkzeug` DispatcherMiddleware 挂载整个应用：

```python
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from chatter import create_app

chat_app = create_app()
app.wsgi_app = DispatcherMiddleware(app.wsgi_app, {'/chat': chat_app})
```

注意：挂载路径改变（`base_path`）后需重启服务生效。

---

## 🛡 权限组

权限点以 `域.动作` 命名，支持通配符：

| 权限点 | 说明 |
| --- | --- |
| `message.send` / `message.recall.any` | 发消息 / 撤回任意消息 |
| `chat.clear` / `chat.delete` / `chat.change_color` | 清屏 / 删消息 / 改颜色 |
| `moderation.mute` / `moderation.unmute` | 禁言 / 解除禁言 |
| `admin.panel` / `admin.users` / `admin.groups` / `admin.plugins` | 管理面板各板块 |
| `admin.traffic` / `admin.database` / `admin.settings` | 流量 / 数据库 / 设置 |
| `admin.tools` / `admin.uploads` | 快捷工具链接管理 / 上传文件管理 |
| `plugins.<插件>.<动作>` | 插件自定义权限点 |

- 权限组定义在 `config.json` 的 `permission_groups`（组名 → 权限列表），默认三组：
  `admin`（`*`）、`moderator`（消息 + 删消息 + 禁言）、`user`（发消息）
- `user_groups` 保存 用户 → 组 映射，`default_group` 为默认组
- `admins` 列表中的用户自动拥有全部权限
- 在 **管理面板 → 权限组** 中可视化编辑，实时生效

---

## 🔌 插件系统

插件目录 `plugins/`，支持两种格式，加载后提供聊天命令、钩子、页面、CSS/JS 注入。
完整 API 说明见 **[Plugin.md](Plugin.md)**（PluginContext 全部方法、钩子事件表、命令签名、权限点约定与示例讲解）。

### 文件夹式

```
plugins/my_plugin/
├── manifest.json     # {"name": "my_plugin", "version": "0.1.0", "author": "…", "entry": "main.py"}
├── main.py           # 入口，定义 on_load(ctx)
└── config.json       # 插件配置（可选，管理面板可编辑）
```

### 单文件式

```python
# plugins/echo.py（项目自带示例）
PLUGIN_INFO = {'name': 'echo', 'version': '0.1.0', 'author': 'syh'}

def on_load(ctx):
    def cmd_echo(username, parts, d_time, command_str):
        from chatter import messages
        return messages.add_system_message('[echo] ' + command_str[len('command: echo'):].strip())
    ctx.add_command('echo', cmd_echo, permission='plugins.echo.echo')
```

### PluginContext 能力

| 方法 | 用途 |
| --- | --- |
| `ctx.add_command(name, fn, permission, description)` | 注册聊天命令（`command: 名称 …`） |
| `ctx.on(event, handler)` | 钩子：`message_send`、`chat_data`、`login`、`logout`、`register`、`message_recall` |
| `ctx.register_blueprint(bp, url_prefix)` | 注册页面/API 蓝图（挂载到 `base_path` 下） |
| `ctx.register_blueprint_absolute(bp, url_prefix)` | 注册页面/API 蓝图（忽略 `base_path`，挂载到根路径） |
| `ctx.add_css(...)` / `ctx.add_js(...)` | 注入 CSS / JS（原始代码或插件内文件路径） |
| `ctx.add_tool_link(title, url)` | 加入聊天室“工具集”弹窗 |
| `ctx.get_config(key, default)` / `ctx.set_config(key, value)` | 读写插件 `config.json` |

插件可访问 `chatter` 包内任意模块（`messages`、`permissions`、`state` 等）。支持**热加载/热停止/热启动**：启用/禁用即时生效（命令、钩子、CSS/JS 注入、快捷工具链接），修改代码后可在管理面板"重载"单个或全部插件；新增插件文件无需重启即可加载。已注册的蓝图路由因 Flask 限制无法注销/新注册，此类变更需重启服务。

---

## ⚙️ 管理面板

拥有 `admin.panel` 权限的用户点击聊天室右下角 **🛡** 按钮打开管理弹窗（独立访问 `http://<host>/admin?update=<token>`），包含：

- **用户**：改颜色、改权限组、改名、重置密码、删除、批量生成邀请码
- **权限组**：增删组、勾选权限点、设置默认组
- **插件**：启停、重载、编辑 JSON 配置
- **上传**：多文件批量上传（点击/拖拽入队、去重、单次最多 20 个），逐文件进度与总进度条；管理 `static/uploads` 已有文件（复制链接、删除；需 `admin.uploads` 权限）
- **流量**：总请求数、今日请求、独立 IP、近 7 天柱状图（生长动画）、热门路径
- **数据库**：消息统计、dbstats、按用户查消息、删除用户消息、清空记录
- **设置**：站点标题、服务器地址、端口、轮询间隔、默认禁言时长、挂载路径、管理员列表
- **快捷工具**：编辑聊天室"工具集"弹窗中的自定义链接（与插件提供的链接一同展示）；支持 emoji 或 `#i-xxx` SVG 图标（可从图标库选择）；地址以 `/` 开头按根路径定位，不再追加 base_path

界面与安全特性：

- **二级跳转 + 复古终端风**：一级为横向可滚动菜单（通高倾斜矩形按钮，rotate 保持直角、独立色描边、hover 自右向左纯色填充 + 发光），二级为分区内容 + 返回按钮；直角窗口、等宽字体、错峰入场；面板全域滚动条主题化美化
- **自研对话框**：所有确认/输入/提示均为自制弹窗（替代原生 `prompt`/`confirm`/`alert`），支持 ESC / 遮罩关闭、Tab 焦点圈闭、输入校验；动态内容全部经 `textContent` 写入，杜绝 HTML 注入
- **登录失效**：确认弹窗之上叠加全屏故障动画（扫描噪声 + 横向撕裂条，覆盖包括弹窗在内的整个屏幕）

---

## 👑 聊天命令

管理员/有权限用户在输入框发送：

- `command: clear` – 清空聊天记录
- `command: delete 10` – 删除最后 10 条消息
- `command: change_color 张三 #00ff00` – 修改用户颜色
- 插件注册的命令（如 `command: hello 张三`、`command: echo 你好`）

---

## 🎨 主题与动画

- 点击右上角 **主题** 按钮：黑白主题通过从按钮中心扩散的 `clip-path` 圆平滑切换（约 500ms）；系统开启"减少动态效果"时直接切换
- "外观设置"窗口菜单与管理面板按钮同款：倾斜矩形、独立色描边、hover 自右向左纯色填充 + 发光
- 页面元素错峰出场动画；登录失效时全屏故障动画；管理面板窗口 L 形四角开合、彩色导航填充动效、柱状图生长、toast 滑入滑出；所有动画尊重 `prefers-reduced-motion`
- 样式：`static/css/chat.css`；脚本：`static/js/chat.js`；管理面板：`static/js/admin.js`

---

## 🗄️ 数据库结构

- 数据库：`chats`
- 集合：`values`（消息）、`mutes`（禁言）、`traffic`（流量，需管理面板查看）
- 消息文档字段：`id`（UUID）、`user`、`content`（含类型标记）、`color`、`time`、`created_at`、`type`（text/image/audio/file/emoji/system）、`recalled`、`reply_to`

---

## 🧪 测试

```bash
python tests\smoke_test.py     # 冒烟测试（初始化、注册、登录、发消息、撤回、命令、禁言、权限）
```

---

## 📁 文件说明

- 数据文件（`config.json`、`usernames.list`、`passwords.list`、`colors.list`、`invite_code.txt`、`log.txt`）位于项目根目录，可经 `create_app(data_dir=...)` 迁移
- 上传文件保存在 `static/uploads/`，表情包在 `static/emoji/`

---

## ❓ 常见问题

**Q：没有自动跳转初始化页面？**  
A：删除 `config.json` 与 `usernames.list` 后重新访问。

**Q：聊天记录重启后丢失？**  
A：未连接上 MongoDB，使用了内存回退。检查 MongoDB 与 `config.json` 连接信息。

**Q：挂载路径修改后不生效？**  
A：`base_path` 在启动时注册路由，修改后需重启服务。

**Q：插件蓝图在“重载”后未更新？**  
A：Flask 在首次请求后不允许注册新蓝图，含蓝图注册的变更需重启服务；命令、钩子、CSS/JS 注入等即时生效（单个或全部插件均可热重载）。

---

## 📄 许可证

本项目仅供学习交流使用，请勿用于非法用途。

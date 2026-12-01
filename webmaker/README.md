# STMG 在线制作器

在浏览器里写剧本、跑预览、导出成品的一套工具。整个东西是静态文件，不需要后端，
丢到任何静态托管（GitHub Pages / Nginx / `python -m http.server`）都能用。

## 怎么跑起来

**不能直接双击 `index.html`。** 浏览器在 `file://` 下禁止加载 WebAssembly，
引擎起不来，页面会一直停在「引擎没起来」。

正确姿势：

```bash
cd dist/maker
python -m http.server 8000
# 浏览器打开 http://localhost:8000/
```

或者丢到 GitHub Pages 上，直接访问仓库地址。

## 界面

界面是 **Unity 2021+ 编辑器风格**的五区布局：

```
┌──────────────────────────────────────────────────────────┐
│ 顶栏：文件 / 编辑 / 游戏对象 / 窗口 / 帮助                │
│      + 项目名 + ▶ ‖ ■ 播放控件 + 平台切换                  │
├───────────┬──────────────────────────┬───────────────────┤
│ Hierarchy │  Scene 视图（舞台预览）  │  Inspector        │
│  剧本标签 │  ────────────────────    │  选中标签的属性   │
│  树       │  Code 视图（脚本编辑器）  │  ─────────────    │
│  / 资源树 │                          │  问题面板         │
├───────────┴──────────────────────────┴───────────────────┤
│ Timeline：相机 / 背景 / 立绘 / 音频 / 文本 5 条轨 + 播放头  │
├──────────────────────────────────────────────────────────┤
│ 状态栏：行列号 / 缩放 / 引擎状态 / 问题数 / 存档位         │
└──────────────────────────────────────────────────────────┘
```

### 五个面板各管什么

| 面板 | DOM id | 说明 |
|---|---|---|
| 顶栏 | `#topbar` | 菜单栏（文件 / 编辑 / 游戏对象 / 窗口 / 帮助）+ 工具栏 + 播放控件 + 平台切换 |
| Hierarchy | `#hierarchy-panel` | 上半 `#hier-labels` 是剧本标签树，下半 `#tree` 是资源树（脚本 / 图片 / 音频 / 其它 分组） |
| Scene | `#scene-panel` | 舞台预览（iframe），右下角有 Unity 风格 Gizmo 角标；点 `Game` 标签开独立大窗 |
| Code | `#code-panel` | 脚本编辑器 + 标签页 + 查找替换 |
| Inspector | `#inspector-panel` | 上半 `#inspector-body` 显示选中标签的属性，下半 `#issues` 是问题面板 |
| Timeline | `#timeline-panel` | `#tl-names` 轨名 + `#tl-tracks` 片段 + `#tl-playhead` 播放头 |

### 常用操作

- **点 Hierarchy 里的标签** → 编辑器跳到那一行，左边树同步高亮，Inspector 显示它的属性。
- **在 Inspector 改名字** → 直接改剧本里那一行 `xxx:` 的文字（重名 / 保留字会被拒绝并提示）。
- **章节标签多一个「显示名」** → 写进项目元数据 `project.json` 的 `chapters` 字段，导出时会一起带走。
- **点 Timeline 上的片段** → 跳到剧本对应行；**拖播放头** → 定位到那一行。
- **拖面板之间的竖条 / 横条** → 调 Hierarchy 宽度、Inspector 宽度、Scene 与 Code 的高度比例。
- **窗口菜单** → 单独显隐某个面板，或者「重置布局」恢复默认。
- **‖ 暂停** → 只是把预览画面遮住，**引擎照跑**，再点一下恢复。
- **点 Scene 面板的 `Game` 标签** → 打开**游戏独立大窗口**（几乎铺满整屏，字看得清）。
  大窗里把同一个 iframe 搬过去，引擎不重启、进度不丢；关掉（点 `关闭 ×` 或按 `Esc`）
  自动搬回 Scene 小窗。工具条上还有 `适应窗口 / 原始尺寸` 切换和浏览器原生 `全屏`。

### 快捷键

| 键 | 作用 |
|---|---|
| `Ctrl+N` | 新建项目 |
| `Ctrl+O` | 导入（zip / 素材） |
| `Ctrl+S` | 立刻保存（平时 900ms 自动存） |
| `Ctrl+F` | 查找替换 |
| `Ctrl+B` | 体检 |
| `Ctrl+W` | 关当前标签 |
| `F5` | 运行预览 |
| `Shift+F5` | 停止预览 |
| `Tab` / `Shift+Tab` | 缩进 / 反缩进（多行选中时整块缩进） |

### 编辑器的几个小动作

- 回车自动跟上一行缩进，`If:` / `Choose:` / `Repeat:` / `While:` 结尾会自动多缩一级
- 行首 4 个空格按一下退格 = 退一级
- 错误行左边行号变红，鼠标点问题面板那一行会跳过去
- 剧本改动后 800ms 自动体检，缺素材也会列出来

## 素材

素材按**相对路径**引用，和桌面版一致：

```
bg/room.png      →  剧本里写 S.cg("bg/room.png")
music/bgm.mp3    →  剧本里写 S.play("music/bgm.mp3")
```

导出时这些文件会原样进 `assets/`，播放器内部把 `bg/room.png` 映射成
`assets/bg/room.png`，剧本不用改。

上传方式：点侧栏的 `↑`，或者直接把文件 / 整个文件夹拖进窗口。
拖文件夹会保留目录结构。

## 导出

点右上角「导出」，四种：

| 格式 | 产物 | 适合 |
|---|---|---|
| **桌面版**（推荐） | `index.html` + `assets/` + `pyodide/` + `启动游戏.bat` + `serve.ps1` + exe 打包脚本 | 发给别人玩 |
| **网页版** | 同上但去掉启动器 | 丢 GitHub Pages |
| **单个 HTML** | 一个 `.html`，素材全 base64 内联 | 小项目、单文件分享 |
| **项目源包** | 只有 `.stm` 和素材 | 备份 / 给桌面版 STMG 仓库 |

### 关于 exe

浏览器**没法直接编译 exe**——那需要本机的 Python 和 PyInstaller。
所以「桌面版」包里放的是：

```
启动游戏.bat      双击 → 用 Windows 自带的 PowerShell 起 http 服务 + 开浏览器
serve.ps1         那个服务（零依赖，不用装 Python）
serve.py          Python 版服务器（可选）
start_game.py     装了 Python 的话双击也行
打包EXE.bat       装了 Python 后双击 → 自动装 PyInstaller 并打包
build_exe.py      打包脚本本体
exe_main.py       exe 的入口
```

`打包EXE.bat` 会生成 `dist/STMG-Game.exe`，30~40MB。
它的本质是「内置 http 服务 + 启动浏览器」，不是原生游戏程序——因为引擎本身
是 WebAssembly 里的 CPython，只能跑在浏览器里。

### 关于启动器为什么必须走 http

`index.html` 里内联了引擎源码，引擎本身在 `pyodide/pyodide.asm.wasm`。
浏览器加载 wasm 要求同源 http(s)，`file://` 会被 CORS 挡死。
`serve.ps1` 就是干这个的，所以别删。

## 目录

```
index.html               制作器外壳（Unity 风格五区骨架）
css/app.css              界面样式（旧版，unity.css 只做覆盖，不改这里的规则）
css/unity.css            Unity 风格主题（深色配色 + 五区布局 + 响应式）
js/editor.js             编辑器（高亮 / 行号 / 缩进 / 查找）
js/storage.js            IndexedDB 项目存储 + 手写 zip 读写
js/engine.js             Pyodide 桥（体检 / 运行驱动）
js/player.js             播放器（预览和导出共用同一份）
js/exporter.js           导出器
js/unity_layout.js       Unity 层：事件总线 + 菜单栏 + 分隔条 + 播放控件 + 面板显隐
js/hierarchy.js          Hierarchy 面板：剧本标签树 + 分组资源树
js/inspector.js          Inspector 面板：标签属性 + 回写剧本 / project.json
js/timeline.js           Timeline 面板：5 条轨 + 片段 + 可拖播放头
js/app.js                主控
js/engine-src.js         ← 构建生成：整个 stmg 引擎的 Python 源码
js/pyodide-manifest.js   ← 构建生成：pyodide 文件清单
pyodide/                 WebAssembly 引擎（一个 .wasm + 几个 .js + stdlib.zip）
```

`js/unity_layout.js` / `hierarchy.js` / `inspector.js` / `timeline.js` 之间
只通过 `window.STMGUnity` 的事件总线和 `window.STMG_APP` 打交道，
互相不直接调用，也不依赖 `app.js` 的内部函数。

`js/engine-src.js` 和 `js/pyodide-manifest.js` 是 `tools/build_maker.py` 生成的，
不要手改。改了源码之后的正确流程：

```bash
python tools/build_maker.py
```

## 和桌面版的关系

预览和导出跑的都是 **同一份 `stmg/*.py`**，通过 Pyodide 在浏览器里执行。
所以剧本的解析、变量求值、分支推进、`R.api`、`stm.os` 的行为和桌面版一致
（`R.api` 受浏览器 CORS 限制，`stm.os` 落在浏览器沙箱里——这两点在网页版
是环境限制，不是引擎差异）。

## 已知限制

- **不能直接 `file://` 打开**，必须 http。
- **首次加载约 10MB**（wasm 本体），之后浏览器会缓存。
- **美化包（`mod/`）不生效**：文件树能看到，但预览和导出不会注入 `theme.css/js`。
  用桌面版发布才会带上。
- **`custom/gui.py` 只认几个字段**：`text_size`、`box_h`、`title_bg` 会被
  正则抠出来用于预览；其它界面逻辑不会执行。
- **exe 需要本机装 Python** 才能打包，浏览器里做不了。
- **单个 HTML 模式**素材是 base64，体积会涨 1/3，超过 24MB 会提示改用桌面版。
- **Timeline 第一版只读**：只能点片段 / 拖播放头定位，不能新增、删除或拖动片段。
- **Hierarchy 的标签树是前端正则解析**的，和 `stmg/parser.py` 的规则对齐，
  但不是同一份代码；剧本写法特别野时可能和引擎判断不一致（引擎那边永远为准）。
- **改名只改标签那一行**：引用这个标签的地方（`S.jump("X")`、`Call "X"`）不会自动跟着改。
- **窗口宽度 < 800px** 时 Hierarchy 和 Timeline 都会收起，只剩 Scene + Code，
  这是桌面 IDE 的定位，没做移动端适配。

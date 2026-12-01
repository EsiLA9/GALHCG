# 安装、运行与本地数据操作

> 首次连接 MCP 客户端和第一次工具调用，请从 [快速接入指南](quickstart.md) 开始。此页记录安装、审阅界面、数据目录、备份和导出。

## 环境与安装

需要 Python 3.11 或更新版本。项目已在 Windows 与 Python 3.13.1 上开发验证。服务使用官方 MCP Python SDK 2.2.0 和 pathspec 1.1.1，依赖版本在 `pyproject.toml` 中固定。

在 PowerShell 中进入本项目目录并安装：

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install .
```

### 本地语义审阅界面

安装后可用独立入口启动本地语义地图审阅界面。它与 stdio MCP 入口分开运行，共用项目配置和 SQLite 数据目录；MCP 客户端连接名见[快速接入指南](quickstart.md)，Python 控制台入口仍是 `project-preview-mcp`：

```powershell
& .\.venv\Scripts\project-preview-ui.exe --project 'my-project=D:\work\my-project'
```

多项目模式下传入同一组 `--project`、`--data-dir` 和 `--exclude` 参数：

```powershell
& .\.venv\Scripts\project-preview-ui.exe `
  --project 'app=D:\work\app' `
  --project 'tools=D:\work\tools' `
  --data-dir 'D:\codex-data\project-preview'
```

界面只监听本机 loopback 地址并默认打开浏览器。启动后可用日志中的 `127.0.0.1` 地址，也可把主机名改为 `localhost` 并保留相同端口；两种地址都指向同一个本地服务。关闭终端中的进程即可停止。可用 `--port` 指定端口，`--no-browser` 禁止自动打开浏览器。

工作区由左侧概念目录、中央图或平铺流和右侧检查器组成。拖动两侧栏缝可调宽，向外拉到边缘后只留小抓手，向内拉开可恢复。抓手聚焦时可用左右方向键调宽，Home 贴边，End 调至可用最大宽度。顶部工具带的下沿可向上拖成单行，向下拉高，聚焦后也可用上下方向键切换。工具带在两档均提供「浏览视图」，可切换结构、关系、文件或平铺。

鼠标中键或拖动画布空白处可平移，有溢出时可拖动右边或底边的浮动滚动条，触屏使用原生滚动。左键用于选择节点。结构视图中的新分支会在原图追加，已展开的同级与子级继续显示。深度工具可切换当前分支的一层或两层。关系视图可筛选边类型与方向。图形工具支持节点间距及卡片文字模式。文件预览支持分页、当前文件搜索和尾部预览。尾部行号无法在预算内确认时会标记，文件搜索依赖 ripgrep（`rg`）。

点击“扫描文件”可从本地项目重建文件清单；扫描遵循项目忽略规则，只更新 SQLite 中的文件元数据，不读取源码正文，也不修改项目文件。检查器支持新增、修改和删除 Module/Concept 节点，以及新增、删除用户维护的关系和修改 `maps_to` 角色。提交前必须查看 plan 差异；删除节点会显示将级联移除的关系和 Evidence 数量，只有校验完整且显式确认后才提交。Project/File 节点及服务管理关系不可编辑。节点字段修改保留现有 Evidence；浏览器不接收或显示 Evidence 版本令牌，新节点以 `tentative` 创建。新增 `maps_to` 关系需提供已进入文件清单的项目相对路径。每条关系可单独转移到另一个语义节点；转移保留关系类型、方向、roles 和 Evidence，目标已有相同关系时会阻止提交并显示冲突，源节点保持不变。

关系视图可筛选“提案指向实现”并显示来源到目标的有向箭头；概念详情分别显示依据状态与生命周期，`confirmed` 不会被显示成已实施。顶栏“文件变化”会只读核对直接引用文件的内容令牌，列出直接 Evidence owner 与 `maps_to` 导航关系；mtime 变化但内容令牌不变时只提示元数据变化，不判为语义过期。点击“重新核验依据”或变化项中的“重新核验并记录”会更新对应节点/关系最近一次 freshness 观察；只查看变化清单、浏览、搜索、预览和打开文件不会修改语义地图。

项目下拉框要求人工选择，选项展示显示名称、项目 ID 和根目录；旧存储 ID `default` 会标为“旧存储 ID”。界面不会仅因某个 ID 排在首位就自动切换到该项目。项目检查栏会显示所选项目的名称、完整根目录和 ID。

本地界面与 MCP 服务要看到同一份文件清单和语义地图，必须使用相同的项目 ID、项目根目录和数据目录。默认数据目录固定为用户主目录下的 `~/.project-preview-mcp`（Windows 上即 `C:\Users\<用户>\.project-preview-mcp`）：该位置不受 Windows 应用沙箱对 `%LOCALAPPDATA%` 的重定向影响，前端与 MCP 服务省略参数即指向同一个数据库，不再需要各入口分别钉住路径。启动日志会打印实际数据库路径（`GALHCG data directory:` / `Data directory:`），这是唯一需要的人工核对点。确需变更位置时设置 `GALHCG_DATA_DIR` 环境变量，或对单次启动传 `--data-dir` 绝对路径；所有入口必须保持同一取值。多个进程并发访问同一个库是支持的（短事务加 busy_timeout），但各入口应使用同一份安装，避免 schema 迁移错位。2026-10-24 统一数据目录之前产生的旧分库只作备份留存（`*.pre-unification-*.sqlite3` 或原位留档），不再被任何入口写入。

### 预览 AI 的关键词搜索

选定项目后，点击顶栏“AI 搜索预览”。每行输入一个关键词或词组，最多 8 项；一次提交即向服务发送词组列表，返回按既有字面规则检索后的**并集**：重复候选合并为一个，每项以“命中词组”标注触发命中的输入词组，语义图域另显示命中的别名。默认搜索语义图，名称和别名精确命中优先，再列字面匹配候选，同质量下命中更多词组的候选优先；节点类型采用项目默认配置。每项显示命中名称、命中词组、命中的别名、摘要、命中字段、并集去重后的结果数量与查询完整性；点击命中项查看概念，或打开文件及命中行。

选择“文件路径”或“源码正文”可显式搜索磁盘，支持限定项目内目录，默认区分大小写；正文搜索需要 ripgrep。三个搜索范围分别执行，不自动回退；路径按规范化路径、正文按文件与行号合并同一位置的重复命中。图搜索支持按服务返回参数继续载入（续页参数携带完整词组列表）；路径或正文因预算截断时，需缩小目录或词组后再查询。未命中只表示当前范围未命中；跳过路径、截断和未查询范围均应一并考虑。

“查看工具调用与查询反馈”展示该页 `graph_search` 参数和查询反馈。本功能与 MCP 共用 `ProgressiveRead.search` 查询逻辑，不调用语言模型；AI 后续改词、展开关系或读取文件仍取决于具体任务。搜索不刷新清单、不修改语义图、不写 freshness，候选摘要不能替代当前文件事实。

### 前端开发自动刷新

在仓库根目录运行：

```powershell
npm run dev
```

这个入口使用现有的 `.venv`，从与 Windows 启动器相同的 SQLite 项目登记表加载数据，默认打开本地浏览器。需要指定端口或仅启动服务时，可用 `npm run dev -- --port 8765 --no-browser`，然后打开终端显示的地址。需要切换数据库目录时沿用 `GALHCG_DATA_DIR` 或 `--data-dir`。

保存 `src/project_preview/static/` 下的 `index.html`、`app.css` 或 `app.js` 后，浏览器自动整页刷新。刷新后需要重新选择项目，未提交的表单内容会丢失。修改 Python 后端后，在终端按 Ctrl+C 停止服务，再运行启动命令。Node.js 只负责启动，项目无需安装 npm 依赖。

### 本仓库的 Windows 启动器

根目录的 `启动前端.cmd` 是为本仓库 checkout 配置的便捷入口，不是其他安装的通用默认值。脚本只做三件事：设置 `PYTHONPATH`、以 `--registry-only` 启动界面、失败时暂停显示错误——界面直接加载共享数据目录登记表中的所有有效项目，不再做启动前项目身份检查；项目登记由 MCP 侧的 `--project ID=PATH` 或 `initialize_project` 负责。除 `--port`、`--no-browser`、`--editor` 外，其余参数原样透传给 `ui_cli`（例如 `--allow-root` 限制加载范围）。启动日志显示实际数据目录。

调用“系统编辑器”时，默认使用操作系统的文件关联。也可通过 `--editor` 或 `VISUAL` / `EDITOR` 环境变量指定命令；命令以参数数组启动，不经过 shell。命令参数中的 `{path}` 会替换为已校验的项目内绝对路径；未写 `{path}` 时，服务会把路径作为最后一个参数追加。

新配置使用 `--project ID=PATH` 给目录分配明确、稳定的身份。旧的 `--root` 入口仍可用于兼容，参数帮助会标明它固定使用旧存储 ID `default`；它不会把已有 `default` 数据改绑或迁移到新 ID：

```powershell
& .\.venv\Scripts\python.exe -m project_preview --project 'my-project=D:\work\my-project'
```

需要管理多个项目时，为每个工作目录分配不同且稳定的 ID。ID 长度为 1–64 个 ASCII 字符，首字符为字母或数字，其余字符限于字母、数字、点、下划线和连字符。ID 一旦写入索引数据库就会绑定到该规范化根目录；同一仓库的不同工作目录也要使用不同 ID：

```powershell
& .\.venv\Scripts\python.exe -m project_preview `
  --project 'app=D:\work\app' `
  --project 'tools=D:\work\tools' `
  --data-dir 'D:\codex-data\project-preview'
```

如果由 MCP 显式初始化新项目，可在没有预先配置目标项目时从登记表启动，再限定动态接入范围：

```powershell
& .\.venv\Scripts\project-preview-mcp.exe `
  --registry-only `
  --allow-root 'D:\work' `
  --data-dir 'D:\codex-data\project-preview'
```

`--root`、`--project` 与 `--registry-only` 用于选择启动来源。`--registry-only` 从 SQLite 持久化项目登记启动，可以不预先指定目标项目；可与重复的 `--allow-root PATH` 一起限制后续动态初始化所允许的根目录。配置了静态 `--project ID=PATH` 时，服务会将该身份写入登记表；运行时新登记项目也会持久化，并由同一数据目录中的运行实例同步发现。`--root` 与 `--project` 不能同时使用。每个项目绑定的 MCP 工具调用都必须显式提供 `project_id`，包括单项目服务；不会按 `default`、客户端工作目录或单项目配置静默选择目标。`status` 用于发现已登记项目，`resolve_project` 用于匹配明确给出的工作目录；MCP 动态接入未登记项目须显式调用 `initialize_project`，命令行也可通过 `--project ID=PATH` 明确登记。`--data-dir` 必须是项目根目录之外的绝对路径；省略时默认 `~/.project-preview-mcp`（所有平台一致，可用 `GALHCG_DATA_DIR` 环境变量覆盖）。SQLite 文件名为 `project-preview.sqlite3`，服务启动时会自动建立目录并迁移数据库结构。

`--allow-root` 同时约束显式启动登记、动态初始化与持久化项目加载；省略时允许通过本地目录校验的绝对根目录。路径及祖先含符号链接、目录联接或其他 reparse point、UNC/设备路径、网络映射盘，以及根目录与数据目录相互包含的情况会被拒绝。接入范围是服务配置策略，项目 ID 仍不是访问权限边界。

其他项目可将 [agentsForOther.md](../agentsForOther.md) 正文插入自己的 `AGENTS.md`；[AGENTSREADME.md](../AGENTSREADME.md) 提供幂等合并步骤与安装指令。正文不包含 GALHCG 自身的任务或归档规则。

### 显式初始化新项目

先对任务给出的绝对工作目录调用 `resolve_project`。若结果为 `workspace_not_configured`，且本次任务授权接入该项目，调用 `initialize_project(workspace_path="<绝对项目根目录>", name="<显示名称>", dry_run=true)` 预检。初始化不依赖已有 `project_id`，也不扫描文件或创建语义概念。核对候选 ID、根目录、显示名称和复用/创建结果后，才显式以 `dry_run=false` 执行；正式响应返回稳定的 `project_id` 和下一步建议。随后用该 ID 调用 `overview`，只在需要更新文件清单时调用 `refresh`，再阅读源码并人工规划语义图。项目登记、文件清单与语义图是不同状态；空图根不表示已经建立语义知识。

新动态项目 ID 为 `path-` 加规范化根路径哈希的前 32 位，显示名称独立保存；同根复用原身份和名称，不重命名已有图。新根与已有根嵌套、名称冲突或历史同根多 ID 时返回明确诊断。初始化只创建 Project 根；正式响应区分本次创建、持久化登记和运行时可用性，不会把复用旧图说成重建完成。

同数据目录的 MCP 实例在每次发现或项目调用前读取登记表，本地界面在状态查询与项目选择前同步；这是按请求同步，没有后台推送。不同实例的 `--allow-root` 可以不同，越界、目录失效或身份冲突的项目会报告不可用并从该实例运行时卸载，持久化数据保留。原路径恢复后下次请求可重新加载。每个项目的额外忽略规则会持久化；重启省略名称和 `--exclude` 时保留原值。

## 索引备份与恢复

语义地图包含人工维护的概念、关系与依据版本，属于项目数据，不是可丢弃缓存。备份或恢复前先停止服务，再复制整个 `--data-dir`（默认目录见上文）；恢复后使用同一组项目 ID 和根目录重新启动。服务启动时会向前迁移受支持的旧 schema；新版本数据库不能交给较旧服务打开。若只丢失文件清单，可以运行 `refresh` 重建清单；这不会恢复已删除的语义图。

Windows PowerShell 示例：

```powershell
Copy-Item -LiteralPath "$env:LOCALAPPDATA\project-preview-mcp" `
  -Destination 'D:\backup\project-preview-mcp' -Recurse
```

已安装入口也可直接启动：

```powershell
& .\.venv\Scripts\project-preview-mcp.exe --project 'my-project=D:\work\my-project'
```

以上命令启动 stdio MCP 服务，运行期间不会向 stdout 写日志；诊断信息写入 stderr。直接在终端启动后，可按 `Ctrl+C` 停止。

## 导出图存储内容为 Markdown

如需查看已存储的语义图，可运行独立命令读取 SQLite 并导出 Mermaid 关系图、节点摘要、全部关系、证据路径和文件元数据。该命令只读数据库，不启动 MCP，也不导出源码正文、版本令牌或版本密钥。必须显式传入经核对的 `--project-id`；省略时命令会报错，不会选择 `default`。默认把 `<项目名>-graph.md` 写到所选项目根目录旁：

```powershell
& .\.venv\Scripts\project-preview-export-map-md.exe --project-id app
```

多项目模式可指定项目 ID，也可以指定服务数据目录和输出路径：

```powershell
& .\.venv\Scripts\project-preview-export-map-md.exe `
  --project-id app `
  --data-dir 'D:\codex-data\project-preview' `
  --output 'D:\exports\app-graph.md'
```

Markdown 的“语义摘要层”显示图中已保存的 Module/Concept 摘要及其字符数；这反映已存储的概括结构，不是自动计算的源码压缩率。

## 索引构建历史

每次 `refresh` 会在服务 SQLite 中持久化一条运行记录：项目 ID、范围、状态、开始/结束时间、扫描耗时、文件/目录数、发现文件的元数据大小总和、移除项数量及失败信息。它不保存源码内容或逐文件正文。可通过 MCP 的 `refresh_history` 分页读取，也可将所选项目的历史导出到项目内的 Markdown；图与历史这两种 SQLite 导出命令都要求显式传入 `--project-id`，单项目时也不例外：

```powershell
& .\.venv\Scripts\project-preview-export-history-md.exe --project-id app
```

默认报告位置为 `<项目根目录>/.project-preview-mcp/refresh-history.md`。该保留目录由服务默认排除规则跳过，避免日志被下一次 refresh 当作项目源码纳入。可用 `--data-dir` 指定 SQLite 数据目录、用 `--output` 改报告路径（必须仍位于所选项目内）。报告同时列出开始/结束时间差（近似构建总耗时）和单调时钟测得的清单扫描耗时；扫描耗时不包含 SQLite 提交。“元数据字节”是发现的普通文件大小合计，不是服务读取的源码字节数。

## 导出原始项目文本

如需查看磁盘上的项目文本原文，可使用另一个独立导出命令；它不会启动 MCP 服务，也不读取 SQLite。默认将所有遵循项目忽略规则且可读取的 UTF-8 文本文件，按相对路径分节汇总到项目根目录旁的 `<项目名>-contents.md`。二进制、非 UTF-8 或无法完整读取的文件会列入导出报告：

```powershell
& .\.venv\Scripts\project-preview-export-md.exe --root 'D:\work\my-project'
```

也可以指定输出路径：

```powershell
& .\.venv\Scripts\project-preview-export-md.exe `
  --root 'D:\work\my-project' `
  --output 'D:\exports\my-project-contents.md'
```

## GALHCG 本仓库身份（2026-10-11）

本仓库已从旧项目 ID `default` 迁移为大小写明确的 `GALHCG`，Project 根为 `project:GALHCG`；MCP 配置使用 `--project GALHCG=<本仓库绝对路径>`，本地 `.galhcg/project.toml` 与前端启动脚本保持一致。迁移保留文件清单、语义节点、关系、Evidence 和刷新记录，并重建与项目身份绑定的 File ID 及管理边 ID。其他项目不受影响。通用 `--root` 仍是旧兼容入口，不应用于启动迁移后的本仓库。

运行中的旧 MCP 连接需重新连接（必要时重启 Codex）以加载新启动配置，再通过工作目录解析核对 ID；旧节点引用、版本令牌及游标不要继续使用。迁移不能证明旧 Evidence 当前有效：仅当旧凭据匹配当前文件时才重签，其余依据保留旧凭据并待人工复核，不用当前内容覆盖历史依据。历史任务、测试样例和旧接口说明中的 default 保留历史/兼容语义。

本仓库渐进界面施工时已将 `.gitignore` 的 `.galhcg/` 改为 `.galhcg/*` 并显式开放 `project.toml`，使项目元信息可被正常读取；其他本地 `.galhcg` 内容继续忽略。这是本仓库配置调整，不改变服务对其他项目忽略边界的处理。新界面使用 `--tool-profile simple`，原注册集合使用 `legacy`，详见 [渐进式界面](mcp-progressive-interface.md)。

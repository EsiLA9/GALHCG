# 快速接入 GALHCG MCP

选择新界面时在服务 args 添加 `"--tool-profile", "simple"` 并重连；首次用 graph_project 的绝对 workspace_path 核对身份，后续用返回 ID。七工具参数与管理开关见 [渐进式界面](mcp-progressive-interface.md)。下文未加 profile 的配置与旧工具调用属于 legacy。

GALHCG 是一个在本机运行的 stdio MCP 服务，用于浏览、搜索、预览本地项目，并按需维护语义地图。它不是托管在 GitHub 上的远程 API：只打开仓库页面不会自动提供工具。要在某个项目中调用它，需要在同一台可访问目标目录的机器上安装 GALHCG，并把 MCP 客户端指向服务。

legacy 工具默认精简返回。需要参数回显传 `include_metadata=["query"]`，需要长指引传 `["guidance"]`，完整详情传 `["all"]`（独占）；改版后重新连接 MCP 加载 schema。业务结果、令牌与分页/错误控制默认保留，完整约定见 [返回契约](response-profile.md)。

## 其他项目使用 simple 的最小配置

已知目标目录时可直接静态登记；以下配置只开放七工具，不需要管理开关：

```toml
[mcp_servers."galhcg-project-map"]
command = "C:/path/to/GALHCG/.venv/Scripts/python.exe"
args = [
  "-m", "project_preview",
  "--project", "app=D:/work/my-project",
  "--tool-profile", "simple",
]
startup_timeout_sec = 30
```

command 指向 GALHCG 安装环境，--project 路径指向目标项目；app 只是新登记的示例 ID，已有登记须沿用现有身份。修改后重连，用 graph_project(workspace_path="<目标绝对工作目录>") 核对根目录，再用返回 ID 调 graph_search、graph_inspect、graph_read；参数不明用 graph_help。graph_edit 默认 plan，提交须显式 apply 同一 changes 和 expected_revision；graph_health 局部只读。

simple 不同时注册旧工具，以下旧调用流程仅适用于 legacy。动态登记、刷新清单或保存 freshness 观察需要额外 --enable-admin，省略时管理工具缺席属于正常配置。仅有查询需求的已登记项目无需开启它；注册管理入口也不等于授权执行写入。把后文 --registry-only 配置用于 simple 时，按确有授权的动态接入需求同时添加 --tool-profile simple 与 --enable-admin。

其他项目的 Agent 规则安装见 [AGENTSREADME](../AGENTSREADME.md)：短正文与独立维护指南两份一起更新，不能直接复制 GALHCG 自身完整 AGENTS.md。

## 先选接入方式

| 想做什么 | 服务配置方式 |
| --- | --- |
| 查询 GALHCG 自身 | 指向 GALHCG 的本地 checkout，并配置 `--project <稳定 ID>=<GALHCG 绝对路径>`；`galhcg` 只是新数据目录中的示例 ID。 |
| 让 GALHCG 浏览另一个本地项目 | 服务命令仍指向 GALHCG 的安装目录；`--project app=<目标项目绝对路径>` 中的路径才是要浏览的项目。 |
| 按需接入多个项目 | 使用 `--registry-only`；可用 `--allow-root` 限定允许的目录，并把 `--data-dir` 指向项目根目录之外的共享数据目录。获准接入某项目后，再调用 `initialize_project`。 |

MCP 客户端连接名与 `project_id` 是两回事。下面统一用 `galhcg-project-map` 作为客户端连接名；示例中的 `galhcg`、`app` 是项目 ID，须与实际服务配置及返回的项目身份一致。所有命令中的目录都必须是 MCP 服务进程能访问的本地绝对路径。

## 安装

需要 Python 3.11 或更新版本。在 GALHCG checkout 根目录安装：

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install .
```

这会在当前 checkout 创建虚拟环境。客户端配置里的 `command` 指向这个环境的 Python；若直接指向 `.venv\Scripts\project-preview-mcp.exe`，则从 `args` 中移除 `-m project_preview`，保留 `--project`、`ID=PATH` 和其他服务参数。

## 配置 Codex

在 Codex 的 `config.toml` 中加入一个 MCP server。将第一条路径换成 GALHCG checkout；第二条路径换成要浏览的项目根目录：

```toml
[mcp_servers."galhcg-project-map"]
command = "C:/path/to/GALHCG/.venv/Scripts/python.exe"
args = [
  "-m", "project_preview",
  "--project", "app=D:/work/my-project",
]
startup_timeout_sec = 30
```

上面使用 Windows 路径；macOS/Linux 请将 `command` 改为 `.venv/bin/python`，并把项目路径换成该系统的绝对路径。

若要查询 GALHCG 自身，把 `app=D:/work/my-project` 改成一个尚未占用的稳定 ID，本仓库配置为 `GALHCG=C:/path/to/GALHCG`（需与项目元信息中的 ID 一致）。若同一数据目录已经为该根登记了其他 ID，应沿用原 ID；项目 ID 绑定根目录，不能仅为统一名称而重新绑定。要同时加载多个已知项目，可重复添加 `--project` 和 `ID=PATH`。

## 配置其他 MCP 客户端

使用 `mcpServers` JSON 格式的客户端可采用相同的命令与参数：

```json
{
  "mcpServers": {
    "galhcg-project-map": {
      "command": "C:/path/to/GALHCG/.venv/Scripts/python.exe",
      "args": [
        "-m",
        "project_preview",
        "--project",
        "app=D:/work/my-project"
      ]
    }
  }
}
```

有些客户端会把连接名转换成工具名前缀。Codex 可能显示为 `mcp__galhcg_project_map__...`；其他客户端以实际工具列表及 schema 为准。修改配置后，按客户端要求重启或重新连接 MCP。

## 允许 Agent 按需接入项目

如果启动时无法提前列出目标项目，可使用持久化登记模式。建议通过 `--allow-root` 限定允许接入的目录，并让数据库位于这些项目根目录之外：

下面是替代静态 `--project` 配置的另一种启动方式；同一个 `config.toml` 中不要重复声明相同的 MCP server 表。

```toml
[mcp_servers."galhcg-project-map"]
command = "C:/path/to/GALHCG/.venv/Scripts/python.exe"
args = [
  "-m", "project_preview",
  "--registry-only",
  "--allow-root", "D:/work",
]
startup_timeout_sec = 30
```

省略 `--data-dir` 时服务使用固定的默认数据目录 `~/.project-preview-mcp`，前端与所有 MCP 客户端无需各自配置即指向同一个数据库；确需自定义位置时再显式传 `--data-dir`（绝对路径，所有入口保持一致）或设置 `GALHCG_DATA_DIR`。

只有当前任务已授权接入目标项目时，Agent 才应初始化未登记目录。它先对明确的项目根调用 `initialize_project(workspace_path=..., name=..., dry_run=true)`，核对根目录、候选 ID 和创建/复用意图，再按授权正式初始化。正式成功后核对返回身份，并用 `overview(project_id="<返回的 project_id>")` 继续。初始化只登记项目并建立空图根，不扫描文件或创建语义概念。

## 第一次调用

如果客户端已显示 GALHCG 工具组，可以跳过安装和配置，直接按客户端 schema 调用工具。先匹配当前任务的绝对工作目录：

若在其他项目中使用服务，先阅读该项目自己的 `AGENTS.md` 和适用约定；本指南不覆盖目标项目规则。

```text
resolve_project(workspace_path="<当前任务工作目录的绝对路径>")
```

核对响应中的 `workspace_path` 和 `root_path` 确实属于当前任务，再把响应返回的 `project_id` 用于后续每一次项目调用：

```text
overview(project_id="<已核对的 project_id>")
search(mode="map", query="<主题关键词>", node_types=["Concept", "Module"], project_id="<同一 project_id>")
map_view(node_id="<搜索结果的 node_id>", view="files", project_id="<同一 project_id>")
preview(path="<map_view 或源码搜索返回的项目内路径>", project_id="<同一 project_id>")
```

路径应来自 `map_view`、`browse`、`list_files` 或 `search(mode="path"|"source")` 的响应，不要凭概念名猜文件名。`overview` 和其他分页工具可能只返回当前查询范围的一页；按响应中的 `next_cursor`、`next_offset` 或专用续读字段继续。概念摘要和文件映射只是导航线索，确认实现时应读取实际源码、测试或文档。

`search(mode="source")` 需要系统中可用的 ripgrep（`rg`）；缺少它时，地图搜索、路径搜索、浏览和预览仍可使用。Windows 可运行 `winget install BurntSushi.ripgrep.MSVC`，macOS/Linux 的安装方式见 [ripgrep 安装说明](https://github.com/BurntSushi/ripgrep#installation)。

除 `status` 项目发现、`resolve_project` 路径匹配和 `initialize_project` 初始化外，每次项目绑定的工具调用都要显式传入已核对的 `project_id`，即使服务只配置了一个项目。不要凭项目名、`default` 或候选列表猜项目；如果当前工作目录未配置，应修正服务配置或在有授权时走显式初始化流程。

## 接入后继续阅读

- [复制到目标项目的 Agent 约定](../agentsForOther.md)：把身份核对、源码核实和写入边界加入目标项目的 `AGENTS.md`。
- [合并约定的步骤](../AGENTSREADME.md)：幂等安装说明及连接排错。
- [工具与行为参考](tool-reference.md)：全部工具参数、分页规则、语义图写入和高级工作流。
- [本地界面、备份与导出](operations.md)：本地审阅界面及索引数据操作。

## 简洁查询入口

完成项目身份核对后，可调用 `project_info(project_id="<ID>")`、`lookup(project_id="<ID>", query="<术语>")` 和 `grep(project_id="<ID>", query="<字面量>")`。元信息资源为 `galhcg://projects/{project_id}/info`；资源未加载时也可完全通过工具查询。可选根目录配置 `.galhcg/project.toml`、命名范围和分页规则见 [项目元信息与简洁查询](project-query.md)。新增工具需客户端重新连接服务后发现。

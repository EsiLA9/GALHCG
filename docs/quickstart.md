# 快速接入 GALHCG MCP

GALHCG 是本机 stdio MCP 服务。客户端需要能启动服务，并能访问目标目录。新接入显式选择 `--tool-profile simple`。已有配置省略 profile 时仍走 Legacy，维护方式见 [Legacy 工具参考](tool-reference.md)。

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

虚拟环境位于当前 checkout。若要让服务在重连后直接加载本地源码改动，安装命令使用 `pip install -e .`。客户端配置里的 `command` 指向这个环境的 Python；若直接指向 `.venv\Scripts\project-preview-mcp.exe`，则从 `args` 中移除 `-m project_preview`，保留 `--project`、`ID=PATH` 和其他服务参数。

## 配置 Codex

在 Codex 的 `config.toml` 中加入一个 MCP server。将第一条路径换成 GALHCG checkout；第二条路径换成要浏览的项目根目录：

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
        "app=D:/work/my-project",
        "--tool-profile",
        "simple"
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
  "--tool-profile", "simple",
  "--enable-admin",
]
startup_timeout_sec = 30
```

省略 `--data-dir` 时服务使用固定的默认数据目录 `~/.project-preview-mcp`，前端与所有 MCP 客户端无需各自配置即指向同一个数据库；确需自定义位置时再显式传 `--data-dir`（绝对路径，所有入口保持一致）或设置 `GALHCG_DATA_DIR`。

只有当前任务已授权接入目标项目时，Agent 才应初始化未登记目录。它先对明确的项目根调用 `initialize_project(workspace_path=..., name=..., dry_run=true)`，核对根目录、候选 ID 和创建/复用意图，再按授权正式初始化。正式成功后核对返回身份，并再次通过 `graph_project` 核对工作目录和返回身份。初始化只登记项目并建立空图根，不扫描文件或创建语义概念。

## 第一次调用

在客户端重连后，用 `graph_help(topic="start")` 确认实际注册的入口。新建的静态配置提供七个 `graph_*` 工具。显式加了 `--enable-admin` 的连接还提供 `initialize_project`、`refresh` 和 `verify_freshness`。

首次调用将当前任务的绝对目录传给 `graph_project(workspace_path=...)`。核对返回的 `identity`，再用返回 ID 调用 `graph_search`、`graph_inspect`、`graph_read`。按 [README 的首调示例](../README.md#第一次调用) 完成一轮，参数、分页和紧凑 JSON 响应见 [Simple 界面](mcp-progressive-interface.md)。在其他项目中使用时，先读该项目适用的 `AGENTS.md`。

源码正文搜索 `graph_search(target="source")` 需要服务进程能调用 ripgrep（`rg`）。Windows 可运行 `winget install BurntSushi.ripgrep.MSVC`。其他平台见 [ripgrep 安装说明](https://github.com/BurntSushi/ripgrep#installation)。

## 接入后继续阅读

- [目标项目的 Agent 规则](../AGENTSREADME.md)
- [项目元信息、命名查询范围与分页](project-query.md)
- [本地界面、备份与导出](operations.md)

# GALHCG｜Unified CodeGraph

GALHCG 在本机共享工程语义图与源码入口。Coding Agent 通过 stdio MCP 调用，开发者通过浏览器审阅台查询和维护同一 SQLite 数据库。

## 开始使用

1. 安装 Python 3.11 或更新版本的项目环境，并显式登记项目。 [快速接入](docs/quickstart.md)
2. 从合法工作目录调用 `graph_project`，后续传入返回的 `project_id`。
3. 用 `graph_search` 查工程词汇，用 `graph_inspect` 查看正式名称对应的卡片，用 `graph_read` 读实际源码。 [MCP 工具参考](docs/tool-reference.md)

接入其他项目的 Agent 可以先读短入口，再根据任务加载配套指南。 [接入指引](docs/agent-project-instructions.md) · [只读使用](docs/agent-reading.md) · [知识编写与维护](docs/agent-maintenance.md)

## 本地审阅台和维护

运行 `project-preview-ui` 或在 Windows 双击 `启动前端.cmd`。界面与 MCP 使用同一项目登记及数据库。搜索「名称与别名」可以查看共享词的各自语境，点击候选进入同一概念卡片。 [运行与开发](docs/operations.md) · [开发验证](docs/development.md)

日常编辑携带当前 `revision` 一次提交，删除等操作可以先预览。健康检查比较实际文件与已保存的复核基线，显式复核才写入新基线。 [查询与复核](docs/project-query.md)

项目身份与工程图来自本地 SQLite 登记。早期用过的项目元信息和术语配置保存在 [旧版项目元信息](docs/history/project-metadata/README.md)。

选择已登记项目后，通过「工作目录」打开 Initiative、Task 和公开 Focus 标签，也可用 MCP 的 `work_monitor` 查询。GALHCG 自身和 AronaClicker 都采用同一套工作文件格式。 [工作查询合同](docs/tool-reference.md#查看项目当前工作)

在本地工作树启用时，把 `/ai/plan/**` 和 `/ai/initiatives/**` 加入 `git rev-parse --git-path info/exclude` 所指的文件。未跟踪的本地任务和 Focus 由 Git 忽略，Work Monitor 仍可读取。可显式纳入经批准共享的 Initiative 与 Task 规格。

将 Task 写入 `ai/plan/task-0001-example.md` 这类文件，在第一个二级标题前单列正式状态，例如 `状态：待处理`。Initiative 使用 `ai/initiatives/<id>/initiative.json`（含 `title`、`state`、`tasks`）和同目录的 `README.md`。用 `ai/initiatives/focus.json` 的 `initiative`、`task` 声明公开选择，两项均为 `null` 时表示未选择。 [本地任务维护说明](tasks/README.md)

# GALHCG｜项目地图与源码导航 MCP

GALHCG 是一个本地 MCP 服务和语义审阅界面，帮助 Coding Agent 与开发者浏览、搜索、预览本地项目，并按需维护轻量语义地图。它使用本机文件系统与 SQLite 索引，不会把源码正文保存进索引。

**这是本地运行的 stdio MCP，不是 GitHub 上可直接调用的远程 API。** 初次从仓库页面了解本项目的 Agent，请从[快速接入指南](docs/quickstart.md)开始；如果客户端已经连接 GALHCG 工具组，可直接按下面的流程开始查询。

## 第一次调用

统一版六工具的隔离入口和本地试用步骤见 [Unified CodeGraph 使用说明](docs/unified-codegraph.md)。

如果你从另一个项目进入此仓库，先遵守那个项目自己的 `AGENTS.md` 和适用约定；此页只说明 GALHCG 服务的接入与调用。

新接入使用 `--tool-profile simple`，按项目 → 搜索 → 节点与文件 → 源码的顺序调查。旧配置省略 profile 时仍使用 Legacy，旧工具见 [Legacy 参考](docs/tool-reference.md)。

先传入当前任务的绝对工作目录：

```text
graph_project(workspace_path="<当前任务工作目录的绝对路径>")
```

核对 `identity` 中的工作目录与项目根，再把返回的 `project_id` 传给后续调用。按实际返回的节点 ID 和文件路径继续：

```text
graph_search(project_id="<已核对的 project_id>", query="<主题关键词>")
graph_inspect(project_id="<同一 project_id>", node_id="<搜索结果的 id>", view="files")
graph_read(project_id="<同一 project_id>", path="<文件映射返回的项目内路径>")
```

图内查不到时，可显式选择 `graph_search(target="path")` 或 `target="source"` 并传入原项目 ID 和关键词。按响应字段继续分页，按 `next` 选择后续调查。参数和当前连接实际能力见 `graph_help`。

## 你要做什么？

| 目标 | 从这里开始 |
| --- | --- |
| 连接服务并查询 GALHCG 或其他本地项目 | [快速接入与首次调用](docs/quickstart.md) |
| 查工具参数、分页行为、索引边界或语义图写入流程 | [Simple 界面](docs/mcp-progressive-interface.md) / [Legacy 参考](docs/tool-reference.md) |
| 使用本地审阅界面、备份索引或导出报告 | [本地界面、备份与导出](docs/operations.md) |
| 设计或修改本地审阅界面 | [前端设计知识](ui-style/00-index.md) |
| 在自己的项目中长期使用 GALHCG | [目标项目 Agent 约定](agentsForOther.md)与[安装说明](AGENTSREADME.md) |
| 参与开发或查看历史验证记录 | [开发与验证说明](docs/development.md) |

## 服务边界

- 图内摘要、文件映射和保存的 freshness 用于导航。确认实现时读取当前源码、测试和正式文档。
- `graph_health` 提供局部只读诊断。`graph_edit` 修改语义地图，默认预览，显式提交同一批变更及预览返回的修订。
- Simple 的项目初始化、清单刷新和当前依据核验需显式启用 `--enable-admin`。刷新只更新文件元数据清单，语义节点及其映射由地图编辑管理。
- SQLite 保存清单、语义条目与版本凭据。源码正文来自本机文件系统。项目身份以工作目录和返回的项目根匹配为准。

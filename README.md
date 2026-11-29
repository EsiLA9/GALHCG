# GALHCG｜项目地图与源码导航 MCP

新的调查主线可使用 `--tool-profile simple`：项目 → 搜索 → 节点/关系 → 源码。七个入口与按需管理配置见 [渐进式界面](docs/mcp-progressive-interface.md)。不加参数仍使用下文的 legacy 接入方式。

GALHCG 是一个本地 MCP 服务和语义审阅界面，帮助 Coding Agent 与开发者浏览、搜索、预览本地项目，并按需维护轻量语义地图。它使用本机文件系统与 SQLite 索引，不会把源码正文保存进索引。

**这是本地运行的 stdio MCP，不是 GitHub 上可直接调用的远程 API。** 初次从仓库页面了解本项目的 Agent，请从[快速接入指南](docs/quickstart.md)开始；如果客户端已经连接 GALHCG 工具组，可直接按下面的流程开始查询。

## 第一次调用

如果你从另一个项目进入此仓库，先遵守那个项目自己的 `AGENTS.md` 和适用约定；此页只说明 GALHCG 服务的接入与调用。

先用当前任务的绝对工作目录解析项目身份：

```text
resolve_project(workspace_path="<当前任务工作目录的绝对路径>")
```

核对返回的 `workspace_path` 和 `root_path`，再把返回的 `project_id` 显式传给后续项目调用：

```text
overview(project_id="<已核对的 project_id>")
search(mode="map", query="<主题关键词>", node_types=["Concept", "Module"], project_id="<同一 project_id>")
map_view(node_id="<搜索结果的 node_id>", view="files", project_id="<同一 project_id>")
preview(path="<map_view 或源码搜索返回的项目内路径>", project_id="<同一 project_id>")
```

项目 ID、节点 ID 和文件 ID 都属于各自项目空间；不要通过名字猜 ID，也不要从另一个项目复制。若当前工作目录未登记，先看[快速接入指南](docs/quickstart.md)里的静态配置或授权初始化流程。

## 你要做什么？

| 目标 | 从这里开始 |
| --- | --- |
| 连接服务并查询 GALHCG 或其他本地项目 | [快速接入与首次调用](docs/quickstart.md) |
| 查工具参数、分页行为、索引边界或语义图写入流程 | [MCP 工具与行为参考](docs/tool-reference.md) |
| 使用本地审阅界面、备份索引或导出报告 | [本地界面、备份与导出](docs/operations.md) |
| 设计或修改本地审阅界面 | [前端设计知识](ui-style/00-index.md) |
| 在自己的项目中长期使用 GALHCG | [目标项目 Agent 约定](agentsForOther.md)与[安装说明](AGENTSREADME.md) |
| 参与开发或查看历史验证记录 | [开发与验证说明](docs/development.md) |

## 服务边界

- 浏览、搜索、预览和地图查询是导航操作；源码事实仍要以实际文件、测试和项目文档为准。
- `refresh` 更新 SQLite 中的文件元数据清单，不重建语义概念；`directory` 必须是目录。筛选单个文件时，将其项目根相对路径放在 `include`，例如 `directory="docs"`、`include=["docs/guide.md"]`；过滤不保证只扫描该文件。`update_map` 修改语义地图。详见[工具参考](docs/tool-reference.md)。
- 语义查询可按生命周期筛选；`map_inventory` 可复用项目显式保存的命名清单范围。`audit_map_quality`、`list_freshness_owners` 和 `plan_path_migration` 提供只读审阅与迁移准备，不代替源码核验或授权写图。
- 服务索引保存路径、文件元数据、语义条目和版本凭据，不保存源码正文。MCP 浏览与刷新不会修改目标项目文件。
- 项目身份必须由工作目录与服务返回的根目录匹配确认。除了项目发现、路径匹配和显式初始化入口外，项目绑定工具都要求显式提供已核对的 `project_id`。

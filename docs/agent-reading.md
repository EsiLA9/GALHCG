# GALHCG · 外部 Agent 只读使用指南

先读[接入指引](agent-project-instructions.md)。本页面向已安装或获准连接 GALHCG 的 Agent。工程知识帮你找入口，源码和项目正式资料提供本次调查的实际依据。

## 1. 连接和确认项目

本地 MCP 使用 stdio，启动命令填安装环境内 `project-preview-mcp` 的绝对路径。项目登记由本机管理者通过 `project-preview-mcp project add/list` 管理。显式配置了 `--data-dir` 时，客户端与浏览器审阅台应连接同一数据目录。按管理者配置使用 `--allow-root`。

调用 `graph_project(workspace_path=当前绝对目录)`，核对 `root` 与正在工作的工程一致。用响应的 `project_id` 继续。有明确调查主题时，顶层模块页只需阅读直接相关部分。项目未登记、根不可访问或客户端缺少工具时，报告具体问题，并用目标项目已有的本地资料继续可行的调查。

工具示例使用 `galhcg`，它是 GALHCG 自身的项目 ID。对其他工程使用它自己的登记结果。碰到工具列表与示例字段不同，使用实际注册的 schema。

## 2. 把问题变成查询

| 手上的线索 | 用法 |
| --- | --- |
| 项目术语、缩写或共享叫法 | `graph_search(target="graph", match="names")`。比较正式名、归属和别名语境，多义词逐个核对。 |
| 已知正式概念名 | `graph_inspect(name=...)`。先读卡片，再按问题读取 `children`、`relations` 或 `files`。 |
| 想快速看一个或几个焦点 | `graph_search(view="observation")` 读取搜索首屏。已知多个正式名时用 `graph_inspect(view="observation", names=[...])`，按返回的提示续读。 |
| 已知文件，想查谁映射它 | `graph_inspect(view="files", path=...)`。同一文件可能对应多个 Concept。 |
| 已知文件名或代码字面词 | `graph_search(target="path")` 或 `graph_search(target="source")`。能确定时用 `directory` 缩小范围。 |
| 已知当前文件或源码映射 | `graph_read(path=..., start_line=..., line_count=...)`，或用字面 `symbol` 定位；多个匹配按实际行号继续读。目录用 `kind="directory"`，多文件用 `kind="batch"`。 |
| 想知道哪些映射需要核对 | `graph_health(check="attention")` 看简短提示；用 `check="changed"` 针对相关正式名或路径观察实际变化。 |

例如，要查 GALHCG 怎样识别正式工作文件，可这样逐步核对。

~~~text
graph_search(project_id="galhcg", query="Work Monitor", view="observation")
graph_inspect(project_id="galhcg", name="Work File Contract", view="files")
graph_read(project_id="galhcg", path="src/project_preview/work_monitor.py", symbol="class WorkScan")
~~~

搜索观察用于首屏，省略 `limit`、`offset` 与 `hits`。按回复给出的调用参数继续读候选或卡片。要通过源码解释行为，再核对关键声明、调用方和测试。映射行的角色和字面符号是导航线索，实际内容以本次读取为准。

## 3. 查 Initiative、Task 和公开 Focus

`work_monitor` 与工程图各自读取自己的数据。先取概览，再读需要的工作项。

~~~text
work_monitor(project_id="galhcg", view="overview")
work_monitor(project_id="galhcg", view="initiative", id="graph-maintenance")
work_monitor(project_id="galhcg", view="task", id="task-0004")
work_monitor(project_id="galhcg", view="diagnostics")
~~~

- 概览包含 Initiative、未归组 Task、正式任务状态计数、公开 Focus 和诊断摘要。`configured: false` 表示当前工作树未采用这套合同。Focus 可表示已选择、未选择、缺失、无效、不可读或引用无法确认。
- Initiative 详情提供正文和按清单排序的成员。Task 详情按稳定 ID 定位当前路径，返回正式状态和全部收录组。重复 ID 或缺失文件应按诊断处理。Windows 路径也使用项目相对路径和 `/`。
- 按需用 `view="archive"` 查询归档目录，用 `view="archive_task"` 和返回的 Task ID 读取正文。归档目录有独立快照，历史归属按归档记录读取。项目可提供 `ai/archive/tasks.zip` 或兼容的 `ai/archive/history.zip`。若客户端的 `work_monitor` schema 暂未列出归档视图，按目标项目现有归档入口核对。
- 阅读更多设计资料时，使用可确认的项目相对路径调用 `graph_read`。浏览器工作目录会预读 Initiative 文件树，并支持 Markdown、解析后的 Obsidian 链接和打开正文时的缓存。这些是本地审阅台能力，Agent 从 MCP 按路径查询即可。

正式任务文件、状态与 Focus 由目标项目自己的维护流程管理。读到一个 Task 或 Focus 后，应按当前授权决定是否调查或施工。跨项目查阅时，逐个确认并使用已登记的项目身份。

## 4. 分页、变化与交付

| 结果 | 续读方法 |
| --- | --- |
| 图候选、顶层模块、直接列表、健康结果 | 保留原查询范围，用返回的 `next_offset` 作 `offset`，带回同次 `revision`。卡片的 `more` 是各组提示，转到独立列表从首屏读取。收到 `revision_conflict` 后重读相关图结果。 |
| 实际磁盘文件搜索 | 用 `next_after` 作 `after`，保留原查询和目录。磁盘查找可能跨页遇到编辑，关键命中需复读。 |
| 正文、实际目录、批读 | 正文用 `next_start_line` 作 `start_line`。目录与批读用 `next_offset`，批读要单独核对每项的结果与正文续读位置。 |
| 工作概览、详情、诊断和归档 | 用返回的 `next_offset` 作 `offset`，传同一查询的 `snapshot`。详情按 Markdown 字符续读。遇到 `snapshot_changed` 后从对应视图的首屏重读。 |

图 `revision`、工作 `snapshot` 和 Git HEAD 记录的是不同事实。关注 `ok`、`complete`、`partial`、预算提示和单项错误，只对实际覆盖的范围下结论。遇到路径排除、超限或无权限时如实说明。交付报告写清调查范围、关键正式名或 Task ID、核对过的路径和仍待确认的事项。

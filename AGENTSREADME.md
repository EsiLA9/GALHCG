# 将 GALHCG 使用约定加入其他项目

本组合供已连接 GALHCG MCP 的其他项目使用：

- 第一次连接、选择静态/动态项目接入方式和首轮工具调用，先看[快速接入指南](docs/quickstart.md)。
- simple 七工具参数、分页与编辑边界见[渐进式界面](docs/mcp-progressive-interface.md)；legacy 参数见[工具与行为参考](docs/tool-reference.md)。
- 本仓库 README 是公开入口；这里的步骤只负责把 Agent 使用约定安装到目标项目，不会替目标客户端配置或连接 MCP。

- [agentsForOther.md](agentsForOther.md)：插入目标 AGENTS.md 的短首读规则，不硬编码项目 ID、工具前缀或本仓库任务规则。
- [Agent 维护指南](docs/agent-maintenance.md)：单独安装为目标项目根的 `.galhcg/agent-maintenance.md`，回填、纠错、删图、迁移或结构整理时才读取，不将全文插入 AGENTS.md。
- 本文件：一次性合并步骤与可交给 Agent 的安装指令，不属于要插入的正文。
- [GALHCG Agent 接入片段.md](GALHCG%20Agent%20接入片段.md)：旧文件名的兼容入口，统一指向上述正文。

## 一次性合并

1. 确认当前目标项目及其实际根目录。读取目标已有的 AGENTS.md 和相关适用规则，再取得 agentsForOther.md 与 docs/agent-maintenance.md 两份源文件。
2. 若目标 AGENTS.md 不存在，创建它；否则保留原有内容，将正文作为“GALHCG 项目地图”一节插入。已有同名或等效章节时更新、合并为一份，不重复追加，不改写无关规则。
3. 只插入短正文；按目标结构调整标题层级，保留 simple/legacy 模式识别、项目确认、初始化授权、只读查询、分页和写入边界。维护指南单独复制到目标项目根 `.galhcg/agent-maintenance.md`，核对客户 Agent 可按需读取；指南可独立使用，无需复制本仓库其他文档。不改变项目忽略规则，不复制 GALHCG 自身完整 AGENTS.md。
4. 不填入本仓库的路径、default、示例 ID、Concept/File ID 或其他项目的归档排除规则；身份由目标工作目录与 MCP 返回根目录匹配确定。
5. 升级已有章节时合并为短规则，详细约定移入配套指南，保留目标项目自己的补充。指南若已有不同用途内容，不整份覆盖，按内容合并或改用明确的新位置，并同步片段路径。
6. 读回检查章节有无重复、原规则是否保留、指南路径相对项目根是否正确且可读取，报告两份目标文件。缺少指南源文件时说明安装不完整，不编造其内容；查询仍可进行。安装不表示已登记项目、建立清单或构建语义图。

## 可交给目标项目 Agent 的指令

```text
请在当前目标项目中安装 GALHCG MCP 使用约定。

读取我提供的 agentsForOther.md、docs/agent-maintenance.md 及目标项目现有 AGENTS.md；源文件无法访问时使用我明确提供的相同内容。把短正文幂等地合并为“GALHCG 项目地图”一节，AGENTS.md 不存在则创建。维护指南另存为项目根的 .galhcg/agent-maintenance.md，按需读取，不把全文塞入 AGENTS.md。保留其他项目规则，已有章节合并更新，不重复追加；只按目标结构调整标题层级。配套指南若已有其他内容，保留并合并，必要时改用新位置并同步正文路径。

不要复制 GALHCG 自身完整 AGENTS.md，不硬编码 GALHCG 仓库路径、default、其他项目 ID、节点 ID 或目录排除规则。安装仅修改目标 AGENTS.md 与配套维护指南；不要据此登记项目、扫描文件、写语义图、记录 freshness 或改变 MCP 服务配置。

完成后读回两份目标文件，核对短章节、原有规则和指南访问路径，并报告文件位置与修改结果。指南源文件缺失时明确说明，不自行编造维护细则。
```

目标 Agent 无法访问本仓库时，提供短正文与维护指南两份文件；短正文可粘贴，指南作为按需读取的配套文件提供。日常查询只需短规则，不加载维护全文、GALHCG 的任务索引或归档。

## 接入条件与首次使用

目标客户端须已连接 GALHCG MCP，实际工具以客户端提供的 schema 为准。选择渐进式界面时，服务启动参数使用 `--tool-profile simple` 并重新连接；未指定 profile 时仍为 legacy。安装文档本身不更改连接配置，也不部署服务。

simple 首次访问：明确绝对工作目录 → `graph_project(workspace_path=...)` → 核对根目录与返回 ID → `graph_search/graph_inspect` → `graph_read`。legacy 首次访问：工作目录 → `resolve_project` → 核对身份 → `overview` → 旧工具导航与读取。每次后续项目调用都显式传返回 ID，不把 GALHCG 仓库自身的 ID 移植到目标项目。

simple 默认只注册七工具；`initialize_project/refresh/verify_freshness` 缺席属于正常配置，不代表版本过旧。管理入口须服务显式使用 `--enable-admin` 并重连，`graph_help` 不会解锁。没有任何 GALHCG 工具时才先排查连接。只有未登记、任务授权接入且初始化工具可用时，才对明确项目根先 dry-run、核对后正式初始化；不得借用另一项目或为绕过诊断自行更改配置。

七工具已含可写图的 graph_edit 和只读迁移盘点 graph_health(check="migration")，缺少 admin 不会阻塞全部维护。Agent 应继续已授权的依据核对、迁移影响盘点和变更计划；不依赖刷新的修改可按 plan/apply 提交。只有新路径需纳入清单、初始化或保存核验观察等具体步骤才报告管理能力阻塞；不得猜造 File ID。启用管理入口时在原参数基础上追加开关，保留项目、数据目录和允许根范围，重连后重新核对身份与修订。

项目已登记、清单已扫描、空图根已创建与人工语义内容已建立是不同结果。refresh、verify_freshness 与 graph_edit 的 apply（legacy 为 update_map 提交）分别修改清单、核验观察与语义地图。simple 编辑先 plan，完整有效后显式 apply 同一 changes 和 expected_revision；查询或安装说明不授权上述写入。目标项目已有旧章节时应按本版升级，避免混用工具。

项目入口见 [README](README.md)，连接与首调见[快速接入指南](docs/quickstart.md)，工具行为见[参考手册](docs/tool-reference.md)，本地界面和数据操作见[运维说明](docs/operations.md)；GALHCG 自身维护规则见 [AGENTS.md](AGENTS.md)。这些链接用于本仓库阅读，不随插入正文复制到其他项目。

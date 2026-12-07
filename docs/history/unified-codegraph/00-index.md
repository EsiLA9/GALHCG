# 00 · 交付索引

## 公共规格（先读）

- [00-design](spec/00-design.md)：产品决策、现有实现去留、技术形态。
- [01-data-contract](spec/01-data-contract.md)：四表、实体关系、字段约束、实际 SQL。
- [02-lifecycle](spec/02-lifecycle.md)：项目、节点、别名、关系、映射、复核及事务生命周期。
- [03-mcp-contract](spec/03-mcp-contract.md)：六工具闭合协议、UI/CLI 接线和错误合同。
- [04-fixture-and-acceptance](spec/04-fixture-and-acceptance.md)：真实固定样本、测试矩阵与端到端验收。
- [05-semantic-content-design](spec/05-semantic-content-design.md)：Module/Concept 内容书写、八大模块 DFS 样例（不是软件遍历任务）。
- [06-language-and-concepts](spec/06-language-and-concepts.md)：统一术语、歧义及人机沟通的具体设计。
- [07-progressive-observation](spec/07-progressive-observation.md) 定义下一阶段的连续文本观察、焦点与邻居矩阵，以及纯图认知验收。
- [08-search-reading-review](spec/08-search-reading-review.md) 汇总 ACProgram 实用反馈，记录已批准的 V03 搜索接续行为、A/B/C 样例和验收矩阵。
- [固定数据](../../../tests/fixtures/unified-codegraph/graph-create.json) / [SQL](../../../tests/fixtures/unified-codegraph/schema.sql) / [项目源码](../../../tests/fixtures/unified-codegraph/DemoGame/README.md)。

## 任务与依赖

| Task | 交付 | 依赖 | 状态 |
|---|---|---|---|
| [U01](tasks/U01-project-store-files.task.md) | 项目登记、新库、安全文件层 | 无 | 已完成 |
| [U02](tasks/U02-nodes-aliases.task.md) | 唯一名称、模块树、语境别名 | U01 | 已完成 |
| [U03](tasks/U03-relations-sources.task.md) | 横向边、文件/符号映射 | U02 | 已完成 |
| [U04](tasks/U04-edit-transaction.task.md) | 单一原子改图、复核失效、可选预览 | U03 | 已完成 |
| [U05](tasks/U05-search-language.task.md) | 统一工程与语言检索 | U03 | 已完成 |
| [U06](tasks/U06-inspect-neighborhood.task.md) | 项目根、概念卡、直接邻域 | U03 | 已完成 |
| [U07](tasks/U07-source-read.task.md) | 路径、源码、符号与批读 | U01 | 已完成 |
| [U08](tasks/U08-review-health.task.md) | 显式复核、变化检查、局部提示 | U04,U07 | 已完成 |
| [U09](tasks/U09-mcp.task.md) | 六工具 stdio、单一协议 | U04–U08 | 已完成 |
| [U10](tasks/U10-ui.task.md) | 人类浏览、搜索、语境、图编辑与复核 | U04–U08 | 已完成 |
| [U11](tasks/U11-final-retirement.task.md) | 实际工程建图与协议验收、退役旧路径 | U09,U10 | 仓库和本机接入已验收，待独立复核 |

推荐 U01 后先 U02→U03→U04，U07 可并行。U05/U06 可在 U03 后并行读取同一合同；U08 在写事务完成后接入 review。U04–U07 就绪后，可用 U09 的隔离 stdio 测试入口先验证搜索、卡片、源码；完整六工具验收仍等 U08。U09 与 U10 共用业务入口；U11 不承担未完成的大规模功能。简单 Task 不强制等长，U10 内分浏览/编辑/复核三个可验收 Step。涉及同一源码文件并行时先安排唯一写入人，不能直接同时提交冲突改动。

## 关键检查点

1. U04：从新项目实际建立一张包含上下层级、带语境别名、关系和文件映射的图，重启读回；同名拒绝、改名保边、批次失败回滚。
2. U05–U08：人类用语或代码符号均能导向同一节点；卡片即有必要的邻域与源码入口；真实文件变更能发现而不自动改知识。
3. U09/U10：Agent 与浏览器共用查询和提交合同，互相看到对方的修改。`保存` 歧义由候选上下文解释，而非另开词表。
4. U11：新库独立启动，旧库未改，旧协议和独立 Terms 退出，真实 stdio 与浏览器走通。检查点不以本包编号数量衡量进度。

## 记录

每个 Task 正文末记录本地 HEAD/变更文件/实际测试结果/待处理范围；完成后更新本索引。不得预先标完成。遇到合同错误时修改公共 spec 和受影响 Task，并记录为什么；不要创建临时替代 API 作为最终结果。

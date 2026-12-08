# 验收自描述阅读与维护链路

ID：task-0022
状态：已完成
提出日期：2026-12-08
归档日期：2026-12-08

## 问题与目标

通过陌生读者的真实调查和连续浏览操作，验证 GALHCG 能否用自己的图定位和解释工程职责，并复核实际调整后的行为。

## 施工与边界

第一步按 [SA07 验收矩阵](../../initiatives/self-describing-architecture/execution-plan.md#sa07--人机阅读与工程维护整体验收) 用本机 GALHCG 图记录项目概览、名称消歧、符号读取和多中心观察。按实际改动运行 Python、MCP stdio 和真实浏览器验证，沿用 `verification/codegraph-live.py` 与 `verification/codegraph-browser.cjs`。在本 Task 记录各探针、调用范围、Git HEAD、图修订、实际证据及仍待负责人裁定的事项。

## 验收

- [x] 陌生读者仅借当前图定位主要职责、事实来源及关键消费者，能调查公共卡片和左栏折叠两类维护问题。
- [x] 五种图与普通工作标签通过连续操作，检查深层定位、分页、共享终点、视口、项目切换和文件变化。
- [x] MCP、HTTP、SQLite、安全文件访问及工作合同通过定向核对。真实源码入口、图映射与现行说明一致。

## 进度与结果

阶段依据为 [Initiative 正文](../../initiatives/self-describing-architecture/README.md)及 [SA07 阶段方案](../../initiatives/self-describing-architecture/execution-plan.md)。

## 施工与验收结果

2026-12-08 完成。工程实现基线为 Git `3a8ce16`，本机自描述图修订为 12。使用实际项目的新 MCP stdio 会话从 `graph_project` 确认八个职责模块，在 `graph_search(match="names")` 通过「公共卡片」与「左栏折叠」找到正式概念及实现，再由 `graph_read` 读取 `createGraphCard`、`revealPane`。「Focus」返回 `Hierarchy Focus` 和 `Public Focus`，分别是工程图定位与工作文件公开选择。「revision」「源码反查」分别命中 `Graph Revision` 和 `File Reverse Graph`。

多中心观察分别比较 `Path Projection / Graph Renderer / Graph Element Cards` 和 `Graph Revision / File Baseline / Work Snapshot`，两组都读到第二页。标准渲染路径与卡片构造可直接到源码定位。图修订、已复核摘要与工作快照有独立的数据来源。此为从图入手的只读探针，未另开陌生 Agent 模拟。

Python 共运行 57 项，56 项通过，1 项因 Windows 当前账户无法创建符号链接跳过。真实 stdio 及 Edge 完整脚本通过，覆盖五种图、栏目操作、标签恢复、文件变化、修订冲突、项目切换、共享文件终点、工作目录和只读归档。实际 AronaClicker 样本读取 2 个 Initiative、10 个 Task 和归档 Task `task-0333`。SQLite 快检、外键核对、图质量与正式工作诊断通过。

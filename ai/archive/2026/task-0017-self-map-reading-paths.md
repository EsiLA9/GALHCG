# 补齐自描述图的调查路径

ID：task-0017
状态：已完成
提出日期：2026-12-08

## 问题与目标

在 SA01 的概要上补充支持实际调查的语境别名、横向关系和可读源码符号，让读者能跨职责解释行为及影响范围。

## 施工与边界

第一步用现有图尝试 [SA02 六条探针](../../initiatives/self-describing-architecture/execution-plan.md#sa02--图谱深读能力与实际代码入口)，再核对 `paths.py`、`ui.py`、`graph-view.js`、`browse-instances.js` 等实际入口。用 `graph_read` 确认长文件里的字面符号，按用途设置映射角色，按实际依赖登记边。源码核对后的复核使用独立批次。

## 验收

- [x] 能从搜索定位层级投影与公共卡片，能区分两个 Focus、图修订、文件基线及工作快照。
- [x] 能调查同一文件的多个图中位置及同一 Task 被多个 Initiative 收录的原因。
- [x] 记录实际调用、续页、符号命中和未覆盖内容。

## 进度与结果

已完成，归档于 2026-12-08。修订 6 新增阅读概念与语境别名，修订 7 增加解释真实调用或语境的关系。修订 8 对 Work Monitor 核心事实和 Browse Instances 独立复核，修订 9 完善 32 个源码入口的映射注记，修订 10 重新复核这六个直接受到映射改动的概念。其他概念按实际情况保留原复核状态。见 [图变更记录](../../initiatives/self-describing-architecture/graph-batches.json)。

| 调查 | 实际读回结果 |
| --- | --- |
| 搜索命中怎样变成层级图 | 名称查询命中 Search Projection。卡片关联 Graph Search、Hierarchy Paths 与 Path Projection。可读取 `drawProjection`、`hierarchy_paths`、`pathScene`。 |
| 如何修改公用图卡片 | 「图卡片」定位 Graph Element Cards，能读取 `createGraphCard`。查询 `card` 同时返回 Concept Cards 和 Graph Element Cards。Graph Renderer 连接共用构造入口与场景。 |
| Focus 的含义 | 精确别名查到 Hierarchy Focus 与 Public Focus，分别能读取 `locateHierarchy`、`WorkScan.focus` 的行为。 |
| 源码变化为何不等于图修订 | `revision` 定位 Graph Revision，经关系找到 File Baseline 和 Work Snapshot，基线又关联 Live Read Guard。 |
| 同一个文件为何有多个图中位置 | 「源码反查」进入 File Reverse Graph，经 Path Projection 到 Graph Resource and Placement。对 `graph-view.js` 反查读到 8 个映射，分两页。 |
| 多 Initiative 收录同一 Task | 「多归属」定位 Initiative Membership，其正式父项 Work File Contract、Task Identity 和浏览器 Work Reading 都可继续读取。定向验证包含跨组收录与组合 Focus 的样例。 |

通过 MCP 实际执行 7 个精确名称或别名查询，读取 22 张卡片，并核对新映射的字面符号。项目模块和 Graph Reading 子项都以每页 3 项续读。映射增补后，修订 10 的质量检查无结果。覆盖范围为这些调查路径，完整图行为及独立陌生读者验收留给 SA07。

# 整理图阅读与工作台协调边界

ID：task-0020
状态：待处理
提出日期：2026-12-08

## 问题与目标

`codegraph-workspace.js` 同时协调项目、请求、浏览实例、搜索和层级定位、Inspector 及布局。根据 SA03 的裁定明确独立职责及状态所有者。

## 施工与边界

第一步沿 `bindDrag`、`paneMetrics` 和 `measurePanes` 列出现有栏宽与折叠状态的消费者，再把尺寸和把手职责移入同一布局控制入口。保留工作台现有实例协调、请求及恢复路径。同步受影响的实际图映射。

## 验收

- [ ] 实际浏览器通过搜索、汇总、定位、关系调查、返回和源码阅读。
- [ ] 快速请求、切项目、关闭恢复、分页与编辑刷新时，迟到结果不会覆盖当前内容。
- [ ] 工作目录展开与滚动、跨组 Task 标签复用、公开 Focus 与工作快照继续遵循现行合同。

## 进度与结果

待办。阶段依据为 [Initiative 正文](../initiatives/self-describing-architecture/README.md)及 [SA05 阶段方案](../initiatives/self-describing-architecture/execution-plan.md)。

## SA03 裁定（2026-12-08）

已完成 [边界调查](../archive/2026/task-0018-architecture-boundary-review.md)。本 Task 范围收敛为提取工作台左右栏布局控制。布局模块拥有首选栏宽、折叠状态、把手和尺寸测量。工作台传入布局及源码面板可见性所需的实际条件，保留轨道状态与目录滚动。项目请求、图搜索和聚焦、Inspector 分页、provider 挂载与捕获恢复继续由现有工作台协调。施工按上面的连续阅读和迟到响应场景回归。后续若发现可验收的独立阅读边界，另立裁定。

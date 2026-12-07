# 验收自描述阅读与维护链路

ID：task-0022
状态：待处理
提出日期：2026-12-08

## 问题与目标

通过陌生读者的真实调查和连续浏览操作，验证 GALHCG 能否用自己的图定位和解释工程职责，并复核实际调整后的行为。

## 施工与边界

第一步按 [SA07 验收矩阵](../initiatives/self-describing-architecture/execution-plan.md#sa07--人机阅读与工程维护整体验收) 用本机 GALHCG 图记录项目概览、名称消歧、符号读取和多中心观察。按实际改动运行 Python、MCP stdio 和真实浏览器验证，沿用 `verification/codegraph-live.py` 与 `verification/codegraph-browser.cjs`。在本 Task 记录各探针、调用范围、Git HEAD、图修订、实际证据及仍待负责人裁定的事项。

## 验收

- [ ] 陌生读者仅借当前图定位主要职责、事实来源及关键消费者，能调查公共卡片和左栏折叠两类维护问题。
- [ ] 五种图与普通工作标签通过连续操作，检查深层定位、分页、共享终点、视口、项目切换和文件变化。
- [ ] MCP、HTTP、SQLite、安全文件访问及工作合同通过定向核对。真实源码入口、图映射与现行说明一致。

## 进度与结果

待办。阶段依据为 [Initiative 正文](../initiatives/self-describing-architecture/README.md)及 [SA07 阶段方案](../initiatives/self-describing-architecture/execution-plan.md)。

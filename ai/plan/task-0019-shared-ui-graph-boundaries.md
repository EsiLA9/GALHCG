# 整理公共 UI 与统一图形实现边界

ID：task-0019
状态：待处理
提出日期：2026-12-08

## 问题与目标

目录、标签、工作阅读等目前从 `graph-view.js` 引用 `button`、`element`、`directoryRow` 等基础函数。同文件还承载 `createGraphCard`、`graphRenderer`、`pathScene` 与图阅读控制。

## 施工与边界

以 SA03 的裁定为前置。第一步列出基础控件和渲染入口的真实消费者，再移动确认适合独立的实现并同步调用方。裁定后确定文件划分。检查 `codegraph/ui.py` 的 `ASSETS`、发行包、热重载和验证脚本。同步受影响图映射，处理实际复核状态。

## 验收

- [ ] 五类场景继续共享卡片、布局、边和视口，搜索与反查共用 `pathScene`。
- [ ] 实际浏览器验证折线、测量、缩放、平移、定位、共享终点、分页和焦点。确认资源可加载及监听正常释放。
- [ ] 按 SA03 裁定消除非图控件对图业务的依赖，检查迁移后的代码入口与图映射。

## 进度与结果

待办。阶段依据为 [Initiative 正文](../initiatives/self-describing-architecture/README.md)及 [SA04 阶段方案](../initiatives/self-describing-architecture/execution-plan.md)。

## SA03 裁定（2026-12-08）

已完成 [边界调查](../archive/2026/task-0018-architecture-boundary-review.md)。实际施工分两步。先将工作目录、文件目录、标签和维护面板使用的通用 DOM、图标及目录行移到公共 UI 模块。再将卡片、renderer 与共用路径构造放入同一公共渲染模块，图阅读装配继续负责具体场景。保留 renderer 接口和文件反查的释放时机。当前不用给卡片、视口或路径构造分别新增模块。检查现有浏览器路由、静态资源白名单、发行包及热刷新。

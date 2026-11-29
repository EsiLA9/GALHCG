# 画布与浮动卡片

## 全画布关系图

- 作用：将当前局部关系图作为主要工作区，并在同一滚动容器中浏览节点与关系。
- 复用入口：`src/project_preview/static/index.html` 的 `#graph-stage`；平移状态由 `src/project_preview/static/app.js` 的 `bindGraphPanning()` 更新。
- 交互：鼠标中键或空白处拖动平移；节点按钮保留左键选择；触屏保留原生滚动。
- 状态：当前实现；图节点或连线变化只更新图区域。

## Program 平铺卡片流

- 作用：在忽略层级的多列卡片流中浏览项目根下可达的 Project、Module 与 Concept；按需追加分页。
- 复用入口：`#flat-stream` / `#flat-cards` 使用 `createGraphCard()`、`updateGraphCard()`；数据来自 `/api/traverse` 的 `contains` 分页。
- 交互：点卡片调用 `selectNode()`，更新现有 `#node-inspector`；平铺流继续显示并保留滚动位置。
- 更新：新增页按节点 ID 追加或更新卡片，保留已有卡片身份和流滚动位置；选中状态同步到卡片与右侧检查器。
- 状态：当前实现，待验收。

## 左右浮动侧卡

- 作用：概念导航与节点检查器叠放于画布两侧，分别收缩以释放空间。
- 复用入口：`#concept-navigator`、`#node-inspector` 与其 `#navigator-toggle`、`#inspector-toggle`。
- 交互：通过 class 与 `aria-expanded` 切换可见状态；不重建卡片内容或主画布。
- 状态：当前实现；窄屏默认收缩，用户可独立展开。

## 可收缩的顶部设置栏

- 作用：收起标题和图形设置，释放画布空间，同时让关系图继续显示。
- 复用入口：`#map-panel` 与 `#map-toggle`。
- 交互：切换顶部栏 class 与 `aria-expanded`；画布 DOM、可见性和滚动位置保持原位。
- 状态：当前实现。

## 查询预览弹窗

- 作用：集中查看多个词组的独立查询反馈，保留关系图工作位置。
- 复用入口：`#ai-search-dialog` 使用现有 `.changes-sheet/header/list/footer`；输入表单与 `#ai-search-results` 是独立区域，搜索条目由 `makeAiSearchEntry()` 创建。
- 内容来源：本地 `/api/ai-search` 转交 MCP 共用 `ProgressiveRead.search`，保留名称、摘要、命中解释、查询边界和续页参数；不在 UI 推断未命中的全项目含义。
- 更新：新查询仅替换结果区；续页追加当前条目的 hits，状态只做 behavior 更新，输入节点、画布、无关条目和已有命中节点保持 identity。结果区单独滚动；关闭弹窗后可返回，切项目清空并隔离旧请求。
- 状态：当前实现；用户体验待验收。

## 语义图编辑计划弹窗

- 作用：在节点检查器中维护语义节点和关系，先查看差异、级联影响与校验结果，再显式提交。
- 复用入口：节点操作位于 `#concept-inspector`；关系操作位于关联列表；表单和计划区共用 `#graph-edit-dialog` 的 `.changes-sheet`。
- 内容来源：`app.js` 持有当前编辑实体和 plan；`/api/graph-edit` 与 `/api/graph-transfer` 转交 `ProgressiveEdit`；文件目标通过 `/api/resolve-paths` 解析当前清单。Evidence 令牌留在服务端。
- 更新：表单、计划和确认区都在独立弹窗内；提交后重载当前检查器与关系图，并按需刷新已展开目录分支，保留画布滚动位置。关系转移一次处理一条边；冲突保留双方内容并阻止提交。
- 状态：当前实现，待验收。

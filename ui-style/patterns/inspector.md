# 检查器与文件预览

以下为源码核对的现状。检查器的固定宿主见 [index.html](../../src/project_preview/static/index.html)，渲染与选择入口见 [app.js](../../src/project_preview/static/app.js)，表面、源码区与浮层尺寸见 [app.css](../../src/project_preview/static/app.css)。

## 审阅区

- `#node-inspector` 共用 `#inspector-scroll`。`renderInspector()` 按已有项目、节点和路径状态切换空态、项目详情、Concept/Module 详情及原文区。项目详情将项目身份、索引范围和语义关联计数放在一起。节点详情先显示类型、依据状态、生命周期、名称、ID 和别名，再显示摘要、记录信息、关联文件、文件级依据和其他概念关系。
- `loadContext()` 使用 `/api/context`。`renderAssociations()` 显示 `maps_to` 导航及其角色，`renderEvidence()` 显示文件级依据与 freshness。“重新核验依据”是显式动作。两者各有自己的入口、计数与状态。节点和行内关系操作复用 [语义图编辑弹窗](dialogs.md#语义图编辑)。

## 原文预览

- `openSource(path, metadata)` 是画布 File 卡、关联文件、依据和查询结果进入原文的复用入口。`#source-inspector` 有路径、元数据、当前文件搜索、可键盘聚焦的源码区及分页工具。`openSource()` 切换路径时重置旧预览和搜索，并从首段开始读取。`loadPreview()` 与文件搜索序号隔离旧响应。
- 预览支持分页、文件内搜索、尾部和外部打开。路径、代码和行号使用等宽排版。`#source-lines` 高度为 120–300px，有自己的滚动区域。尾部行号受预算限制时显示对应反馈，文件内搜索不可用时仍可浏览源码。后端操作见 [本地界面操作](../../docs/operations.md)。

## 图卡关联文件预览

- 画布 Concept 卡在非触屏指针悬停或键盘聚焦时，经 `showCardFilePreview()` 打开复用的非模态 `#graph-file-preview`。它按图卡定位，最大宽度为 360px、最大高度为 380px，两者都受 viewport 约束，内部独立滚动。平铺卡沿用卡片外观和选择行为，当前没有这个悬浮入口。
- `ArrowDown` 可进入浮层，Escape 可关闭并回焦仍连接的图卡。指针移入浮层或焦点留在卡片、浮层时保留它。滚动时重算位置，锚点断开时关闭。基础动作包括打开单个文件、查看加载或失败状态，以及进入所选概念的完整文件视图。
- 映射结果按项目 ID 与节点 ID 缓存，当前节点已载入的映射可直接复用。共享 `openSource()` 打开源文件，`openAllConceptFiles()` 转入文件视图。`closeCardFilePreview()` 和 `invalidateCardFilePreviewCache()` 分别处理退出与缓存淘汰。

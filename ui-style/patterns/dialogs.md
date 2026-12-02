# 工具弹窗

## 当前图编辑与健康工具

采用 [codegraph.html](../../src/project_preview/static/codegraph.html) 中的固定对话框宿主，继续使用原生非模态 dialog 与现有纸色、边框及控件。工具以标题和操作表单开头，结果或确认随下方内容更新，关闭入口在工具溢出滚动时仍可达。编辑和图健康同时只显示一个；外部选择或切项目沿用当前编辑的未提交确认，编辑或复核提交中等待结果。

工具窗从双层顶栏下边缘起排布，沿用工作台的 5px 圆角、浅色固定标题和独立正文滚动。Ribbon 高度改变时重新对齐。普通关闭或 Escape 把焦点还给打开工具的按钮。由健康结果或复核文件打开源码时，工具暂时让出空间并保留结果，源码的「返回工具」恢复对话框与原文件按钮。健康关注节点直接进入概念检查器。工具表单、返回锚点及请求分别由 [graph-editor.js](../../src/project_preview/static/graph-editor.js) 与 [graph-health.js](../../src/project_preview/static/graph-health.js) 持有。

## 旧审阅台记录


以下为源码核对的现状。三个工具复用 [index.html](../../src/project_preview/static/index.html) 的原生 `dialog` 和 `.changes-sheet` 外壳。包含固定标题与关闭入口、独立滚动的结果区和工具自己的表单、状态或页尾。基准弹窗宽度上限 790px、常规高度上限 `min(88vh, 860px)`，AI 搜索宽度上限 900px。编辑表单桌面双列，620px 及以下改为单列。各变体对应 [app.css](../../src/project_preview/static/app.css) 的 `.changes-*`、`.ai-search-*` 和 `.graph-edit-*`。状态、事件与请求由 [app.js](../../src/project_preview/static/app.js) 持有。

## AI 搜索预览

- `#ai-search-dialog` 从项目顶栏打开并聚焦输入。表单和 `#ai-search-results` 是各自独立的区域。`runAiSearch()` 将最多八个词组交给 `/api/ai-search` 一次查询，`makeAiSearchEntry()` 创建结果条目。当前展示同一请求中各词组的去重并集，并在命中项显示触发词组。接口复用 `ProgressiveRead.search`，内容保留名称、摘要、命中解释、有效和未查询范围、预算状态及续页参数，查询域由用户选择。
- 新查询只替换结果区并重置该区域滚动位置。续页使用返回参数追加当前条目的 hits，状态在原节点更新。保留输入节点、画布、无关条目和已有命中节点。普通关闭后可返回结果，切项目清空并隔离旧请求。图候选经 `selectNode()` 打开，文件和正文命中经原文预览进入对应路径及行。
- 查询契约由 [test_ui_ai_search.py](../../tests/test_ui_ai_search.py) 覆盖，包括词组并集、续页、项目隔离和部分磁盘结果。实际关键词体验待用户验收。[AI 搜索操作说明](../../docs/operations.md#预览-ai-的关键词搜索)

## 文件变化

- `#changes-dialog` 按路径或当前过滤条件检查文件。依次显示筛选、加载或范围反馈、滚动列表和页尾续页。`renderChangeEntry()` 生成路径按钮、状态、刷新前后时间及依据 owner 列表。内容变化与缺失使用锈色强调，其余状态有独立文案和色阶。
- `loadChangesPage()` 读取 `/api/changes`。文件列表与单个文件的 owner 列表分别续页，有独立状态。`renderChanges()` 会重建列表区的条目，外层弹窗和滚动宿主保留。路径可打开原文，owner 可定位主体或发起显式重新核验。浏览变化与记录 freshness 是不同动作。[文件变化操作说明](../../docs/operations.md#本地语义审阅界面)

## 语义图编辑

- 节点新增从目录进入。`#concept-inspector` 的 `.node-actions` 放置节点编辑、删除和关系新增，关系行与关联文件区放置各自的操作。`openGraphEdit()` 将当前实体和操作交给 `#graph-edit-dialog`，表单、计划、确认和应用都在独立弹窗内。
- `app.js` 持有当前编辑实体和 plan。`/api/graph-edit` 与 `/api/graph-transfer` 转交 `ProgressiveEdit`，文件选择由 `/api/resolve-paths` 解析当前清单。Evidence 令牌留在服务端。先显示差异、级联影响与校验结果，再显式确认和提交。编辑字段变化会使旧计划失效。关系转移一次处理一条边，保留类型、方向、角色和 Evidence，发现冲突时保留双方内容并停在计划阶段。
- `refreshGraphAfterEdit()` 提交后刷新当前项目摘要、检查器和关系图，结构受影响时补读已展开的目录分支，平铺启用时更新平铺流。画布与平铺滚动位置在刷新前后保留。此功能待用户验收。[编辑操作说明](../../docs/operations.md#本地语义审阅界面)

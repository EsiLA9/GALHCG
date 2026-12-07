# 当前实现与统一图形合同

## 已核对的实际链路

| 消费者 | 当前数据与绘制 | 可继承的入口 |
| --- | --- | --- |
| Structure | `structureGraph()` 的 `nodeItem()` 从分支缓存构造已打开的树，源码位置键含 owner 与 path。`makeCard()`、`paint()` 管理 keyed DOM、键盘与分支控件。`draw()/measure()/placeGroup()` 量取 offsetWidth/Height，按深度求列宽并预留子项、源码、根分页及重试控件空间，单独绘制 SVG 折线。 | 根及分支加载、显式选中、同层切换、左右键与焦点回退、根/子项/源码独立续页，图编辑后的刷新和已有展开恢复。 |
| Observation | 同一模块内 `graphCard()` 与 `draw()` 维护另一组键值 DOM。CSS 用 220 × 96，JS 固定列位、116 步距和边端点。左侧是父级和被依赖，右侧是子项、依赖、相关与源码。`center()` 创建场景，`clearCenter()` 清理并还原 Structure。 | `loadNeighborhood()`、`updateMore()`、角色与关系回执、现有图层和 viewport。 |
| File Reverse | `drawPaths()` 按内部节点 ID 合并链、按路径合并文件终点，建 `reverse-column/reverse-card` 并整体替换 `reverse-world`，另测矩形绘制 SVG。字体加载后重画边。根与文件定位分别滚向左右边缘。 | 反查 API、角色预设和筛选、映射明细、文件状态和覆盖统计、续页与角色/已加载数/滚动恢复。 |

[结构与调查代码](../../../src/project_preview/static/graph-view.js) · [反查代码](../../../src/project_preview/static/file-reverse.js) · [画布和各卡片样式](../../../src/project_preview/static/codegraph.css) · [基础主题](../../../src/project_preview/static/app.css)

`cardText()` 共享层级及调查的文本子树，卡片外壳、动作和布局仍分开。HTML 提供 `graph-stage`、canvas、SVG 和节点层，Structure 与 Observation 已共用 `graphView()` 的缩放、滚动和空白区域拖动。独立文件反查由浏览实例挂到中栏。检查了工作区、实例、编辑、健康、源码、文件目录与 Work Monitor 的实际挂载和 SVG 调用，确认除此三处无正式图形消费者。目录图标、Inspector 与表单保留现有行为。旧样式和历史工作区说明里的平铺卡片目前无正式调用。

`codegraph-workspace.js` 的 `call()` 用项目 epoch、AbortController 和按项目/修订分区的恢复缓存；搜索和选择另有序号。实例更新由 `browseInstances()` 激活、保存和关闭；图状态捕获已有展开、查询、所选与视口。新的路径及布局异步结果还需检查具体场景身份和操作代次。编辑后 `afterCommit()` 处理修订及局部更新，Work Monitor 用独立工作快照。

[工作区](../../../src/project_preview/static/codegraph-workspace.js) · [实例](../../../src/project_preview/static/browse-instances.js) · [工作台挂载](../../../src/project_preview/static/codegraph.html)

## 工程数据与拟补足读取

- `graph_search(view="candidates")` 返回正式名、类型、直接父级、摘要、命中依据、歧义及修订，分页由 `complete/next_offset` 和输出预算决定。默认图候选未承诺全局准确总数。MCP 文本观察通过 `observation.py` 组织阅读内容，保留原合同。
- `graph_inspect(view="card")` 祖先以名称提供，深度超过 16 时保留首尾各 8，预算不足还会删节。children 按正式名排序并独立分页，files 同样可续。项目根使用 project 的 modules 分页。
- `nodes.ancestors()` 以项目约束的递归查询从顶向下返回实际祖先。反查另有事务内按内部 ID 缓存的父链遍历，输出完整 `nodes:[{id,name,type}]` 和映射元数据。反查的库存采样、可用性和图关系为不同事实。

[搜索](../../../src/project_preview/codegraph/search.py) · [检查器查询](../../../src/project_preview/codegraph/inspect.py) · [节点](../../../src/project_preview/codegraph/nodes.py) · [反查查询](../../../src/project_preview/codegraph/file_reverse.py) · [预算](../../../src/project_preview/codegraph/query.py) · [MCP 分发](../../../src/project_preview/codegraph/protocol.py)

搜索沿用原候选请求和排序，再以一次浏览器端批量查询补齐该页正式名的完整路径。按 project_id 和必带 revision 在事务内核对，复用已有祖先查询，可合并返回共享链。显式预算不足时可拆分目标批次或提供带同修订的完整路径续读，单条路径无法完整返回时报告失败。路径未完成时显示加载或重试，不画跳阶边。定位向同一浏览器读取域按正式名直接取完整路径和目标，已有 project/inspect 补兄弟、子项及映射。目标始终单独保留，兄弟页排除目标只影响展示，续页按原响应游标。读取接口取名及传输形状在相应 Task 核对后定稿，建议优先一个小型 `/api/hierarchy-paths` 供两者复用。继续沿用本地 HTTP 的 JSON、项目登记、令牌、校验和预算。

## 最小场景合同

```js
{
  projectId, revision,
  elements: [{key, resource: {kind, name, path}, content, presentation, state, actions}],
  edges: [{from, to, kind, note}],
  layout: {organization, groups}
}
```

- Resource 在当前项目和修订中以带类型的正式名、规范文件路径或项目根识别。反查的内部节点 ID 可作为同修订构建过程的合并键，对外选择仍走正式名。位置键由构建器按分支、关系角色或文件归并策略生成；同一文件在两个概念下分别放置，在反查可汇成一个终点。公共渲染按位置键更新 DOM，按资源执行动作。遇到改名、移动和删除，按新修订重构，只有实际编辑回执明确给出变动才迁移旧选择。场景仅在前端当前阅读中存在。
- 内容含标题、类型、摘要/路径、角色、命中依据或诊断。展示参数控制密度、换行、摘要行数和宽度。选中、命中、焦点和路径语境为独立维度。动作由业务入口传入，保留现有键盘选择、展开、文件打开和焦点回退。
- 边端点引用位置键。包含从真实父级到子项，映射从概念到文件，依赖从使用方到所依赖项，相关无方向。箭头、颜色和虚线沿现有主题表达；曲线、折线和共享主干属于几何。共享主干须保留不同语义边的可辨性。
- 创建或更新卡片后用实际布局尺寸计算列、分组、控件占位、连线和边界。层级、两侧分组及汇聚只决定列和分组安排。公共视口含滚动、拖动、锚点缩放、显露、居中和显式适配，实例分别保存视口。字体和尺寸变化触发带身份保护的重新测量。自然重绘、局部追加保留可见位置和键盘焦点。
- 维持工作台现有宿主。搜索实例区分查询、已加载候选与路径、选中资源、投影/聚焦/调查场景，以及各视口。搜索投影复用反查首用的路径合并器，合并前缀并保存命中事实。直接聚焦显露目标及邻近父级与首层子项，返回沿用原查询投影视口。

采用浏览器原有技术栈。新增静态模块时同步 `ui.py` 的 ASSETS、Git 白名单、打包和浏览器验证；现有包数据使用 `static/*.js`。仅提取真实消费者需要的接口。

## 基线验证入口

`verification/codegraph-browser.cjs` 的 `verifyStructure` 已覆盖长内容、原位开合、根/子项/源码分页、键盘、映射、视口保持、拖动/缩放和编辑刷新。`verifyBrowseInstances` 覆盖鼠标锚点、边同步、自身视口与实例恢复。`verifyFileDirectory` 覆盖角色、覆盖率、同一文件终点及两条映射边。`verifyWorkbench` 和 Work Monitor 验证覆盖宿主、轨道、标签和独立 Focus。现有服务的 HTTP/预算/深祖先基线见同名测试。后续以行为断言代替待删除 DOM 类名。

[浏览器回归](../../../verification/codegraph-browser.cjs) · [HTTP 测试](../../../tests/test_codegraph_ui.py) · [搜索测试](../../../tests/test_codegraph_search.py) · [Inspector 测试](../../../tests/test_codegraph_inspect.py) · [现行工作区约定](../../../ui-style/patterns/workspace.md)

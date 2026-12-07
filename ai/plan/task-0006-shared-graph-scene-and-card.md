# 公共图场景与图要素卡片

ID：task-0006
状态：待验收
提出日期：2026-12-07

## 交付与施工入口

从 `graph-view.js` 的 `cardText()`、`structureGraph.makeCard()/paint()` 开始。当前层级图用 article 包裹选择按钮和独立续页控件，调查另建 button 并复用文本元素，反查则另建 article。先使正式 Structure 生成带 projectId/revision 的场景元素，通过同一个卡片构造和更新入口接入现行测量及布局。第一阶段保留原布局，以真实 Structure 验证替换。

按共用合同实现资源类型与位置键。Project 用项目根，Module/Concept 用正式名，File 用规范路径。相同路径在不同 owner 下可有多个位置，避免名称/路径碰撞。结构卡片的行为、默认 Full 和当前主题继续使用。Compact 显示名、类型及必要标记，Summary 增加受限行数的摘要/路径及角色或命中依据，Full 自然换行。宽度、精度、选中/命中/焦点可组合。业务动作通过描述或回调提供；卡片提供按钮、aria 状态、焦点回退与状态区，业务请求留在结构构建端。保持同位置重绘的 DOM 身份。新增静态模块时更新 HTTP 白名单、打包核对及仓库白名单。

## 验收

- [x] 普通项目结构中的 Project、Module、Concept 和 File 使用公共卡片；同文件在两个归属中的位置键不同，打开的是同一实际路径。
- [x] Full 在实际层级图支持长内容和键盘，Compact 与 Summary 在同一 DOM 验证精度、宽度及叠加状态；浏览器验证源码返回、分支与各类分页。
- [x] 普通层级图只从公共入口创建卡片，结构分支继续提供动作。关系调查与反查由 0008、0009 迁移。

## 进度与交接

公共卡片沿用 article、主操作按钮与独立控件区，按位置键更新已有 DOM。结构分支继续持有请求、展开与重试状态。刷新期间保留原画面，重绘采用同修订的分支数据。保留当前层级图的尺寸测量、列布局和 SVG 几何，作为 0007 的接入起点。

Edge 浏览器回归通过，并在真实 GALHCG 图修订 4 用键盘展开到概念、打开映射源码并验证返回焦点。Python 测试 51 项通过、1 项跳过。后续在整体验收核对不同图之间的阅读感受。 [Initiative](../initiatives/unified-graph-reading/README.md) · [当前源码调查与共同合同](../initiatives/unified-graph-reading/design.md)

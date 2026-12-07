# 公共图场景与图要素卡片

ID：task-0006
状态：待处理
提出日期：2026-12-07

## 交付与施工入口

从 `graph-view.js` 的 `cardText()`、`structureGraph.makeCard()/paint()` 开始。当前层级图用 article 包裹选择按钮和独立续页控件，调查另建 button 并复用文本元素，反查则另建 article。先使正式 Structure 生成带 projectId/revision 的场景元素，通过同一个卡片构造和更新入口接入现行测量及布局。第一阶段保留原布局，以真实 Structure 验证替换。

按共用合同实现资源类型与位置键。Project 用项目根，Module/Concept 用正式名，File 用规范路径。相同路径在不同 owner 下可有多个位置，避免名称/路径碰撞。结构卡片的行为、默认 Full 和当前主题继续使用。Compact 显示名、类型及必要标记，Summary 增加受限行数的摘要/路径及角色或命中依据，Full 自然换行。宽度、精度、选中/命中/焦点可组合。业务动作通过描述或回调提供；卡片提供按钮、aria 状态、焦点回退与状态区，业务请求留在结构构建端。保持同位置重绘的 DOM 身份。新增静态模块时更新 HTTP 白名单、打包核对及仓库白名单。

## 验收

- [ ] 在普通项目结构中验证 Project、Module、Concept 和 File 走公共入口；同文件分别显示在两个归属位置，打开的是同一实际路径。
- [ ] 支持三种精度并共享节点结构；用混合状态验证长标题/摘要、键盘打开、收起及续页控件隐藏后的焦点回退；局部更新保留未移除卡片。
- [ ] 旧 Structure 专用卡片构造与公共入口的重复部分退出；保留结构动作。此任务的剩余消费者由 0008、0009 迁移。

## 进度与交接

规格已登记，待负责人授权施工。[Initiative](../initiatives/unified-graph-reading/README.md) · [当前源码调查与共同合同](../initiatives/unified-graph-reading/design.md)

# U10 · 一个工程工作台：人类浏览、词汇理解与改图

状态：已完成｜前置：U04–U08｜合同：spec03 §8、spec05/06。U09 与此项共用业务入口。

## 1. 目标与真实消费者

保留 GALHCG 现有视觉体系、项目选择、树/局部图、节点检查器、源码阅读以及最新 Terms 中有价值的词汇消歧体验，但取消独立术语表的数据/查询/编辑。调查 `static/app.js`（最新 `showTermsDetail`、termsSequence、termsNodeId、搜索与 inspector）、`static/index.html`、`static/app.css`、`ui_server.py` 的 /api/terms 与现有图接口、`ui-style/`、`dev.cjs`。不增加前端框架、复杂状态管理库或第二个“术语工作台”。可重写混乱的 DOM 组织，不保留无消费者的 UI 状态。

## 2. 数据所有权与界面结构

```text
顶栏  项目选择 | 搜索 [全部 / 名称与别名] | 新建 | 局部健康
左栏  Module 树 + 搜索候选（选择其一，不销毁当前概念）
中区  当前概念及直接邻居的局部图；聚焦/点击邻居
右栏  单一概念检查器
      正式名称、归属、摘要、aliases{text,note}
      children / depends_on / used_by / related_to
      files(path/roles/symbols/note) + 真实文件阅读
```

状态仅为 `project_id, revision, focused_name, selected_name, expanded_names, query, match, selected_candidate, selected_path, pending_form, loading/error`（示意，不强制全局 store）；业务数据来自响应，不另存可写节点副本。表单编辑期间可保留临时输入；提交才改变 SQLite；取消不写。切换项目清除旧树/搜索/选中及未提交表单（有未提交内容先提示）；迟到响应必须按项目与请求序号忽略，防止跨项目串图。概念改名后选中项更新为新名，展开列表中过时名称清理，不用哈希 identity。源码阅读属于右侧或独立视图，不强制重新挂载整个工作台。健康结果是本次观察，不保存图中的自动状态。

## 3. Step 1 · 浏览与人机词汇同源

**施工记录（2026-12-01）**：新版审阅台由 `python -m project_preview.codegraph.cli --data-dir <临时目录> ui` 启动。沿用现有 Host、Origin、会话令牌和静态资源门槛。浏览通过共享 `protocol.invoke()` 访问 project/search/inspect/read。保留原布局的四个稳定宿主和视觉样式。工作区协调项目及请求，目录节点、画布和源码阅读分别按自己的区域更新。

Edge 真实浏览器验证同级分支展开、检查与聚焦分离、宿主和画布位置保持、从别名返回「保存」的两个候选、读取第 3500 行定位及跨项目迟到响应隔离。HTTP 自动检查覆盖来源与会话拒绝及共享查询结果。

1. UI `/api/project/search/inspect/read/health/edit` 统一消费 spec03 的服务函数；保留 Origin 检查、localhost 绑定、允许根安全。禁止 UI 直接 SQL。项目列表/管理可调用最小登记接口；保留 npm run dev 开发启动，无知识监控。
2. 左栏展开只取 children 页，折叠不请求后代；根列表仅顶层 Module 摘要，直接子节点按真实 `has_children` 展开；单击概念只改变选中和右栏，保留调查中心与画布。展开和收起只改目标分支，保留当前检查对象。显式聚焦才切换调查中心与检查对象。局部图以调查中心、父/子及横向直接邻居为范围，不默认布局全仓；边方向及 note 可见，超出页显式“更多”。邻居双向点击使用正式 name，不需要 node_id。
3. 搜索使用 `/api/search`，全部模式 `match=all`，术语速查 `match=names`。候选列表含 name、parent、summary、命中的词、alias_note。若 `ambiguous_terms` 非空显示每词 N 个准确候选；不自动选第一。点击候选、点击卡片 alias 重新搜索、点击邻居均访问同一个节点检查器。没有独立 term card、glossary 源、关联术语回查或 `/api/terms`。无查询词时提示输入，继续允许项目树浏览。
4. 真实源码读取使用 path/symbol；显示行号、候选位置、错误、续读。文件不存在不影响图卡片。普通卡片不自动打开或读取所有映射，局部图聚焦保持稳定。测试固定 3500 行定位。

**Step 1 验收**：浏览器启动、项目树逐层展、搜索保存出现两个候选及语境、进入 Definition Editing 可直接看到其实际关系与文件；切换为全部查 commitCopy 返回真实概念；从同一卡片点击 alias 返回同一搜索结果。不出现独立 Terms 内容或第二份数据。使用 MCP 对同一名称 inspect 核对字段。

## 4. Step 2 · 统一图编辑（包括语言知识）

**施工记录（2026-12-01）**：图编辑脚本持有草稿、项目内修订及预览。HTTP 编辑接唯一业务入口。Edge 实测浏览器修改语境后由 MCP 搜索读回，外部 MCP 写入产生修订冲突时草稿保留。验证了节点和项目切换取消、重新对照修订、改名与移树、重复名、非法路径、增删映射与边、删除预览取消和确认删除后仍可读取源码。

创建 Module/Concept 表单字段 type/name/parent/summary/aliases/sources（仅 Concept）；正式名冲突立即提示服务返回错误，不以 UI 校验代替唯一约束。aliases 每行 text 与可选 note，增删排序是一个临时数组；保存走 `update{name,aliases:[...]}`，不调用术语端点。更新摘要、改名、移动、关系 link/unlink、源码 map/unmap 都形成同一 changes 数组。多个操作可一次提交；普通修改用最新已读 revision 直接请求，不强制预览。结构性删除/大移树先 preview=true，展示全部影响、用户确认再以返回 revision 提交；不能把预览成功当提交成功。递归删除明确确认，不触碰实际文件。

示例：
```json
{"project_id":"demo","revision":1,"changes":[{"op":"update","name":"Definition Editing","aliases":[{"text":"保存","note":"编辑器中的提交，不是写磁盘"},{"text":"定义修改"}]}]}
```
用户确认保存后刷新当前卡片与受影响搜索；若有 revision_conflict 保留表单输入，提示重新加载/核对再提交，禁止盲覆盖。切换项目或选择其他资源时按未保存输入提示；普通浏览无写入。写后使用实际响应 revision，而非前端自增假状态。

**Step 2 验收**：真实浏览器新增别名与 note→MCP search 即可见；MCP 改名/改 alias 后刷新 UI 显示同一对象；删除 Game Save 后 `保存` 只剩 Definition Editing，save.ts 原样保留；改名后关系与路径不丢失；两个客户端并发冲突保留输入。测试错误回执、取消预览、无效路径、重复名、改名后选中、移动树、重复别名拒绝，至少每类一项真实操作。

## 5. Step 3 · 复核与健康、消除旧状态

**施工记录（2026-12-01）**：审阅台通过统一 health 与 edit 入口提供项目摘要、质量提示、项目/节点/路径文件检查及显式复核。Edge 实测内容变化、独立基线、文件缺失、复核失败和卡片保留映射。成功复核更新当前卡片，普通卡片始终区分保存的复核时间和本次尚未检查。健康检查及失败复核前后的图修订由真实 MCP 复查一致。

健康入口按当前节点/指定路径或项目范围显式查 changed；标注 unchanged/changed/unreviewed/missing/inaccessible/unstable，提示直接邻居的调查理由，不自动改变图状态。卡片只展示 reviewed_at 和未在本次检查状态；review 作为显式独立操作，提示需要实际核对源码，直接带 revision 提交；缺失文件保持现有图，不允许假复核。质量提示缺映射或共享 alias 缺语境，不把歧义当错误。

移除旧 UI glossary 状态、terms panel 的独立结果和 node_id 回查；不保留旧 `/api/terms` 或旧图 API 备用通路。将开发热刷新仅用于静态资源开发，不做产品级后台知识监控。避免继续扩张原 3800+ 行 app.js 的重复逻辑；可按明确职责拆少量 JS/CSS 文件，不引入复杂框架。

**Step 3 验收**：显式健康检查前后 revision 不变；文件改变在健康面报告，普通卡片仍保留映射；单独 review 仅更新对应节点；错误与预算状态可见。完成浏览器实际截图/操作记录，若浏览器不可用明确标记未验收，不用静态 mock 代替。

## 6. 交付记录

记录实际入口、界面状态与业务数据分离方式、HTTP 调用矩阵、所有旧端点退出情况、真实浏览器操作和失败反馈、与 MCP 共享函数的证据。非目标：任务分配、人工概念组、LLM UI、代码文件编辑器、独立词表编辑器、实时协同推送。

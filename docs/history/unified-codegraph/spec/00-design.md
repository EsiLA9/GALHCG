# 00 · 产品与技术裁定

## 1. 当前事实及重整边界

基准 `e2f3821` 新增 `terminology.py`（178 行）、`.galhcg/glossary.toml`、`graph_search(target="terms")`、UI `/api/terms` 与弹窗。`search_terms` 先读取独立 TOML，再投影 `map_nodes` 名称与 Alias；独立术语以 `id/node_ids/confusable_with` 表达另套身份，图节点与术语表分别维护。TOML 解析使用 `read_versioned_snapshot`，即使只读术语也走版本令牌。结果将 glossary 候选置于图节点之前，UI 能按节点 ID 反查，MCP 不能。此前 `store.py` / `semantic_map.py` 仍以 Project/File/Module/Concept 同表、多父 contains、Evidence、File UUID 等为中心。源路径可从 [基准仓库](https://github.com/EsiLA9/GALHCG/tree/e2f3821ee8e4942fe15d42c6adc4cc5aa46a1af2/src/project_preview) 核对；本包没有执行其代码或读取本机数据库。

**问题不是术语能力无用，而是同一知识有两套权威、编辑入口、索引和生命周期。** 术语消歧值得保留，独立术语数据与查询管线不值得保留。

## 2. 一个产品模型

Project → Module → (Module/Concept) → Concept；横向依赖/相关边；Concept → 真实文件路径。一个 Node 是人和 Agent 共同理解的对象：有正式名称、职责摘要、若干别名（附可选语境）、实际代码入口。正式名称用于确定对象，别名用于发现对象。自然语言相同但不同职责的节点，正式名称必须不同，别名可相同。不存在抽象的 `保存` 多义词节点，仅为了聚合搜索词而建的节点没有工程价值。

| 人类表达 | 图内候选 | 说明 |
|---|---|---|
| 保存 | Working Copy Persistence、Game Save、Content Application（若实际团队如此称呼） | 每个候选附自己的语境；不将三者写为同义词 |
| 工作副本 | PackWorkingCopy | 普通别名，不复制定义 |
| 资料库/书写约定 | 实际稳定的 Convention Concept（若有独立知识价值） | 无代码机制也可有文档映射；不强制伪造代码 |
| commitCopy | PackWorkingCopy、Definition Editing | 源码定位词命中；不把每个函数建成节点 |

重要判断：用户问一个术语到底指什么时，直接在工程图中搜索；有多个确切候选时显示区别，而不是要求 Agent 先读另一本词典。人类打开概念后可直接增改别名，同一事务生效。可提供“术语”视觉过滤器，但只调用同一个 graph 搜索，返回同一种节点卡片。没有术语独立写入 API、TOML 或同步器。词汇与代码互相指向，仍以源码为事实依据。

## 3. 技术形态

保留 Python 3.11+、标准库 sqlite3、已有 MCP SDK 和 pathspec。保留本地 HTTP + 静态 HTML/CSS/JS，不引入前端框架/ORM/图数据库/搜索引擎。单进程业务核心可被 CLI、MCP、HTTP 共同调用；多进程共享同一新库，通过 SQLite 事务和整数 revision 一致化。不需要全局内存图状态、后台进程、文件 watcher（开发热刷新除外）、事件总线或同步服务。

建议物理组织（不是要求每项新建类或固定文件名）：`store.py`（连接/DDL/登记）；`filesystem.py`（安全实际文件访问）；`graph.py`（节点、关系、映射、查询和事务，可按真实长度拆成 query/edit 两文件）；`health.py`（显式复核与检查，复用 store/filesystem）；`server.py`（唯一 MCP）；`ui_server.py`（HTTP 入口复用同一方法）；`static/`（界面）。控制职责而非文件数，不强制增加 repository/provider/adapter/service 层。数据对象可用 dict 或少量 dataclass/Pydantic（输入 schema），不要复制多个业务模型。业务校验仅一处，MCP/HTTP 不直接操作 SQL。

```text
Coding Agent (stdio) ─┐
人类浏览器 (HTTP) ────┼→ 同一 Graph/Files 操作 → SQLite 四表 / 当前磁盘
CLI 项目管理 ─────────┘
```

SQLite 保存项目、节点、横向关系和源码映射；别名、符号、小型角色数组在各自实体中用 JSON TEXT。节点名称规范化后唯一。Graph 查询只读已存图；不进行目录扫描、文件哈希或语义判断。文件访问时按真实项目根、安全范围和忽略规则处理，不要求文件清单。图少量数据用普通 SQL 和有界 Python 字面匹配，规模足够后再实测决定索引，不预建全文或向量服务。

## 4. 现有实现去留

| 当前文件/机制 | 行为 |
|---|---|
| store.py, semantic_map.py, map_ids.py | 重新实现精简合同；不用旧表/UUID、managed File 节点、多父 DAG、旧 evidence 表 |
| content_query.py, semantic_discovery.py | 改为统一名称/别名/符号/摘要检索；删除项目专用词族算法与重复排序 |
| terminology.py, glossary.toml | 删除独立运行服务与配置依赖；不修改用户旧文件；用节点 aliases 及 note 表达有意义的语言知识 |
| progressive_read/edit/tools, server.py | 单一六工具协议；可抽取安全预算/错误处理，删除 profile/legacy 双路径、强制两阶段、复杂 guidance |
| filesystem.py, path_filters.py, registration.py | 优先复用可验证的根/路径安全、UTF-8、忽略过滤、项目识别；拆掉清单依赖 |
| versions.py, freshness_owners.py, maintenance_* | 不保留公开令牌、签名 cursor、Evidence/freshness 图；复用受限内容读比较的可靠部分（非身份） |
| project_metadata.py, .galhcg/project.toml | 不再作为配置权威；项目简介/排除范围登记在 SQLite。旧文件仍可正常读 |
| ui_server.py/static | 复用视觉语言、树/局部图与术语交互的可用部分；切掉 /api/terms 独立路径，术语筛选使用 /api/search |
| dev.cjs/package.json/dev-reload.js | 继承开发启动与热刷新（仅开发资产，不是知识 watcher）；验证新默认数据目录 |
| verification/tests | 复用真实 stdio 评估思想和路径安全用例；重写旧合同专属断言，不能通过删测试掩盖回归 |

## 5. 复杂度约束与主动取舍

无迁移、无兼容层；新数据目录与旧库隔离。六工具（project/search/inspect/read/edit/health），无 help 工具（SDK schema 与简短接入文档足够）。无多跳/DFS 产品接口，项目根+直接邻域已足够；内容样例仍以 DFS 展示。无术语组、任务流辅助、自动任务上下文、自动生成知识。没有外部知识文件引用身份冲突，改名只发生在内部主键稳定的图上。没有强制预览往返，普通写入以已读 revision 一次完成；危险删除 UI 预览并确认，MCP 递归删除显式 recursive 且 revision。复核不证明正确，不绑定外部证据令牌；它是维护者显式判断及内部文件内容基线。

保留低成本健康能力是有意决策：文件变化可提醒对应概念及直接邻居，但不自动传播语义失效、不删除历史映射、不触发自动建图。所有新数据字段和操作参见后续规格。若本地已有尚未推送的更新，只核对，不覆盖用户修改。

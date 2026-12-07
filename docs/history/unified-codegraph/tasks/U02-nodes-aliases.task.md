# U02 · 正式名称、模块树与语境别名

状态：已完成｜前置：U01｜共同合同：`../spec/01-data-contract.md` §1–3、6；`02-lifecycle.md` §3、7

## 1. 目的

Agent 输入 `PackWorkingCopy` 就能可靠打开实际概念；不需要查一个 opaque ID。模块可以逐层展开，概念只有一个主要归属，改名/移树不复制节点。将旧 Project/File/Module/Concept 混合图、同名语义节点、多父 DAG 及身份生成移出新数据模型。

调查 `store.py`（原 map_nodes、map_aliases、map_edges）及 `semantic_map.py`（原 `_parse_node`、`_check_contains_cycles`）、`map_ids.py`、`test_semantic_map.py` 同名和 DAG 用例。旧测试的同名允许/多父允许不再是新版行为，不为了旧用例保留双模型。

## 2. 数据合同

```text
nodes(node_id INTEGER PK, project_id, type, name, name_key, parent_id, summary, aliases_json, reviewed_at)
UNIQUE(project_id,name_key)
FK(project_id,parent_id) -> nodes(project_id,node_id)
```

具体 DDL 见 spec 01。项目根不存成 Node；内部 node_id 由 SQLite 分配，只在内部保留。名称按 NFKC + 空白合一 + casefold 比较，正式名称、别名的展示值不改为哈希。Module 根/Module 父；Concept 必须有 Module/Concept 父；type 不可改。alias 可跨节点歧义，不能等于本节点正式名。summary 非空≤500字符；reviewed_at 初始 null。节点内容的写作原则见 `../spec/05-semantic-content-design.md`，不增加数据类别字段或按文本语义自动拒绝节点。

示例：Authoring(Module,root) → Working Copy(Module,Authoring) → PackWorkingCopy(Concept,Working Copy)。另一个 Concept 可以叫 WorkingFieldInput；不可以同时创建 `packworkingcopy`。把 Working Copy 移至 Content 后，PackWorkingCopy 的父仍是 Working Copy；内部 ID 与后续文件/边不变。

## 3. 操作及生命周期

| 操作 | 实际改变 |
|---|---|
| create_node | 写 nodes（含 aliases_json），引用合法现有父 |
| lookup_name | 唯一正规化正式名查询；别名通过 U05 搜索 |
| update_node | 改 summary 或替换 aliases，省略保留 |
| rename_node | 改 name/name_key，不重建主键；冲突拒绝 |
| move_node | 改 parent_id，检查类型、祖先与循环 |
| delete_node | 叶允许；非叶明确 recursive 才允许，由 U04 负责完整预览 |
| list_children / ancestors | 从 parent_id 查直接孩子/祖先，固定排序 |

节点实际变化清空本 Concept reviewed_at；无变化不清空；没有全树传播。U02 实现可在调用方同一 SQLite 事务中操作的函数，**不要每个函数自己提交或递增 revision**；U04 负责批次事务和唯一 revision 语义。U02 单元测试使用测试事务辅助，不能暴露另一公开写入口。

### 3.1 语言知识没有独立生命周期

例如 `Definition Editing.aliases=[{"text":"保存","note":"作者提交副本，不是磁盘持久化"}]`，另一 `Game Save` 可拥有同样 text、不同 note。创建和更新直接写节点同一 JSON 列，绝不把它翻译为 glossary、term 表或额外节点。改名保留数组；删除节点即删除其用语。测试修改 note 后 reviewed_at 清空、共享词的另一节点不变、无额外 DB 记录。参见 spec06。

## 4. 施工步骤

**Step 1**：新库 DDL、外键、索引；检查每个连接都启用 foreign_keys。用跨项目 parent 的 SQL/业务用例验证隔离，不仅应用层名解析。

**Step 2**：统一名称清理、唯一性及别名解析。检查 `Story Editor`、`story  editor`、全角等价字符冲突；单个项目别名冲突可列候选。正式名查找与别名搜索明确分开；inspect 只接受正式名称。alias 为对象数组 `{text,note?}`，note 是该词的适用语境；同一 Node 内规范化去重，跨节点合法；note 不参与命中。更新名称时若等于保留的自身 alias，拒绝并提示先移除别名（可在同批先 update 再 rename）。

**Step 3**：实现 create/update/rename/move，定义类型约束及自父、任意长度环验证。父节点不存在、不同项目、Module 挂 Concept 等拒绝。操作按实际内容判定 no-op。子树查询用固定名称序，不引入 closure table 或人工 sort index。

**Step 4**：实现直接子列表、祖先路径、后代枚举（可供 U05/U06/U04）；删除保护，返回删除范围供 U04 使用；不添加公开递归通用图遍历器。

**Step 5**：持久化重启、同库两个连接并发唯一性验证。保留必要的旧回归思想但按新语义重写测试。

## 5. 验收矩阵

- demo 与 demo2 同名节点允许；同项目不同类型重名拒绝；唯一性不是 UI 约定。
- 正式名唯一；读卡与写定位都拒绝仅别名命中，别名仅通过搜索候选发现。
- 根 Module、子 Module、子 Concept、Concept 子 Concept 可建；孤儿、环、Module→Concept 父非法。
- 改名不改变内部键；move 保子树；未授权删除非叶不修改任何数据；递归删除不越出子树。
- 查询不创建记录；重启后所有数据相同；外键阻断跨项目关系。

不做旧库迁移、节点类型扩展、源码映射、健康基线或公开 ID。U02 完成后 U03 使用相同 Node 查询与事务连接。

## 6. 施工记录

2026-12-01 从 `3fc8773` 开工，沿用 U01 的四表结构。

- `src/project_preview/codegraph/nodes.py` 在调用方连接上提供正式名定位、节点创建与更新、改名、移树、层级查询、拟删范围及删除。U03 可用 `lookup_name()` 在同一项目解析关系和源码映射端点。U04 接入单一改图事务并统一检查修订、回执预算和删除对存活邻居的影响。U05/U06 可复用名称键及层级查询。
- `test_codegraph_nodes.py` 覆盖 Unicode 等价名称、跨项目外键、语境别名、无变化时保留复核、同库并发唯一性、调用方回滚、深层环及递归删除。暂存数据库按 DemoGame 固定 JSON 创建 11 个节点，重启后读回全部节点和四个顶层 Module，并核对两个「保存」候选各自的语境。
- 递归删树和删除项目登记按子节点优先的顺序执行。实际验证 1,002 层树可完整删除，避免 SQLite 的级联触发器深度限制。
- 全量回归 281 项，278 项通过、3 项跳过。深树项目删除调整后重新运行 U01/U02 专项，9 项全部通过。

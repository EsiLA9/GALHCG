# U04 · 单一原子改图、可选预览与冲突

状态：已完成｜前置：U03｜共同合同：`../spec/03-mcp-contract.md` §6、`02-lifecycle.md` §7

## 1. 目标

一次 `create` 可以同时建立概念、父归属、别名及实际文件路径，不需要多次获取节点/文件 ID。一次批次可同时建立多个概念和依赖。用户预览删除/移动影响；并发冲突不丢失图或写出半棵树。此任务交付真正的业务写入口，U09 仅注册 MCP，U10 直接消费同一入口。

调查 `progressive_edit.py` 的 edit/compile、`semantic_map.py` update_map 与 store 事务、旧回归 `test_progressive_edit.py`。可复用事务保护与差异计算思路，不能直接把新 API 翻译为需要旧文件 UUID/Evidence 的长期适配层。

## 2. 输入、状态及输出

```json
{"project_id":"demo","revision":0,"changes":[
 {"op":"create","type":"Module","name":"Content","summary":"定义合同"},
 {"op":"create","type":"Concept","name":"PaymentOptionDef","parent":"Content","summary":"支付结构","sources":[{"path":"src/contracts/world.ts","roles":["contract"],"symbols":["PaymentOptionDef"]}]}
]}
```

数据所有者：projects.revision；nodes（含 aliases_json）/relations/sources 同 SQLite。执行器解析十种 op（create/update/rename/move/delete/link/unlink/map/unmap/review；review 由 U08 接入，之前明确未交付，不伪造成功）。按顺序解析正式名，支持引用本批创建节点。普通提交直接传 revision（无需先 plan）；preview=true 只返回影响及 revision，不存计划对象、哈希 ID、请求身份。所有已提交实际变化 revision+1 一次；no-op 保持。拒绝未知字段/null/别名写地址。

## 3. 步骤

**Step 1 · 严格输入合同。** 为每 op 实现闭合校验；严格 aliases 对象数组；区别缺字段与清空，指定 parent=null 仅根 Module 合法。单批 32 op、128KiB 输入、256 受影响记录及完整预览预算。错误带 0-based operation、committed=false。解析和业务验证均统一，避免 MCP/UI 不同。

**Step 2 · 批次执行。** 复用 U02/U03 的同事务函数。用 SQLite 事务执行顺序操作；预览可用回滚试运行（不消耗永久身份、不写文件），或轻量临时数据；禁止实现与正式写入不同的校验逻辑。正式提交先 `BEGIN IMMEDIATE` 核对当前 revision，再同规则执行。revision 只用于冲突保护，不是计划凭据。预览与提交复用同一验证逻辑。图编辑不写实际源码。

**Step 3 · 差异、删除与复核失效。** 预览至少包含实际字段前后值、节点/父/关系/路径增删；非叶默认 non_leaf；recursive=true 先枚举所有后代、边、映射、存活端点的复核变化，无法完整呈现则拒绝并要求拆小。删除前清空存活 Concept 的 reviewed_at。move 只改 parent，保留全部数据。rename 保留内部主键，后续 op 用新名称。只返回正式名、路径、关系，不暴露主键或 digest。

**Step 4 · 原子性与竞争。** 测试先建节点后非法边/路径导致整批回滚；两实例同 revision 首个成功后第二个 revision_conflict；无变化 link/update 不增加 revision；SQLite busy 清晰拒绝。重启时预览不留存，已提交状态保留。图读写不会隐式刷新文件。

**Step 5 · 验证真实操作序列。** 按 spec 04 用真实 graph-create.json 直接提交，另测可选预览；重启后读取；对节点重命名、移动、解绑缺失路径、叶删除及递归删除实际执行，记录前后 SQL/图结果。U08 可接独立 review-only 分支，必须复用 revision 与原子提交合同，不重建一套写入口。

## 4. 验收

| 输入/行为 | 必须发生 |
|---|---|
| preview=true 合法 create+source+link | 返回差异，无 DB 持久化 |
| 直接提交当前 revision（无预览） | 一次提交，完整概念与关联可查 |
| 正式提交缺 revision/过时 revision | 明确拒绝，无改变 |
| 批内先 rename 再按新名 link | 成功；旧名写入不猜 |
| 后半 op 失败 | 前半全部回滚，revision 不变 |
| 删除存在孩子的 Module | 默认拒绝；显式 recursive=true 且影响在预算内；UI 必须预览确认 |
| 两次相同 link | 第二次无变化、不清空复核 |
| map/unmap | 源码文件不被创建/删除/修改 |

U04 不负责 MCP schema 注册、UI 编辑器设计、旧协议适配、代码文件写入、自动事务重试或任务管理。交付后各消费者只能经这一业务写入口，不得自行改 SQLite。

## 5. 施工记录

2026-12-01 从 `58d7f77` 开工。唯一业务入口为 `codegraph.edit.edit(projects, project_id, changes, revision=..., preview=...)`，在同一 SQLite 写事务执行。正式提交前核对修订及完整回执预算。预览通过同路径和保存点执行后回滚。显式复核的执行分支由 U08 接入。

`python -m unittest discover -s tests -p 'test_codegraph_*.py' -v` 共 16 项通过。用跟踪的 `fixture/graph-create.json` 实测预览后仍为空，提交后重启可读到 4 个顶层 Module、11 个节点、5 条横向边和 11 条映射。两实例同修订只提交一次。失败回滚、数据库忙、无变化、先改再改回、删除边影响、必要回执超限和缺失路径解绑均已覆盖。

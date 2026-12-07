# U08 · 概念复核与局部文件变化检查

状态：已完成｜前置：U04、U07｜共同合同：`../spec/02-lifecycle.md` §4–7、`03-mcp-contract.md` §7

## 1. 目标

让 Agent 在完成代码调查或更新图后明确复核某个概念；日后能按文件或概念检查实际内容是否变化，以及可能涉及哪些直接邻居。不再依赖 Evidence owner、HMAC token、缓存 freshness、文件清单或后台全图扫描。文件变化不是语义变化的证明。

调查 `versions.py`、`semantic_map.py:verify_freshness/review_changes`、`freshness_owners.py`、`progressive_health.py`、`maintenance_audit.py` 及测试。仅复用可靠的受限安全读取和内容变化判断；不保留旧 token 结构、管理观察表或迁移审计入口。

## 2. 数据生命周期

```text
Node.reviewed_at: nullable UTC time (明确语义复核)
SourceLink.review_digest: nullable 私有内容摘要 (某次复核对应此映射)
health result: 临时计算 unchanged / changed / unreviewed / missing /
               inaccessible / unstable / not_checked
```

一个文件可映射多个概念；每个映射基线独立。review A 不自动更新 B，普通读取/检查不写状态。改摘要、归属、关系、映射等按 lifecycle 清空相关直接 Concept 的 reviewed_at；保留未删除 path 的历史 baseline 以供比较。删除文件保留映射；恢复同内容可为 unchanged，但不证明语义复核仍成立。

例：PaymentOptionDef 与 Spot Purchase 都映射 world.ts，在 t1 对二者复核为 F1。外部改为 F2，health 两者 changed；仅复核 PaymentOptionDef 后该映射基线 F2，Spot Purchase 仍 F1。后续再改 PaymentOptionDef 摘要，reviewed_at=null，即使文件 unchanged 也需语义复核。不要存一个文件全局 freshness。

## 3. Step 施工

**Step 1 · 私有内容比较。** 在明确 review/health 时使用安全受限读取计算普通 SHA-256（不是身份，不公开，不需要客户端 token）。读取前后核对路径/文件元数据，观察到变化返回 unstable；同次相同 path 只读一次。建议单文件≤32MiB、单调用≤128MiB、≤5秒；超限明确，不假设 unchanged。只比较实际内容，mtime-only 应 unchanged；等长内容改变即使恢复 mtime 仍 changed。普通 graph_read 不受该基线读取逻辑影响。

**Step 2 · review-only 操作。** 接入 U04 的 `review {name}`，只允许独立复核批次。Module 或无映射 Concept 拒绝。preview 仅列出全部待复核路径；正式提交按 revision 捕获当前文件内容（不保证和之前 Agent 阅读同字节），锁外读取、写事务内检查 revision/映射集合及文件元数据，原子更新全部基线与 reviewed_at、revision+1。任何文件失败不部分提交。明确该操作是调用方声明复核，不是服务证明源码语义。禁止自动生成已确认状态。

**Step 3 · changed 查询。** 按 name 子树/path 精确/全图选映射，排序 path/name、limit/offset/revision；返回每映射独立状态与 reviewed_at。处理 missing、不可访问、读取不稳定、未复核、预算；单条超限标 inaccessible 并推进，预算暂停给 next_offset，未检查不能报告 unchanged。读取不改图。scope path 允许缺失以定位旧映射。

**Step 4 · 直接邻居提示。** neighbors=true 时对本页需要复核的 Concept 查横向出入和无向关系，带 via/relation/direction/reason；每 Concept 最多8个提示，超过明确计数；不自动清空邻居复核、无递归、不推断实际业务故障。邻居关系仍可 inspect 深入。

**Step 5 · summary/quality。** summary 只查存储计数，quality 提示叶无映射、缺乏语境 note 的歧义别名（歧义本身不是缺陷）、无阅读理由，不扫描文件。可选 name 范围，分页与明确错误。删除旧维护工具的新版公开依赖；U09/U10 共用此面。

## 4. 验收矩阵

| 变化 | 期望 |
|---|---|
| 从未 review | unreviewed；reviewed_at=null |
| review 全部文件 | 成功保存独立基线与时间，一次图修订 |
| 仅改 mtime | unchanged |
| 改内容、恢复时间戳 | changed |
| 删文件或移名 | missing，图节点与旧映射保留 |
| 只 review 共享文件的一个 Concept | 另一 Concept 仍按自己的旧基线比较 |
| 修改摘要/别名语境/边/note | 按 lifecycle 清空直接 Concept，旧 baseline 保留 |
| review 缺失路径或并发图变化 | 整批拒绝，不更新任何 baseline |
| health 多次调用 | revision/DB 内容不变；无邻接失效传播 |

非目标：签名令牌、哈希 ID、严格阅读证明、文件监控、自动重建图、跨批任务系统。复核与文件系统之间不是共同事务，应在文档/测试中保留这个边界。

## 5. 施工记录

2026-12-01 从 `3a03b2d` 开工。显式复核已接入统一 `edit()`。锁外捕获私有内容基线，写事务内复校修订、映射及可观察文件元数据，再整体提交。 `health.graph_health()` 提供只读摘要、质量提示、文件比较和一跳邻居。

用 DemoGame 实测同路径读取去重、独立映射基线、等长内容和 mtime-only 变化、缺失或读取期间变化导致失败、并发修订冲突、普通改图清复核时间、健康查询不变库、歧义质量提示和邻接上限。

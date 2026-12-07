# U05 · 一套工程检索，同时承担语言理解

状态：已完成｜前置：U03｜合同：spec01 §3/6、spec03 §3、spec06。

## 1. 实际问题和重整范围

当前 `terminology.py:search_terms` 单独读 glossary、查 map_nodes、合并候选；`content_query.py:query_nodes` 又独立处理名称/alias/摘要；`progressive_read.py` 分支 target=terms；UI /api/terms 单独接入。这些分别拥有数据与搜索契约。新版不移植独立服务，不再解析 TOML，不存 term id、confusable_with、node_ids，不为旧 API 造兼容壳。以同一 Node 搜索结果支持代码查找与用语消歧，保证人和 Agent 看见的是同一个概念。

## 2. 输入、实体与临时结果

```text
Node(name,name_key,summary,parent_id,aliases_json)
SourceLink(path,symbols_json)
  ↓ 统一匹配（只读事务）
Candidate(name,type,parent,summary,matched[])
  matched = {query, field, kind, value, alias_note?}
  ambiguous_terms = [{query,count}]
```

`match=all` 含名称、aliases.text、symbols、summary；`match=names` 仅名称/aliases.text，返回相同 Node 投影。note 不进入匹配。每个节点一条；一个 query 最强命中可来自正式名、alias 或符号。名称归一复用 U02，exact name > exact alias > exact symbol > contains > summary；多词组取最佳等级、命中词组数、name_key；各词组精确 name/alias 跨节点数>1 才报语言歧义，范围内全量而非页内。禁止“正式名优先”变成自动选中。

固定样本：`保存` -> Definition Editing（作者提交工作副本）和 Game Save（玩家序列化）。`支付` -> PaymentOptionDef、Payment Editor、Spot Purchase 三个精确 alias，各 note。`commitCopy` 命中数据实体和修改服务，不需要读源码。`under=Authoring` 缩小范围。所有结果只存临时内存，搜索不更新词典、日志或复核。

## 3. Step 施工

**Step 1 · 统一读取与候选范围。** 复用节点/后代枚举及符号映射；同一读事务取 revision。graph 全范围或 under 正式名子树，type 过滤；不允许将别名当 scope。图搜索不读磁盘。最多5000节点/20000映射的读取预算，超过 scope_too_large 明确缩范围；names 模式不读取 sources。不要建设搜索镜像或全量缓存。

**Step 2 · 归一匹配与排序。** 实现公共 rank 函数，query 字符串或1–8词组去重；每节点每词组选一个最强命中，alias 命中携带原文和语境 note。精确名称和别名必须分级；同等级按稳定规则。多词组并集去重，不生成独立 term 结果。

**Step 3 · 真实消歧。** 按每个词组统计当前范围内不同 Node 的精确正式名/别名命中数；一个词组命中多个别名但同节点只计一次。正式名精确另有 alias 精确的节点时仍报告歧义。limit=1 时总计数不缩成1；摘要/符号不是自然语言精确候选。只返回候选，不自行打开、写图或选择任务。

**Step 4 · 分页和错误。** limit/offset/revision 按 spec03，返回完整记录，输出预算截断有真实 next_offset。无命中是当前图范围内零候选，不证明代码不存在；不自动退到 path/source。未知参数（包括 target=terms）拒绝；项目隔离、过期修订明确。

**Step 5 · 用真实消费者证明接管。** 从旧 UI 术语入口、MCP 与文档提取需要保留的用户行为，交 U09/U10 统一 search。测试直接调用新查询函数，而非 mock 假结果。修改/删 alias 或改名后无需刷新，下一次 query 与 inspect 一致；旧 glossary 文件修改不会影响结果。旧 terminology.py 退出运行依赖，U11 删除失去消费者的实现。

## 4. 验收

| 场景 | 结果 |
|---|---|
| 正式名精确和其他节点同词 alias | 正式名第一，两节点仍为候选 |
| `保存` names | 两个候选和各自 note，歧义计数2 |
| `支付` limit=1 | 页内一条，歧义计数3；续页可到其余 |
| `[保存,支付]` | 两个词各自计数；同一节点不重复 |
| under=Authoring | 只含该子树；保存不歧义 |
| commitCopy all/names | all 符号命中；names 不匹配符号 |
| alias note 修改、节点改名/删除 | 立即由同一 Node 派生，无同步和外部引用 |
| unknown query、旧 glossary 改动 | 零候选/不影响现有查询；无数据库写入 |

非目标：语义相似度模型、翻译、拼音、智能分词、自动术语生成、任务上下文、独立词表服务。已有术语价值通过 Node 直接呈现，不以旧术语数量衡量进度。

## 5. 施工记录

2026-12-01 从 `324f59f` 开工。业务入口 `codegraph.search.search_graph()` 在只读事务内获得图及 revision，按正式名、语境别名、定位词和摘要排序。名称与别名模式共用相同结果结构，跳过源码映射查询。

用真实编辑入口写入 DemoGame，验证「保存」的两个语境、「支付」分页仍显示全范围歧义、正式名与他人别名共享、符号命中、子树筛选、旧词表变更无影响及输出预算可续读。统一专项 19 项通过。U09/U10 接入此结果结构，U11 处理旧入口退出。

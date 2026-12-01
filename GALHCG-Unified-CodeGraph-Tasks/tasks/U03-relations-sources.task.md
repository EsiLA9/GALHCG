# U03 · 横向关系与代码入口映射

状态：已完成｜前置：U02｜共同合同：`../spec/01-data-contract.md` §4–6、`02-lifecycle.md` §3–4

## 1. 目的与场景

在 Payment Editor 卡片中能够看到它为什么依赖 PaymentOptionDef 与 Definition Editing，并直接找到 `src/ui/payment.ts` 中 `editPayment`。同一 `world.ts` 可以是多个 Concept 的不同阅读入口；一个外部文件删除只使路径失效，不应删除图知识。

调查 `semantic_map.py` 原端点表、`_parse_edge`、关系存储与文件级联，`store.py` 原 `_ensure_file_node` 及 `map_ids.py`；识别原 UI / 导出调用方。新模型不建 File 节点、contains 边或 maps_to 边副本；不依赖 refresh。旧关系/清单库无需迁移。

## 2. 实际实体

```text
relations(project_id, source_id, relation, target_id, note)
sources(project_id, node_id, path, roles_json, symbols_json, note, review_digest)
```

`depends_on` 有向：A→B，B 读面显示 used_by A；`related_to` 无向：用较小内部键规范存一条；同项目非自身，可有真实依赖环。`note` ≤240字符。`sources` 主键 node/path；path 指磁盘，角色 `contract|implementation|consumer|test|documentation` 非空；symbols ≤12，字面；不存行号、源码正文或符号 ID；review_digest 私有，U08 写。

```json
{"path":"src/contracts/world.ts","roles":["contract"],"symbols":["PaymentOptionDef"],"note":"支付方案字段及语义"}
```

同一 path 对 PaymentOptionDef 与 Spot Purchase 各一行，note/roles/复核基线彼此独立。映射一条 path 多角色使用同一数组，不重复边。

## 3. 操作

- `link`：正式名解析端点，写/更新横向关系；note 缺失时保留，空字符串清除。重复同值 no-op。
- `unlink`：严格查找边，方向规范化；不存在报告 relation_not_found。
- `map`：新 path 必须通过 U01 安全文件解析、存在及普通文件；roles 必填。现有 path 的注记/角色/符号可改，即使文件已缺失；缺字段保留。新路径不继承旧摘要。
- `unmap`：仅删除指定概念/path 的行，文件不存在也可执行，绝不删除源码。
- `list_relations`、`list_sources`、`list_mapped_nodes(path)`：真实读面固定排序，可供卡片、搜索、健康使用。

实际关系变化清空两端 Concept 的 reviewed_at；实际映射变化清空所属 Concept；保留未删除的旧 path 基线；删除节点的边影响存活端点，U04 在删除前计算。纯结构操作 U02 负责；所有函数接受同一事务，不独立提交或改 revision。

## 4. Step 施工

**Step 1**：实现 relations/sources DDL、索引、枚举及内容验证，外键同项目、仅 Concept 可 map。没有单独 edge ID。测试同名文件/不同项目隔离。

**Step 2**：实现有向与无向关系写/读；逆向 related_to 查询与 unlink 等价，rename 不改变边端点；用反向查询验证 used_by。允许依赖环但不改变层级。

**Step 3**：路径映射写入及读面；复用 U01，不刷新清单。检测 duplicate path 规范化及 roles/symbols 去重。测试 Module 直接 map 拒绝、越界拒绝、多个 Concept 同 path 可有不同 note。

**Step 4**：落实关系变化的直接复核失效。测试源文件外部删/改名后 sources 行不变；同一批 unmap/map 由 U04 事务接管，基线不复制。删除语义节点与实际文件独立。

**Step 5**：检查查询输出数据不包含内部键或 digest 的路径；U06 负责最终卡片投影；为 U05 暴露符号字面匹配输入，不建立额外持久索引表。

## 5. 验收

实际构建 Payment Editor → PaymentOptionDef 依赖、Payment Editor ↔ Spot Purchase 相关及两种源码映射。改名节点后所有读面使用新名。无向边反序更新仍一行，有向反序可独立存在。文件删除不级联，解绑只删图，另一节点的同路径映射仍存在。roles 空、非法角色、空符号、重复、越界均符合 spec。重启读回注记、角色、符号。

不建立关系证据、File UUID、源码符号树、调用图、边权重或迁移兼容。映射 note 和关系 note 的实质内容依据 `../spec/05-semantic-content-design.md`，不通过自动评分、强制填充模板或分析源码来生成。完成后 U04/U05/U06 可独立使用。

## 6. 施工记录

2026-12-01 从 `fb5a3bd` 开工。横向关系和映射均使用调用方事务。读取返回正式名称、方向和路径，不输出内部键或私有摘要。新映射走与登记数据同一连接的安全文件解析。已有路径缺失时仍可更新注记和解绑，保留其他映射及其复核基线。

`python -m unittest discover -s tests -p 'test_codegraph_*.py'` 共 11 项通过。固定 DemoGame 样本验证 Payment Editor 的出入向依赖、无向边反序更新与解绑、改名重启读回、同路径多概念与旧路径删除后的事务回滚。

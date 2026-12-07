# 01 · 四表数据合同（无迁移）

## 1. 实体关系与所有权

```text
Project [1] ── [N] Node ── parent_id ── Node [0..1]
                    ├─ aliases: [{text,note}]（节点内部，不是另一个实体）
                    ├─ Relation ── Node（横向边）
                    └─ SourceLink ── 相对文件路径（真实磁盘，非图节点）
```

Project、File 在视图中可临时显示为根/叶，不是普通可编辑 Node。`contains` 由 parent_id 表达；`maps_to` 由 SourceLink 表达，不重复保存通用边。独立 Terms、File、Evidence Owner 均无表。核心 DDL 见 [schema.sql](../../../../tests/fixtures/unified-codegraph/schema.sql)（规范性结构，Python 业务校验补充跨字段约束）。所有事务连接启用 foreign_keys，短写事务，busy_timeout 有界；可使用 WAL。四张业务表，不计 SQLite 内部表。`PRAGMA user_version=1` 仅用于识别新 schema；同时核对表/列结构，避免旧库误开。不提供迁移。新库创建只能在明确新路径；发现已有不匹配库就拒绝。

## 2. Project

| 字段 | 合同 | 用途 |
|---|---|---|
| project_id | 人工明确指定的 ASCII slug `[a-z0-9][a-z0-9._-]{0,63}`，唯一、不改 | 共享服务项目地址，不是权限凭证 |
| root | 规范化绝对现存目录，唯一 | 一切实际文件访问的边界 |
| name | 1–120 字符 | 展示名 |
| summary | 0–500 字符 | 项目简介 |
| excludes_json | 字符串数组，最多32项，每项≤512字符 | 额外排除规则，不扩大访问范围 |
| revision | 非负整数，从0开始 | 所有实际项目配置/图变更每批+1 |

登记 CLI 显式操作；允许根由服务配置限定，禁止根目录互相包含、根与数据目录重叠。项目根永久不改；新根登记为新项目（不复制图）。根离线时允许仍在许可范围内的已登记图读取；文件读拒绝。项目名称、简介和排除范围可明确更新；不读取 `.galhcg/project.toml` 作为另一配置源。忽略规则统一走安全文件层，保留 `.gitignore` 和系统默认排除。

## 3. Node：统一知识实体

```ts
// 逻辑公共结构，不要求引入 TS 依赖
interface Alias { text: string; note?: string }
interface Node {
  name: string;
  type: 'Module' | 'Concept';
  parent: string | null;
  summary: string;
  aliases: Alias[];
  reviewed_at: string | null;
}
```

- `node_id` SQLite 分配单调整数（内部，不输出）；`project_id,node_id` 同项目复合外键。正式名称、父链、文件路径均不是内部键，改名不改关联。无 UUID/哈希身份。
- `name` 1–120 字符，trim 后展示；名称键统一 Unicode NFKC → Unicode 空白连续合一 → casefold → trim；拒绝控制字符、换行、NUL，归一化后非空。全项目跨 Module/Concept 唯一；其他项目可同名。`Payment Editor` 和 `payment  editor` 冲突。正式名称与另一节点的 alias 相同允许（语言歧义），写地址不采用 alias。
- `type` 创建后固定；Module 仅根或 Module 下，Concept 必有父 Module/Concept；单父、无环、自父禁止、禁止游离 Concept。子树 move 原子改变父引用；不改变后代身份、边、映射。兄弟按 name_key 排序。父链仅组织职责，不代表依赖。
- `summary` 必填 1–500 字符；说明数据/行为/边界，不复制源码。字段只允许表达当前核实的事实或明确的未知，不把拟议任务当现行事实；不加 proposal/history/state 分类。拟议设计留 Task/Wiki。`reviewed_at` 由服务写 UTC 时间，Module 固定 null，未复核 Concept null；复核需至少一条可读映射。不是实现正确证明。
- `aliases_json` 保存有序 `Alias[]`，最多20项；text 1–120 字符，比较规则同 name；note 0–160 字符（缺省空），解释这一叫法的语境，而非再写完整节点定义；同节点内 text 规范化后唯一，不与自身正式名称等价；跨节点可重名。数组按输入顺序保存，匹配以规范键进行，UI 原样展示。禁止独立 alias ID、额外术语表和语义同步。update aliases 替换全数组（`[]` 清空，省略保留）；rename 不自动添加旧名。若新名撞本节点别名，可先同批 update 去掉别名再 rename。别名 note 不参与搜索匹配（防止语境文字意外命中），显示于命中详情和卡片。

示例：两个词汇相同而数据行为不同的节点：

```json
[
 {"name":"Definition Editing","type":"Concept","parent":"Working Copy","summary":"接收副本、路径、文本并委派 commitCopy，返回新的工作副本值，不写磁盘。","aliases":[{"text":"保存","note":"作者口语：把编辑结果提交到工作副本；不是持久化"},{"text":"文件修改"}]},
 {"name":"Game Save","type":"Concept","parent":"Game Runtime","summary":"将玩家状态转为 JSON 文本，不修改作者定义，也不写磁盘。","aliases":[{"text":"保存","note":"玩家口语：保存游戏进度"}]}
]
```

两例对应 DemoGame fixture 中的实际提交与序列化能力（摘要是简写）；完整建图输入见 spec04。短别名足够时不要求 note；多义词/团队特定用语优先补清晰语境。没有源码的稳定协作概念可用 documentation 映射或暂不映射，不强行发明实现。

## 4. Relation：直接语义关系

```ts
interface Relation { from:string; relation:'depends_on'|'related_to'; to:string; note:string }
```

两端同项目、非自身；允许 Module/Concept 任意组合。depends_on 有向、允许环；反向显示 used_by，不另存边。related_to 无向，按内部整数键升序存一条；正反输入等价，不按名称排序。组合主键保证唯一；note 0–240 字符，建议说明真实消费/关联理由。link 是明确添加/更新该组合；未给 note 保留旧值，新边默认空，空字符串清除。unlink 不存在报 not_found。不存权重、置信度、关系 ID、边 Evidence。改名不重建边。只登记有独立调查价值的直接关系，不复制 import 图。

## 5. SourceLink：工程概念的实际入口

```ts
interface SourceLink {
 path:string;
 roles: ('contract'|'implementation'|'consumer'|'test'|'documentation')[];
 symbols:string[];
 note:string;
}
```

| 字段 | 合同及用途 |
|---|---|
| node_id | 只允许 Concept；Module 通过子概念组织源码 |
| path | 规范化项目相对路径、统一 /，≤4096 字符；新映射需真实安全普通文件；已有缺失映射可解绑/编辑注记 |
| roles | 非空去重，按上述枚举顺序输出；数据合同、实现、实际消费者、测试、文档 |
| symbols | 0–12 个 1–160 字符的字面定位词（去重、区分原文大小写），不解析 AST，不保存行号 |
| note | 0–240 字符，说明读取目的/关注的职责 |
| review_digest | nullable 私有内容比较摘要；显式 review 才设置，不对外输出，不当 ID |

同节点同 path 唯一，同一文件可服务多个概念，不同注记/符号/基线独立。不要全局 casefold 路径（Linux 大小写不同）；由安全文件层给出真实路径。文件不存在不会自动删映射；改路径通过同批 unmap + map，不能复制旧基线。读取任何许可路径无需图映射，无需 refresh/文件清单。

## 6. 存储、投影、搜索成本

aliases、roles、symbols 仅为小数组，不需要单独表或反向词典。Python 编解码统一校验，JSON 以稳定格式存储，不能存不受限对象。graph_search 可在单一读事务中按 under 取子树节点及其 SourceLink.symbols，Python 做简单规范化字面匹配，避免维护索引副本。单次最多扫描5000节点/20000映射（不是存储总量限制）；超限明确 scope_too_large，要求缩小 under。`match="names"` 不读取映射，只查 name/aliases。实现可以用 SQL 优化，但不改变结果，不预建 FTS/向量库。单卡片使用局部 SQL 查询，不为检查一个节点加载全图。节点的祖先/孩子/邻居/文件列表只是组装视图，不持久化卡片。

## 7. 数据安全与校验层

SQL 外键、唯一键、type 检查为最后防线；业务唯一写入口必须检查父类型/循环、JSON 数组、名称归一、仅 Concept 源码映射、项目许可路径及递归删除影响。不能给 UI 任意 SQL 写入。path、project_id 永远显式校验；图读不扫描源码，文件读不改图，术语别名不是操作授权。

[实际建图 JSON](../../../../tests/fixtures/unified-codegraph/graph-create.json) 与 [固定源码](../../../../tests/fixtures/unified-codegraph/DemoGame/README.md) 是可执行样例的输入；完整操作协议见 spec03，复核与失败生命周期见 spec02。

# 03 · 单一 MCP 公开协议

本章全部为新版目标，不是旧服务的可调用 schema。JSON 示例可直接转成工具参数；不在 API 中传内部整数键、File ID、Edge ID、UUID、签名游标、文件令牌。Python/Pydantic 等实现方式由现有项目决定，公开结构必须简单、闭合、可验证。六个工具共享业务层，UI 不复刻算法。

## 1. 通用约定

- 除首次工作目录匹配，每次调用明确 `project_id`。普通节点输入统一 `name`；关系输入 `from`/`to` 为正式名称；文件统一 `path` 相对路径。所有写操作、范围参数只认正式名称（规范化精确匹配），不把别名、子串当作写地址。
- 成功 `{"ok":true,...}`，失败 `{"ok":false,"error":"code","message":"简明原因",...}`。业务校验失败返回工具错误；不要使用成功状态包裹静默失败。失败写操作附 `operation`（0-based 下标）与必要的冲突名称/路径，`committed:false`。不重复嵌套三层 validation/guidance/source/effective_scope。
- 图查询包含 `project_id,revision`，表示本次读取的图版本。可选 `revision` 参数仅用于续页/精确一致性检查，不提供时读当前；不同则 `revision_conflict`。单次读取使用同一 SQLite 读事务。文件查询标 `live:true`，不宣称跨页磁盘快照。
- 图分页统一 `limit,offset,next_offset,complete`。next_offset 为下一条未返回记录的位置；complete=true 表示该声明范围读完，不表示整个项目无其他事实。卡片内不同列表分别提示 `more`；要继续用相应 view。文件搜索使用下文可读 `after`（实际位置）而非 opaque cursor；扫描预算耗尽要给可继续位置及原因。未查询域不必重复列出，明确 `target` 即可。
- 默认输出上限 48 KiB UTF-8 JSON（可复用旧安全预算）；不能为了达到上限返回损坏 JSON、漏掉必要错误、或把部分结果写为完整。正式写入应在提交前确保必要成功回执完整且在上限内。提交成功后，输出预算不得将回执替换为未提交错误。优先完整记录分段，极长源码行按规定裁剪并标注。批量查询仅返回已完成项目与逐项错误，给下一条位置；不得将工具错误替换为零命中。
- 读图、读文件、查询健康均不写 DB、不自动刷新、不自动核验。读取文件不需要存在语义映射，不返回版本令牌。普通 `graph_inspect` 不读磁盘；`reviewed_at` 与 `source_status:"not_checked"` 只说明保存的状态。
- 任何未知字段、非法枚举、超限或组合错误应拒绝并给可理解提示，不偷偷改语义；不支持旧参数别名。各 Task 可根据实测修订数值上限，但必须更新本 spec 和对应测试，不增加公开控制参数堆栈。

## 2. graph_project — 确认项目与顶层模块

```text
graph_project(workspace_path? | project_id?, limit=12, offset=0, revision?)
```

二选一，workspace_path 为真实绝对工作目录；返回其所属登记项目。不要求从根开始；工作目录不匹配时不能自动选择其他项目。project_id 模式可用来续页。返回项目名称、根、摘要、revision、顶层 Module 简短列表；不默认返回全库统计、文件清单、范围描述或项目候选全集。

```json
{
  "ok": true, "project_id": "demo", "name": "DemoGame", "root": "D:/DemoGame",
  "summary": "小型数据驱动游戏与作者工具", "revision": 3,
  "modules": [{"name":"Authoring","summary":"作者读取及文件编辑"},{"name":"Content","summary":"定义合同"}],
  "complete": true, "next_offset": null
}
```

root 已离线时 project_id 方式可返回已存图、`root_available:false`；workspace_path 必须存在且可合法解析。项目登记/删除/设置由显式本地管理入口（CLI 为最低交付）处理，不增 MCP 管理工具。未知项目返回 `unknown_project` / `unregistered_workspace`，禁止默认 fallback。

## 3. graph_search — 工程语言、代码线索、实际文件检索

```text
graph_search(project_id, query, target="graph", under?, type?, match="all",
             view="candidates", hits="all", limit=20, offset=0, revision?, directory?, after?, case_sensitive?)
```

`query` 单字符串或 1–8 个非空字面词组，每项 ≤256 字符，trim 后去重。graph 模式用 spec01 的名称规范化规则匹配名称、alias.text、SourceLink.symbols、summary。排序：正式名精确 > 别名精确 > 符号精确 > 名称/别名/符号包含 > 摘要包含；多词组取最佳等级，其次命中不同词组数降序，再按 name_key。符号只是已存定位词，不读源码。`match="names"` 只检索正式名称和别名，用于术语速查（同一算法、同一节点、同一响应；不是另一服务）；`match="all"` 默认全字段。alias.note 只展示，不作为匹配字段。`under` 正式名，含其自身及全部后代；`type` 可选 Module/Concept。graph 拒绝 directory/after/case_sensitive；文件域拒绝 under/type/match（显式 all 可等价默认）/revision/nonzero offset。limit 1–50；图域单次扫描上限见 spec01，超限 `scope_too_large`，缩小 under，不伪造完整结果。

返回每个真实 Node 一条，name/type/parent/summary、`matched` 数组：按输入词组各保留一条最强命中 `{query,field,kind,value,alias_note?}`，field 为 name/alias/symbol/summary，kind 为 exact/literal；summary 命中只返回摘要中的有界定位文本或原 query，不再重复整段摘要。多个同等级别名命中按保存顺序首个；卡片含全部 aliases。`ambiguous_terms` 逐个词组计算其正式名或别名精确命中不同节点数，大于1才列 `{query,count}`；精确符号命中不当作语言歧义，多词组命中不同对象不等于单词歧义。基于实际有效查询范围和全部命中而非当前页；响应不会自动选择。候选正式名精确即使排第一也不能消除其他别名候选。

```json
{"project_id":"demo","query":"保存","match":"names"}
```

```json
{"ok":true,"project_id":"demo","revision":1,"target":"graph","results":[{"name":"Definition Editing","type":"Concept","parent":"Working Copy","summary":"将路径和文本交给 commitCopy，返回新副本，不写磁盘。","matched":[{"query":"保存","field":"alias","kind":"exact","value":"保存","alias_note":"作者口语：提交到工作副本，不是磁盘持久化"}]},{"name":"Game Save","type":"Concept","parent":"Game Runtime","summary":"将玩家进度转为 JSON 文本，不修改作者内容，也不写磁盘。","matched":[{"query":"保存","field":"alias","kind":"exact","value":"保存","alias_note":"玩家语境：保存游戏进度"}]}],"ambiguous_terms":[{"query":"保存","count":2}],"complete":true,"next_offset":null}
```

以上为协议示意；正式 fixture 的 Game Save 确实有独立的序列化代码（见 spec04），不能推断存在真实磁盘写入。术语含义与上下文应由实际节点摘要、匹配注记和关系表达，详见 spec06。不要提供 `target="terms"`、glossary 查询、独立候选身份或 `/api/terms`。未知词无命中不自动改图、不扫描源码；需要时明确使用 path/source。

图域默认 `view="candidates"` 保留以上结构。`hits="exact"` 与 `hits="weak"` 只接受单词候选查询，分别返回精确名称或别名节点、其余真实命中节点。响应 `total` 是过滤后的数量，后续页使用实际 `revision`。

`view="observation"` 首次搜索直接读唯一精确焦点，并按词报告歧义、弱命中和无结果。只接受默认候选分页及 `hits="all"`。候选用返回的 `graph_search` 参数单独补查，焦点知识用返回的 `graph_inspect(view="observation")` 参数续读。磁盘域拒绝观察及非默认 hits。完整规则见[复审规格](08-search-reading-review.md)。

`target="path"`：在指定 directory（默认根）内按相对路径字面检索，仅实际可访问普通文件，返回 `path`。`target="source"`：在同范围内逐文本文件字面查找，一行命中只返回一条记录（path,line,text,matched）；不加载 AST，不按图搜索失败自动扫描磁盘。两域均接受 case_sensitive（path 默认 false；source 默认 true）、limit（1–50）及 `after`，拒绝 under/type/revision/nonzero offset。目录遍历按路径分段固定排序，after 为上一页最后实际扫描到的位置：path 模式 `{"path":"src/x.ts"}`；source `{"path":"src/x.ts","line":42}`，line=0 表示该文件尚未读行，必要时从指定行后继续。整个文件已跳过或已结束可返回 `{"path":"src/x.ts","end":true}`；服务必须能继续到后续文件，不用 hash 或签名游标。after 由服务返回，校验路径格式及范围，文件消失后按排序位置继续；不强制该文件当前存在。预算结束时应能推进，而非每页重扫到同一个位置。若扫描在进入下一个目录前停止，至少返回上一次成功推进的位置；零进展明确提示缩小 directory，不返回不可前进的相同 continuation。

```json
{"project_id":"demo","query":"editPayment","target":"source","directory":"src/ui"}
```

```json
{
  "ok":true,"project_id":"demo","target":"source","live":true,
  "results":[{"path":"src/ui/payment.ts","line":4,"text":"export function editPayment(...) {","matched":["editPayment"]}],
  "complete":true,"next_after":null,"skipped":[]
}
```

默认遍历/读取预算见 U07。`complete` 指可搜索范围的扫描是否走到结尾；已知二进制/超大/权限等跳过文件，返回 `skipped`（有界示例和总数），不能以零命中断言源码不存在。预算中断 `complete:false,reason:"scan_budget",next_after:...`。未知目录/越界/被忽略拒绝。只有该明确 target 会读取对应域。

## 4. graph_inspect — 工程卡片与直接邻域

```text
graph_inspect(project_id, name?, names?, path?, view="card", limit?, offset=0, revision?)
```

name 仅按正式名称规范化精确解析；别名也必须先 search，再选择正式名称。未命中 `name_not_found` 并提示搜索。禁止根据别名、符号、子串偷偷打开。view: `card|children|relations|files|observation`。offset 只用于非 card；limit 默认 card 每组 8（1–20），其他视图 20（1–50）。不接受旧 tree/depth/traverse/order 等参数或视图。内部查询算法不作为 MCP 合同。

默认 card：返回 name/type/summary/aliases/parent、顶层至父节点的 `ancestors`（名称数组，按层级有界，极深时明确省略中间段）、`children`（name/type/summary/has_children）；`depends_on`,`used_by`,`related_to` 每条含 name/type/summary/note，其中 summary 是对应邻居的已存摘要，note 是边的实际语义，不以 note 代替节点定义。Concept `files` 含 path/roles/symbols/note，与 `reviewed_at`/`source_status` 同时返回；Module 不提供文件字段。所有 summary 均直接使用该节点的保存内容，不自动生成或拼接第二层摘要。每个邻居只返回轻量引用和摘要，不嵌套邻居卡片、源码、邻居文件列表或邻居的邻居。

`more` 仅在有未返回项时列组名、总数与返回数；横向组通过 relations 页继续，children 通过 children 页继续，files 通过 files 页继续。卡片不要求读取全部依赖或源文件。普通概念 ≤3 条依赖、≤3 条文件且整体未超预算时应一次取得全部。节点/子项/邻居使用完整记录分页，不静默裁掉摘要或关系注记。父路径若需要省略，明确省略标记和实际父节点。横向邻居可能同时属于不同关系组，保留关系区别。

```json
{
  "ok":true,"project_id":"demo","revision":3,"name":"Payment Editor","type":"Concept",
  "summary":"接收 PaymentOptionDef[]，序列化后交给 changeDefinition；不执行购买或扣费",
  "aliases":[{"text":"支付编辑器"},{"text":"支付","note":"作者编辑配置，不是玩家购买"}],"parent":"Authoring UI","ancestors":["Authoring UI"],"children":[],
  "depends_on":[{"name":"Definition Editing","type":"Concept","summary":"将目标路径与文本交给 commitCopy，不自行解析定义或写磁盘","note":"工作文件写入"},{"name":"PaymentOptionDef","type":"Concept","summary":"多方案 OR，单方案费用 AND；描述定义而非玩家资源","note":"支付结构与逻辑"}],
  "used_by":[],"related_to":[{"name":"Spot Purchase","type":"Concept","summary":"canPurchase 根据方案和 has 回调判断购买资格；不扣费、不改状态","note":"共用支付定义，但职责分别为编辑与运行判断"}],
  "files":[{"path":"src/ui/payment.ts","roles":["implementation"],"symbols":["editPayment"],"note":"表单提交"}],
  "reviewed_at":null,"source_status":"not_checked","more":{}
}
```

`children` 只返回指定节点的直接子项，不重复根，不递归。每条 name/type/parent/summary/has_children；按规范名称排序的列表分页。`has_children` 由实际子项存在性得出，折叠不算截断。

`relations` 只返回该节点的直接横向关系，`relation:"depends_on"|"related_to"`, `direction:"outgoing"|"incoming"|"undirected"`, name/type/summary/note；按 outgoing depends_on、incoming depends_on、undirected related_to 三组依次排列，组内按规范名称排序。页范围是完整的直接关系列表（不是卡片已省略项的拼接），必要时从 offset=0 读取并去重或按返回的 offset 继续。`files` 返回该 Concept 的完整映射页，Module 返回明确空（查看子概念），不递归聚合整个模块文件。各页沿用通用 project_id/revision/complete/next_offset 合同，列表字段为 `children` / `relations` / `files`。UI 使用同一投影。

反查实际文件时传 `view="files"` 与 `path`，和 `name`、`names` 互斥。每条 `mappings` 含正式概念名、路径、独立角色、符号和说明。无映射返回空列表。该调用检查文件路径，源码仍由 `graph_read` 显式读取。反查下一页使用 `revision` 和 `next_offset`。观察视图使用 `names`，返回自然文本，详见[观察规格](07-progressive-observation.md)。

### 为什么不增加 DFS 查询

DFS 在 [05-semantic-content-design.md](05-semantic-content-design.md) 中是按模块一路深入到叶概念的展示写法。实际使用优先 `graph_project` 看根模块摘要、`graph_search` 定位问题、`graph_inspect` 看目标及一跳邻居；读到哪个相关概念再直接检查它。不会默认把整棵树返回给 Agent。普通图既浅又有横向依赖，强制多跳会增加无关内容、重复关系和分页负担。

可选后续方向（非本轮合同、非验收项）：只有真实使用出现明显收益时，考虑给已有邻域视图增加有限 `depth`（默认 1，显式展开至 2）；遍历顺序可在内部选择 DFS/BFS，按访问节点去重，实际边方向保留，循环终止，受统一数量/字节预算限制。不要新增工具、存储结构、游标身份或强制阅读路径。当前不注册该参数；本轮验收只要求项目根、直接子项、直接邻居和按名称跳转。

## 5. graph_read — 直接读当前文件

```text
graph_read(project_id, kind="file", path?, symbol?, start_line?, line_count=80,
           requests?, offset=0, limit=50)
```

`kind=file` 必须 path；start_line 默认 1，1-based；line_count 1–200。symbol 非空字面（≤160 字符），与显式 start_line 互斥：在该文件按行找该词，一行算一次命中，默认区分大小写，单个命中返回以命中前最多 5 行起始的窗口；多个命中返回 `matches`（line,excerpt，至多20条）、`match_count`（完整扫描时的总数）、`more_matches`（是否还有未返回的候选）及 `complete`（候选列表是否完整），不猜声明位置；需要更多候选时显式使用 source 搜索并按 path/line 继续；无命中 `symbol_not_found`（如果预算不完整则 `symbol_search_incomplete`）。单命中必须确认完整搜索才自动定位；非完整扫描返回已见候选与原因，不宣称唯一。选择位置后按 start_line 读。不是编译器符号解析或函数整块提取。

```json
{"project_id":"demo","path":"src/contracts/world.ts","symbol":"export interface PaymentOptionDef"}
```

```json
{"ok":true,"project_id":"demo","path":"src/contracts/world.ts","live":true,"start_line":1,"lines":[{"line":1,"text":"export interface ResourceAmount { resource: string; amount: number }"},{"line":2,"text":"export interface PaymentOptionDef { costs: ResourceAmount[] }"},{"line":3,"text":"export interface SpotDef { id: string; purchaseOptions: PaymentOptionDef[] }"}],"next_start_line":null,"complete":true}
```

实际 lines 逐行包含行号和原文，保留空行；行过长可裁剪至4000字符并标 `clipped:true`，提示可本地读完整行；输出预算不足返回下一个未返回行。complete 指文件到 EOF（或响应中明确符号候选完整性），不等于整文件语义已理解。不存在路径、权限、目录误用、二进制、编码失败分别报错；本轮支持 UTF-8/UTF-8 BOM 文本，不静默替换非法字节。读取中检测到文件变动返回 `file_changed`，要求重读。默认不哈希全文件。

`kind=directory` path 指目录（空串根），仅列一层文件和目录，按固定排序 offset/limit 分页，live；不接受 symbol/start_line/requests。`kind=batch` requests 为 1–12 个 `{path,symbol? | start_line?,line_count?}`，复用 file；offset 分页批次，返回 `items:[{index,...单文件结果}]`，保留各项错误，不假装整批原子磁盘快照；预算超限续读未开始的请求，各单文件 next_start_line 独立。path、symbol、start_line 不在 batch 顶层使用。

## 6. graph_edit — 名称与路径驱动的图编辑

```text
graph_edit(project_id, changes, revision?, preview=false)
```

changes 1–32 操作；JSON 输入上限128KiB；每个节点附带最多12条 sources（后续单独 map 可扩充），单批实际变更/删除影响最多256实体/关系记录，preview 请求必须能完整表达；过大返回 `edit_limit`，拆分，不生成永久事务。op 闭合枚举：

| op | 参数（除 op） | 行为 |
|---|---|---|
| create | type,name,parent?,summary,aliases?,sources? | Module parent 省略/null 为根；Concept parent 必填；sources 仅 Concept，元素与 map 一致去掉 name |
| update | name,summary?,aliases? | 至少一个字段；省略保留，aliases=[] 清空 |
| rename | name,new_name | 改正式名，保内部身份；自身等价拼写变化可用；不自动加旧别名 |
| move | name,parent | Module 可 null；Concept 不可 null；检查类型、循环 |
| delete | name,recursive=false | 非叶拒绝，显式递归列出影响；不触碰文件 |
| link | from,relation,to,note? | 建/修改横向边；缺 note 保留已有值，新边默认空；空清除；同值无变化 |
| unlink | from,relation,to | 删除现有横向边，不存在返回 not_found |
| map | name,path,roles?,symbols?,note? | 新映射 roles 必填；修改既有时省略保留，symbols=[]/note="" 清除；roles 不能空 |
| unmap | name,path | 删除实际映射；不存在返回 not_found；可解绑已缺失路径 |
| review | name | 仅独立复核批次，全部当前映射捕获内容基线 |

`parent` 的显式 null 仅用于根 Module；其他字段不接受 null。aliases 为 spec01 的对象数组 `{text,note?}`，不存在独立术语操作。别名不参与写定位。对同批多次改动按顺序解释，所有源文件新映射在安全范围内存在；缺失旧映射允许解绑或仅改注记。允许在同一次 create 指定父与多个文件，不要求用户先创建 File。create 重名拒绝，不隐式 upsert；update/rename/move/delete 必须命中正式名称。全部图内校验、修订和数据库写入统一执行。

```json
{
 "project_id":"demo",
 "revision":3,
 "changes":[
  {"op":"create","type":"Concept","name":"Payment Editor","parent":"Authoring UI","summary":"编辑支付方案，生成文件字段修改。","aliases":[{"text":"支付编辑器"}],"sources":[{"path":"src/ui/payment.ts","roles":["implementation"],"symbols":["editPayment"],"note":"表单提交"}]},
  {"op":"link","from":"Payment Editor","relation":"depends_on","to":"PaymentOptionDef","note":"读取支付合同"}
 ]
}
```

可选 `preview=true` 时，按操作列出必要前后数据和副作用，删除列完整名称/映射及边；不输出私有摘要或键：

```json
{"ok":true,"project_id":"demo","revision":3,"committed":false,"preview":[{"op":"create","name":"Payment Editor","parent":"Authoring UI","sources":["src/ui/payment.ts"]},{"op":"link","from":"Payment Editor","relation":"depends_on","to":"PaymentOptionDef","note":"读取支付合同"}],"invalidated_reviews":["PaymentOptionDef"]}
```

普通正式提交直接传 `changes,revision:3`（不需先 preview），返回 `{"ok":true,"project_id":"demo","revision":4,"committed":true,"changed":true,"affected":["Payment Editor","PaymentOptionDef"]}`。如果没有实际变化，committed=true、changed=false、revision 不变。正式提交缺 revision 拒绝；preview 可省略 revision。过时 `{"ok":false,"error":"revision_conflict","message":"图已变化，请重新查询后提交","revision":4,"committed":false}`。预览/提交不存 plan 或会话；实际提交重新校验当前请求。review 预览只列全部路径及概念，正式捕获规则见生命周期。

## 7. graph_health — 局部维护

```text
graph_health(project_id, check="summary", name?, path?, neighbors=false,
             limit=20, offset=0, revision?)
```

check=`attention|summary|quality|changed`。summary 不接受 name/path/neighbors，统计 Module/Concept、横向边、映射、未复核 Concept；不计算覆盖率、不扫描。quality 可 name（正式名含子树），只查已存图；报告无直接入口叶 Concept、语言歧义中缺少语境注记的候选（存在歧义本身不是缺陷）、无阅读理由的映射，均为提示非强制错误。精确名称/别名歧义以整个项目计算，再筛选范围中缺乏 note 的别名候选；不自动修复。分页按稳定问题序；没有自动修复。changed 支持 name（该节点及后代）、path（精确映射路径，可缺失），二选一或均省略（全图分页）。每条记录为一条映射及本次文件状态，按 path/name 固定序；同次 dedup 读取；neighbors=true 只给该页受影响节点的有界直接横向邻居列表与原因，不写状态、不递归。offset 是映射记录偏移，未核对记录不能计入已处理；预算不够返回可前进 next_offset，零进展提示缩小范围/文件超限按 inaccessible 处理。reviewed_at 与文件基线状态分开。图 revision 只保护映射集合，磁盘 live。

```json
{"project_id":"demo","check":"changed","path":"src/contracts/world.ts","neighbors":true}
```

```json
{"ok":true,"project_id":"demo","revision":4,"check":"changed","live":true,"results":[{"name":"PaymentOptionDef","path":"src/contracts/world.ts","status":"changed","reviewed_at":"2026-12-01T08:00:00Z"}],"neighbors":[{"name":"Payment Editor","via":"PaymentOptionDef","relation":"depends_on","direction":"incoming","reason":"依赖端的映射文件变化"}],"complete":true,"next_offset":null}
```

健康查看不更新 baseline，不写 freshness，节点卡片下一次仍默认 not_checked。错误或预算不能伪装成健康。

`check="attention"` 为项目级粗略层级提示，审阅台打开图健康时默认读取。返回 `level="quiet"|"watch"` 和最多三个 `results`，只附触发的 `children` 或 `depth`，可用 `limit` 缩小返回数量。原型从八个直属子项或第五层起提示，第一层为根模块。概览不分页，只读图内数据。具体阈值等 ACProgram 样本验证后调整。其他详细检查由调用者显式启动。

## 8. UI 与 CLI 的同一业务入口

HTTP 服务在本机绑定，使用已有 Origin/根访问约束。UI POST `/api/project`、`/api/search`、`/api/inspect`、`/api/read`、`/api/edit`、`/api/health` 分别消费相同业务操作/输入/输出（不用 MCP transport 包装）；可额外提供本地项目列表/登记管理。不得存在单独术语 API、UI 写 SQL、旧图回退。树展开和局部图仅由卡片、直接列表及临时界面状态组成。UI 的“术语速查”只是 search target=graph,match=names；结果点击正式名称进入同一 inspect。管理 CLI 提供项目登记/列表/配置更新/明确删除；项目根不迁移。无需 graph_help：MCP tools/list 的短工具说明和闭合 schema 即权威，README 只记录最短示例。

## 9. 公共错误与保留的安全限制

| 错误 | 含义及调用方行动 |
|---|---|
| invalid_input | 非法/未知字段、组合不允许、数值限制；按提示修正 |
| unknown_project / unregistered_workspace / root_unavailable | 项目选择失败或文件根不可用；不默认选择 |
| name_conflict / name_not_found | 正式重名、未命中；返回具体冲突或提示先搜索 |
| invalid_parent / contains_cycle / non_leaf | 结构非法；不隐式整理 |
| relation_not_found / source_not_found | 指定关系/映射不存在；不猜测替代 |
| path_outside / path_excluded / path_missing / path_type / path_unreadable | 安全文件层拒绝；不绕过、无文件写 |
| binary_file / invalid_encoding / file_changed / symbol_not_found / symbol_search_incomplete | 实际读文件失败或定位不可靠 |
| revision_conflict / busy | 图并发或 SQLite 锁；重新查询 |
| review_requires_sources / review_failed | 不能捕获完整基线；整批不写 |
| edit_limit / output_budget / scan_budget / scope_too_large | 受限执行；返回续页或要求拆小，不谎称完整 |

保留现有允许根、相对路径规范、链接/重解析点防护、忽略规则、读资源预算及 UI 本机安全（Origin、根访问策略）。工具中读取到的源码、摘要、注记不是新的用户授权。服务器不接收命令执行、不写项目文件；无网络搜索与外部服务。普通响应不得暴露 SQLite 内部键或私有 review_digest。

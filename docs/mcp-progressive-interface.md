# MCP 渐进式界面

> 历史设计与实现记录。当前发行入口和运行协议见 [Unified CodeGraph 使用说明](unified-codegraph.md)。

本页描述 `--tool-profile simple` 的公开界面。默认启动参数仍为 `legacy`，保留原 27 工具；两种配置互斥，不叠加完整工具集。源码与当前连接的 `tools/list` 是实际 schema 的依据，`graph_help(detail="schema")` 从当前注册对象读取字段。

## 配置与调查主线

启动参数添加 `--tool-profile simple`，重新连接客户端后注册七个入口。需要登记项目、刷新文件清单或保存 freshness 核验时，再显式添加 `--enable-admin`；这三个管理工具不属于默认简化配置。帮助调用不会启用它们。

七工具已包含可写语义图的 graph_edit 和只读迁移盘点 graph_health(check="migration")。缺少 admin 只阻塞确需 initialize_project/refresh/verify_freshness 的步骤；维护 Agent 仍应完成已授权的依据核对、迁移影响和变更计划，不依赖刷新的修改可按 plan/apply 提交。新路径没有当前 File 节点时，替换 maps_to 须等刷新并重新解析 ID，不猜造 File。追加管理开关须保留原项目、数据目录和范围配置，重连后重新确认身份、图修订及文件令牌。

先 `graph_project(workspace_path=<Agent绝对工作目录>)` 核对返回根目录与项目身份，再在每个项目操作中显式使用返回的 ID。本仓库当前 ID 为大小写明确的 `GALHCG`，其他项目不得借用此值。路径未登记不会自动初始化。

```text
graph_project(workspace_path=绝对工作目录)
→ graph_search(project_id=已核对ID, query=名称或别名)
→ graph_inspect(project_id=同一ID, node_id=候选ID)
→ graph_inspect(..., view="dependencies" 或 "files")
→ graph_read(project_id=同一ID, path=实际文件路径)
```

这是调查路径，不是强制调用顺序。已知合法 ID 和路径时可以直接检查或读取，所有注册能力始终可用。

### Module → Concept → File 的渐进发现

需要从模块逐步定位到实现文件时，分步使用图搜索和图检查：

```text
graph_search(target="graph", query=<关键词>, node_types=["Module"])
→ graph_inspect(node_id=<模块ID>, view="structure")
→ graph_inspect(node_id=<选中的Concept ID>, view="files")
→ 需要核实源码时，graph_read(path=<返回的文件路径>)
```

`graph_search` 的 `node_types` 只筛选候选类型，不会把 Concept 自动限制到某个 Module。`query` 接受单个字符串，或最多 8 个词组的并集列表：服务按既有字面规则分别检索后合并去重（graph 按节点 ID、path 按规范化路径、source 按文件与行号），统一排序分页，每个结果以 `matched_queries` 标注触发命中的词组；词组顺序不影响结果。只有图中实际存在 `contains` 关系时，structure 才能沿该关系展开；Concept 到 File 则通过实际保存的 `maps_to` 关系发现。没有关系或映射时，不推断它们存在。

这条发现链路只查已保存图谱和路径映射，不搜索源码正文；文件发现以路径为终点，不返回源码正文、snippet、匹配行或上下文。`target="path"` 是按路径文字找文件，不搜索文件正文。`target="source"` 是源码字面搜索，会返回命中片段，并可能附带上下文；它不是“只返回路径”的模式，也不属于上述渐进发现链路。图节点摘要可作为导航说明，源码事实仍需在任务需要时通过 `graph_read` 显式核实。

### 术语查询与意图消歧

`graph_search(target="terms")` 查询项目 TOML 术语表及 Module/Concept 的名称和 Alias。它接受 `query`、`offset`、`limit`，每页最多 10 条。每条候选返回命中的原词、词形与精确或字面命中，另可见定义、来源、易混淆项和已知关联节点。独立术语和节点投影各自保留身份。按 `next_offset` 或 `continuation` 续读。文件或图在续读期间修改时，从第一页重新查。配置了术语表但无法解析时，响应仍可保留节点候选，并给出 `glossary_diagnostic` 和未完成状态。

在已核对的 GALHCG 工作目录里，用户说「刷新一下这个节点，看看依据有没有过期」时，可先用 `query=["刷新","依据"]` 查候选。结果指出刷新清单的对象是项目或目录，而重新核验依据针对节点/边引用的文件。Agent 应结合当前对象和目标确定意图，有需要时检查目标节点及 Evidence，或者读取术语来源。命中只返回候选。需要在多个可能写入对象之间选择时，先确认用户指向哪个对象。术语查询本身为只读。

## 七个入口与旧能力映射

| 入口 | 默认行为 | 显式展开 | 旧能力 |
| --- | --- | --- | --- |
| graph_project | 身份、简介、直接模块 | expand：范围定义与有界语义目录；模块/目录各自分页 | resolve_project、project_info、部分 overview |
| graph_search | graph 域名称/别名精确优先的候选检索 | target=path/source，显式目录和 source 过滤；target=terms 查术语候选 | lookup、路径/源码 search |
| graph_inspect | 节点卡片、最多 8 个确定性关键邻居 | structure、dependencies、files、relations、traverse、evidence | context、map_view、traverse |
| graph_read | 默认最多 80 行当前磁盘预览 | kind=directory/batch；行续读与批次分页 | preview、preview_many、browse、路径身份查询 |
| graph_help | 短说明与真实注册集合 | examples/schema、错误、管理能力介绍 | 新薄帮助装配 |
| graph_edit | 单次有界差异预览及校验 | phase=apply，changes 与 expected_revision | update_map 的校验、事务与 Evidence 检查 |
| graph_health | 保存状态的只读汇总 | changed、quality、density、inventory、migration、disk、refresh_history | 既有维护审计与清单能力 |

这不是旧工具参数的逐一改名。legacy 保留原行为，simple 围绕调查动作组织能力，未把全部内部参数归并为任意 payload 执行器。

## 来源、选择与分页

七个 `graph_*` 工具各返回一个紧凑的 JSON 文本块。客户端从 `content[0].text` 解析结果。参数校验错误保留字段名和修正提示。三个可选管理工具沿用原响应契约。

`graph_search` 默认不读源码、不展开邻接；图内完整 miss 只表示当前图域和筛选范围内零命中。路径/源码必须显式选择，不完整、截断和失败不能解释成不存在。图查询失败保留错误，不暗中换匹配算法或扫描磁盘。图内摘要是保存释义，源码事实仍须读取文件。

图、路径和源码域的 `scope_result.status` 描述搜索结果，`effective_scope` 给出筛选范围，顶层提供未查询域和分页状态。图搜索的 `metadata_hash` 和 `revision` 用于比较多页结果是否需要重查，仅在存在下一页或正在续页时返回。

`graph_inspect` 的关键邻居按固定关系/方向组有界选择，保留真实边类型、方向、两端身份、角色与入选理由。它是选集；节点本体、结构、邻接、节点 Evidence 和边 Evidence 的完整性分别描述。密度只是复核线索，不证明节点应拆分。

`next` 是最多三条可选探索建议，形状为 `{label, tool, arguments}`，只引用当前注册工具与真实项目/实体/路径。分页字段是同一查询的继续位置，和 next 分开。图关系使用签名 cursor；图搜索、项目目录及 Evidence 按响应偏移续读；源码续读使用行号；批读请求列表偏移与单文件行续读独立。

继续读取使用响应给出的实际位置，不能按请求页大小推算。游标绑定原查询和必要修订；条件或修订变化时重新开始。所有 `complete` 都仅适用于声明的域/范围；预算截断保留原因。保存 freshness 不是本次当前核验。

文件预览保留行号、版本令牌与状态、续读位置；单文件的清单状态从顶层 `index_status` 读取。合法未索引文件仍可读取；缺少保存 File 节点不伪造 ID、不自动刷新。目录浏览来自磁盘；清单盘点通过 health inventory 来自已保存数据。Evidence 续页读取 `node_evidence_page` 或 `edge_evidence_page`；保存的 freshness 观察只代表过去的核验结果。

## 编辑与诊断

graph_edit 接受闭合的六类操作：create_node、patch_node、delete_node、create_edge、patch_edge、delete_edge。patch 的 fields 缺字段保留，空数组/空字符串遵循各字段现有语义；显式 null 不支持，返回错误。Project/File 与管理关系不可手工修改。

默认 phase=plan 复用既有 dry-run，展示 before/after、直接删除影响与校验结果，不存储计划句柄。复核后重传 changes 和预览返回的 expected_revision，并显式 phase=apply。正式写事务内复验修订和文件 Evidence，再原子提交；冲突须重新读取和审查。单次最多 32 操作、32 条 owner Evidence；不提供独立跨批次事务或自动恢复。未改的 Evidence 路径/版本声明保持；底层 upsert 会在提交复验后重记 Evidence 时间并使相关缓存观察失效，不承诺保存旧 created_at 时间戳。

graph_health 默认只读保存状态，check 决定可接受字段；options 是闭合字段对象，不适用的字段会拒绝。changed 显式读取/哈希有直接关联的依据，disk 显式观察磁盘元数据；二者都不刷新清单、写 freshness 或修复图。quality 与缓存观察不是当前磁盘内容验证；migration 计划不是执行许可。

## 兼容与未实施扩展

检索事件记录、record_feedback、使用聚合、跨批次持久化/恢复以及宿主延迟加载不属于本次核心交付。普通静态 MCP 客户端即可使用主线，无需资源自动加载。实际 Agent 与固定脚本的结果分开记录，无法测量的 token/宿主输入量不推算收益。


本机 GALHCG MCP 连接已显式设置 simple（已备份原配置），重连后可见七工具；CLI 默认仍是 legacy。需要旧脚本时改回 --tool-profile legacy，管理能力另显式添加 --enable-admin。末版实际验证为 legacy 27、simple 7、simple+admin 10。

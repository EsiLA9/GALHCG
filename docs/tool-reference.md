# MCP 工具与行为参考

本页下方为 legacy 的 27 工具参考。simple 静态注册七个 graph_* 入口，参数/分页映射见 [渐进式界面](mcp-progressive-interface.md)；精确 schema 可由已注册 graph_help(detail="schema") 获取。新工具不接受旧工具统一的 include_metadata 参数。

> 初次接入和安全首调见 [快速接入指南](quickstart.md)。本页覆盖工具参数、结果边界和高级工作流；实际 schema 以运行中的 MCP 工具定义为准。

## 工具

所有工具默认精简返回；通过 `include_metadata` 显式选择附加信息，完整字段矩阵见 [精简返回契约](response-profile.md)。下文的参数来源、身份来源、统计追踪及长指引字段只在对应组开启时返回；业务结果、错误、令牌与独立分页控制仍默认保留。

除 `initialize_project` 外，所有读取或维护具体项目数据的工具都要求显式提供 `project_id`，单项目与多项目服务一致；`default` 只是可能存在的旧存储 ID，不代表调用方的工作目录。`status` 用于发现登记项目，`resolve_project` 接受调用方明确提供的绝对工作目录。先比较解析结果中的项目根目录/指纹与任务目标，再将返回的 ID 传给每一次后续项目调用。解析是无状态匹配，不读取 MCP 客户端当前目录，不保存隐式选择，也不注册新项目；显式开启 identity 组时，成功响应含 `project_selection`（`mode="explicit"`、`reason="caller_supplied_project_id"`、`selection_is_persistent=false`），记录本次显式选择来源，不代表权限判断。若省略 ID，服务返回 `project_id_required` 诊断及候选项目提示，不会代选；未登记目录或身份不匹配时，应检查初始化入口和服务允许的根目录范围，不得静默改用其他项目。

分页结果统一报告 `complete`、`truncated` 和 `stop_reason`。普通续页为 `complete=false`、`truncated=false`、`stop_reason="page_limit"`；预算或硬限制截断结果时 `truncated=true`，即使仍有安全续读位置也会保留对应预算原因。续读字段按数据域提供：图遍历与文件变化复核使用自包含的 `next_cursor`；列表、搜索和状态等页面使用响应中的 `next_offset`；节点上下文在各 Evidence 页中报告偏移与完整性。新增的指导字段属于补充信息；若 48KB 响应上限导致省略，会设置 `advisory_omitted`。完整数据和必要身份信息无法一起返回时，工具返回有界的 `output_budget` 错误，不返回不完整记录。始终原样使用服务返回的续读值。

### `resolve_project`

将调用方显式传入的工作目录匹配到服务持久化登记的项目根，或通过启动参数 `--root` / `--project` 登记的项目根。路径必须存在且是绝对目录；工作目录可以等于项目根，也可以是其子目录。它只返回项目 ID 和匹配信息，不改变服务配置或后续调用的项目选择。

```json
{"workspace_path":"D:\\work\\my-project\\src"}
```

成功结果包含 `project_id`、规范化的 `workspace_path`、匹配的 `root_path`；identity 组另返回 `match_type` 和 `selection_is_persistent: false`。调用方必须核对根目录确实属于本次任务，再在后续每个项目绑定工具中显式使用返回的 ID。省略 ID 的项目操作返回 `project_id_required`、候选 ID/根目录提示及 `request_executed: false`；未知的显式 ID 返回 `unknown_project` 和候选提示。目录未登记时返回 `workspace_not_configured`；同根目录被不同 ID 重复登记时返回候选列表，要求调用方显式消歧。相对路径、不存在的路径和文件路径会分别返回输入错误。

### `initialize_project`

这是唯一不要求已有 `project_id` 的项目绑定入口。它要求显式提供存在的绝对项目根目录和非空显示名称；默认 `dry_run=true` 只预检身份与允许的根目录范围，不写入登记表、文件清单或语义图，也不扫描项目文件。预检返回候选 ID、规范化根路径、显示名称及创建或复用意图。核对结果并确认本次任务授权后，调用 `dry_run=false` 创建或复用项目登记和空图根；同一根目录重复请求复用唯一现有身份和原显示名称，包括旧存储 `default`，不会重复建图或迁移命名空间。正式结果包含 `project_id`、`root_path`、`display_name`、`created`、`dry_run`；guidance 组另返回 `next_steps`；成功后立即可以显式使用该 ID 调用其他工具，其他运行实例会同步已持久化的登记。初始化不刷新文件清单，也不创建 Concept 或关系。若根目录未登记且当前服务策略不允许该路径、根目录存在身份冲突，或输入有歧义，应按诊断停止并复核服务配置。

```json
{"workspace_path":"D:\\work\\my-project","name":"My Project","dry_run":true}
```

项目可通过 `scope_presets` 持久化命名盘点范围。每项包含根相对 `directory`、`include`、`exclude` 和 `description`；最多 32 个范围，名称最多 64 字符、说明最多 256 字符，每个模式列表最多 32 条且每条最多 256 字符，规范化 JSON 总量最多 64 KiB。`scope_presets` 省略时保留已有配置，传 `{}` 表示明确清空；`dry_run=true` 只预览，只有 `dry_run=false` 才保存。它只保存路径筛选定义，不扫描磁盘、刷新清单或创建语义节点。

### `browse`

列出目录的直接子项，并按相对路径排序。项目绑定工具均需在请求中传入已核对的 `project_id`。参数：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `directory` | `""` | 项目根目录或项目内相对目录，使用 `/` 分隔 |
| `limit` | `100` | 每页数量，最大 `500`；超过上限时按上限返回 |
| `offset` | `0` | 已枚举结果中的起始位置 |

每项包含 `path` 和 `type`（`file` 或 `directory`）。`pagination` 会返回下一页偏移、是否还有结果、枚举是否触顶以及继续浏览提示。单次最多检查 10,000 个直接子项；更大的目录会明确返回 `enumeration_limited`，并提示进入更小的子目录。结果正文最多 48,000 UTF-8 字节。

调用示例：

```json
{"project_id":"app","directory":"src","limit":100,"offset":0}
```

### `preview`

从 1 起始的行号读取 UTF-8 文本，接受 UTF-8 BOM，并返回每行的实际行号。参数：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `path` | 必填 | 项目内相对文件路径，使用 `/` 分隔 |
| `start_line` | `1` | 起始行，必须大于等于 1 |
| `line_count` | `80` | 请求行数，最大 `200`；超过上限时按上限返回 |

调用示例：

```json
{"project_id":"app","path":"src/main.py","start_line":1,"line_count":80}
```

常见流程是先将 `browse` 返回的文件 `path` 传给 `preview`，再按 `next_start_line` 读取下一段。

`preview` 还会返回不透明的 `version_token`、`version_token_status`、`version_token_reason`，以及令牌对应快照的 `source_mtime_ns` 和 `source_size`。对不超过 64 MiB、且快照在 5 秒预算内完成的文件，服务将同一份内存快照用于预览和生成令牌；令牌只对应实际预览所用的字节。快照内容最多 64 MiB，只保留在内存、不写入磁盘。超大、超时或在快照时检测到变化的文件仍可按原预算预览，但不会获得令牌。令牌用于 `update_map` 依据校验，调用方无需计算或暴露文件哈希。

结果中的 `truncated`、`reason`、`next_start_line` 和 `continuation` 说明内容是否截断及如何继续。正常到达文件末尾时 `reason` 为 `file_end`，且没有下一行号。输出最多 48,000 UTF-8 字节；单行最多 8,192 字节；一次调用最多读取 1 MiB。超长行不会被伪装成完整行，也不支持拆分读取行内字节。读取预算不足以定位请求的行号时，结果会明确说明无法续读，因为原型没有行索引。

错误响应包含 `ok: false`、可区分的 `error` 代码和说明。常见代码包括 `invalid_path`、`not_found`、`not_directory`、`not_file`、`ignored`、`unreadable`、`link_disallowed`、`binary` 和 `unsupported_encoding`。

### `search`

使用 `mode` 明确选择路径搜索、源码搜索或语义地图搜索。路径均为项目根目录下的相对路径；搜索范围和结果会遵循与 `browse`、`preview` 相同的 `.gitignore`、默认排除及链接边界。

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `mode` | 必填 | `path` 按相对路径中的文字片段查找文件；`source` 搜索 UTF-8 源码文本；`map` 搜索语义地图 |
| `query` | 必填 | `path`/`source` 最多 512 个字符，并拒绝空值、NUL 和换行；`map` 最多 256 个字符，并拒绝空值和 NUL |
| `directory` | `""` | 限定项目根目录或其子目录，仅适用于 `path`/`source`；`map` 不接受此参数 |
| `limit` | `20` | 返回结果数，最大 `100`；超过时会截断并说明原因 |
| `context_lines` | `0` | 源码命中行前后各返回多少行，范围 `0` 到 `5`；仅适用于 `source` |
| `case_sensitive` | `true` | 是否区分大小写 |
| `offset` | `0` | 仅 `map` 模式使用的分页偏移 |
| `node_types` | 不限类型 | `map` 节点类型筛选：`Project`、`Module`、`Concept`、`File` 的非空子集 |
| `lifecycles` | 不筛选 | 仅 `map` 使用；按 `unspecified`、`proposed`、`implemented`、`historical` 的非空子集筛选 Module/Concept |

路径搜索示例：

```json
{"project_id":"app","mode":"path","query":"入口","directory":"src","limit":20}
```

源码搜索默认按字面文本匹配，不解析正则表达式。以连字符开头的查询也按普通文字处理：

```json
{"project_id":"app","mode":"source","query":"-feature-flag","directory":"src","limit":20,"context_lines":2}
```

源码命中包含 `path`、`line_number`、短 `snippet`、可选 `context` 及片段截断状态。无法按 UTF-8 读取或在搜索期间变得不可访问的命中会列在 `skipped_files`，不会以替换字符伪装成有效文本。将命中的相对路径和行号传给 `preview`，即可继续阅读：

```json
{"project_id":"app","path":"src/main.py","start_line":42,"line_count":40}
```

每次搜索最多运行 5 秒、最多枚举 20,000 个目录项，工具结果正文最多 48,000 UTF-8 字节；超长行的命中片段会缩短。`outcome` 为 `complete`、`no_results`、`truncated` 或 `timeout`。缺少 ripgrep 时返回 `error: "rg_unavailable"`，ripgrep 执行错误返回 `error: "search_failed"`。截断结果说明 `reason` 和建议的缩小范围方式。

递归路径或源码搜索遇到不可读取的后代路径时，会保留其他可访问范围的命中，并在 `skipped_paths` / `skipped_path_count` 列出跳过项；结果标记 `complete: false`、`truncated: true`、`reason: "unreadable_paths"`（若同时触发其他限制，以对应限制原因为准）。若搜索起点本身不可读取，仍返回 `unreadable` 错误。

### `refresh`

建立或更新项目文件元数据清单。它只枚举文件系统项的相对路径、类型、大小和修改时间，不读取或保存源文件内容。首次使用 `list_files` 前需要先刷新：

```json
{"project_id":"app","directory":""}
```

省略 `directory` 或传空字符串会完整刷新项目。指定子目录会先扫描该范围，扫描全部成功后再用一个 SQLite 事务更新清单，并只删除该目录及其子项中已不存在的记录。刷新子目录不会影响其他目录；当子目录已删除时，刷新其仍存在的父目录，或执行完整刷新。成功响应含 `migration_guidance`，说明本次范围、`semantic_rebuild_performed: false` 与建议后续步骤；跨目录搬迁时，只刷新新目录不会清除旧目录清单项，也不会盘点范围外旧 Evidence，应按提示分别核对旧、新范围。移除旧 File 节点可能级联删除其映射边，路径 Evidence 仍需另行审阅。扫描遇到不可访问目录、路径超限、条目上限（500,000）或 120 秒时限时，会保留已有清单并记录失败；如果服务在刷新期间中断，`status` 会显示未完成尝试。每条刷新记录还保存扫描耗时、发现文件元数据字节总量和移除项数量，可用 `refresh_history` 分页读取。符号链接、目录联接和特殊文件按服务的访问边界跳过。同一服务进程内，同一项目的刷新会排队串行处理。若多个服务进程同时使用同一数据目录，SQLite 仍保证单次提交原子性，但并发扫描未串行化，最后提交的扫描结果生效。

`directory` 必须是项目根或项目内现存目录（空字符串表示项目根）；把文件路径传给它会返回 `not_directory`，该次刷新记为失败，原清单保持不变。可选 `include` / `exclude` 是项目根相对的 Git wildmatch 路径模式，每项最多 256 字符、最多 32 项；Windows 分隔符会规范为 `/`。`include` 为空或省略时选中全部非忽略文件，`exclude` 优先且会在进入目录前剪枝。过滤不会打开 `.gitignore`、默认排除或链接规则拒绝的路径。`include` 只筛选纳入清单的文件，不缩小 `directory` 扫描范围；精确选中单个文件也不保证扫描成本等于只扫描该文件。

根级单文件示例：

```json
{"project_id":"app","directory":"","include":["README.md"]}
```

嵌套单文件示例。`directory` 指定文件所在目录，`include` 仍使用相对项目根的完整路径：

```json
{"project_id":"app","directory":"docs","include":["docs/guide.md"]}
```

过滤刷新也会先完整扫描其实际访问的目录，然后原子提交。它只移除已完整扫描范围内、匹配 `include` 且不匹配 `exclude` 的旧文件记录；范围外和排除子树里的文件记录保留。扫描经过的目录元数据可能更新，过滤刷新不会清理旧目录记录；要清理已删除目录或确认完整覆盖时，应对现存目录执行无过滤刷新。响应与刷新历史含 `filters`，全根过滤刷新不会被统计成无过滤的完整全项目刷新。

### `refresh_history`

查询一个已配置项目的持久化刷新记录，按开始时间倒序返回。支持 `limit`（默认 20，最大 100）和 `offset` 分页；每条记录含范围、状态、耗时、文件/目录数、元数据字节、移除项及失败原因。响应不超过 48,000 字节。

```json
{"project_id":"app","limit":20,"offset":0}
```

### `status`

用于发现已配置项目，并返回根目录、文件清单、最近刷新情况及语义地图覆盖摘要。`semantic_map.node_counts` 和 `relation_counts` 分别统计 Module/Concept 节点及全部非自动管理的关系类型，`semantic_edge_count` 是这些关系总数。`contains` 可能包含 Module→File 归属边；`mapped_file_count` 统计 `maps_to` 关系涉及的不同文件数，不等于 `maps_to` 边数。当前已存依据与清单文件关联的覆盖统计不计入服务自动生成的 Project→File 结构边；它表示建立过关联的范围，不代表理解准确率。`freshness` 统计每个 owner 最近已保存观察中的 stale、fresh、unknown 与未检查数量；旧版 `context` 可能曾写入这些观察，当前新观察由 `verify_freshness` 显式写入。观察可能已过时，`status` 不会全库哈希。根目录过长时，结果会设置 `root_truncated: true` 并附带 `root_fingerprint`；比较服务配置身份时应使用完整启动配置、项目 ID 与指纹，不要按截断前缀判断。`status` 可不带 `project_id` 发现本次服务登记的项目；结果按项目 ID 排序并支持 `limit`、`offset` 翻页。输出受 48,000 字节上限约束。

### `overview`

读取一个项目的精简概况和有界的 Project→Module→Concept 结构；必须传入已核对的 `project_id`，单项目服务也一样。默认响应包含当前页节点/边、范围与分页状态；identity 组提供项目根/指纹，stats 组提供文件/地图汇总，query 组提供 `effective_query`。guidance 组的 `read_guidance` 汇总 `page_state`、续读字段、停止原因和建议动作；`complete_within_effective_scope` 只表示当前有界查询读完，不表示全图没有遗漏。普通续页按 `next_cursor` 继续，预算截断则保留 `stop_reason` 并按提示续读或缩小范围。

```json
{"project_id":"app"}
```

可传 `lifecycles` 筛选结构树中的 Module/Concept；缺省不筛选。过滤是严格剪枝，不能穿过被筛掉的语义节点。Project 根仍保留。`project.semantic_map` 摘要和 freshness 继续覆盖全项目，响应的 `semantic_map_scope` 标明该统计口径；本次调用不会核验 freshness。

### `map_view`

读取一个语义节点的常见邻接视图，固定预算；query/guidance 组分别回显有效查询与 `read_guidance`。`structure` 查看下级结构，`dependencies` 查看当前节点依赖的对象，`files` 查看 Concept 的 `maps_to` 文件映射。需要反向依赖或自定义关系、方向、跳数时使用 `traverse`。

```json
{"project_id":"app","node_id":"concept:session-auth","view":"files"}
```

### `review_changes`

只读复核项目内有直接 Evidence 或 `maps_to` 关系的文件。它对 Evidence 文件当前内容计算版本令牌，并与每条节点/关系 Evidence 的令牌比较；查询不写 freshness、不刷新清单、不改语义图。mtime 和大小只作辅助线索，不能单独证明内容改变。

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `directory` | 省略时全项目 | 限定项目内目录及其子目录；与 `path` 互斥 |
| `path` | 省略时全项目 | 精确复核单个已有关联的相对路径 |
| `limit` | `20` | 文件页大小，最大 `20` |
| `offset` | `0` | 文件路径页偏移；始终使用响应的 `next_offset` |
| `owner_offset` | `0` | 单文件直接关联 owner 页偏移，仅与 `path` 一起使用 |
| `owner_limit` | `5` | 每文件最多返回 5 个直接关联项 |
| `include_unchanged` | `false` | 是否也返回未变化和无 Evidence 的导航文件 |

状态为 `content_changed`、`metadata_only`、`missing`、`unknown`、`metadata_since_refresh`、`unchanged` 或 `no_evidence`。旧 Evidence 仍可通过保存的 `version_token` 判断内容是否变化，但没有捕获时 mtime；这时会明确标出时间基线不可用。仅有 `maps_to` 的文件没有内容版本基线；若当前文件 mtime/大小与最近一次清单刷新不同，只报告“清单后有变化”候选，不宣称语义内容过期。完成 `refresh` 后，此清单差异会消失。

邻接仅限该文件的直接 Evidence owner 与直接 `maps_to` Concept；不递归扩展 Concept 邻居。`maps_to` 始终按原方向 Concept→File 展示。每页最多检查 20 个文件，最多读取 256 MiB，最长 15 秒，响应正文最多 48,000 字节；结果含 `complete`、`truncated`、`stop_reason`、`next_offset` 与签名 `next_cursor`。优先只把 `next_cursor` 原样传回即可续读文件页或单路径 owner 页，服务会从游标恢复原筛选条件和页大小；仍须在多项目服务里提供 `project_id`。兼容调用可使用 `offset` 与 `owner_offset`，但不能与 cursor 混用。cursor 绑定项目、筛选条件与语义图修订，地图内容变化后需从头开始。默认不列出 unchanged，但它们仍计入 `checked_paths`。

`limit` 默认 20、上限 20；`owner_limit` 默认 5、上限 5。超过服务上限的正整数会钳制到上限。返回的 `parameter_feedback` 分别记录 `requested`、`effective`、`request_sources` 与 `adjustments`；续读时游标恢复的参数标为 `signed_cursor`，不要把生效值误认为调用方原始请求。

示例：

```json
{"project_id":"app","directory":"src","limit":10,"offset":0}
```

### `verify_freshness`

显式重查一个语义节点或关系的 Evidence，并将最新结果写入派生 freshness 观察。它只写入该 owner 的核验状态，不改变 Concept、关系或 Evidence；查询清单时不会自动调用此工具。

```json
{"project_id":"app","owner_type":"node","owner_id":"concept:session-auth"}
```

### `list_freshness_owners`

只读分页列出 Module/Concept 和非服务管理关系 owner 的最近 freshness 观察。`observation_status` 可选 `stale`、`unknown`、`unchecked`、`fresh`、`all`（默认 `all`）；`owner_type` 可选 `node`、`edge`、`all`（默认 `all`）。默认每页 20 项，最大 20，按 `next_cursor` 续读；续读时只需 `project_id` 和游标，筛选及页大小由签名游标恢复，显式冲突参数会报 `invalid_cursor`。

每项返回 owner 标识、最近观察时间/原因、检查文件计数、Evidence 数量、`stale_paths` 和 `complete`。`observation_state` 区分 `latest_saved_observation`、`never_checked`、`no_evidence`；`current_evidence_state`、`evidence_count_matches_observation`、`saved_observation_complete` 说明目前保存的 Evidence 与旧观察是否仍能对应。比如旧观察曾为 `fresh`，而 Evidence 后来被清空，当前会显示 `current_evidence_state="no_evidence"`、`has_evidence=false`、`complete=false`，不能把旧状态当成当前依据 fresh。顶层 `freshness_checked_this_call=false`、`observation_is_cached=true`；本工具不读或哈希源码，也不写 freshness。

游标绑定地图修订和全部观察字段；地图或观察变化会返回 `stale_cursor`。只读查询共享 2 秒、100,000 行、16 MiB 已存数据、500 万 SQLite 指令及 48 KB 响应预算；超限返回 `maintenance_query_budget_exceeded`，不得从不完整页推算全量。

### `list_files`

按已成功刷新的持久化清单查询，不会读取源码。默认只返回文件；设 `include_directories` 为 `true` 可一并列出目录，便于观察文件与目录路径的类型变化。支持项目内 `directory` 前缀过滤、稳定的路径排序与分页：

```json
{"project_id":"app","directory":"src","limit":100,"offset":0}
```

响应包含 `total`、`next_offset`、路径、类型、大小、修改时间和稳定的 `node_id`，结果正文不超过 48,000 UTF-8 字节。下一页把 `next_offset` 作为新的 `offset`；如果本页因字节预算缩短，会设置 `output_limited: true`、`reason: "output_budget"`。`list_files` 显示最近一次成功刷新的快照；刷新前的新增、删除和重命名不会自动反映在其中。`preview` 始终读取磁盘当前内容。

### `update_map`、`context` 与语义地图搜索

轻量语义地图不会自动分析或总结源码。服务自动维护 `Project` 与 `File` 节点；Agent 通过 `update_map` 管理 `Module` 与 `Concept` 节点。语义节点 ID 必须稳定且分别以 `module:`、`concept:` 开头，长度最多 128 个安全 ASCII 字符。同名节点允许并存，按 `project_id` 和 ID 消歧。名称最多 120 字符，短摘要最多 500 字符，最多 20 个别名（每项最多 120 字符）。`tentative` 可不带依据；`confirmed` 至少需要一个依据。

关系方向及节点类型固定如下：

| 关系 | 允许方向 |
| --- | --- |
| `contains` | Project → Module/File；Module → Module/Concept/File；Concept → Concept（允许多父 DAG，结构关系整体无环） |
| `maps_to` | Concept → File |
| `depends_on` | Module → Module；Concept → Concept（有向依赖允许成环） |
| `related_to` | Concept ↔ Concept（无向关系，只存一条） |
| `proposes_for` | Concept → Concept（源 lifecycle 为 `proposed` 或 `historical`，目标为 `implemented`） |

`update_map` 接受 `upsert_nodes`、`delete_node_ids`、`upsert_edges`、`delete_edges`、`dry_run` 和 `project_id`。节点对象字段为 `id`、`type`、`name`、`summary`、`aliases`、`state`、`lifecycle`、`evidence`；`state` 表示依据状态（`tentative`/`confirmed`），`lifecycle` 独立表示实施阶段（`unspecified`/`proposed`/`implemented`/`historical`）。缺省 lifecycle 对新节点为 `unspecified`；更新时省略该字段会保留原值。`confirmed` 不代表已实施。边对象字段为 `source_id`、`relation`、`target_id`、`evidence`，`maps_to` 可另带 `roles`（`implementation`、`documentation`、`test` 中的一项或多项；旧关系显示为 `unspecified`）。每条依据严格使用 `{"path":"相对路径","version_token":"preview 返回的令牌"}`。可以省略空数组；每次最多 upsert 50 个节点、删除 50 个节点、upsert 100 条边、删除 100 条边并校验 32 条依据引用。同一路径被两个 owner 引用按两条引用计算；同一 owner 内重复引用无效。整个批次先校验端点、类型、重复关系、`contains` 环和当前文件版本，再以一个事务提交；任一项失败时整批不写入。

`dry_run: true` 使用同一校验流程检查端点、结构、依据令牌、预算和预计操作数量，然后回滚试写事务，不留下图变更或可复用的批准票据。预检会尽量聚合独立错误，最多返回 50 条；`errors_complete: false` 表示因依赖或预算原因仍有项目未检查。正式提交会重新检查文件版本、图结构和端点。Project/File 节点由服务维护，不能手动创建或删除；删除语义节点会级联删除其关系和依据。响应最多 48,000 字节。

如果需要把工作分成多个 `update_map` 调用，每次成功提交都独立生效；后续批次失败不会回滚之前成功的批次。记录已成功写入的 ID，并在失败后从剩余概念继续。

先预览实际依据文件并保存其返回的 `version_token`，再把该令牌随节点或关系一起提交。文件在预览后变化时，服务拒绝整批更新并列出需要重新读取的文件。令牌是不透明值；服务不返回原始内容哈希。

一个典型写入流程是先用 `preview` 取得依据令牌、用 `resolve_paths` 按完整相对路径取得文件节点 ID，再预检并提交确认概念与文件关系：

```json
{"project_id":"app","paths":["src/auth.py"]}
```

若路径存在但未进入清单，结果会建议刷新对应目录；服务不会为查 ID 而自动扫描整个项目。

```json
{
  "project_id": "app",
  "upsert_nodes": [
    {
      "id": "concept:session-auth",
      "type": "Concept",
      "name": "Session authentication",
      "summary": "Validates a session token before granting access.",
      "aliases": ["session verification"],
      "state": "confirmed",
      "evidence": [{"path": "src/auth.py", "version_token": "<preview.version_token>"}]
    }
  ],
  "upsert_edges": [
    {
      "source_id": "concept:session-auth",
      "relation": "maps_to",
      "target_id": "<resolve_paths.results[0].node_id>",
      "roles": ["implementation"],
      "evidence": [{"path": "src/auth.py", "version_token": "<preview.version_token>"}]
    }
  ]
}
```

`search(mode="map", query=...)` 按节点名称、别名和短摘要检索，使用 `offset` 与 `limit` 分页，可设 `node_types: ["Concept"]` 限定类型。结果含 `matched_fields` 和 `matched_terms`，说明命中字段及实际匹配词项；`match_mode` 标明本条结果的最佳匹配方式：`exact` 表示查询等于整个名称/别名/摘要字段，`direct` 表示原查询在字段中直接出现，`curated_variant` 表示受控变体规则命中。当前受控规则只对由已知词族及分隔符组成的查询启用；含其他限定词的查询仍按原文匹配，不忽略限定词。候选须在同一字段 14 字符内包含地区词（区域/地区/地域）+“目标”+达成词（成就/达成/完成），顺序不限；不做模糊 n-gram，也不把“指标/目的/实现”视作同义词。地图搜索仍不是源码全文搜索。`map` 模式只接受单个字符串 query；`lookup`/`grep` 与 `search(mode="path"/"source")` 的 `query` 接受最多 8 个词组的并集列表（去重、统一排序与 `matched_queries` 命中来源见 [项目元信息与简洁查询](project-query.md)）。Agent 搜索概念时可显式传 `case_sensitive: false`；未找到概念时再转到 `path`/`source` 搜索，不能把普通文件命中当作已建语义概念：

```json
{"project_id":"app","mode":"map","query":"authentication","case_sensitive":false,"node_types":["Concept"],"limit":20,"offset":0}
```

`lifecycles` 缺省时保留所有阶段，包括 `historical`；显式筛选只作用于 Module/Concept，Project/File 不受影响。`map` 续页使用 `next_offset`，需保留查询、`node_types` 和 `lifecycles`。`source`/`path` 不接受 `lifecycles`。

```json
{"project_id":"app","node_id":"concept:session-auth","neighbor_limit":10}
```

`context` 是纯读查询，返回节点摘要、独立查询的 `contains` 父子结构、多父祖先、相关文件、依据和一跳邻居；`related_to` 会标为无向并保留关系原方向，`proposes_for` 的语义是从提案/历史 Concept 指向现行实现 Concept。节点对象另带 `lifecycle`，关系对象带 `relation_semantics` 和 `edge_direction="source_to_target"`；在 `context` 邻居中，`direction` 仍说明该边相对当前节点是 incoming 还是 outgoing。每个区段都有 `completeness`，包含实际总数、是否完整、截断原因和可继续方式。邻居最多 20 个；依据可用 `evidence_offset`/`evidence_limit` 续读；输出不超过 48,000 字节。`read_guidance` 把邻接区段的完整性和后续动作、Evidence 的 `next_offset` 续读模板集中列出；结构不足时提示改用 `map_view` 或 `traverse`。`freshness_guidance` 标出 `checked_this_call=false`、`observation_is_cached=true` 和最近观察时间；状态未知或从未核验时给出 `verify_freshness` 参数模板。`context` 不重读源码、不更新 freshness；`fresh` 只表示最近一次已保存观察到版本匹配，不保证语义绝对正确，也可能已经过时。旧版 `context` 曾写入的观察仍按最后已知状态保留。清单刷新不会清除已观察到的 `stale`，需要 Agent 重新阅读并通过 `update_map` 更新摘要和依据版本。

`traverse` 按关系方向做有界多跳查询，默认从起点沿 `contains` 向外走 2 条边；横向关系须显式加入 `relations`，例如 `proposes_for` 可用于查找提案/历史到实现概念的有向路径。提案关系含 `relation_semantics="proposal_or_history_to_implementation"` 和 `edge_direction="source_to_target"`；返回边仍保留原始 `source_id`、`target_id`，`traversal_direction` 说明查询沿图中哪个方向行走。可用 `node_types` 限制遍历中纳入的节点类型，适合排除服务自动维护的 Project→File 清单边。最大深度为 8，每页最多 50 个节点与 100 条边。目标查询返回一条按稳定排序选出的最短路径。`max_depth` 定义本次查询范围，达到深度边界本身不表示结果不完整。响应的 `read_guidance` 说明页面状态和下一步，`complete_within_effective_scope` 仍仅指当前查询边界。`complete=false` 且 `truncated=false`、`stop_reason=page_limit` 表示普通续页；`truncated=true` 表示访问、时间或输出预算使本次结果不完整；输出限制同时标明 `output_limited=true`。未找到目标仅表示本次范围内未找到。存在 `next_cursor` 时，把游标原样传回以续读。游标绑定项目、查询条件（包括 `node_types` 和规范化的 `lifecycles`）及地图修订号，图变化或项目不符会要求重新开始。

可选 `lifecycles` 为 `unspecified`、`proposed`、`implemented`、`historical` 的非空子集；缺省保留所有阶段。它仅筛 Module/Concept，Project/File 不受影响。遍历严格剪枝不匹配的语义节点，不会穿过被筛掉节点继续走邻接边；起点被筛掉时返回空结果并以 `filter_reason="start_node_excluded"` 说明，目标被筛掉时以 `target_filter_reason="target_node_excluded"` 标注且 `target_reached=false`，不报告目标不存在。续读时只需传 `project_id`、`start_node_id` 和 `next_cursor`，其他查询条件由签名游标恢复；显式重传的冲突参数返回 `invalid_cursor`。MCP schema 对 `max_depth` 限定 0–8、`node_limit` 限定 1–50、`edge_limit` 限定 1–100，越界请求会被拒绝。

`review_changes` 与 `context` 对可钳制上限的参数返回 `parameter_feedback`：`requested` 是原始输入，`effective` 是实际值，`request_sources` 标明调用方、默认值或签名游标来源，`adjustments` 说明被调整的参数与原因。`context` 的 `neighbor_limit` 默认 10、上限 20（可传 0），`evidence_limit` 默认 20、上限 20；`review_changes` 的 `limit` 默认 20、上限 20，`owner_limit` 默认 5、上限 5。传入超限值会钳制并反馈 `clamped_to_service_maximum`；这些字段不会替代 `complete` 和分页状态。

`maps_to.roles` 描述文件用途，不表示它是当前或历史版本。`lifecycle` 独立标记语义节点为未标注、提案、现行实现或历史记录；`state` 只表示依据状态。Agent 应先读取所选项目的 `AGENTS.md` 和当前文档路由，再区分现行实现与历史材料；来源时序无法确认时，保留为未知，不按目录编号或时间自动推断。没有概念命中也不妨碍继续用 `path`/`source` 搜索和 `preview` 阅读。

## 忽略规则与访问边界

服务使用 pathspec 的 Git 忽略规则实现，读取项目根目录及目标路径祖先目录下的 `.gitignore`。嵌套规则和否定规则遵循目录层级；已被忽略的父目录不能通过子目录中的否定规则重新开放。默认排除 `.git`、`.hg`、`.svn`、`.project-preview-mcp`、`node_modules`、Python 虚拟环境与缓存、常见构建目录及覆盖率输出。`.project-preview-mcp/` 是服务生成报告的保留目录。

可在启动命令中重复添加项目相对的额外排除模式；这些模式不能通过 `.gitignore` 的否定规则取消：

```powershell
& .\.venv\Scripts\python.exe -m project_preview `
  --root 'D:\work\my-project' `
  --exclude 'fixtures/private/' `
  --exclude '*.generated'
```

所有工具共用同一套边界：拒绝绝对路径、越界路径、ADS 冒号、符号链接与目录联接；访问前解析真实路径并应用忽略规则。Windows 下也会拒绝尾空格、尾点、设备名和无法对应到规范路径的短文件名别名。浏览会跳过链接与特殊文件，不会跟随链接形成循环。`.gitignore` 文件最多读取 256,000 字节。

预览只读取常规文件；SQLite 数据库位于服务数据目录，不会写入目标项目根目录。索引含路径和文件元数据，不含源码副本。二进制内容和非 UTF-8 编码会返回不同错误。

## 大型项目的映射盘点与批量读取

`map_inventory` 直接查询已保存清单和关联，不读正文、不哈希文件、不写 freshness：

```json
{"project_id":"app","directory":"src","selection":"all","limit":50,"owner_limit":10}
```

响应按路径列出 `entries`；`owners` 是 Concept→File 映射，包含关系 ID、Concept 名称和完整 roles。文件页用 `next_cursor`，每文件映射页用 `owners_next_cursor` 调同一工具（仅回传 cursor 和 project_id）。`complete` 只描述当前分页域，文件页读完仍需检查 `all_owners_complete`。游标绑定项目、筛选、地图 revision 和清单/刷新基线，变化后返回 `stale_cursor`，需重新盘点。

`selection=unmapped` 表示清单 F 中没有 maps_to 的 F−M；`unassociated` 表示 F−(M∪E)，E 是节点/边 Evidence 路径。仅有 Evidence 的文件未映射但已关联，Module→File contains 不计为这两类关联。`all` 可用 `concept_id` 或 `roles` 过滤映射，角色任一匹配且边只计一次；未映射/未关联选择不能混用这些过滤。映射总数受过滤影响，未映射/未关联/Evidence 统计仍是目录内全图集合，`totals_scope` 明示口径；清单外历史 Evidence 单独计数，存在性未核验。

`scope_name` 可选用 `initialize_project` 中已保存的命名范围；它与 `directory` 不能同时传。该范围的 `directory/include/exclude` 只筛已持久化的文件清单、映射目标和 Evidence 路径，不扫描磁盘、不读取正文、不扩大清单，也不能让 include 重开 `.gitignore`、服务默认或项目排除路径。可与 `concept_id`/`roles` 交集筛选。显式预设时响应回显有效规则、配置哈希和已知排除来源；`.gitignore` 与启动时附加规则的全集不会枚举，范围外/忽略目录中未进入清单的磁盘文件数量未知。`totals` 分别报告 maps_to 边数、唯一目标数、Evidence 文件、Evidence-only、unmapped、unassociated 等；`totals_scope` 说明哪些统计受 Concept/role 限制，避免把边数和文件数合成一个覆盖率。预设配置哈希绑定游标，配置更改后返回 `stale_cursor`。

```json
{"project_id":"app","scope_name":"active-docs","selection":"all","limit":50}
```

默认每页 50 文件/每文件 10 owner，上限 100/50；总输出 48KB，扫描 10 万行/16MiB 已存数据、500 万 SQLite 指令、2秒。目录筛选在数据库查询中生效。统计超预算时返回明确失败及非精确总数，不给出假覆盖率；超长单项无法返回时明确终止。`manifest_baseline` 区分最近成功、最近全量成功、局部成功及失败/运行中刷新；局部刷新不代表整个项目已更新。

### `audit_manifest_disk`

对账持久化文件/目录清单、已保存的直接 `maps_to`/Evidence 路径与当前磁盘元数据。它只观察类型、文件大小和修改时间，不读或哈希源码正文。默认 `directory` 是项目根；可用 `directory`、`include`、`exclude` 限定，或用 `scope_name` 引用项目通过 `initialize_project` 明确保存的命名范围。`scope_name` 不能和显式 `directory`、`include` 或 `exclude` 同传。参数边界：`directory` 最多 4096 字符；`include`/`exclude` 各最多 32 个根相对模式、每条最多 256 字符；`limit` 默认 20、范围 1–50；`owner_limit` 默认 5、范围 1–20；`cursor` 最多 8192 字符。

```json
{"project_id":"app","directory":"src","include":["src/**/*.py"],"limit":20,"owner_limit":5}
```

`include` 只筛文件；所选范围的目录行仍参与结构对账。它用于筛掉纳入清单的普通文件差异，但会保留必要的同路径旧身份和磁盘元数据，以检测 file↔directory 类型翻转。`exclude`、`.gitignore`、服务默认排除、项目启动时附加排除、链接与不可读路径都不能被过滤重新开放。

`differences` 可包含 `missing`、`new_unindexed`、`type_changed` 和文件 `metadata_changed`。missing 只在所选 scope 已安全确认不存在，或其父目录被完整枚举且目标路径确实不在其中时报告；当前忽略、显式排除、链接/重解析点、不可读、忽略规则错误或未观察完的路径会作为 skip/unobserved 原因列出，不冒报 missing。`new_unindexed` 按保存清单的路径/类型身份判断；include 筛掉的普通文件不计为新增，类型变化则优先报告一次 `type_changed`。`metadata_changed` 只表示保存与磁盘的文件 size/mtime 不同，不证明内容变化。移动或重命名表现为各自的 missing/new 候选，不自动配对，也不推断语义等价。

`totals` 将文件和目录差异分开计数，并分别给出 observed、compared、unobserved 路径统计。只有完整扫描且无未观察路径时 `totals_exact=true`；`disk_observation.complete=false` 时 `differences` 只是有界样本，不能把零差异或样本称为全范围结果。`unobserved_saved_paths`、`skipped_paths`、`skipped_path_counts` 和 `stop_reason` 说明遗漏及原因。

每个差异带有该路径直接相关的 owner；仅含 `maps_to` 关系和 node/edge Evidence，不递归扩展 Concept。owner 按 `(owner_type, owner_id)` 去重合并，`channels` 表示该 owner 命中的通道；`owner_total` 是唯一 owner 数，`mapping_owner_count` 和 `evidence_owner_count` 分别计唯一映射 owner/Evidence owner，`association_row_total` 计不同 owner-channel 关联数。未计入 `contains`。

文件差异页用 `file_page.next_cursor` 续读；每项的 `owners_next_cursor` 用同一个 `cursor` 参数独立续读该路径 owner 页，owner 响应的 `owners_page.next_cursor` 再续后续 owner。文件页 `file_page.complete` 同时要求磁盘扫描完整且文件差异页读完；`disk_observation.complete` 仅表示本次磁盘扫描完整；`all_owners_complete` 只覆盖当前返回的 differences，owner 页的 `owners_page.complete` 表示当前路径 owner 页是否读完。owner continuation 只读取绑定基线的数据库 owner，不重新扫描磁盘，并回显 `disk_observation.performed_this_call=false`。

文件页游标绑定数据库 baseline、规范化筛选和最终磁盘 fingerprint；续页重扫后发现磁盘成员、文件元数据或实际排除规则发生变化时返回 `stale_cursor`。owner 游标只绑定同一数据库 baseline、路径及差异类型，不重新计算磁盘状态。命名 `scope_name` 游标只带名称、配置 SHA-256 与页大小，因此长的已保存 profile 仍可续读；显式 `directory/include/exclude` 太大而令签名游标超过上限时返回 `cursor_too_large`，需缩小显式模式。

磁盘 fingerprint 覆盖路径/类型、文件 size/mtime、已实际解析的 `.gitignore` pattern/include 规则哈希、服务默认排除和当前项目启动额外排除规则签名，并以完整枚举目录的成员路径集合绑定 membership。目录 mtime 不进签名，避免 Windows 目录 mtime 延迟和范围外子项造成错误变化；它不是磁盘快照或正文内容哈希，响应 `snapshot=false`。为执行现有忽略边界，可能读取项目范围内 `.gitignore` 规则；这是规则文件读取例外，不读取源码正文。响应明确 `refresh_performed=false`、`content_read_or_hashed=false`、`graph_or_freshness_written=false`。

每个数据库 snapshot phase 最多 2 秒、100,000 行、16 MiB 和 500 万 SQLite 指令；磁盘观察最多 2 秒、5,000 个目录项和 1 MiB 累计路径字节；比较最多 5,000 个保存路径，全工具总时限 6.5 秒。单次操作系统调用的耗时属于软边界；末端预算检查确保超时不会报告完整。预算中断会保留 `complete=false` 和停止原因，不得从部分扫描推断磁盘全集。

### `audit_map_quality`

只读审计已保存的 Concept→File `maps_to` 候选，给出可复核的确定性提示：`role_unspecified`、缺节点/关系 Evidence、最近保存的 `stale`/`unknown` 观察，以及 `proposed`/`historical` owner 的人工复核提示。可用 `directory` 或 `scope_name` 限定，二者互斥；这两个路径范围筛选作用于映射目标 File。也可加 `concept_id` 或精确 `target_path`。默认候选页 5、最大 10；候选游标用 `next_cursor` 续读。每个 Concept 或关系 owner 的 Evidence 是独立页，初始候选只预览部分路径；`evidence_limit` 默认 10、最大 20；检查对应 evidence 页的 `complete`，并在后续调用用 `evidence_cursor` 续读。Evidence continuation 列出该 owner 保存的全部路径，即使某些 Evidence 路径位于初始映射目标路径范围之外。候选页的 `complete` 与 owner Evidence 页完整性是不同范围。

结果报告角色、lifecycle、Evidence 路径和最近保存 freshness，不核验磁盘存在性或当前文件内容；`freshness_checked_this_call=false`。`current_evidence_state` 表示当前保存的 Evidence 是否存在；`cached_observation` 保留真实的最近观察状态和时间。若当前无 Evidence，`source="current_saved_evidence_state"` 与 `status="no_evidence"` 不会把旧 `fresh` 观察冒充为当前状态；旧观察仍单独可见。该工具不读/哈希文件，不写 freshness、清单或语义图，不自动删除、重绑或改摘要。候选只是人工审阅入口，不能单凭路径、文件名或提示判断映射错误。候选游标及独立 Evidence 游标绑定地图、清单、Evidence、观察和范围配置基线；变化后需重查。只读 SQLite 操作预算为 2 秒、100,000 行、16 MiB、500 万 SQLite 指令，响应最多 48 KB；预算失败、超长游标或单项放不进输出会明确报错，不返回同位置的空续页。

### `plan_path_migration`

只读盘点显式旧/新路径对，供迁移前审阅数据库中仍保存的清单、File、直接关系和 owner Evidence。`moves` 为 1–16 项，每项含规范化根相对 `old_path`、`new_path` 及 `kind="file"|"directory"`；路径各最多 4096 字符，moves 规范化编码总量最多 12 KiB。单文件刷新建议范围会用父目录加根相对 `include` 表达。默认 impacts 页 10、最大 20；每个 owner 的 Evidence 默认预览 1 条，另用 `evidence_cursor` 独立续读，Evidence 页默认 5、最大 10。每次续读必须原样重传同一 `moves`；impact `cursor` 和 `evidence_cursor` 不能同时传。

即使旧路径已经从磁盘缺失，仍会查出数据库保留的直接 owner 风险；目录展开会纳入已保存清单、File 节点和清单外历史 Evidence 路径。直接 `maps_to`、`contains`、其他关系分别计数；已在旧刷新中级联删除的节点/关系无法从当前数据库恢复。逐项检查 `blockers_or_stop_points`；重复旧路径会标 `duplicate_old_path`，重复新路径会标 `duplicate_new_path`，均须先消歧。新根路径及展开出的后代文件只观察存在性、类型、链接与忽略状态，不读文件正文、不哈希、不刷新。响应带 `disk_observation.observed_at` 且 `snapshot=false`；磁盘可能在分页间变化，清单 baseline 不保证磁盘一致。候选文件元数据观察最多 100 路径/1024 个路径组件，超出时标记未检查和停点。

检查三个独立的完整性域：外层 impacts 页 `complete`、所有 owner 的初始 Evidence 页 `all_evidence_complete`、连同候选磁盘状态一起完成的 `review_complete`。`complete=true` 只表示当前 impacts 页结束；任何 `evidence_complete=false`、后代观察未完成或还有 `next_cursor` 都意味着仍需继续审阅。输出 `plan_only=true`、`execution_performed=false`、`requires_explicit_execution=true` 只陈述本工具未执行，不表示计划获得提交许可。`ordered_steps` 要求先读完影响与 owner Evidence，在可能删除 File 前先落盘文档/索引，再按需分别刷新旧、新范围，之后解析新路径、重新预览令牌、人工决定图处置，最终对所有直接改动运行 `review_changes` 并回读关系。工具不刷新、不删除、不更新语义图。数据库预算同其他维护审计工具；超长项/游标或预算耗尽会明确失败，需拆小范围重新规划。

`preview_many` 接收完整有序请求列表，逐项返回预览与版本凭据：

```json
{"project_id":"app","requests":[{"path":"src/main.py","start_line":1,"line_count":40},{"path":"tests/test_main.py","line_count":20}],"offset":0}
```

每项保留 `request_index`，重复路径独立处理；缺失、忽略或无可用令牌的项不隐藏其他结果。`next_offset` 用原请求列表续读剩余文件；单文件 `next_start_line` 用于继续该文件内容。跨次会重新读取文件，并不锁定快照，令牌变化时应重读依据。`available` 令牌对应实际展示内容的快照，正式 `update_map` 仍会重新验证。

完整请求列表最多 128 项/128KB，每次最多 8 项，整批输出 48KB，快照哈希合计 64MiB，时间预算 10秒，逐项释放快照。无法生成快照时可返回有界普通预览及 unavailable 令牌；该普通磁盘读取的时间边界为软边界，`work` 说明实际耗时与预算。快照内存/哈希和失败状态不等于跨文件一致版本。

## 源码搜索路径过滤

`search(mode="source")` 可增加 `include` 和 `exclude`；`path/map` 不接受这些字段：

```json
{"project_id":"app","mode":"source","query":"needle [x]","include":["src/**/*.py"],"exclude":["src/generated/"]}
```

模式采用 Git wildmatch，但全部锚定项目根，大小写敏感（所有平台相同），Windows 分隔符转 `/`。`*.py` 只匹配根层，`**/*.py` 包括根层及嵌套文件；`src/` 匹配该目录下路径。include 空集不额外限制，非空时任一匹配；exclude 任一匹配即排除，不能重新开放原默认/项目忽略文件。最多各 32 条、每条 256 字符，拒绝绝对路径、`..`、`!`、注释与控制字符规则。query 组的 `effective_query` 回显规范模式，合法零命中与非法模式分别报告；正文仍为字面量搜索。source 没有分页游标，预算截断时缩小目录、关键词或过滤范围。

## 多批地图操作的结构规划

`plan_map_updates(project_id=…, upsert_nodes=[…], upsert_edges=[…])` 接收完整的纯 upsert 操作集，返回 `batches`，只包含原数组的 `node_indices`、`edge_indices`、操作/Evidence/唯一路径计数及依赖批次。按批次顺序从原输入取对应对象，逐批 `update_map(dry_run=true)`，完整有效后再正式提交；不得把规划直接当成提交许可。

规划复用现有节点/边解析、关系端点和 contains DAG 检查，使用当前项目一致数据库读取快照与临时内存影子图，核对最终图和每批中间图；不读取正文、不哈希 Evidence、不写地图、清单或 freshness。`structure_complete=true` 只表示结构检查完整，`evidence_verified=false` 明示未核验文件依据，不返回 `valid=true`。非空 delete、重复身份、缺端点、非法关系、contains 环和单 owner 超限均明确阻断，不自动删减输入或弱化关系。

输入上限 500 节点、1000 边、256KB；结构快照 10 万节点/边记录、时间 2秒、输出 48KB。每批继续遵守原有 50 节点/100 边/32 Evidence 引用上限；同一路径在不同 owner 上分别计数，单 owner 不可拆分。开始施工前如外部变动改变基线应重审。每次实际提交仍复验当前令牌与结构，失败后停止并记录已成功批次；多批不构成整体事务，不自动回滚。批次计划用于减少手工计数/错拆，增加一次规划调用，不承诺减少往返或性能提升。

## 路径迁移后的语义图重建

`refresh` 只更新指定范围的文件元数据清单。迁移后，路径搜索和源码搜索可发现磁盘上的文件，但这不会自动重建 Concept、别名、Evidence 或 `maps_to` 关系。按以下顺序人工核对：

1. 确认项目身份。用 `resolve_project(workspace_path="<Agent 的绝对工作目录>")` 匹配配置，并将返回根目录与任务目标比较；再将返回的 ID 显式带入后续每一个项目绑定工具。不要把 `default` 当作当前目录。明确新目录是否纳入检索，并遵循目标项目自身的归档/忽略约定；GALHCG 对 `tasks/archive/**` 的本地规则不通用于其他项目。
2. 若迁移或刷新可能移除旧 File，先用 `plan_path_migration` 读完所有影响页、owner Evidence 页和磁盘状态观察；外层页 `complete` 不代表 owner Evidence 已读完，跨页磁盘状态也不是快照。计划本身不执行且不是提交许可。之后才只刷新确需发现新增、移动或删除文件的范围，并查看 `migration_guidance`。若文件跨目录搬迁，应分别刷新旧目录和新目录：新目录刷新不清除旧目录的清单项，移除旧 File 还可能级联删除旧关系。然后分别用 `map_inventory` 对照两边已保存清单，用 `review_changes` 和 `context` 复核直接依据与旧关系；范围外 Evidence 需另行核对。路径、同名文件和内容是不同线索，单凭同名不能证明新旧文件语义一致。迁移前后若要保留历史来源，应由维护者明确其用途。
3. 阅读当前源码和适用文档，重新确认概念边界、摘要、别名以及生命周期。`state` 表示依据状态，`lifecycle`（`unspecified`、`proposed`、`implemented`、`historical`）表示实施阶段；`confirmed` 不等于已实施。概念搜索无命中时可继续用局部 `search(mode="source")` 和 `preview`，并区分文件命中与语义节点命中。
4. 用 `resolve_paths` 解析每个新映射目标，并用 `preview_many` 获取 Evidence 令牌。每次至多请求 8 项，响应还可能因时间或输出预算而更短；逐项检查 `request_index`、错误和令牌状态，按原请求的 `next_offset` 续读，单文件另按 `next_start_line` 续行。跨次读取不是同一快照，正式提交仍会复验令牌。
5. 汇总完整纯 upsert 后先调用 `plan_map_updates`。每批最多 32 条 Evidence 引用，同一路径被不同 owner 引用仍按多条计数，单 owner 不可拆分。曾有一次操作含 28+16=44 条引用，须按规划分批并保留全部依据；这个示例不改变通用上限。按端点依赖顺序逐批 dry-run；仅 `valid=true` 且检查完整才正式提交。批次各自生效，后批失败不会撤销先前提交，需记录成功批次和剩余项。
6. 先将本次相关文档和索引改动落盘，再按需同步清单；随后对全部直接修改的源码、测试、文档和索引调用 `review_changes`，逐项处理 owner 并回读预期关系。最后用 `search(mode="map")` 核对发现性、用 `traverse` 核对关系方向和目标。需要主动确认当前文件依据时再显式调用 `verify_freshness`；`context` 只显示最近已保存观察，不会重读源码或写 freshness。`overview` 为有界分页结果，跟随返回的 `next_cursor` 或改用局部视图，勿把一页当成完整全图。

当前工具 schema 以本文及运行中的 `list_tools` 定义为准。

## 项目元信息与简洁查询补充

新增 `project_info`、`lookup`、`grep` 及项目/节点 MCP 资源模板；`search(mode="source")` 新增命名文件范围 `scope_name`。字段、默认优先级、身份校验、分页与兼容规则见 [项目元信息与简洁查询](project-query.md)。这些入口均只读，共享服务仍须显式传入 project_id。

客户 Agent 首读规则见 [接入片段](../agentsForOther.md)；回填、纠错、删图、迁移与结构整理的操作流程统一见 [Agent 维护指南](agent-maintenance.md)，按需读取。

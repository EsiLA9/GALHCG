# MCP 精简返回与按需详情

> 历史设计与实现记录。当前发行入口和运行协议见 [Unified CodeGraph 使用说明](unified-codegraph.md)。

本页按需元数据矩阵描述 legacy MCP 包装。simple 的薄适配直接提供必要来源、范围、选集和分域分页，不套用 legacy 字段省略矩阵，见 [渐进式界面](mcp-progressive-interface.md)。内部/资源数据仍保留原契约。

所有 27 个 MCP 工具默认返回施工所需结果。`include_metadata` 省略、`null` 或 `[]` 均为精简模式，不需要额外传“精简”参数。展示选择仅作用于本次调用，续页不继承；传入筛选参数也不会自动开启详情。

```json
{"project_id":"app","query":"Session","include_metadata":["query"]}
```

| 组名 | 内容 |
| --- | --- |
| `query` | effective_query、parameter_feedback、参数来源、预设及工具特有参数回显 |
| `identity` | project_selection、选择原因、匹配类型和根指纹等身份追踪信息 |
| `stats` | work、budget、计时、可选汇总及校验工作量 |
| `guidance` | read/freshness/migration/batch 指引、固定长说明、步骤示例 |
| `provenance` | 只用于追踪的修订号、配置哈希及清单基线 |
| `all` | 完整详情，保留现有字段名；必须独占 |

可组合前五组，例如 `include_metadata=["query","guidance"]`。未知值由 schema 拒绝；`all` 与其他组混用返回 `invalid_metadata`、`request_executed=false`，不会先执行操作。不适用组不产生占位对象。重复合法组按集合处理。

精简模式保留 `ok`、实际 `project_id`、业务结果、错误码/原因、必要候选、Evidence 令牌，以及各自独立的分页状态与续读字段。参数发生钳制时默认返回简短 `parameter_adjustments`；lookup/grep 保留非空 `limit_adjustment`。过滤起点/目标、不可读路径、预算停止及部分结果仍有明确提示。默认省略无意义 null；`next_*` 和 `stop_reason` 的 null 保留为分页终止标记。state/lifecycle、匹配依据及业务统计仍保留。

完整性只适用于实际查询范围。`complete=false/truncated=false/stop_reason=page_limit` 是普通续页，预算停止使用 `truncated=true`。原样使用返回的游标/偏移，不按 limit 推算；文件页、owner 页、Evidence 页必须分别读完。签名游标恢复原查询条件；offset 分页保留原请求条件。context 结构节保留 `completeness/continue_with` 和各 Evidence 页的续读参数。需要完整查询回显或解释时选择 query/guidance。

非快照分页的 `snapshot=false`、缓存观察的状态/时间、context 的 `freshness_checked_this_call=false`、verify_freshness 的当前核验内容保留。隐藏修订追踪不表示锁定快照，也不表示 freshness 已在本次核验。地图/配置变化应重新查询。

工具主体不能按名称误删：project_info 的入口/默认值/范围、status 的发现与汇总、map_inventory 的统计、审计差异、preview 的正文/令牌、plan/update 的分批索引/依据计数/完整校验都保留。plan_map_updates 的 `map_revision` 是施工基线，默认保留；其他只用于追踪的修订字段按 provenance 开启。

## 逐工具字段边界

下面列出各工具的主体与额外可选字段。所有工具另适用上述公共组；仅存在的字段会输出。implementation 中的完整白名单为 `response_profile.py` 的 TOOL_FIELDS/NESTED，并由工具注册清单测试约束。

| 工具 | 默认主体与控制信息 | 特有可选字段 |
| --- | --- | --- |
| resolve_project | ID、workspace_path、root_path、错误/候选 | identity：匹配类型/选择来源 |
| initialize_project | 创建/复用、根路径、dry_run、预设更新、是否扫描/运行可用 | guidance：next_steps |
| browse | 路径项、pagination、完成状态 | query：directory |
| preview | 正文行、位置、version_token 及可用状态、next_start_line | guidance：continuation 长示例 |
| preview_many | 各 request_index、正文/令牌/错误、单文件与整批续页 | query：offset；stats：work；guidance：各项 continuation |
| search | 命中与匹配依据、total、跳过路径、续页/截断 | query：搜索参数/有效范围/named_scope |
| project_info | 项目定义、默认值、命名范围、诊断、范围续页 | query：默认来源/范围页参数；guidance：scope_contract；provenance：配置哈希/修订 |
| lookup | 节点身份/释义/入口、匹配依据、歧义、命中与续页 | query：参数/来源；provenance：配置哈希/修订 |
| grep | 节点身份/摘要、字面命中片段与续页 | query：参数/来源；provenance：配置哈希/修订 |
| refresh | 实际范围/过滤、变更结果与数量 | guidance：migration_guidance |
| refresh_history | 请求的刷新记录和续页；记录内耗时属于主体 | query：limit/offset |
| status | 项目发现、根路径、清单/地图/freshness 汇总、续页与异常登记诊断 | query：limit/offset；identity：根指纹；guidance：freshness 长说明 |
| overview | 当前节点/边、start_node_id、scope 与完成状态 | query：遍历参数；stats：遍历计数及 project 汇总；identity：project 根/指纹；guidance：关系说明 |
| map_view | 节点/边与映射角色、方向、范围/完成状态 | query：遍历参数；stats：遍历计数；guidance：关系说明 |
| traverse | 节点/边、目标是否到达、过滤原因、最短路径与续页 | query：遍历参数/路径选择；stats：遍历计数；guidance：关系说明 |
| map_inventory | 文件关联、映射/Evidence 与分别计数、total 精确性、独立 owner 续页 | query：筛选回显；provenance：manifest_baseline；guidance：totals_scope 中的固定解释 |
| audit_map_quality | 候选、理由、owner/Evidence 与独立续页、缓存观察 | guidance：note/各候选 next_action |
| plan_path_migration | moves/impacts、owner/Evidence 页、磁盘观察/风险与审阅完成状态 | guidance：ordered_steps/note/Evidence 范围长说明 |
| audit_manifest_disk | 差异、未观察路径、磁盘与 file/owner 完成状态 | guidance：固定说明；stats：额外遍历量/计时 |
| review_changes | 直接引用路径/owners、差异、独立续页与检查完整性 | query：筛选/页参数；provenance：检查时间 |
| verify_freshness | 实际核验状态、依据文件、核验完整性、观察已保存 | stats：freshness_check 的重复工作量/预算 |
| list_freshness_owners | owner、Evidence 数量、已保存观察状态/时间、续页 | 公共组 |
| list_files | 持久化文件/目录记录、身份与续页 | query：目录/页参数 |
| plan_map_updates | 原数组分批索引、端点依赖、逐 owner 依据计数、map_revision、结构完整性/未核验令牌 | stats：validation_work/input_bytes/limits；guidance：next_step |
| update_map | valid/errors_complete、错误、依据计数、实际更新/删除结果与本批状态 | stats：validation_work；guidance：batch_guidance |
| context | 节点、结构、文件、邻居、Evidence 与各节完整性、缓存观察 | guidance：freshness_check/read/freshness 指引及关系固定解释 |
| resolve_paths | 精确路径与 File ID、失败原因 | 公共组 |

查询记录中与顶层相同的 project_id 不重复；独立 owner/跨项目候选仍保留归属。按明确路径裁剪附加信息，业务记录里的同名字段不会被递归删除。stats 请求不使审计/图查询开始额外读正文或核验文件。

## 兼容与预算

这是 MCP 默认返回契约变更。依赖旧详情字段的客户端需显式选组，或迁移期使用 `include_metadata=["all"]`；重连 MCP 以加载新增参数。MCP Resource 的两个入口继续提供完整详情，未改变原资源契约；它们不等同于工具默认精简响应。内部 ProjectIndex/文件系统 API 和前端 HTTP API 保持完整结构。

预算在裁剪业务页之前按本次选择计算；不先用隐藏的元数据挤掉记录。all 模式仍可能因原有预算而省略可选指引，或返回明确 output_budget 错误；它不解除预算/权限/校验限制。MCP SDK 的文本与 structuredContent 包装继续保留且语义一致，本实现没有依赖某个客户端只消费其中一份。

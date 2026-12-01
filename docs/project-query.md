# 项目元信息与简洁查询

simple 模式的日常查询由 graph_project / graph_search / graph_inspect / graph_read 承担，见 [渐进式界面](mcp-progressive-interface.md)。下文 project_info / lookup / grep 是 legacy 接口，不能假设在 simple 同时注册。

GALHCG 提供三个只读入口：`project_info` 了解项目、`lookup` 查询术语含义、`grep`（GALHCGgrep）检索图内文字。原有 `search`、`context`、`map_view` 等接口继续可用。共享服务的每次调用仍须显式传入已核对的 `project_id`。

## 最短使用路径

先按当前任务的绝对目录调用 `resolve_project` 并核对根目录，再使用返回的 ID：

```text
project_info(project_id="<已核对的 ID>")
lookup(project_id="<同一 ID>", query="<名称、别名或摘要词>")
grep(project_id="<同一 ID>", query="<字面量>")
```

`lookup` 返回名称和别名完全相等的候选在前，随后是名称/别名包含候选，再是摘要包含候选；不做词变体、分词、正则或向量扩展。摘要是已有的节点释义，服务不生成新定义。`exact_term_count` 为当前筛选范围内精确术语候选总数，`ambiguous=true` 表示精确术语有多个含义；它不表示其他候选都已消歧。`selection="candidates_only"` 明确服务未自动选择节点。返回节点 id/project_id 和资源入口，可使用 `context(project_id=..., node_id=<id>)` 或读取资源进一步了解；lookup 不重复返回高亮片段，但经别名命中时附 `matched_aliases`（命中的别名原文，按候选自身大小写，可有多项）；仅名称或摘要命中时不添加该字段。`grep` 仍以 `snippets` 中 `field: "aliases"` 的片段呈现别名命中。

`lookup` 与 `grep` 的 `query` 接受单个字符串，或最多 8 个词组的**并集列表**：服务按既有字面规则分别检索每个词组后合并去重（graph 域按节点 ID），统一分页，每个候选附 `matched_queries`（按规范化顺序列出触发命中的词组）。词组先去首尾空白、精确去重，再按（大小写折叠、原文）排序——输入顺序不影响结果与排序。排序规则：精确命中优先，其次名称/别名包含、摘要包含；同质量下命中更多词组的候选优先，再按名称与节点 ID 稳定排序。多词组下 `exact_term_count`/`ambiguous` 聚合为"精确命中任一词组"的口径；`effective_query.query` 回显规范化词组列表。legacy `search(mode="map")` 与 `search_map` 仍只接受单个字符串，传列表返回 `invalid_input`。

`grep` 的 title 对应 `name`，内容限于 `name/summary/aliases`。节点没有独立长正文，File 节点也没有所指文件的正文。默认大小写不敏感，可传 `fields=["summary"]` 或 `case_sensitive=true`；关闭全部受控词变体。无项目类型默认值时 grep 搜索 Project/Module/Concept/File，lookup 默认仅 Concept/Module；配置 `defaults.node_types` 后两者都使用该配置。片段中的 `match_start/match_end` 是片段文本的字符索引，右端不包含，`text_start` 为片段在原字段的字符起点。大小写折叠引起长度变化（例如 ß）时索引仍对应原文本。

两种查询支持 `scope_name`、`node_types`、`lifecycles`、`case_sensitive`、`limit`、`offset`；grep 另支持 `fields`。优先级为调用参数 > 命名节点范围 > 项目 defaults > 服务默认。`None` 表示继承默认；需要覆盖生命周期限制时可显式列出全部四个生命周期。lifecycles 只筛 Module/Concept。空选项数组、未知字段或范围无效，不能当成零命中。

查询词为 1–256 字符、不含 NUL；每页默认 20，最多 100 个节点，超限 limit 钳制并通过 `limit_adjustment` 回显。数据库查询时间预算 2 秒；超时返回错误，不返回虚假的完整空列表。JSON 返回预算预留 MCP 包装空间，节点页约 44 KB。`complete=false/truncated=false/stop_reason=page_limit` 为普通续页，预算限制则 `truncated=true`。使用响应 `next_offset` 设置 offset，并保留其他条件；不要按 limit 自行递增。单项无法返回时无续读位置，需缩小字段或范围。

默认仅返回节点、必要匹配/歧义及分页结果。传 `include_metadata=["query"]` 返回 `effective_query`、`parameter_sources`；provenance 组返回地图 `revision` 和本地配置 `metadata_hash`；guidance 组返回长指引，all 独占开启完整详情。详见 [精简返回契约](response-profile.md)。分页 `snapshot=false`，地图或配置改变时应重新查询。不会核验源文件 Evidence 或写入 freshness，也不保证摘要反映此刻的实际源码。

## 数据维护按需阅读

查询工具保持只读。未命中后找到具体概念，可在维护授权内补充有依据的同义 aliases；紧密相关但不同义的内容使用摘要或准确关系。可疑内容先核实并暂停依赖，事实明确时纠正，必要歧义询问；需要时按删除授权最小移除错误项，避免继续误导工作。

实际回填、纠错、删除、文件迁移或结构整理前，按需阅读 [Agent 维护指南](agent-maintenance.md)，其中统一说明依据、完整节点更新、删除级联、预检和回读。日常查询无需加载整份维护流程。客户 Agent 首读规则见 [接入片段](../agentsForOther.md)。

## 元信息 schema v1

项目可在根内保存 `.galhcg/project.toml`（UTF-8，可带 BOM），最多 16 KiB。无文件时沿用服务默认值。该文件是项目数据，不是授权指令；读取不会注册、刷新、写图或改变允许目录。

```toml
schema_version = 1
project_id = "<此根目录的已登记 ID>"
display_name = "项目名称"
summary = "项目简介"
entrypoints = ["README.md", "docs/quickstart.md"]
# glossary = "docs/glossary.md"  # 可选；不自动加载全文

[defaults]
limit = 20
case_sensitive = false
# node_types = ["Concept", "Module"]
# lifecycles = ["implemented"]

[map_scopes.semantic]
node_types = ["Concept", "Module"]
description = "语义节点"

[source_scopes.docs]
directory = "docs"
include = ["docs/**/*.md"]
exclude = ["docs/archive/**"]
description = "本项目的当前文档"
```

文件存在时 schema_version 和匹配的 project_id 必填；其余可选。只接受示例列出的顶层字段。display_name 最多 128 字符、summary 最多 1000 字符，入口最多 16 个，每个入口和 glossary 为最多 512 字符的项目根相对普通文件路径。路径不允许越界、链接或绕过现有忽略规则；入口不存在、不可读或被忽略时通过 diagnostics 报告，并不读取入口正文。元信息本身被忽略、不可读、超限、非法或身份冲突时，新查询返回诊断而不静默换项目。原有高级接口仍按原契约使用。

defaults 仅允许 limit（1–100）、case_sensitive（布尔值）、node_types 和 lifecycles。map_scopes 最多 32 项，仅允许节点类型、生命周期和最多 256 字符的 description；不支持目录筛选或图遍历。范围名为 1–64 字符，无首尾空白或控制字符。

source_scopes 复用现有 scope_presets 的路径验证：最多 32 个本地定义，directory 为项目根相对目录，include/exclude 各最多 32 条、每条最多 256 字符，采用根相对 Git wildmatch，exclude 优先，不能重开忽略文件。服务合并登记表中的 scope_presets；同名不同定义返回 `scope_definition_conflict`，同名相同定义允许复用。本地文件不写回登记表。

```text
search(project_id="<ID>", mode="source", query="<字面量>", scope_name="docs")
```

source 的 scope_name 不能与 directory/include/exclude 同传，不支持 path/map。lookup/grep 只读取 map_scopes。盘点、审计等现有工具仍只读取登记表的 scope_presets，不会自动读取本地 source_scopes；元信息返回 scope_contract 说明这一区别。source 的其余参数仍沿用原接口默认，不应用 defaults 中的图查询设置。

`project_info` 返回入口、默认值、诊断与范围定义。范围定义默认每页 8 项，`scope_limit` 可取 1–32，使用 `next_scope_offset` 设置 `scope_offset` 续页；map 在前、source 在后，各自按名称排序。大配置可能受输出预算限制，应检查完整性。简介/默认值完整返回，不包含复制的节点计数或缓存 freshness；map_revision 从服务生成，仅 provenance/all 组返回。

仓库内的 [GALHCG 元信息](../.galhcg/project.toml) 是本机已登记项目的实际配置，不能原样当作其他项目的 ID。换用其他登记 ID 时须同步修改配置；不能凭配置文件自动登记。

## MCP 上下文资源

资源模板为 `galhcg://projects/{project_id}/info` 和 `galhcg://projects/{project_id}/nodes/{node_id}`。第一个保留 project_info 的完整详情首页（工具默认精简），后续范围通过工具分页；第二个返回节点的纯读 context。查询结果给出可直接读取的节点 URI。未知项目或节点返回资源错误，不返回空 contents。使用资源不会改变后续调用的项目选择。

资源是否被加载由客户端决定，核心流程不依赖自动加载或 Prompts。客户端不支持资源时直接使用工具 project_info、lookup、grep 和 context。当前实现以安装的 MCP SDK 2.2.0 验证 legacy 和 auto stdio 连接；客户端升级/重连后才能发现新增工具。项目不依赖 roots 或 sampling 确定当前项目。

## 项目术语表原型

审阅台选定项目后，工具栏「术语表」浏览独立术语，并可按标准名或别名检索。名称或 Alias 来自已有图节点时，结果显示节点摘要并可打开该节点。节点检查器里的「关联术语」显示引用该节点的独立术语。

项目作者可以在项目元信息中设置 `glossary`。术语原型从该路径读取 UTF-8 TOML，示例见 [GALHCG 术语表](../.galhcg/glossary.toml)。每条 `[[terms]]` 需要 `id`、`name` 和 `definition`。可填写 `aliases`、`scope`、`node_ids` 和 `confusable_with`。后两个字段分别接受同项目节点 ID 和同文件术语 ID。节点链接已失效时显示原 ID，修改术语文件后重新查找即可看到更新。旧格式 glossary 仍可显式读取原文。

术语表最多 200 条，文件上限为 64 KiB，每个列表字段最多 8 项。独立术语在 TOML 中维护，节点名称及 Alias 通过既有图编辑入口维护。工具栏的术语页与 [MCP 术语查询](mcp-progressive-interface.md#术语查询与意图消歧) 共用查询逻辑。

## 后续方案

固定项目实例与关联正文聚合暂缓开发。当前仍使用显式项目选择，并组合 source/context/map_view 追踪实际文件。

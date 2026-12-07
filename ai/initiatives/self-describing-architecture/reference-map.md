# 参考图谱：从产品职责进入实际实现

> 本文是建图参考，不是运行时配置、现行 SQLite 导出或必须逐项照搬的节点清单。依据 `main@1fa69ac5b174c5205e0a7403dbd4cd8448ff85e9` 的实际源码撰写。建图前重新读取本地代码与现有图，合并已有有效认识；本地较新实现优先于本文。所有建议名称和关系须经实际源码确认。

## 1. 图的认识原则

项目摘要建议：GALHCG 是一个本地工程认知与审阅环境，通过持久化的工程知识、受控的实时源码访问及工作记录，为人和 Coding Agent 提供共同的工程阅读、调查与维护入口。MCP 和浏览器使用相同的项目登记及主要业务服务，知识图与工作文件分别保持自己的事实来源及一致性边界。

图谱的层级表达稳定的职责归属，不是目录结构、Python import 图、调用栈或施工路线。横向关系表达实际工程依赖或具有解释力的联系，源码映射提供真实实现入口。

- Module 摘要首先解释该职责域解决什么问题，提供哪些服务以及与其他职责域如何区分。Concept 摘要使用包含明确主语的完整陈述句，独立阅读仍有意义，遵守当前 500 字符限制。
- 优先复用已有正式名称；节点在项目内规范化唯一，不创建只为区分文件而存在的同义概念。Concept 下允许 Concept，不需要为每个分组建立 Module。
- File 是由映射表达的工程文件，不是额外的持久化节点类型。Project 是项目记录。不得把 Initiative/Task 实例、图形位置、某次查询结果或历史修订写入正式节点。
- 以真实关系为依据使用 `depends_on`（依赖者 → 被依赖者）和 `related_to`（无向相关），关系说明应解释联系为何成立。不要机械地把同文件、父子、import 或相似命名转成横向依赖。
- 源码映射按真实路径及角色建立，优先使用实际可唯一字面定位的符号。一个路径可具有多个角色与符号，同一个文件可服务多个 Concept。不能把未来准备迁移到的路径当成当前映射。
- 先使用正式图的 MCP 入口了解项目、搜索和 inspect，再读取实际源码。图内没有结果不代表源码没有该服务。只在明确授权后改图，保留有价值的旧节点及其关系，不清空数据库重建。

## 2. 候选一级结构

| Module | 独立摘要 |
|---|---|
| Projects and Storage | Projects and Storage 负责登记工程、建立共享数据环境、限定工作树访问范围，并提供工程图修订语境。 |
| Knowledge Model | Knowledge Model 定义工程知识的稳定身份、层级、横向关系和源码映射，并保持修改过程的完整性。 |
| Knowledge Reading | Knowledge Reading 将工程知识组织为项目概要、搜索候选、单点卡片和多中心观察，使读者能够在有限输出范围内逐步调查。 |
| Source Access | Source Access 读取、搜索和定位实际工程文件，并通过映射反查连接源码与知识图。 |
| Review and Health | Review and Health 保存明确复核的源码基线，并以只读方式调查工程图质量及文件变化。 |
| Work Monitor | Work Monitor 实时读取项目工作文件及公开选择，为人和 Agent 提供具有来源和一致性边界的工作视图。 |
| Service Interfaces | Service Interfaces 提供 CLI、MCP 和本地 HTTP 入口，使不同消费者访问共同业务能力。 |
| Review Workbench | Review Workbench 组织人类的导航、标签、图形阅读、源码调查、工作资料及维护操作。 |

八个模块是阅读建议，不是节点数量目标。后端和浏览器中的同名能力若实际职责不同，应使用明确的名称与相关边区分，而不是重复复制摘要。

## 3. 直属 Concept 与现行映射入口

以下源码均相对于 `src/project_preview/`，除非明确指出仓库根文件。表中的入口是需要核对的主要源码候选，并非已写入的映射记录。

### Projects and Storage

| Concept | 摘要 | 主要入口 |
|---|---|---|
| Project Registry | Project Registry 维护已登记工程的身份、根路径、名称、摘要和访问配置，并通过工作目录匹配确定工程。 | `codegraph/projects.py`：`Projects` |
| SQLite Store | SQLite Store 管理数据库创建、schema 验证、连接与事务，为图知识提供共同持久化基础。 | `codegraph/store.py`：`Store`；`codegraph/schema.sql` |
| Workspace Boundary | Workspace Boundary 规范化项目根并检查允许范围和路径关系，防止不合法的工程访问。 | `registration.py`；`codegraph/projects.py` |
| Project File Access | Project File Access 根据工程记录建立受控文件环境，处理相对路径、排除规则、安全解析和目录枚举。 | `filesystem.py`：`ProjectFiles`；`codegraph/paths.py`：`ProjectPaths` |
| Graph Revision | Graph Revision 表达工程知识状态的版本，并为编辑提交、查询续页和显示一致性提供检查依据。 | `schema.sql`、`edit.py`、`query.py`（均在 `codegraph/`） |

### Knowledge Model

| Concept | 摘要 | 主要入口 |
|---|---|---|
| Node Hierarchy | Node Hierarchy 维护 Module 与 Concept 的真实父子归属、祖先路径及移动删除约束。 | `codegraph/nodes.py`：`_parent_id`、`ancestors`、`move_node`；`schema.sql` |
| Node Names | Node Names 以规范化名称建立项目内唯一的正式节点身份，使读者能够用可读名称定位节点。 | `codegraph/nodes.py`：`name_key`、`lookup_name` |
| Contextual Aliases | Contextual Aliases 为正式节点提供带语境说明的别名，使不同术语及多义词能够被搜索和区分。 | `codegraph/nodes.py`：`_aliases`；`codegraph/search.py` |
| Lateral Relations | Lateral Relations 表达有向依赖和无向相关，并维护它们的唯一性、方向及说明。 | `codegraph/relations.py`；`schema.sql` |
| Source Mappings | Source Mappings 将 Concept 与实际项目文件、映射角色、源码符号和说明建立关系。 | `codegraph/sources.py`：`map_source`、`list_sources`；`schema.sql` |
| Atomic Graph Editing | Atomic Graph Editing 在指定图修订下执行有序变更批次，并通过事务及预览处理影响范围和失败。 | `codegraph/edit.py`：`edit`、`_apply`；`protocol.py` |

### Knowledge Reading

| Concept | 摘要 | 主要入口 |
|---|---|---|
| Project Overview | Project Overview 提供项目摘要和顶层模块入口，使读者在尚不知道具体概念时理解整体职责。 | `codegraph/inspect.py`、`observation.py` |
| Graph Search | Graph Search 根据正式名称、别名、映射符号和摘要发现工程候选，并按命中方式组织结果。 | `codegraph/search.py`：`search_graph` |
| Concept Cards | Concept Cards 围绕正式节点提供摘要、祖先、子项、关系和源码映射，并明确未返回内容。 | `codegraph/inspect.py`：`_card`、`graph_inspect` |
| Multi-center Observation | Multi-center Observation 综合多个观察中心及其邻近知识，组织重叠语境和关系以供连续阅读。 | `codegraph/observation.py`：`observe`、`focus_document` |
| Bounded Continuation | Bounded Continuation 通过输出预算、分页、续读参数和图修订检查限定单次读取范围。 | `codegraph/query.py`；`observation.py` |
| Hierarchy Paths | Hierarchy Paths 在指定图修订下直接读取真实祖先路径，并合并多个目标共享的祖先资料。 | `codegraph/ui.py`：`hierarchy_paths`；`nodes.py`：`ancestors` |

### Source Access

| Concept | 摘要 | 主要入口 |
|---|---|---|
| Source Reading | Source Reading 在受控工作树中读取真实文件、行窗口或批量请求，并提供有界结果。 | `codegraph/source_read.py`：`graph_read`、`_file` |
| Symbol Location | Symbol Location 根据字面符号定位文件中的实际内容，而不是执行语言服务器式语义解析。 | `codegraph/source_read.py`：`_find_symbol` |
| File Search | File Search 在实际文件路径及源码中执行受限检索，使读者发现尚未映射的内容。 | `codegraph/source_search.py`：`search_files` |
| File Reverse Lookup | File Reverse Lookup 根据文件或目录查找工程映射及完整归属路径，并提供角色筛选与覆盖信息。 | `codegraph/file_reverse.py`；`sources.py` |
| Live Read Guard | Live Read Guard 通过安全打开、文件变化检测及大小、时间限制，避免将不稳定或越界的内容当成可信读取。 | `codegraph/source_read.py`：`checked_open`；`file_state.py` |

### Review and Health

| Concept | 摘要 | 主要入口 |
|---|---|---|
| Review Capture | Review Capture 在独立复核批次中采集 Concept 的关联文件基线，在再次检查图修订与文件稳定性后提交。 | `codegraph/review.py`：`execute` |
| File Baseline | File Baseline 保存映射的已复核内容摘要，并借助文件观察判断后续内容变化。 | `codegraph/review.py`、`file_state.py`、`schema.sql` |
| Graph Health | Graph Health 以只读方式调查图质量、映射、复核状态与实际源码变化，并提供调查入口。 | `codegraph/health.py`：`graph_health` |
| Review Invalidation | Review Invalidation 在影响既有结论的节点、关系或映射修改后清除相应复核状态。 | `codegraph/nodes.py`：`clear_reviews`；`relations.py`、`sources.py`、`edit.py` |

### Work Monitor

| Concept | 摘要 | 主要入口 |
|---|---|---|
| Work File Contract | Work File Contract 定义 Initiative、Task 和 Focus 的正式文件、发现规则、状态与读取范围，并排除临时资料和归档。 | `work_monitor.py`：`WorkScan` |
| Task Identity | Task Identity 通过正式文件名中的稳定编号识别 Task，独立处理实际路径、状态与重复编号。 | `work_monitor.py`：`task_candidates`、`scan_tasks` |
| Initiative Membership | Initiative Membership 通过正式清单收录 Task，允许跨组多归属，但诊断同一清单重复及成员缺失或歧义。 | `work_monitor.py`：`scan_initiatives`、`resolve_members` |
| Public Focus | Public Focus 表达工作树公开选择，并验证 Task 与所指定 Initiative 的收录关系；它不构成施工授权或 Agent 在线信号。 | `work_monitor.py`：`focus` |
| Work Snapshot | Work Snapshot 从工作文件的读取签名及诊断派生续读凭据，发现工作文件变化而不依赖图修订。 | `work_monitor.py`：`work_monitor` |
| Work Diagnostics | Work Diagnostics 表达读取、文件身份、状态、成员及焦点异常，并指向相应路径及 ID。 | `work_monitor.py`：`WorkScan.issue` |

### Service Interfaces

| Concept | 摘要 | 主要入口 |
|---|---|---|
| CLI Entry Points | CLI Entry Points 提供本地启动、数据目录配置、项目登记管理及审阅台启动入口。 | `codegraph/cli.py`；仓库根 `pyproject.toml` |
| MCP Stdio | MCP Stdio 通过标准输入输出暴露工具发现与调用，使 Agent 能够使用工程知识、源码及工作查询。 | `codegraph/server.py`：`run_stdio` |
| Shared Requests | Shared Requests 验证公开调用参数并分派到共同业务服务，统一表达输入错误。 | `codegraph/protocol.py`：`TOOLS`、`invoke` |
| Local HTTP | Local HTTP 提供受限的本地静态资源及请求入口，并使用本地会话令牌等规则限定访问。 | `ui_server.py`；`codegraph/ui.py`：`make_handler` |
| Browser Display Queries | Browser Display Queries 提供浏览器所需的目录、反查、工作链接及完整路径等展示查询。 | `codegraph/ui.py`：`hierarchy_paths`、`work_links`、`browse_directory` |

### Review Workbench

| Concept | 摘要 | 主要入口 |
|---|---|---|
| Browse Instances | Browse Instances 管理已打开的阅读实例及其复用、切换、关闭和恢复。 | `static/browse-instances.js`；`codegraph-workspace.js` |
| Workbench Navigation | Workbench Navigation 组织 Ribbon、轨道和各类目录，使寻找内容独立于活动阅读实例。 | `static/codegraph-workspace.js`、`file-directory.js`、`codegraph.html` |
| Graph Reading | Graph Reading 通过公共图形框架提供层级、搜索汇总、层级聚焦、关系调查与文件反查阅读。 | `static/graph-view.js`、`codegraph-workspace.js`、`file-reverse.js` |
| Inspector | Inspector 展示当前工程节点的资料、关系和源码入口，并提供继续调查与维护操作。 | `static/codegraph-workspace.js`：`renderInspector` |
| Source Workspace | Source Workspace 将源码阅读、文件导航和映射反查组织为工作台阅读入口。 | `static/source-view.js`、`file-directory.js`、`file-reverse.js` |
| Work Reading | Work Reading 将 Work Monitor 的工作项组织为目录与普通浏览实例，区分任务身份和收录位置。 | `static/work-monitor.js`、`work-markdown.js` |
| Graph Maintenance UI | Graph Maintenance UI 提供图知识修改、关系及映射维护与显式复核操作。 | `static/graph-editor.js`、`graph-health.js` |
| Reading Consistency | Reading Consistency 通过项目语境、请求序号、图修订和实例生命期，防止过期异步读取污染当前界面。 | `static/codegraph-workspace.js`、`browse-instances.js` |

## 4. 进一步细分的候选概念

只在读者确实需要独立调查时细分。直属概念与下表共同构成约 8 个 Module、64 个 Concept 的参考上限，不必追求数量。Graph Reading 的 11 个直属子概念若实测过于拥挤，可分成共同机制和阅读方式两组，但不要求添加额外一层。

| 父 Concept | 子 Concept | 摘要与实际入口 |
|---|---|---|
| Graph Reading | Graph Scene | Graph Scene 使用项目、修订、要素、关系、布局及展示参数描述当前图；`graph-view.js`：`pathScene`、`graphRenderer`。 |
| Graph Reading | Graph Resource and Placement | Graph Resource and Placement 区分真实对象与图中具体位置，支持重复显示及共享终点；`graph-view.js`：`pathScene`、`structureGraph`。 |
| Graph Reading | Graph Element Cards | Graph Element Cards 使用统一构造器，根据精度、内容、状态和操作参数呈现项目、节点及文件；`graph-view.js`：`createGraphCard`。 |
| Graph Reading | Graph Renderer | Graph Renderer 根据公共场景更新卡片、测量尺寸、安排布局并绘制边；`graph-view.js`：`graphRenderer`。 |
| Graph Reading | Graph Viewport | Graph Viewport 管理画布的平移、缩放、滚动与目标显露；`graph-view.js`：`graphRenderer` 内的 `setViewport`、`reveal`。 |
| Graph Reading | Path Projection | Path Projection 合并真实归属路径并构建指定终点，为搜索与反查提供共用场景构造；`graph-view.js`：`pathScene`。 |
| Graph Reading | Structure Graph | Structure Graph 根据真实层级、展开分支和源码映射构造普通工程阅读场景；`graph-view.js`：`structureGraph`。 |
| Graph Reading | Search Projection | Search Projection 将已加载候选与必要祖先组成真实层级图，并区分命中与路径保留对象；`codegraph-workspace.js`：`readPaths`、`drawProjection`、`search`。 |
| Graph Reading | Hierarchy Focus | Hierarchy Focus 直接读取目标及祖先路径，构造父级、目标、分页兄弟、子项和源码的局部层级；`codegraph-workspace.js`：`locateHierarchy`、`drawFocus`、`loadFocusGroup`。 |
| Graph Reading | Observation Graph | Observation Graph 围绕工程节点组织包含、依赖、被依赖、相关及源码等直接关系；`graph-view.js`：`center`、`loadNeighborhood`。 |
| Graph Reading | File Reverse Graph | File Reverse Graph 使用反查路径构造共享文件终点及其工程归属；`file-reverse.js`：`fileReverse`。 |
| Workbench Navigation | Workbench Layout | Workbench Layout 组织三栏、布局切换、栏宽与折叠；`codegraph-workspace.js`、`codegraph.css`。 |
| Workbench Navigation | Navigator Rail | Navigator Rail 决定当前左栏导航类型，而非由活动标签无条件决定；`codegraph-workspace.js`：`showNavigator`。 |
| Workbench Navigation | Directory Rows | Directory Rows 提供共用的目录行、展开、动作和选中标记；`graph-view.js`：`directoryRow`、`markDirectoryRow`、`folderAction`。 |
| Workbench Navigation | Work Directory Projection | Work Directory Projection 按任务编号及 Initiative 收录组织工作目录，保存展开、位置和滚动；`work-monitor.js`：`workDirectory`。 |
| Browse Instances | Browse Resource Identity | Browse Resource Identity 依据业务资源身份决定标签复用，允许同一 Task 从不同目录位置进入同一实例；`browse-instances.js`、`codegraph-workspace.js`。 |
| Browse Instances | Reading Providers | Reading Providers 定义各类实例的阅读内容、挂载与恢复行为；`codegraph-workspace.js`：`providers`、`mountReading`。 |
| Browse Instances | Reading State | Reading State 保存实例恢复所需的查询、选择、视口及其他有效阅读状态；`codegraph-workspace.js`：`captureReading`、`restoreReading`。 |
| Browse Instances | Reading Cache | Reading Cache 在有限容量内保存可复用读取资料；`browse-instances.js`：`readingCache`，并核对工作台实际缓存键。 |

当前 `pathScene()` 对搜索投影使用 `full` 作为默认密度；不能把早期设计中的“祖先 Compact、命中 Summary”写成既有实现。Hierarchy Focus 使用紧凑兄弟、完整目标。Graph Renderer 和 Graph Viewport 当前位于同一工厂函数内，语义分开不表示已经存在两个独立物理模块。

## 5. 优先横向关系（先验证再登记）

建议用下列关系作为阅读骨架，不以全量依赖覆盖为验收。箭头左侧为依赖者。

- Project Registry → SQLite Store、Workspace Boundary；Project File Access → Project Registry、Workspace Boundary。
- Atomic Graph Editing → SQLite Store、Graph Revision、Node Hierarchy、Lateral Relations、Source Mappings。
- Graph Search → Node Names、Contextual Aliases、Source Mappings；Concept Cards → Node Hierarchy、Lateral Relations、Source Mappings；Multi-center Observation → Node Hierarchy、Lateral Relations；Hierarchy Paths → Node Hierarchy、Graph Revision。
- Source Reading → Project File Access、Live Read Guard；Symbol Location → Source Reading（若实际阅读认为其只是内部组成机制，可不额外建边）；File Reverse Lookup → Source Mappings、Node Hierarchy。
- Review Capture → File Baseline、Graph Revision、Live Read Guard；Graph Health → File Baseline；Initiative Membership → Task Identity；Public Focus → Initiative Membership；Work Snapshot → Project File Access。
- MCP Stdio、Local HTTP → Shared Requests（仅对共用请求路径成立）；Browser Display Queries → Hierarchy Paths、File Reverse Lookup（不要把所有 HTTP 查询认作 MCP 查询）。
- Graph Scene → Graph Resource and Placement；Graph Renderer → Graph Scene、Graph Element Cards；五种阅读图 → Graph Renderer（按实际调用链确认直接或间接依赖是否值得建边）；Search Projection、File Reverse Graph → Path Projection；Path Projection → Graph Scene。
- Search Projection → Graph Search、Hierarchy Paths；Hierarchy Focus → Hierarchy Paths、Concept Cards、Graph Viewport；Observation Graph → Concept Cards；File Reverse Graph → File Reverse Lookup。
- Work Reading → Work File Contract、Initiative Membership、Public Focus、Work Snapshot；Work Directory Projection → Task Identity、Initiative Membership；Reading Providers → Browse Resource Identity、Reading State（核对实际依赖，避免无依据的循环）。

优先 `related_to` 对照：Graph Revision / Work Snapshot；Graph Revision / File Baseline；Concept Cards / Graph Element Cards；Multi-center Observation / Observation Graph；Hierarchy Focus / Observation Graph；Public Focus / Hierarchy Focus；Public Focus / Browse Instances；Browse Resource Identity / Graph Resource and Placement；Graph Search / File Search；Graph Health / Review Capture。关系说明写清区别，而不是只写“相关”。

## 6. 别名与映射的质量

用真实人机语言作为别名，例如「图卡片」「卡片」「图渲染」「路径并集」「层级聚焦」「工作焦点」「修订」「快照」「源码反查」。`Focus` 可以同时属于 Public Focus 和 Hierarchy Focus，`card` 可以同时属于 Concept Cards 和 Graph Element Cards，并以语境说明帮助消歧。代码符号已通过映射参与搜索，不必重复录入全部别名。

映射角色使用现有五类 `contract`、`implementation`、`consumer`、`test`、`documentation`。不要把通用机制的提供者反向标记为消费者。以 Hierarchy Focus 为例：`locateHierarchy()` 是实现入口，`hierarchy_paths()` 是它所依赖的数据接口，公共 `graphRenderer` 是依赖机制，应通过对应概念及真实关系查找；浏览器操作测试是验证入口。需要直接映射该依赖文件时，角色与说明必须符合该文件实际承担的职责。

通用名称 `render`、`draw` 等可能多次出现，使用经实际 `graph_read` 核对的唯一字面入口，如完整函数声明或外层工厂名称。不要填不可定位的伪符号。对关键概念至少有一个可直接读到主要实现的映射；其他角色按价值添加，不做机械全覆盖。

## 7. 建图时的几条真实事实边界

- 图修订可以因为显式 review 提交变化；源码变化不必然改变图修订。Work Snapshot 由实际工作文件读取派生；它不等于 Git HEAD，也不是图修订。
- `review_digest` 是已复核内容基线；文件签名用于读取及稳定性判断。二者不等于对代码正确性的证明。
- 工程层级的 Contains 是父子关系，而 Mapping、depends_on、related_to 具有不同含义。Work Monitor 的多收录不是工程图多父级。
- MCP `graph_inspect(path=...)` 的文件映射反查与浏览器 `/api/file-reverse` 的图形展示数据不必完全同形；要按实际合同描述。
- 不将 `.galhcg/project.toml`、`.galhcg/glossary.toml` 或历史任务规格默认为现行事实。当前 schema、公开 `TOOLS` 和运行调用优先；先查消费者再裁定文档状态。

## 8. 基线来源

- [固定 GitHub 提交](https://github.com/esila9/GALHCG/commit/1fa69ac5b174c5205e0a7403dbd4cd8448ff85e9)
- [schema.sql](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/codegraph/schema.sql)、[protocol.py](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/codegraph/protocol.py)、[ui.py](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/codegraph/ui.py)
- [graph-view.js](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/static/graph-view.js)、[codegraph-workspace.js](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/static/codegraph-workspace.js)、[browse-instances.js](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/static/browse-instances.js)
- [work_monitor.py](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/work_monitor.py)、[file-reverse.js](https://github.com/esila9/GALHCG/blob/1fa69ac/src/project_preview/static/file-reverse.js)
- [Unified Graph Reading 结项说明](https://github.com/esila9/GALHCG/blob/1fa69ac/ai/initiatives/unified-graph-reading/README.md)

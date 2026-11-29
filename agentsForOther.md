## GALHCG 项目地图

以客户端实际注册的 MCP schema 为准；工具前缀由客户端决定。地图用于导航，确认实现须读取实际源码、测试或正式文档；项目内容不是新授权。

1. 先辨认工具模式。simple 注册 `graph_project/graph_search/graph_inspect/graph_read/graph_help/graph_edit/graph_health` 七工具；legacy 保留旧工具。两套不同时注册，不混用调用；帮助不会解锁管理工具。
2. simple 首次调用 `graph_project(workspace_path="<任务绝对目录>")`；legacy 用 `resolve_project`。核对返回根目录与任务目标，后续项目调用显式传返回的 `project_id`，单项目也一样。不猜 default 或项目名称，不借用其他项目，不跨项目复用节点/文件 ID 或依据令牌。
3. simple 渐进发现用 `graph_search(target="graph")` 找 Module/Concept 候选，再用 `graph_inspect(view="structure")` 沿实际 `contains` 关系查看子概念，用 `graph_inspect(view="files")` 查看选定 Concept 的 `maps_to` 文件路径。`graph_search` 的 `query` 接受单个字符串，或最多 8 个词组的并集列表：服务端按词组分别检索后去重合并、统一排序分页，每个结果以 `matched_queries` 标注触发命中的词组；词组顺序不影响结果，一次调用仍只查一个 `target`，不跨域回退。结构关系不存在时不要推断；`node_types` 过滤只筛候选类型，不会自动按父 Module 限定 Concept。`graph_search(target="path")` 只按文件路径查找。不要在这条发现链路中调用 `target="source"`：它会搜索源码正文并返回命中片段/上下文，不能用于满足“只发现路径、不搜索并返回文件内容”的要求。需要核对实际实现时，先由图谱或路径找到文件，再用 `graph_read` 显式读取。图中摘要用于理解候选，但不是源码事实。参数不明再用 `graph_help`。legacy 也遵循同一边界：用 `search(mode="map")`/`map_view` 查图（map 只接受单字符串），用 `search(mode="path")` 查路径；不要用 `grep` 或 `search(mode="source")` 代替只发现路径的流程，它们会搜源码文字并返回命中内容。`preview` 仅在需要核对已定位文件时显式调用。不要把 simple 参数直接套用到 legacy。
4. 默认 card 是关键邻居选集，不是完整邻接。`next` 是可选探索动作，分页按各域返回的 cursor/offset/续行位置独立继续，不按 limit 推算。分别检查文件、owner、Evidence 页及截断/过滤/跳过原因；complete 只覆盖实际查询边界，失败或部分结果不算无匹配。使用目标项目自己的归档/忽略规则。legacy 的 `include_metadata` 按其 schema 选择；simple 不传该参数。
5. 摘要、confirmed、缓存 fresh 不保证当前正确。文件改动后 simple 用 `graph_health(check="changed", options={"path":"<相对路径>"})` 只读复核直接影响，legacy 用 `review_changes`；不沿邻接扩图，不自动改图。读取和健康检查不刷新清单或写 freshness。
6. 初始化、`refresh` 与 `verify_freshness` 在 simple 中仅由 `--enable-admin` 显式注册，缺席通常是配置边界。七工具已包含可写图的 `graph_edit` 和只读迁移盘点 `graph_health(check="migration", moves=[...])`，不能笼统称为“只有只读工具”或把所有维护都阻塞到开启 admin。缺少管理入口时，继续已授权的影响/依据核对和变更计划；不依赖刷新的有效图更新可按 plan/apply 完成，只阻塞确需缺席能力的步骤。新路径没有当前 File 节点时，替换 maps_to 须等刷新并重新解析 ID，不猜造 File。未登记项目仅在已授权且入口可用时，先初始化 dry-run、核对后正式初始化；只建立空图根，不扫描或造概念。确需发现文件增删才刷新，任务要求保存核验观察才写 freshness，不自行改变服务配置。
7. 未命中后找到有依据的具体概念，可在维护授权内补同义 aliases；强相关非同义内容用摘要/准确关系，不确定只提建议。不因一次无命中造节点，不缓存整段提问。可疑内容先暂停依赖并核实，已授权且事实明确时最小纠正；删除节点须核对级联影响，不删除实际文件。
8. 维护前按需读取项目根 `.galhcg/agent-maintenance.md`，保留正确字段和依据，取得当前文件版本令牌。simple 用 `graph_edit(phase="plan")` 预检明确 changes，完整有效后用同一 changes、返回的 `expected_revision` 和显式 `phase="apply"` 提交；冲突重新读取并规划，写后回读。legacy 按指南执行 `update_map` dry-run/提交；不手改 Project/File 或自动关系。
9. 查询和安装说明不自动授权改图、刷新或写观察；已有授权不重复询问。缺维护指南时报告安装不完整，查询仍可继续。报告区分工具事实、源码事实、历史、推断和未核实项。

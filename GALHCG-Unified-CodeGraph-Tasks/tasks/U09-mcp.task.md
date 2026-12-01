# U09 · 单一六工具 MCP 公共协议

状态：已完成｜前置：U04–U08｜共同合同：`../spec/03-mcp-contract.md` 全部

## 1. 目标

Agent 面对的工具就是 graph_project / graph_search / graph_inspect / graph_read / graph_edit / graph_health。普通调查使用项目、正式名称、路径、代码符号即可，不需要先理解数据库 ID、Evidence、签名游标或多 profile。此任务只负责公开协议接线与最终返回合同，不重写前置任务已交付的行为。

调查 `progressive_tools.py:register_progressive_tools`、`server.py:make_server`、`cli.py`、`launcher.py`、`response_profile.py`、`tests/test_progressive_stdio.py` 与协议测试。现有 Simple/Legacy 互斥注册已经存在；新版直接成为唯一公开面。管理登记留在 U01 CLI，不额外注册 MCP 管理工具；不为兼容旧 schema 增加 profile。

## 2. 服务数据与生命周期

```text
MCP 请求 (明确 project_id 或 workspace_path)
 -> 闭合输入 schema / 项目安全解析
 -> 现有业务入口（U04/U05/U06/U07/U08）
 -> 精简 JSON 投影 + 边界/错误
 -> 工具结果
```

无长时会话、计划对象、当前项目全局状态、版本令牌缓存；连接断开只结束 transport，SQLite 已提交数据保留。`revision` 是 graph 的整数修订，文件读取 live；调用者不需要自行组装内部 ID。单一默认工具 schema 是权威；短文档同步维护。项目不存在或不合法时不自动创建。

## 3. 实现步骤

**Step 1 · 六工具注册。** 按 spec 03 实现严格 Pydantic 或等价闭合输入 schema，操作联合类型完整可发现。删除重复公开参数（node_id, evidence_owner, edge_id, cursor, expected_revision, profile 等），不保留同义参数。target 只含 graph/path/source，match=names 为 graph 的同一检索过滤。旧 terms、node_id、apply/phase、graph_help 均退出。入口不扩大权限：不接受 shell、文件写、任意 DB 查询。CLI 默认启动 stdio；原 UI 启动命令如需更新同步文档。

**Step 2 · 返回边界。** 直接使用前置任务输出，统一 ok/error/message、revision、complete、next_offset/next_after/next_start_line，避免旧多层 wrapper。错误映射为实际 MCP isError（工具执行失败/业务错误），保持有用字段。输出字节≤48KiB、完整 JSON；普通响应无内部 node_id、digest、UUID、token。测试字节上限、中文字符、多页和大输入；保留必要的权限和资源限制。

**Step 3 · Agent 指引。** 更新 README、AGENTS.md、quickstart 与新版工具参考。给出最短流程：graph_project → graph_search → graph_inspect → graph_read；已知名称/路径可直接使用。分别演示模块直接子项、目标概念与带摘要的直接邻居、under 范围搜索、符号定位、create+source+link、直接 revision 提交及可选 preview、review/health。不得把 DFS、多跳或树深参数写成当前工具能力。不教 Agent 管理 SQL、旧 File ID、哈希或旧 profile。工具说明应简短、具体，区分图知识和当前文件事实。

**Step 4 · 真实 stdio 验收。** 通过官方 MCP SDK 客户端连接新服务，tools/list 精确六个工具；使用 spec 04 fixture 逐项调用，验证注册 schema 与实际接受行为一致。检查两客户端同库、项目隔离、竞争写入、重启后的状态、权限拒绝、真实分页及失败不会被视为成功。

**Step 5 · 消费者接线。** 更新仓库内新客户端脚本和测试入口；尚未使用的新工具不允许只注册空壳。旧实现/未使用文件清理归 U11，不能继续作为可公开调用的备用路径。

## 4. 验收

- 实际 tools/list 不出现 legacy 或旧管理工具；不注册 graph_help，工具描述和 schema 为权威。
- `graph_inspect(project_id,name)` 一次返回普通概念卡片及直接邻居摘要、关系注记和源码入口；不需要先获得 node_id。view=children 可独立分页；不注册 DFS/tree/depth/traverse 等接口。
- 未登记文件 `graph_read(path,symbol)` 可以定位；不会自动 refresh。
- 创建、改名、移动、关系、路径映射、复核均经同一事务入口；正式提交缺修订拒绝。
- 输入非法、名称歧义、路径越界、过时 revision、输出预算等错误真实可读；工具失败不假装零结果。
- 两个 stdio 连接/两个项目及重启保持真实语义；不会写入项目源码。

非目标：任务辅助协议、MCP resources 自动加载、服务端动态 Agent 策略、第三种 profile、兼容旧工具名。U09 结束即可让目标项目 Agent 使用新版服务，U10 负责本地界面。

## 5. 施工记录

2026-12-01 从 `7ce0db7` 开工。隔离启动入口为 `python -m project_preview.codegraph.cli --data-dir <独立目录>`。SDK 实际发现六工具。共享 `protocol.invoke()` 校验闭合请求并直接调用业务函数。真实错误带 MCP `isError` 和结构化错误。正式入口切换归 U11。

SDK 真实验收经两条 stdio 连接验证建图、分页、符号读、权限拒绝、独立复核、健康查询、项目隔离、修订冲突与重启。固定场景 `tools/list` 压缩 JSON 为 12,109 个 UTF-8 字节。设定图数据后，search → inspect → read 三次典型响应的正文分别为 522、1324 和 3231 字节（从实际 SDK 文本取样，未计 JSON-RPC 包装）。入口和示例见 [新版使用说明](../../docs/unified-codegraph.md)。

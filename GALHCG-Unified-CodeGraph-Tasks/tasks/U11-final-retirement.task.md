# U11 · 真实工程验收与旧职责退出

状态：仓库和本机接入已验收，待独立复核｜前置：U09、U10｜合同：spec04–06。

## 1. 目标

将新版本作为唯一实际可用的 GALHCG 服务交付。旧数据原样留档但无迁移、无兼容运行；删除旧代码路径以实际无消费者为条件，不把旧依赖换名再保留。验收图内容是否能支持工程认知，而不只是检查节点数量与协议 schema。

## 2. Step 1 · 完整真实协议与跨消费者验证

使用官方 MCP SDK 启动实际 stdio 服务，读取 tools/list 恰好六工具；复制固定项目与 graph-create.json，按 spec04 A–X 执行。测试 project add/list/update/remove、两项目、多客户端、重启、跨项目隔离、权限、中文、分页、输出预算、失败回滚。普通 create/update 无强制预览，UI preview 不写，正式 revision 冲突。通过浏览器完成 U10 的三步行为并与 MCP 互相核对。保留实际运行日志、失败原因、请求/响应及结果，测试未执行不可标完成。

## 3. Step 2 · 真实概念内容建设

使用当前实际 GALHCG 新实现作为小型项目，明确登记新测试项目，不覆盖用户正式图。选至少三个真实概念（数据实体、服务、实际调用者），例如 Node、Graph Editing、Graph Search、UI Search Consumer，名称以实际实现为准。按 spec05 模块→子模块→概念写作原则建图、映射真实文件/符号/测试；为至少一个共享词汇提供两个真实有不同职责的候选及语境注记，不造虚构机制。使用正常 graph_edit，不直接写 SQL，不以旧图库导入。先凭根和卡片写出调查预期，然后读取源码核实；记录错误、改图并复读。实际探针至少：节点改名为何不丢边？别名修改为什么不用同步词表？搜索词“修订”与数据修订有什么区别？普通 inspect 为什么不读源码？具体边界以实际代码为准。

再按 spec06 用固定 DemoGame 测试用户语言（保存、支付）与代码符号（commitCopy、editPayment）能进入同一图。词义不同仍保留独立节点；不加空泛的聚合 Terms 节点。对照实际 TS 文件，不宣称 fixture 有持久化或扣费。缺知识先修正 summary/alias.note/relation/source，不增加 DFS/多跳或 AI 服务。记录每个问题的命中候选、直接邻居、准备读的路径/符号及真实支持/否定的事实。

## 4. Step 3 · 旧职责退役矩阵

| 旧路径 | 退出标准 |
|---|---|
| legacy/simple profile、旧 27 工具与 graph_help | tools/list 只见六工具；无旧注册分支、无兼容参数 |
| old store migrations、File/Project 混合节点、map_ids UUID | 新库只四业务表；启动不打开旧库；实际节点/路径查询不依赖旧表 |
| glossary.toml、terminology.py、target=terms、/api/terms | 新版无独立术语解析、配置、投影或写入口；旧文件原样保留，只有普通读文件可读 |
| evidence、freshness owners、HMAC/version_token/signed cursor | 普通协议无凭据；仅显式私有内容比较及数字 revision，删除无消费者维护代码 |
| 清单、refresh、path migration、自动 File 级联 | 合法未映射文件可读；源变化保留映射；无旧清单依赖 |
| 多套图 query/editor/HTTP | MCP 与 UI 消费同一业务逻辑；无静默旧回退 |
| 旧 export/planner/历史工具 | 检查实际消费者；无正式需求的退出，不为保留脚本引入新兼容模式 |
| npm run dev | 保留实用本地开发热刷新，使用新库与现行 UI 启动参数 |

逐项用 import/调用方/注册路由/实际运行检查。不要仅删除文件名或将旧代码隐藏在仍会执行的兼容分支；保留仍有意义的安全文件层、复用的测试工具和路径规则。旧库和项目文件绝不由本 Task 删除。若旧 .galhcg 文档是用户工程文件，不改它；本仓库现行 README/AGENTS/quickstart/docs 更新为新版真实合同，历史说明可明确归档而非当现行操作指导。

## 5. Step 4 · 实测与交付

复用现有 `verification/evaluate_progressive_interface.py` 的 stdio 测量思路，改成新版实际测试，不维护旧运行协议。测实际 tools/list schema 大小、一次已知名称 inspect+read、术语 search+inspect+read、普通一次编辑请求的调用数及响应字节。记录必要的追加查询；不伪造 Token、模型成功率、耗时收益。验证 graph 查询无文件访问、health 只读、路径/源码 live、普通文件读不哈希、所有真实写入只有一个图事务，旧项目源文件校验前后不变。记录测试通过/失败/跳过（尤其平台符号链接权限）。

最终交付：实际 HEAD、独立库启动命令、六工具示例、UI 浏览/改图验证、固定与真实图的质量证据、旧职责删除清单、已执行测试命令及结果、仍存在的具体限制。未通过项交回对应 Task，不在 U11 用特殊补丁掩盖公共合同缺陷。

## 6. 切换与验收记录

2026-12-01 从 `8ad087b` 开工。正式入口为 `project-preview-mcp`、`project-preview-ui` 与 `python -m project_preview`；Windows 启动器和 npm 开发入口共用相同数据库选项。用隔离库实际启动并访问三种 UI 入口，核对本机绑定、数据库日志和开发热刷新端点。

SDK 与 Edge 使用临时库和 DemoGame 副本，验证源码改路径、固定图预览与提交、保存和支付歧义、符号定位、浏览器与 MCP 双向回读、改名保留关系、并发冲突、误操作回滚、来源限制、独立复核及文件缺失。真实目录联接用例已执行。新版全套 32 项在 Git 暂存树的干净副本通过；wheel 包含新版 SQL 与静态资源，解包后能启动项目登记入口。

真实仓库验收通过 `verification/codegraph-live.py` 和正式 stdio 命令，在独立临时库登记 `galhcg`，创建五个模块和 20 个概念。角色、路径和符号位置来自当前代码。

| 探针 | 从卡片定位的实现 | 核实结果 |
| --- | --- | --- |
| 共享别名 | Node Names → `nodes.py` 的 `name_key` | 正式名按项目唯一，节点内部校验自身别名。实测「查找」在 Graph Search 与 File Search 返回两个语境。 |
| 改名保边 | Lateral Relations → `relations.py` 的 `link` | 边使用稳定键。实际改名后，直接依赖和映射在新卡片读回。 |
| 两端相同编辑入口 | Shared Requests → `protocol.py` 的 `invoke` | HTTP 与 MCP 使用相同闭合输入与业务函数；浏览器改别名由真实 MCP 读回，并受其并发订正约束。 |
| 健康是否改变图修订 | Graph Health → `health.py` 的 `graph_health` | 实际文件检查通过后再次读取项目修订，保持原值。 |
| 新映射是否先扫描 | Source Mappings → `sources.py` 的 `map_source` | 新映射核对实际目标路径，临时库建成 20 条入口，无文件清单依赖。 |

MCP schema 压缩 JSON 为 12,109 字节。已知名称的卡片加源码是两次调用。真实仓库「查找」命中正文为 832 字节，「修订」为 850 字节。真实仓库一次建图提交的回执为 581 字节。测量使用 UTF-8 工具正文，未计 RPC 包装。

正式发行已移除旧注册分支、旧浏览器、导出脚本、清单及词表和 Evidence 服务。旧协议专属测试随对应入口退出，安全文件访问、真实 stdio、并发、回滚与浏览器行为由新版测试覆盖。旧项目数据和仓库 TOML 未迁移，临时旧库拒绝测试中 SHA-256 保持原值。五个探针由当前验收运行核实，尚无未读历史上下文的独立 Agent 复核。

2026-12-01 本机接入验证。按用户指示仅登记当前仓库，显式 ID 为 `galhcg`。新启 Codex app-server 的 MCP 清单返回恰好六项工具。用同一入口发起真实 stdio 调用，从仓库子目录匹配根并读取当前源码。未登记目录返回 `unregistered_workspace`，请求 `project_id="default"` 返回 `unknown_project`，缺少项目选择参数返回 `invalid_input`。数据库内只有这一个测试项目，图修订为 0。

# 开发与验证

> 本页保留项目维护和历史验证记录。使用服务的外部 Agent 请从 [快速接入指南](quickstart.md) 开始。

## 开发验证

安装后可运行内置回归测试：

```powershell
$env:PYTHONPATH = 'src'
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
& .\.venv\Scripts\python.exe -m unittest discover -s tests -p test_semantic_map.py -v
& .\.venv\Scripts\python.exe -m unittest discover -s tests -p test_mcp_stdio.py -v
& .\.venv\Scripts\python.exe verification\accept_stage1.py
& .\.venv\Scripts\python.exe -m verification.evaluate_progressive_interface
```

此前易用性改进全套回归共运行 105 项：104 项通过，1 项 Windows 符号链接用例因缺少创建权限跳过；包括语义地图专项 24 项、映射清单 16 项、批量预览 14 项、结构规划 11 项、路径过滤 2 项和 SDK stdio MCP 测试 3 项。此前独立阶段 1 协议验收 11 项通过，2 项符号链接检查因相同权限跳过，保留为历史记录。回归还覆盖持久化、多项目隔离、工作目录绑定、清单分页、局部刷新、文件/目录类型变化、刷新历史统计和分页、失败原子性和未完成刷新状态。

项目初始化与明确身份验收共运行153项：151项通过，2项Windows符号链接权限相关用例跳过，0失败/错误；实际 batch 两种模式与真实 SDK 多实例/重启流程通过。

前置项目身份与语义维护改进验收共运行 126 项：125 项通过，1 项 Windows 符号链接权限用例跳过；独立协议验收 11 项通过。新增测试覆盖显式项目选择、迁移与分批失败、检索候选、生命周期和有向提案关系、旧库/导出兼容以及纯读观察。

语义地图测试覆盖 schema v1–v9 迁移、早期 v2 证据表兼容、v4/v6/v8/v9 升级、重启持久化、节点依据状态与生命周期、定向提案关系、搜索匹配说明、节点/边 freshness、只读变化清单、捕获 mtime、直接邻接分页、批量原子性、概念多父结构、遍历游标与预算、文件角色及生命周期导出、过期令牌和文件删除级联；真实 SDK stdio 验收会调用 `update_map`、`context`、`review_changes`、`verify_freshness`、`search(mode="map")`、`resolve_paths` 和 `traverse`。

测试覆盖浏览与分页、路径与源码搜索、中文内容、忽略规则、路径边界、预算截断、文件错误、链接限制，以及通过官方 SDK 客户端进行的真实 stdio MCP 连接。

阶段 1 脚本运行独立 MCP 协议验收客户端。最后一条命令在临时项目和数据库中通过真实 stdio 对照 Legacy 与 Simple，输出工具 schema 体积、同一调查流程的调用数与响应字节数。脚本会校验读取前后的项目状态，并且会区分实测字节与未知的宿主 token 开销。

# 快速接入

在仓库根目录运行。

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e .
& .\.venv\Scripts\project-preview-mcp.exe project add --id demo --root 'D:\DemoGame' --name DemoGame
& .\.venv\Scripts\project-preview-mcp.exe project list
```

将客户端的本地 stdio 命令指向安装所得 `project-preview-mcp.exe` 的绝对路径。需要限制项目访问时，添加 `--allow-root` 及允许目录的绝对路径。MCP 与审阅台默认都使用 `~/.galhcg-codegraph/codegraph.sqlite3`。显式改用数据目录时，两端配置相同的 `--data-dir`。

连接后先执行 `graph_project(workspace_path=当前绝对工作目录)`。确认根与预期一致，再传入响应的 `project_id`。 [查询示例](unified-codegraph.md)

给目标项目配置 Agent 时，可将接入指引合入该项目的 Agent 说明，并把两篇配套指南留作按需阅读。 [接入指引](agent-project-instructions.md) · [只读使用](agent-reading.md) · [知识编写与维护](agent-maintenance.md)

本仓库自身的任务与工程图维护约定见 [AGENTS.md](../AGENTS.md)。

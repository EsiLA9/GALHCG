# 六工具参考

实际输入字段以 SDK 的 `tools/list` 为准。

| 工具 | 常用调用 |
| --- | --- |
| `graph_project` | 用绝对 `workspace_path` 匹配项目，或用 `project_id` 查看顶层模块。 |
| `graph_search` | 用 `project_id`、`query` 查图。用 `match="names"` 查看用语，或显式选 `target="path"` / `"source"` 搜磁盘。 |
| `graph_inspect` | 给 `project_id` 和正式 `name`，查看卡片及直接邻域。 |
| `graph_read` | 给 `project_id`、项目相对 `path`，按行或字面 `symbol` 读当前磁盘。支持目录和批读。 |
| `graph_edit` | 给 `project_id`、`changes`、当前 `revision`。按需 `preview=true`。 |
| `graph_health` | 用 `attention` 快速查看最多三个层级关注节点。需要细查时可显式选 `summary`、`quality` 或 `changed`。 |

图分页使用 `next_offset` 和 `revision`。文件搜索使用 `next_after`，普通文件续读使用 `next_start_line`。错误返回 MCP `isError` 及结构化错误。 [完整合同与示例](../GALHCG-Unified-CodeGraph-Tasks/spec/03-mcp-contract.md)

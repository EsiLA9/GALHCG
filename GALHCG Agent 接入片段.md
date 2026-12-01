接入 GALHCG 后，先用 `graph_project(workspace_path=<当前绝对工作目录>)` 确认项目根。后续显式使用返回的 `project_id`。用 `graph_search` 找候选，以正式名调用 `graph_inspect`，用 `graph_read` 核对实际源码。

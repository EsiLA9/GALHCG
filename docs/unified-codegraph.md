# Unified CodeGraph

安装项目后先登记，再用同一目录运行 stdio 或审阅台。

```powershell
project-preview-mcp --data-dir 'C:\CodeGraphData' project add --id demo --root 'D:\DemoGame' --name DemoGame
project-preview-mcp --data-dir 'C:\CodeGraphData'
project-preview-ui --data-dir 'C:\CodeGraphData'
```

默认目录为 `~/.galhcg-codegraph`。配置 `GALHCG_DATA_DIR` 可覆盖默认值，命令行 `--data-dir` 优先。启动日志在 stderr 显示实际数据库路径。按需通过 `--allow-root` 限定项目范围。

1. `graph_project(workspace_path=...)` 返回项目 ID 和顶层 Module。后续调用使用实际返回的 `project_id`。
2. `graph_search(project_id="demo", query="保存", match="names")` 返回正式名与各自的语境。通过 `under="Authoring"` 限定正式名称对应的子树。
3. `graph_inspect(project_id="demo", name="Payment Editor")` 返回卡片。用 `view="children"` 浏览直接子项，用 `view="relations"` 或 `view="files"` 继续读独立列表。
4. `graph_read(project_id="demo", path="src/ui/payment.ts", symbol="editPayment")` 读取当前文件。知道路径时可以直接读取。用 `graph_search(target="source", ...)` 明确搜索实际源码。

建图可在同批创建节点、附带源码映射并添加横向关系。按返回的当前 `revision` 直接提交，或先用 `preview=true` 查看影响。正式提交重新核对修订。明确复核使用单独的 `review` 批次。 `graph_health(check="changed", ...)` 查看当前文件与已保存基线的比较结果。

工程图公开六个 `graph_*` 工具，另有只读工作查询 `work_monitor`。字段以 SDK 的 `tools/list` 响应为准。可用 [固定建图输入](../GALHCG-Unified-CodeGraph-Tasks/fixture/graph-create.json) 和 [协议示例](../GALHCG-Unified-CodeGraph-Tasks/spec/03-mcp-contract.md) 做本地试用。

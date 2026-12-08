# MCP 工具参考

实际输入字段以 SDK 的 `tools/list` 为准。

## 六工具参考

| 工具 | 常用调用 |
| --- | --- |
| `graph_project` | 用绝对 `workspace_path` 匹配项目，或用 `project_id` 查看顶层模块。 |
| `graph_search` | 用 `project_id`、`query` 查图。用 `match="names"` 查看用语。用 `view="observation"` 从唯一精确词进入首次阅读，或显式选 `target="path"` / `"source"` 搜磁盘。 |
| `graph_inspect` | 给 `project_id` 和正式 `name`，查看卡片及直接邻域。用 `view="files", path=...` 反查概念映射。 |
| `graph_read` | 给 `project_id`、项目相对 `path`，按行或字面 `symbol` 读当前磁盘。支持目录和批读。 |
| `graph_edit` | 给 `project_id`、`changes`、当前 `revision`。按需 `preview=true`。 |
| `graph_health` | 用 `attention` 快速查看最多三个层级关注节点。需要细查时可显式选 `summary`、`quality` 或 `changed`。 |

图分页使用 `next_offset` 和 `revision`。文件搜索使用 `next_after`，普通文件续读使用 `next_start_line`。错误返回 MCP `isError` 及结构化错误。 [统一版早期协议示例](history/unified-codegraph/spec/03-mcp-contract.md)

## 从搜索继续阅读

```json
{"project_id":"demo","query":["Payment Editor","保存"],"view":"observation"}
```

按回复给出的 `graph_inspect` 参数续读焦点，按 `graph_search` 参数补查具体词。`hits="exact"` 与 `hits="weak"` 用于单词候选，返回各自的 `total`。图修订变化后重新开始搜索。

## 从文件找到概念

```json
{"project_id":"demo","view":"files","path":"src/contracts/world.ts","limit":2}
```

返回每个概念在该文件上的角色、字面符号和说明。需要读文件正文时显式调用 `graph_read`。

## 查看项目当前工作

MCP 的 `work_monitor` 与浏览器的 `POST /api/work-monitor` 接受相同 JSON，HTTP 请求沿用本地界面会话。先由 `graph_project` 取得项目 ID，然后查询工作资料。

| 操作 | 参数示例 | 返回内容 |
| --- | --- | --- |
| 概览 | `{"project_id":"aronaclicker"}` | Initiative 和未归组 Task、正式状态计数、公开 Focus、诊断摘要。 |
| Initiative | `{"project_id":"aronaclicker","view":"initiative","id":"game-package-pipeline"}` | 正式状态、正文相对路径、按清单排列的成员及 Markdown。无法唯一定位的成员保留 ID。 |
| Task | `{"project_id":"aronaclicker","view":"task","id":"task-0484"}` | 实际位置、正式状态、全部收录组及 Markdown。文件移动后按稳定 ID 重新定位。 |
| 诊断 | `{"project_id":"aronaclicker","view":"diagnostics"}` | 文件位置、问题代码与相关 ID。 |
| 归档目录 | `{"project_id":"aronaclicker","view":"archive","limit":30}` | 归档 Task ID、由文件名派生的目录标题、历史归属和归档诊断摘要。 |
| 归档正文 | `{"project_id":"aronaclicker","view":"archive_task","id":"task-0333"}` | ZIP 内原始路径、正式状态、历史归属与对应的 Markdown。 |

概览和诊断可调整 `limit`，最多 50 条。响应有 `next_offset` 时，把该值作为 `offset`，连同同次响应的 `snapshot` 传到下一次查询。详情的偏移按 Markdown 字符计，从 0 开始。工作文件变化时返回 `snapshot_changed`，从首页重读即可。

响应标明登记根、UTC 读取时间、工作文件快照，以及首次读取可取得的 Git HEAD。快照来自实际工作文件内容和诊断。Git HEAD 单独反映提交位置，工程图修订由图服务维护。工作资料随查询重新扫描，`configured: false` 表示当前工作树未采用该合同。公开 Focus 区分未选择、缺失、无效、不可读和引用无法确认。

GALHCG 的读取端容许同一个 Task 被不同 Initiative 收录。Task 的 `item.initiatives` 返回完整的组 ID 列表，详情的 `owners` 给出组信息。原 `item.initiative` 在恰有一组时保留该 ID。同一清单内重复成员、多个文件使用同一 Task ID 继续产生诊断。组合 Focus 须命中指定组，Task-only Focus 只接受未归组项。此容错仅适用于 GALHCG 的读取与展示，AronaClicker 的维护规则仍由项目自己的合同和脚本定义。

### 压缩归档的读取合同

归档查询单独使用 `snapshot`，续读规则与普通工作查询相同。系统优先读取 `ai/archive/tasks.zip`，缺失时兼容 `ai/archive/history.zip`。包内支持 `ai/plan/` 或 `ai/archive/YYYY/` 下符合正式文件名的任务正文，其他资料不列为 Task。归档包可继续由 Git 忽略，项目登记的显式排除、项目根和常规文件边界仍适用。

项目归档时可在任务包根部的 `task-membership.json` 记录 Task ID 到历史 Initiative ID 列表的关系，例如 `{"task-0010":["alpha","beta"]}`。未记录归属的条目可在「全部归档」中查阅。旧的活动清单、Focus 和 Git 独立维护。归档只读查询直接读取 ZIP，目录使用文件名生成标题，打开正文后才读取 Markdown。

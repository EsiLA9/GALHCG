# U01 · 项目登记与安全文件访问

状态：已完成｜前置：无｜共同合同：`../spec/01-data-contract.md` §2、`02-lifecycle.md` §2、`03-mcp-contract.md` §1–2

## 1. 目的与可观察行为

Agent 从任意合法工作目录确认项目，随后可凭 `project_id + path` 直接读实际文件，哪怕该文件没有任何图映射。登记项目只登记根目录，不扫描全仓、不创建 File 节点、不分配路径哈希。两个项目即使包含同名文件也绝不串读。

调查 `store.py` 的项目登记与连接、`registration.py`、`filesystem.py`、`path_filters.py`、`index.py` 及项目/路径相关测试；核对 Windows 路径、允许根、符号链接/重解析点和忽略规则的实际行为。可复用有效的边界校验和读取函数，禁止简单用 `root / user_path` 代替安全解析。采用 spec00 的独立默认数据目录，新数据库用明确独立的目录；旧库不迁移、不清理。

## 2. 数据与关系

```text
projects: project_id PK, root UNIQUE, name, summary, excludes_json, revision=0
ProjectFiles(project_root, effective_ignores) -> 规范化 path + 实际安全路径
```

例如 `demo -> D:/DemoGame` 与 `demo2 -> D:/DemoGame2`；`src/contracts/world.ts` 在两个项目中各自解析。没有文件主键，没有文件清单引用。root 规范化后不能重叠；路径采用实际文件相对拼写和 `/`；不得把 POSIX 不同大小写的文件合并。保存忽略规则不等于扩大允许根。

生命周期：明确登记 → 可通过工作目录匹配 → 读写图/读取磁盘 → 根离线时只读允许范围内已存元数据 → 上线恢复文件访问 → 明确删除登记时只删图数据库记录。项目 ID 不可原地改，根移动不自动猜测。项目名称、简介或有效范围实际改变时 revision 递增；范围改变后旧映射仍存在，但访问失败会显式报告。

## 3. 施工步骤

**Step 1 · 新数据目录与登记。** 选择新的库文件/目录；拒绝意外打开旧 Schema；提供最小 CLI `project add --id --root --name`（summary/excludes 可选）、`project update --id`（只改 name/summary/excludes）、`project list`、`project remove --id --confirm`。命令实际写 projects；退出不触碰文件。不得在启动时扫描所有注册根。按 schema.sql 创建四表；旧 `.galhcg/project.toml` 和 glossary 不读取为运行配置。服务根/简介/排除规则只由 projects 维护。测试重复 ID、同根、祖先/后代根、数据目录重叠和明确授权的删除。

**Step 2 · 统一项目解析。** 建立单一项目查询，给定工作目录返回登记项目及规范根；未知目录拒绝，不默认选第一项。每个后续操作都显式取 project_id；允许根限制在每次加载项目时生效。图查询与文件根可用性分开，返回清晰错误。

**Step 3 · 统一安全路径。** 把相对路径解析、忽略、真实大小写、目录/普通文件区分、链接检查集中到现有文件层；拒绝绝对路径、`..`、NUL、Windows drive/UNC 逃逸及非法链接。新映射使用文件层；历史映射解绑只做合法存储路径检查，不要求文件还存在。定义稳定的路径错误代码和规范化结果，不生成 File ID。

**Step 4 · 真实入口验证。** 先用一个最小服务函数或 CLI 确认身份并直接打开未登记的文件；将其作为 U07/U09 的入口。证明无文件清单、refresh、哈希或写图副作用。测试两个独立服务实例共享新库时项目身份一致，不引入当前项目全局变量。

## 4. 验收

| 操作 | 期望 |
|---|---|
| 登记 demo | projects 一行，revision 0，无目录扫描 |
| 从 demo/src/ui 匹配 | 返回 demo；demo2 不匹配 demo |
| 访问未知工作目录 | unregistered_workspace |
| 读取真实但未映射路径 | 成功 |
| ../outside、绝对/忽略/逃逸链接 | 明确拒绝，无文件读取泄漏 |
| 根临时下线 | 元数据可用（若允许根仍合法），文件读 root_unavailable |
| 重启服务 | 登记一致，无隐式初始化 |
| 删除项目记录 | 图数据清除，实际源码不变 |

平台不支持链接权限时记录跳过原因，不能声称已执行。U01 不建语义图、源码符号解析、复核、旧库兼容或任务系统。完成后把路径合同和可调用入口交 U02/U03/U07。

## 5. 施工记录

2026-12-01 从 `e2f3821` 开工，四个 Step 均已通过专项验收。

- 模块入口为 `python -m project_preview.codegraph.cli --data-dir <独立临时目录> project`，支持 `add`、`list`、`update` 和带 `--confirm` 的 `remove`。默认使用 `~/.galhcg-codegraph`，显式 `--data-dir` 优先于 `GALHCG_DATA_DIR`。
- `Store.transaction()` 提供共享 SQLite 事务。U02 可使用同一连接，U03 可使用 `ProjectPaths.resolve()` 验证新映射及 `stored_file_path()` 解绑已不存在的文件，U07 可沿用 `Projects` 和 `ProjectPaths` 的项目与文件边界。
- `python -m unittest discover -s tests -p 'test_codegraph_projects.py' -v` 的 5 项均通过。用临时 DemoGame 副本核对了重启、子目录匹配和跨项目未映射同名文件读取。Windows 目录联接实际拒绝；旧格式、空文件及未知格式拒绝前后的 SHA-256 相同。
- 从独立源码目录构建 wheel，确认包含 `codegraph/schema.sql`，并成功从解包结果运行 `project list`。六工具注册和正式入口切换分别由 U09 和 U11 接续。
- 全量 `python -m unittest discover -s tests` 运行 277 项，274 项通过、3 项跳过。

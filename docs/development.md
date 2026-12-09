# 开发验证

在仓库根目录安装可编辑项目并运行测试。

```powershell
$env:PYTHONPATH = 'src'
& .\.venv\Scripts\python.exe -m unittest discover -s tests
& .\.venv\Scripts\python.exe verification\codegraph-live.py
```

测试使用独立 SQLite 和临时项目。SDK 验收启动真实 stdio。浏览器验收运行 `verification/codegraph-live.py --browser`。提供已安装的 Playwright Core 与 Chromium 浏览器，可通过 `CODEGRAPH_PLAYWRIGHT` 指定模块位置，通过 `CODEGRAPH_BROWSER_EXECUTABLE` 指定浏览器可执行文件。

为浏览器验收设置 `CODEGRAPH_WORK_ROOT` 为 AronaClicker 工作树的绝对路径，可追加实际工作文件与「工作监视」入口检查。测试只在临时数据库中登记此工作树。

## 审阅台源码入口

| 改动 | 实现位置 |
| --- | --- |
| 目录行、图标、焦点与拖拽控件 | [workbench-controls.js](../src/project_preview/static/workbench-controls.js) |
| 图卡片、测量、连线、视口、搜索及反查共用的路径场景 | [graph-renderer.js](../src/project_preview/static/graph-renderer.js) |
| 概念目录、项目级展开记忆和路径定位 | [concept-directory.js](../src/project_preview/static/concept-directory.js) |
| 结构图、层级聚焦与观察图的场景装配 | [graph-view.js](../src/project_preview/static/graph-view.js) |
| 侧栏宽度、折叠、把手及工具栏尺寸 | [workbench-layout.js](../src/project_preview/static/workbench-layout.js) |
| 项目请求、浏览实例和目录轨道协调 | [codegraph-workspace.js](../src/project_preview/static/codegraph-workspace.js) |

新浏览器模块需要加入 [HTTP 静态资源白名单](../src/project_preview/codegraph/ui.py)。发行包按 [包数据声明](../pyproject.toml) 包含静态模块，开发服务观察整个静态目录。

历史实现和历史测试保存在 Git。统一版施工与验收记录见 [历史施工包](history/unified-codegraph/00-index.md)。

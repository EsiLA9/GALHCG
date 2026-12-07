# 开发验证

在仓库根目录安装可编辑项目并运行测试。

```powershell
$env:PYTHONPATH = 'src'
& .\.venv\Scripts\python.exe -m unittest discover -s tests
& .\.venv\Scripts\python.exe verification\codegraph-live.py
```

测试使用独立 SQLite 和临时项目。SDK 验收启动真实 stdio。浏览器验收运行 `verification/codegraph-live.py --browser`。提供已安装的 Playwright Core 与 Chromium 浏览器，可通过 `CODEGRAPH_PLAYWRIGHT` 指定模块位置，通过 `CODEGRAPH_BROWSER_EXECUTABLE` 指定浏览器可执行文件。

为浏览器验收设置 `CODEGRAPH_WORK_ROOT` 为 AronaClicker 工作树的绝对路径，可追加实际工作文件与「工作监视」入口检查。测试只在临时数据库中登记此工作树。

历史实现和历史测试保存在 Git。统一版施工与验收记录见 [任务施工包](../GALHCG-Unified-CodeGraph-Tasks/00-index.md)。

# 本地运行

使用仓库环境安装 `python -m pip install -e .`。项目管理通过 `project-preview-mcp project add/list/update/remove`。删除登记必须传 `--confirm`，只删除该项目的图记录。 [登记示例](quickstart.md)

- `project-preview-mcp` 启动 stdio。客户端配置使用安装命令的绝对路径。
- `project-preview-ui` 启动本机审阅台。Windows 也可运行 `启动前端.cmd`。需要固定端口时传 `--port`，只启动服务可用 `--no-browser`。
- `npm run dev -- --no-browser` 启动开发预览，默认使用 [127.0.0.1:5173](http://127.0.0.1:5173/)。在当前终端按 Ctrl+C 停止。端口占用时启动失败，可用 `npm run dev -- --port 5174 --no-browser` 指定另一个固定端口。
- 两端默认使用 `~/.galhcg-codegraph`。可通过 `GALHCG_DATA_DIR` 或优先级更高的 `--data-dir` 覆盖；数据目录应与项目根隔离。用两端日志中的实际 SQLite 路径核对配对。

审阅台只绑定 `127.0.0.1`。旧数据库及工程内已有的 TOML 可留档，需要新版项目时重新显式登记。 [新版操作](unified-codegraph.md)

开发预览发现 CSS 变化时更新样式并保留页面。JavaScript 或 HTML 保存后刷新浏览器，恢复当前项目和活动阅读实例。Python 或 SQL 源文件保存后，启动器在同一个端口重启 UI 服务，已打开的预览会重新连接。若修改造成 Python 启动失败，终端会保留错误，下次保存会重试。工作目录或源码等项目内容仍通过各自的读取或刷新入口更新。

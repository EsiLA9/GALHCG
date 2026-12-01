# 本地运行

使用仓库环境安装 `python -m pip install -e .`。项目管理通过 `project-preview-mcp project add/list/update/remove`。删除登记必须传 `--confirm`，只删除该项目的图记录。 [登记示例](quickstart.md)

- `project-preview-mcp` 启动 stdio。客户端配置使用安装命令的绝对路径。
- `project-preview-ui` 启动本机审阅台。Windows 也可运行 `启动前端.cmd`。需要固定端口时传 `--port`，只启动服务可用 `--no-browser`。
- `npm run dev -- --no-browser` 使用同一 UI 和现有开发热刷新。修改浏览器静态文件后可自动刷新。
- 两端默认使用 `~/.galhcg-codegraph`。可通过 `GALHCG_DATA_DIR` 或优先级更高的 `--data-dir` 覆盖；数据目录应与项目根隔离。用两端日志中的实际 SQLite 路径核对配对。

审阅台只绑定 `127.0.0.1`。旧数据库及工程内已有的 TOML 可留档，需要新版项目时重新显式登记。 [新版操作](unified-codegraph.md)

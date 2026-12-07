const { execFile, spawn } = require("node:child_process");
const { existsSync, watch } = require("node:fs");
const path = require("node:path");

const root = path.dirname(__dirname);

const python = process.platform === "win32"
  ? path.join(root, ".venv", "Scripts", "python.exe")
  : path.join(root, ".venv", "bin", "python");

const args = process.argv.slice(2);
const portArg = args.findIndex(arg => arg === "--port" || arg.startsWith("--port="));
const port = portArg < 0 ? "5173" : args[portArg].includes("=") ? args[portArg].split("=")[1] : args[portArg + 1];

if (!existsSync(python)) {
  console.error("找不到项目的 .venv。请先按 docs/operations.md 安装 Python 环境。");
  process.exitCode = 1;
} else if (!/^\d+$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
  console.error("开发模式需要固定端口，请提供 1–65535 范围内的 --port。");
  process.exitCode = 1;
} else {
  runDev(portArg < 0 ? [...args, "--port", port] : args);
}

function runDev(args) {
  const src = path.join(root, "src");
  let child;
  let stopping = false;
  let timer;
  let transition = Promise.resolve();
  const watcher = watch(path.join(src, "project_preview"), {recursive: true}, (_event, file) => {
    if (!file || !/\.(py|sql)$/.test(file)) return;
    clearTimeout(timer);
    timer = setTimeout(() => {
      transition = transition.then(async () => {
        if (stopping) return;
        console.log("Python 服务文件已变化，正在重启预览。");
        await stopChild();
        if (!stopping) start(false);
      }).catch(fail);
    }, 250);
  });
  watcher.on("error", fail);

  function start(first) {
    const run = spawn(python, ["-m", "project_preview", "ui", "--dev", ...args, ...(first ? [] : ["--no-browser"])], {
      cwd: root,
      env: {...process.env, PYTHONPATH: src},
      stdio: "inherit",
    });
    child = run;
    run.once("error", fail);
    run.once("exit", (code) => {
      if (child !== run) return;
      child = null;
      if (stopping) return;
      if (first && code !== 0) {
        shutdown(code ?? 1);
      } else {
        console.log("预览进程已退出，下次保存 Python 文件时重试。");
      }
    });
  }

  async function stopChild() {
    if (!child) return;
    const run = child;
    child = null;
    if (!run.pid || run.exitCode !== null || run.signalCode !== null) return;
    const exited = new Promise(resolve => run.once("close", resolve));
    if (process.platform === "win32") {
      // A Windows venv launcher can start a second Python process.
      await new Promise(resolve => execFile("taskkill.exe", ["/PID", String(run.pid), "/T", "/F"],
        {windowsHide: true}, resolve));
    } else run.kill();
    await exited;
  }

  function shutdown(code = 0) {
    if (stopping) return;
    stopping = true;
    process.exitCode = code;
    clearTimeout(timer);
    watcher.close();
    void transition.then(stopChild).catch(error => {
      console.error(error.message);
      process.exitCode = 1;
    });
  }

  function fail(error) {
    console.error(error.message);
    shutdown(1);
  }

  for (const signal of ["SIGINT", "SIGTERM", ...(process.platform === "win32" ? ["SIGBREAK"] : [])]) {
    process.on(signal, () => shutdown());
  }
  start(true);
}

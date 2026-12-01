const { spawn } = require("node:child_process");
const { existsSync } = require("node:fs");
const path = require("node:path");

const python = process.platform === "win32"
  ? path.join(__dirname, ".venv", "Scripts", "python.exe")
  : path.join(__dirname, ".venv", "bin", "python");

if (!existsSync(python)) {
  console.error("找不到项目的 .venv。请先按 docs/operations.md 安装 Python 环境。");
  process.exitCode = 1;
} else {
  const child = spawn(python, ["-m", "project_preview.ui_cli", "--registry-only", "--dev", ...process.argv.slice(2)], {
    cwd: __dirname,
    env: { ...process.env, PYTHONPATH: path.join(__dirname, "src") },
    stdio: "inherit",
  });
  child.on("error", (error) => {
    console.error(error.message);
    process.exitCode = 1;
  });
  child.on("exit", (code) => { process.exitCode = code ?? 1; });
}

import {button, element} from "./graph-view.js";

export function sourceView(call, report) {
  const host = document.querySelector("#source-inspector");
  const form = document.querySelector("#source-form");
  const status = document.querySelector("#source-status");
  const candidates = document.querySelector("#source-candidates");
  const lines = document.querySelector("#source-lines");
  const more = document.querySelector("#source-more");
  let sequence = 0;
  let savedPath = "";
  let nextLine = null;

  async function load(path, symbol, startLine, append = false) {
    const own = ++sequence;
    if (!append) {
      lines.replaceChildren();
      lines.hidden = true;
      candidates.replaceChildren();
      more.hidden = true;
    }
    status.textContent = "读取中…";
    try {
      const args = {path};
      if (symbol) args.symbol = symbol;
      if (startLine) args.start_line = startLine;
      const data = await call("read", args);
      if (!data || own !== sequence) return;
      savedPath = data.path;
      nextLine = data.next_start_line;
      more.hidden = !nextLine;
      candidates.replaceChildren();
      if (data.matches) {
        const marker = data.match_count === undefined ? "扫描未完成" : data.match_count + " 处匹配";
        status.textContent = marker;
        for (const entry of data.matches) {
          candidates.append(button(`第 ${entry.line} 行 · ${entry.excerpt}`,
            () => load(data.path, "", Math.max(1, entry.line - 5)), "codegraph-entry"));
        }
      } else {
        status.textContent = data.matched_line ? "定位到第 " + data.matched_line + " 行" : data.lines.length ? data.path : "已到文件末尾。";
        lines.hidden = !data.lines.length && !append;
        for (const row of data.lines) {
          const line = element("div", "source-line");
          line.append(element("span", "line-number", row.line), element("span", "", row.text + (row.clipped ? " …" : "")));
          lines.append(line);
        }
      }
    } catch (error) {
      if (own !== sequence) return;
      status.textContent = error.message;
      report(error);
    }
  }

  function open(path = "", symbol = "") {
    host.hidden = false;
    form.elements.path.value = path;
    form.elements.symbol.value = symbol;
    if (path) void load(path, symbol);
    else form.elements.path.focus();
  }
  function reset() {
    sequence++;
    host.hidden = true;
    status.textContent = "";
    form.reset();
    savedPath = "";
    nextLine = null;
    lines.replaceChildren();
    candidates.replaceChildren();
    more.hidden = true;
  }
  form.addEventListener("submit", event => {
    event.preventDefault();
    void load(form.elements.path.value, form.elements.symbol.value);
  });
  more.addEventListener("click", () => { if (nextLine) void load(savedPath, "", nextLine, true); });
  document.querySelector("#source-close").addEventListener("click", reset);
  return {open, reset};
}

import {button, element, restoreFocus} from "./workbench-controls.js";

const fileStates = {
  unchanged: "与基线相同", changed: "内容已变化", unreviewed: "没有复核基线",
  missing: "文件缺失", inaccessible: "文件不可访问", unstable: "读取期间变化", not_checked: "本次尚未检查",
};
const problemLabels = {
  unmapped_leaf: "叶概念缺少源码入口", ambiguous_alias_without_note: "多义别名缺少语境",
  source_without_note: "映射缺少阅读理由",
};
const counts = {modules: "模块", concepts: "概念", unreviewed_concepts: "未复核概念", relations: "横向关系", mappings: "源码映射"};

export function graphHealthPanel({host, call, selected, select, committed, showFile, fallbackFocus}) {
  const panel = element("dialog", "codegraph-dialog codegraph-health-dialog");
  const title = element("h2", "", "图健康与复核");
  title.id = "graph-health-title";
  panel.setAttribute("aria-labelledby", title.id);
  const status = element("p", "section-hint");
  status.setAttribute("role", "status");
  const content = element("div");
  const controls = element("div", "codegraph-actions");
  const close = button("关闭", () => reset(), "quiet-button");
  const header = element("div", "codegraph-dialog-header");
  header.append(title, close);
  panel.append(header, controls, status, content);
  host.append(panel);
  let sequence = 0;
  let query = null;
  let origin = null;
  let busy = false;

  function reset(restore = true) {
    sequence++;
    query = null;
    if (panel.open) panel.close();
    if (restore && origin) restoreFocus(origin, ...fallbackFocus());
    origin = null;
  }

  function browseFile(path) {
    if (busy) return;
    const trigger = document.activeElement;
    const scroll = panel.scrollTop;
    const resume = () => {
      if (!origin) return;
      if (!panel.open) panel.show();
      panel.scrollTop = scroll;
      restoreFocus(trigger, close);
    };
    panel.close();
    if (!showFile(path, "", {origin: trigger, resume})) resume();
  }

  function show(titleText) {
    title.textContent = titleText;
    status.textContent = "";
    controls.replaceChildren();
    content.replaceChildren();
    if (!panel.open) panel.show();
    panel.scrollTop = 0;
    restoreFocus(close);
  }

  function renderRow(row) {
    if ("status" in row) {
      const entry = button(row.path, () => browseFile(row.path), "codegraph-entry");
      entry.append(element("small", "", [row.name, fileStates[row.status] || row.status,
        row.reviewed_at ? "复核于 " + row.reviewed_at : "节点未复核"].join(" · ")));
      return entry;
    }
    return element("p", "codegraph-entry", [problemLabels[row.kind], row.name, row.alias, row.path].filter(Boolean).join(" · "));
  }

  async function load(args, offset = 0, revision = null, trigger = null) {
    const own = ++sequence;
    if (!offset) content.replaceChildren();
    query = args;
    status.textContent = "检查中…";
    if (trigger) trigger.disabled = true;
    try {
      const data = await call("health", {...args, offset, ...(revision === null ? {} : {revision})});
      if (own !== sequence || !data) return;
      trigger?.remove();
      if (data.counts) {
        const grid = element("dl", "record-grid");
        for (const [key, value] of Object.entries(data.counts)) {
          grid.append(element("dt", "", counts[key]), element("dd", "", value));
        }
        content.append(grid);
      }
      if (data.check === "attention") {
        for (const row of data.results) {
          const entry = button(row.name, () => void select(row.name), "codegraph-entry");
          const reasons = [];
          if (row.children) reasons.push(row.children + " 个直属子项");
          if (row.depth) reasons.push("第 " + row.depth + " 层");
          entry.append(element("small", "", reasons.join(" · ")));
          content.append(entry);
        }
        status.textContent = data.level === "watch" ? "建议先看以下节点。" : "暂未发现明显的层级压力。";
        return;
      }
      for (const row of data.results || []) content.append(renderRow(row));
      for (const hint of data.neighbors || []) {
        content.append(element("p", "section-hint", [hint.via, hint.name, hint.direction, fileStates[hint.reason]].filter(Boolean).join(" · ")));
      }
      for (const group of data.neighbors_more || []) {
        content.append(element("p", "section-hint", `${group.via} 已显示 ${group.returned}/${group.total} 条直接关系`));
      }
      status.textContent = data.reason === "scan_budget" ? "已达到扫描预算，可从当前位置继续。" :
        data.reason === "output_budget" ? "已达到输出预算，可继续核对。" :
        data.results && !data.results.length ? "当前范围没有结果。" : "图修订 " + data.revision;
      if (data.next_offset != null) {
        const more = button("继续检查", () => load(args, data.next_offset, data.revision, more));
        content.append(more);
      }
    } catch (error) {
      if (own !== sequence) return;
      status.textContent = error.message;
      if (trigger) trigger.disabled = false;
    }
  }

  function open() {
    origin = document.activeElement;
    show("图健康");
    const details = element("details");
    details.append(element("summary", "text-button", "详细检查"));
    const actions = element("div", "codegraph-actions");
    details.append(actions);
    const path = element("input");
    path.placeholder = "项目相对路径";
    path.setAttribute("aria-label", "健康检查路径");
    const neighborLabel = element("label", "codegraph-field", "直接邻居");
    const neighbors = element("input");
    neighbors.type = "checkbox";
    neighborLabel.append(neighbors);
    function changed(scope) {
      const extra = scope === "name" ? {name: selected()?.name} : scope === "path" ? {path: path.value.trim()} : {};
      if (scope === "name" && !extra.name || scope === "path" && !extra.path) {
        status.textContent = scope === "path" ? "请填写项目相对路径。" : "请先选择概念。";
        return;
      }
      void load({check: "changed", ...extra, neighbors: neighbors.checked});
    }
    actions.append(button("图摘要", () => load({check: "summary"})),
      button("质量提示", () => load({check: "quality", ...(selected() ? {name: selected().name} : {})})),
      button("检查项目文件", () => changed("project")),
      button("检查所选节点", () => changed("name")), neighborLabel,
      path, button("按路径检查", () => changed("path")));
    controls.append(button("关注概览", () => load({check: "attention"})), details);
    void load({check: "attention"});
  }

  async function review(card) {
    origin = document.activeElement;
    show("复核 " + card.name);
    const own = ++sequence;
    query = null;
    const changes = [{op: "review", name: card.name}];
    status.textContent = "读取待复核的映射…";
    try {
      const plan = await call("edit", {revision: card.revision, preview: true, changes});
      if (own !== sequence || !plan) return;
      for (const path of plan.preview[0].paths) content.append(button(path, () => browseFile(path), "codegraph-entry"));
      status.textContent = "核对实际源码与节点内容后，记录本次复核。";
      const submit = button("记录本次复核", async () => {
        busy = true;
        submit.disabled = close.disabled = true;
        try {
          const result = await call("edit", {revision: plan.revision, changes});
          if (own !== sequence || !result) return;
          await committed(result, changes);
          if (own === sequence) reset();
        } catch (error) {
          if (own === sequence) status.textContent = error.message;
        } finally {
          busy = false;
          submit.disabled = close.disabled = false;
        }
      }, "quiet-button");
      controls.append(submit);
    } catch (error) {
      if (own === sequence) status.textContent = error.message;
    }
  }
  panel.addEventListener("cancel", event => { event.preventDefault(); if (!busy) reset(); });
  panel.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      if (!busy) reset();
    }
  });
  return {open, review, reset, isOpen: () => panel.open, isBusy: () => busy,
    refresh() { if (panel.open && query) void load(query); }};

}

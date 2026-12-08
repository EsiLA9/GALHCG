import {button, element} from "./workbench-controls.js";
import {graphRenderer, pathScene} from "./graph-renderer.js";

const roles = {
  contract: "契约", implementation: "实现", consumer: "使用方", test: "测试", documentation: "文档",
};
const allRoles = Object.keys(roles);
const keyRoles = ["contract", "implementation"];
export function fileReverse({host, call, ref, saved, live, signal, locate, openFile}) {
  let selected = saved?.roles || (ref.kind === "file" ? allRoles : keyRoles);
  let inventory;
  let revision;
  let offset = null;
  let records = [];
  let requestId = 0;

  const header = element("header", "reverse-header");
  const title = element("h1", "", ref.kind === "file" ? "文件反查" : "文件夹反查");
  const scope = element("p", "reverse-path", ref.path || "项目根");
  const actions = element("div", "reverse-actions");
  const status = element("p", "reverse-status");
  status.setAttribute("role", "status");
  const summary = element("p", "reverse-status");
  const scroll = element("div", "graph-stage reverse-stage");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", "文件与图归属路径");
  const canvas = element("div", "codegraph-canvas");
  const layer = element("div", "codegraph-layer");
  const nodes = element("div", "graph-nodes");
  const edges = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  edges.setAttribute("class", "graph-links");
  edges.setAttribute("aria-hidden", "true");
  layer.append(edges, nodes);
  canvas.append(layer);
  scroll.append(canvas);
  const renderer = graphRenderer(scroll, canvas, nodes, edges);
  signal.addEventListener("abort", renderer.dispose, {once: true});
  let firstFile = null;
  const details = element("div", "reverse-details");
  const key = button("关键", () => filter(keyRoles));
  const all = button("全开", () => filter(allRoles));
  const more = button("更多映射", () => void load(true));
  const retry = button("重新查询", () => {
    revision = undefined;
    void load();
  });
  retry.hidden = more.hidden = true;
  const choices = element("fieldset", "reverse-filters");
  choices.append(element("legend", "", "映射角色"));
  const checkboxes = allRoles.map(role => {
    const control = element("input");
    control.type = "checkbox";
    control.value = role;
    control.addEventListener("change", () => filter(checkboxes.filter(input => input.checked).map(input => input.value)));
    const label = element("label");
    label.append(control, document.createTextNode(roles[role]));
    choices.append(label);
    return control;
  });
  const root = button("查看项目根", () => renderer.reveal("root"));
  const files = button("定位文件", () => renderer.reveal(firstFile, true));
  actions.append(key, all, choices, root, files);
  header.append(title, scope, actions, summary, status, more, retry);
  host.append(header, scroll, details);

  function filter(next) {
    if (selected.length === next.length && next.every(role => selected.includes(role))) return;
    selected = next;
    void load();
  }

  function draw(data, initial) {
    const files = new Map(records.map(row => [row.path, row.file]));
    const placeholder = ref.kind === "file" && !files.size;
    if (placeholder) files.set(data.path, null);
    const openTarget = placeholder ? () => {
      status.textContent = data.total ? "当前角色筛选下无关联节点，可切换到「全开」查看。" :
        "未找到与此文件关联的工程节点。";
    } : openFile;
    firstFile = files.size ? "file:" + files.keys().next().value : null;
    renderer.render(pathScene({projectId: ref.project, revision: data.revision, projectName: data.project,
      paths: records, files, pick: locate, locate, openFile: openTarget, selected: null}));
    if (initial) {
      if (saved) renderer.setViewport(saved.zoom ?? 1, saved.left, saved.top);
      else renderer.reveal(firstFile);
    }
    const heading = element("h2", "", "映射明细");
    const list = element("ul");
    for (const row of records) {
      const entry = element("li");
      const name = row.nodes.at(-1).name;
      entry.append(element("strong", "", name + " · " + row.roles.map(role => roles[role]).join("、")));
      entry.append(element("div", "reverse-path", row.path));
      if (row.symbols.length) entry.append(element("div", "", "符号 " + row.symbols.join("、")));
      if (row.note) entry.append(element("div", "", row.note));
      if (row.file.message) entry.append(element("div", "reverse-path-issue", row.file.message));
      list.append(entry);
    }
    details.replaceChildren(heading, list);
    details.hidden = !records.length;
  }

  async function load(append = false, initial = false) {
    const own = ++requestId;
    for (const checkbox of checkboxes) checkbox.checked = selected.includes(checkbox.value);
    key.setAttribute("aria-pressed", String(selected.length === keyRoles.length && keyRoles.every(role => selected.includes(role))));
    all.setAttribute("aria-pressed", String(selected.length === allRoles.length));
    more.hidden = retry.hidden = true;
    status.textContent = "正在反查文件映射…";
    if (!append) canvas.style.visibility = details.style.visibility = "hidden";
    try {
      const data = await call("file-reverse", {path: ref.path, kind: ref.kind, roles: selected,
        offset: append ? offset : 0, revision});
      if (!live() || own !== requestId || !data) return;
      revision = data.revision;
      inventory = data.inventory || inventory;
      records = append ? records.concat(data.mappings) : data.mappings;
      offset = data.next_offset;
      if (inventory) {
        const {files, mapped, complete, outside_inventory: outside} = inventory;
        summary.textContent = (complete ? "文件覆盖 " : "已扫描范围 ") + mapped + "/" + files +
          (complete && files ? "（" + Math.round(mapped / files * 100) + "%）" : "") +
          (complete ? "" : " · 扫描未完成") + (outside ? " · " + outside + " 个登记路径不在当前文件清单" : "");
      }
      const hidden = data.total - data.matched;
      status.textContent = data.matched ? "已显示 " + records.length + "/" + data.matched + " 条映射" :
        data.total ? "没有符合所选角色的映射" : "暂无图映射";
      if (hidden) status.textContent += " · " + hidden + " 条被角色筛选隐藏";
      canvas.style.visibility = details.style.visibility = "";
      draw(data, initial);
      more.hidden = offset === null;
      if (append && !more.hidden) more.focus({preventScroll: true});
    } catch (error) {
      if (!live() || own !== requestId) return;
      status.textContent = error.message;
      retry.hidden = false;
    }
  }

  return {
    start: async () => {
      await load(false, true);
      if (saved?.count > records.length && live()) {
        while (offset !== null && records.length < saved.count && live()) {
          const before = records.length;
          await load(true);
          if (records.length === before) break;
        }
        if (live()) scroll.scrollTo(saved.left, saved.top);
      }
    },
    capture: () => ({roles: selected, zoom: renderer.zoom, left: scroll.scrollLeft, top: scroll.scrollTop, count: records.length}),
  };
}

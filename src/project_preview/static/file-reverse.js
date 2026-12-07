import {button, element} from "./graph-view.js";

const roles = {
  contract: "契约", implementation: "实现", consumer: "使用方", test: "测试", documentation: "文档",
};
const allRoles = Object.keys(roles);
const keyRoles = ["contract", "implementation"];
const svg = "http://www.w3.org/2000/svg";
const fileName = path => path.split("/").at(-1) || "项目根";

function drawPaths(world, project, mappings, emptyPath) {
  const levels = [[{key: "root", name: project, type: "项目"}]];
  const nodes = new Set(["root"]);
  const fileNodes = new Map();
  const edges = new Map();
  function connect(from, to, mapping = false) {
    edges.set(JSON.stringify([from, to]), {from, to, mapping});
  }
  for (const row of mappings) {
    const fileKey = "file:" + row.path;
    fileNodes.set(fileKey, {key: fileKey, name: fileName(row.path), type: "文件", path: row.path, file: row.file});
    let parent = "root";
    row.nodes.forEach((node, index) => {
      const key = "node:" + node.id;
      if (!nodes.has(key)) {
        (levels[index + 1] ??= []).push({...node, key});
        nodes.add(key);
      }
      connect(parent, key);
      parent = key;
    });
    connect(parent, fileKey, true);
  }
  if (emptyPath && !fileNodes.size) {
    fileNodes.set(emptyPath, {key: emptyPath, name: fileName(emptyPath), type: "文件", path: emptyPath});
  }
  levels.push([...fileNodes.values()]);

  const links = document.createElementNS(svg, "svg");
  links.setAttribute("class", "graph-links");
  links.setAttribute("aria-hidden", "true");
  const cards = new Map();
  const columns = levels.filter(items => items.length).map(items => {
    const column = element("div", "reverse-column");
    for (const item of items) {
      const card = element("article", "reverse-card");
      card.dataset.kind = item.type;
      const heading = element("div", "graph-card-head");
      heading.append(element("strong", "", item.name), element("small", "graph-card-type", item.type));
      card.append(heading);
      if (item.path) card.append(element("small", "reverse-path", item.path));
      if (item.file?.message) card.append(element("small", "reverse-path-issue", item.file.message));
      column.append(card);
      cards.set(item.key, card);
    }
    return column;
  });
  world.replaceChildren(links, ...columns);

  function lines() {
    const paths = [];
    for (const {from, to, mapping} of edges.values()) {
      const a = cards.get(from);
      const b = cards.get(to);
      const x1 = a.offsetLeft + a.offsetWidth;
      const y1 = a.offsetTop + a.offsetHeight / 2;
      const x2 = b.offsetLeft;
      const y2 = b.offsetTop + b.offsetHeight / 2;
      const turn = (x1 + x2) / 2;
      const edge = document.createElementNS(svg, "path");
      edge.setAttribute("d", `M${x1} ${y1} C${turn} ${y1} ${turn} ${y2} ${x2} ${y2}`);
      edge.setAttribute("class", mapping ? "mapping-edge" : "contains-edge");
      paths.push(edge);
    }
    links.replaceChildren(...paths);
  }
  lines();
  document.fonts?.ready.then(() => { if (links.isConnected) lines(); });
}

export function fileReverse({host, call, ref, saved, live}) {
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
  const scroll = element("div", "reverse-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", "文件与图归属路径");
  const world = element("div", "reverse-world");
  scroll.append(world);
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
  const root = button("查看项目根", () => { scroll.scrollLeft = 0; });
  const files = button("定位文件", () => { scroll.scrollLeft = scroll.scrollWidth; });
  actions.append(key, all, choices, root, files);
  header.append(title, scope, actions, summary, status, more, retry);
  host.append(header, scroll, details);

  function filter(next) {
    if (selected.length === next.length && next.every(role => selected.includes(role))) return;
    selected = next;
    void load();
  }

  function draw(data, initial) {
    const left = scroll.scrollLeft;
    const top = scroll.scrollTop;
    drawPaths(world, data.project, records, ref.kind === "file" ? data.path : "");
    scroll.scrollLeft = initial ? saved?.left ?? scroll.scrollWidth : left;
    scroll.scrollTop = initial ? saved?.top ?? 0 : top;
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
    if (!append) world.style.visibility = details.style.visibility = "hidden";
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
      world.style.visibility = details.style.visibility = "";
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
    capture: () => ({roles: selected, left: scroll.scrollLeft, top: scroll.scrollTop, count: records.length}),
  };
}

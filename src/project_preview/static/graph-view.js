export function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

export function button(text, action, className = "text-button") {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

const svg = "http://www.w3.org/2000/svg";
const edgeNames = {parent: "父节点", children: "子节点", used_by: "被依赖", depends_on: "依赖", related_to: "相关", files: "源码"};

export function graphView({call, select, showFile, report, revision}) {
  const roots = document.querySelector("#tree-roots");
  const stage = document.querySelector("#graph-stage");
  const canvas = document.querySelector("#graph-canvas");
  const cards = document.querySelector("#graph-nodes");
  const edges = document.querySelector("#graph-edges");
  const status = document.querySelector("#graph-completeness");
  const title = document.querySelector("#selected-title");
  const summary = document.querySelector("#selected-summary");
  const treeRows = new Map();
  const graphCards = new Map();
  let current = null;
  let selected = null;
  let loading = false;

  function mark(name) {
    selected = name;
    for (const [rowName, row] of treeRows) {
      row.classList.toggle("selected", name === rowName);
      row.querySelector(".tree-select").setAttribute("aria-current", name === rowName ? "true" : "false");
    }
    for (const card of graphCards.values()) {
      card.classList.toggle("selected", card.dataset.name === name);
    }
  }

  function appendTree(list, entries) {
    for (const entry of entries) {
      if (treeRows.has(entry.name)) {
        const known = treeRows.get(entry.name).parentElement;
        if (!known.isConnected) list.append(known);
        continue;
      }
      const item = element("li");
      const row = element("div", "tree-row");
      const children = element("ul", "tree-list");
      const toggle = button("▸", async () => {
        if (toggle.getAttribute("aria-expanded") === "true") {
          toggle.setAttribute("aria-expanded", "false");
          toggle.textContent = "▸";
          children.hidden = true;
          return;
        }
        toggle.setAttribute("aria-expanded", "true");
        toggle.textContent = "▾";
        children.hidden = false;
        if (!children.dataset.loaded) await loadChildren(0);
      }, "tree-toggle");
      toggle.setAttribute("aria-label", "展开或收起 " + entry.name);
      toggle.setAttribute("aria-expanded", "false");
      toggle.classList.toggle("empty", !entry.has_children);
      const choose = button("", () => select(entry.name), "tree-select");
      choose.append(element("span", "tree-name", entry.name));
      choose.title = entry.summary;
      row.append(toggle, choose);
      row.treeEntry = entry;
      treeRows.set(entry.name, row);
      item.append(row, children);
      children.hidden = true;
      list.append(item);

      async function loadChildren(offset, more) {
        if (more) more.disabled = true;
        else toggle.disabled = true;
        try {
          const result = await call("inspect", {name: entry.name, view: "children", offset, revision: revision()});
          if (!result) return;
          more?.parentElement.remove();
          appendTree(children, result.children);
          children.dataset.loaded = "true";
          if (!result.children.length && offset === 0) toggle.classList.add("empty");
          if (result.next_offset !== null) {
            addMore(children, "更多子节点", control => loadChildren(result.next_offset, control));
          }
        } catch (error) {
          report(error);
          if (more) more.disabled = false;
        } finally {
          toggle.disabled = false;
        }
      }
    }
    mark(selected);
  }

  function addMore(list, text, next) {
    const item = element("li");
    const control = button(text, () => next(control), "text-button tree-load-more");
    item.append(control);
    list.append(item);
  }

  function setRoots(project, loadMore, offset = 0, oldControl = null) {
    oldControl?.parentElement.remove();
    appendTree(roots, project.modules.map(row => ({...row, has_children: true})));
    if (project.next_offset !== null) {
      addMore(roots, "更多顶层模块", control => loadMore(project.next_offset, control));
    }
    if (!project.modules.length && offset === 0) roots.append(element("li", "tree-message", "当前项目还没有节点。"));
    if (!current) {
      title.textContent = project.name;
      summary.textContent = project.summary;
    }
  }

  function graphCard(key, data, x, y, role) {
    let node = graphCards.get(key);
    if (!node) {
      node = button("", () => data.path ? showFile(data.path) : select(data.name), "graph-card");
      node.dataset.name = data.name || "";
      node.append(element("span", "graph-card-type"), element("strong", "graph-card-name"), element("span", "graph-card-sub"));
      graphCards.set(key, node);
      cards.append(node);
    }
    node.classList.toggle("file-node", Boolean(data.path));
    node.children[0].textContent = role || data.type;
    node.children[1].textContent = data.name || data.path;
    node.children[2].textContent = data.note || data.summary || "";
    node.title = [data.summary, data.note].filter(Boolean).join("\n");
    node.style.left = x + "px";
    node.style.top = y + "px";
  }

  function draw() {
    if (!current) return;
    const desired = new Set();
    const left = ["parent", "used_by"];
    const right = ["children", "depends_on", "related_to", "files"];
    const centerX = 300, centerY = 105;
    const edgeNodes = [];
    const show = (key, data, x, y, role) => {
      desired.add(key);
      graphCard(key, data, x, y, role);
    };
    show("center:" + current.name, current, centerX, centerY, "调查中心");
    let height = centerY + 145;
    for (const [groups, x] of [[left, 24], [right, 576]]) {
      let y = 24;
      for (const group of groups) {
        for (const data of current[group] || []) {
          show(group + ":" + (data.name || data.path), data, x, y, edgeNames[group]);
          const line = document.createElementNS(svg, "path");
          const incoming = group === "used_by" || group === "parent";
          const fromX = incoming ? x + 220 : centerX + 220;
          const toX = incoming ? centerX : x;
          const fromY = (incoming ? y : centerY) + 48;
          const toY = (incoming ? centerY : y) + 48;
          const middle = (fromX + toX) / 2;
          line.setAttribute("d", `M${fromX} ${fromY} C${middle} ${fromY} ${middle} ${toY} ${toX} ${toY}`);
          line.setAttribute("class", group === "files" ? "mapping-edge" : group === "related_to" ? "related-edge" :
            group === "used_by" || group === "depends_on" ? "dependency-edge" : "contains-edge");
          if (group === "depends_on" || group === "used_by") line.setAttribute("marker-end", "url(#codegraph-arrow)");
          edgeNodes.push(line);
          y += 116;
        }
      }
      height = Math.max(height, y);
    }
    edges.replaceChildren(...edgeNodes);
    for (const [key, card] of graphCards) {
      if (!desired.has(key)) {
        card.remove();
        graphCards.delete(key);
      }
    }
    canvas.style.width = "822px";
    canvas.style.height = (height + 24) + "px";
    mark(selected);
  }

  function center(card, recenter = true) {
    current = {...card, parent: card.parent ? [{name: card.parent}] : [], offsets: {}};
    for (const group of ["children", "used_by", "depends_on", "related_to", "files"]) {
      if (card[group]) current[group] = [...card[group]];
    }
    title.textContent = card.name;
    summary.textContent = card.summary;
    draw();
    updateMore();
    if (recenter) stage.scrollLeft = Math.max(0, 410 - stage.clientWidth / 2);
  }

  function listFor(parent) {
    if (parent === null) return roots;
    const row = treeRows.get(parent);
    if (!row) return null;
    row.querySelector(".tree-toggle").classList.remove("empty");
    const list = row.nextElementSibling;
    return list.dataset.loaded ? list : null;
  }

  function applyTree(changes) {
    for (const change of changes) {
      const row = treeRows.get(change.name);
      if (change.op === "rename" && row) {
        treeRows.delete(change.name);
        treeRows.set(change.new_name, row);
        row.treeEntry.name = change.new_name;
        row.querySelector(".tree-name").textContent = change.new_name;
        row.querySelector(".tree-toggle").setAttribute("aria-label", "展开或收起 " + change.new_name);
      } else if (change.op === "move" && row) {
        const item = row.parentElement;
        const target = listFor(change.parent);
        item.remove();
        if (target) target.append(item);
      } else if (change.op === "create") {
        const target = listFor(change.parent || null);
        if (target) {
          target.querySelector(".tree-message")?.remove();
          appendTree(target, [{name: change.name, summary: change.summary, has_children: false}]);
        }
      } else if (change.op === "delete" && row) {
        const item = row.parentElement;
        for (const child of item.querySelectorAll(".tree-row")) treeRows.delete(child.treeEntry.name);
        item.remove();
      } else if (change.op === "update" && row && "summary" in change) {
        row.treeEntry.summary = change.summary;
        row.querySelector(".tree-select").title = change.summary;
      }
    }
    mark(selected);
  }

  function updateMore() {
    status.replaceChildren();
    if (!current) return;
    const shown = current;
    const options = [
      ["children", "更多子节点", ["children"]],
      ["relations", "更多关系", ["depends_on", "used_by", "related_to"]],
      ["files", "更多源码", ["files"]],
    ];
    for (const [view, label, groups] of options) {
      if (shown.offsets[view] === null || !(view in shown.offsets) && !groups.some(group => shown.more[group])) continue;
      status.append(button(label, async () => {
        if (loading) return;
        loading = true;
        try {
          const data = await call("inspect", {name: shown.name, view, offset: shown.offsets[view] || 0, revision: shown.revision});
          if (!data || shown !== current) return;
          for (const row of data[view]) {
            const group = view === "relations" ? ({outgoing: "depends_on", incoming: "used_by", undirected: "related_to"})[row.direction] : view;
            const key = row.name || row.path;
            if (!shown[group].some(existing => (existing.name || existing.path) === key)) shown[group].push(row);
          }
          shown.offsets[view] = data.next_offset;
          draw();
          updateMore();
        } catch (error) {
          report(error);
        } finally {
          loading = false;
        }
      }));
    }
  }

  let pan = null;
  stage.addEventListener("pointerdown", event => {
    if (event.target.closest("button") || ![0, 1].includes(event.button)) return;
    pan = [event.clientX, event.clientY, stage.scrollLeft, stage.scrollTop];
    stage.classList.add("is-panning");
    stage.setPointerCapture(event.pointerId);
  });
  stage.addEventListener("pointermove", event => {
    if (pan) stage.scrollTo(pan[2] + pan[0] - event.clientX, pan[3] + pan[1] - event.clientY);
  });
  for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
    stage.addEventListener(event, () => {
      pan = null;
      stage.classList.remove("is-panning");
    });
  }
  return {
    mark, center, setRoots, applyTree,
    hasVisible(name) { return [...graphCards.values()].some(card => card.dataset.name === name); },
    clearCenter() {
      current = null;
      title.textContent = "项目结构";
      summary.textContent = "";
      cards.replaceChildren();
      edges.replaceChildren();
      status.replaceChildren();
      graphCards.clear();
    },
    reset() {
      current = null;
      selected = null;
      roots.replaceChildren();
      cards.replaceChildren();
      edges.replaceChildren();
      status.replaceChildren();
      summary.textContent = "";
      title.textContent = "项目结构";
      treeRows.clear();
      graphCards.clear();
      stage.scrollTo(0, 0);
    },
  };
}

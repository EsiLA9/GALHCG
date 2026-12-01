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

export function graphView({call, select, showFile, report, revision, useRevision}) {
  const roots = document.querySelector("#tree-roots");
  const stage = document.querySelector("#graph-stage");
  const canvas = document.querySelector("#graph-canvas");
  const cards = document.querySelector("#graph-nodes");
  const edges = document.querySelector("#graph-edges");
  const status = document.querySelector("#graph-completeness");
  const title = document.querySelector("#selected-title");
  const summary = document.querySelector("#selected-summary");
  const returnButton = document.querySelector("#show-structure");
  const treeRows = new Map();
  const graphCards = new Map();
  let current = null;
  let selected = null;
  let loading = false;
  let structureScroll = [0, 0];
  const structure = structureGraph({stage, canvas, cards, edges, call, select, showFile, revision, useRevision,
    visible: () => !current, selected: () => selected});

  function mark(name) {
    selected = name;
    for (const [rowName, row] of treeRows) {
      row.classList.toggle("selected", name === rowName);
      row.querySelector(".tree-select").setAttribute("aria-current", name === rowName ? "true" : "false");
    }
    for (const card of graphCards.values()) {
      card.classList.toggle("selected", card.dataset.name === name);
    }
    structure.mark(name);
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
      summary.textContent = "";
    }
    structure.setRoots(project, offset);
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
    if (!current) {
      structureScroll = [stage.scrollLeft, stage.scrollTop];
      structure.clearPaint();
    }
    current = {...card, parent: card.parent ? [{name: card.parent}] : [], offsets: {}};
    for (const group of ["children", "used_by", "depends_on", "related_to", "files"]) {
      if (card[group]) current[group] = [...card[group]];
    }
    title.textContent = card.name;
    summary.textContent = card.summary;
    returnButton.hidden = false;
    draw();
    updateMore();
    if (recenter) stage.scrollLeft = Math.max(0, 410 - stage.clientWidth / 2);
  }

  function clearCenter() {
    current = null;
    graphCards.clear();
    cards.replaceChildren();
    edges.replaceChildren();
    status.replaceChildren();
    returnButton.hidden = true;
    title.textContent = structure.title() || "项目结构";
    summary.textContent = "";
    structure.draw();
    stage.scrollTo(...structureScroll);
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
    mark, center, setRoots, applyTree, clearCenter,
    refreshStructure: structure.refresh,
    hasVisible(name) { return [...graphCards.values()].some(card => card.dataset.name === name); },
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
      structure.reset();
      structureScroll = [0, 0];
      returnButton.hidden = true;
      stage.scrollTo(0, 0);
    },
  };
}

function structureGraph({stage, canvas, cards, edges, call, select, showFile, revision, useRevision, visible, selected}) {
  const branches = new Map();
  const painted = new Map();
  let root = null;

  function branchFor(name) {
    if (!branches.has(name)) branches.set(name, {
      open: false, revision: null, children: [], files: [], next: {}, error: null,
    });
    return branches.get(name);
  }

  function publishRoots(data, offset = 0) {
    if (!root) root = {open: true, modules: [], next: null, error: null};
    root.data = data;
    if (offset === 0) root.modules = data.modules;
    else if (offset === root.modules.length) root.modules.push(...data.modules);
    if (root.modules.length === offset + data.modules.length) root.next = data.next_offset;
    root.error = null;
    draw("root");
  }

  function makeCard(item) {
    const card = element("article", "graph-card structure-card");
    const toggle = button("", () => item.root ? toggleRoot() : void toggleNode(card.item), "structure-toggle text-button");
    const content = item.root ? element("div", "structure-root-label") : button("", async () => {
      const entry = card.item;
      if (entry.data.path) return showFile(entry.data.path);
      const result = await select(entry.data.name);
      if (result && !entry.branch.open && branches.get(entry.data.name) === entry.branch) await toggleNode(entry);
    }, "structure-choice");
    content.append(element("span", "graph-card-type"), element("strong", "graph-card-name"), element("span", "graph-card-sub"));
    const controls = element("div", "structure-controls");
    const retry = button("重试", () => void retryBranch(card.item));
    const children = button("更多子项", () => void loadBranch(card.item, "children"));
    const files = button("更多源码", () => void loadBranch(card.item, "files"));
    const more = button("更多顶层模块", () => void nextRoot());
    const feedback = element("span", "structure-feedback");
    feedback.setAttribute("role", "status");
    controls.append(retry, children, files, more, feedback);
    card.append(toggle, content, controls);
    card.parts = {toggle, content, controls, retry, children, files, more, feedback};
    cards.append(card);
    return card;
  }

  function paint(item) {
    let card = painted.get(item.key);
    if (!card) {
      card = makeCard(item);
      painted.set(item.key, card);
    }
    card.item = item;
    const {toggle, content, controls, retry, children, files, more, feedback} = card.parts;
    const focused = document.activeElement;
    const {data, branch} = item;
    card.dataset.name = data.name || "";
    if (data.path) card.dataset.path = data.path;
    card.classList.toggle("file-node", Boolean(data.path));
    card.classList.toggle("selected", Boolean(!item.root && data.name && data.name === selected()));
    content.children[0].textContent = item.root ? "项目" : data.path ? data.roles.join(" · ") : data.type;
    content.children[1].textContent = data.name || data.path;
    content.children[2].textContent = data.summary || data.note || "";
    toggle.hidden = !branch;
    content.classList.toggle("structure-leaf", !branch);
    if (branch) {
      toggle.textContent = branch.open ? "▾" : "▸";
      toggle.setAttribute("aria-expanded", String(branch.open));
      toggle.setAttribute("aria-label", "展开或收起 " + data.name);
    }
    retry.hidden = !branch?.open || !branch.error;
    children.hidden = item.root || !branch?.open || branch.next.children == null;
    files.hidden = item.root || !branch?.open || branch.next.files == null;
    more.hidden = !item.root || !branch.open || branch.next === null;
    for (const control of [retry, children, files, more]) control.disabled = Boolean(branch?.job);
    const empty = item.root ? !root.modules.length && root.next === null
      : branch?.revision != null && !branch.children.length && !branch.files.length;
    feedback.textContent = branch?.open ? branch.error?.message || (branch.job ? "加载中…" :
      empty ? item.root ? "暂无模块" : "暂无子项" : "") : "";
    controls.hidden = [retry, children, files, more].every(control => control.hidden) && !feedback.textContent;
    if ([retry, children, files, more].includes(focused) && focused.hidden) toggle.focus({preventScroll: true});
    item.card = card;
    item.width = card.offsetWidth;
    item.height = card.offsetHeight;
  }

  function nodeItem(data, seen, owner = null) {
    if (data.path) return {data, key: JSON.stringify([owner, data.path]), children: []};
    if (seen.has(data.name)) return null;
    seen.add(data.name);
    const branch = branchFor(data.name);
    return {data, branch, key: "node:" + data.name, children: branch.open
      ? [...branch.children.map(child => nodeItem(child, seen)).filter(Boolean),
         ...branch.files.map(file => nodeItem(file, seen, data.name))] : []};
  }

  function draw(anchor) {
    if (!root || !visible()) return;
    const anchored = painted.get(anchor);
    const previous = anchored ? [anchored.offsetLeft, anchored.offsetTop, stage.scrollLeft, stage.scrollTop] : null;
    const seen = new Set();
    const tree = {data: root.data, branch: root, root: true, key: "root",
      children: root.open ? root.modules.map(entry => nodeItem({...entry, type: "Module"}, seen)).filter(Boolean) : []};
    const widths = [];
    const wanted = new Set();
    function measure(item, depth) {
      wanted.add(item.key);
      paint(item);
      widths[depth] = Math.max(widths[depth] || 0, item.width);
      item.children.forEach(child => measure(child, depth + 1));
    }
    measure(tree, 0);
    for (const [key, card] of painted) {
      if (!wanted.has(key)) {
        card.remove();
        painted.delete(key);
      }
    }
    const columns = [24];
    widths.forEach((width, depth) => { columns[depth + 1] = columns[depth] + width + 44; });
    const paths = [];
    function line(d, mapping) {
      const edge = document.createElementNS(svg, "path");
      edge.setAttribute("d", d);
      edge.setAttribute("class", mapping ? "mapping-edge" : "contains-edge");
      paths.push(edge);
    }
    function place(item, depth, top) {
      item.y = top + item.height / 2;
      item.card.style.left = columns[depth] + "px";
      item.card.style.top = top + "px";
      let bottom = top + item.height + 16;
      for (const child of item.children) bottom = place(child, depth + 1, bottom);
      if (item.children.length) {
        const x = columns[depth + 1] - 22;
        line(`M${columns[depth] + item.width} ${item.y} H${x} V${item.children.at(-1).y}`,
             item.children.every(child => child.data.path));
        for (const child of item.children) {
          line(`M${x} ${child.y} H${columns[depth + 1]}`, Boolean(child.data.path));
        }
      }
      return bottom;
    }
    const bottom = place(tree, 0, 20);
    edges.replaceChildren(...paths);
    canvas.style.width = (columns.at(-1) - 20) + "px";
    canvas.style.height = (bottom + 16) + "px";
    if (previous && anchored.isConnected) {
      stage.scrollTo(previous[2] + anchored.offsetLeft - previous[0], previous[3] + anchored.offsetTop - previous[1]);
    }
  }

  function toggleRoot() {
    if (!root) return;
    root.open = !root.open;
    draw("root");
  }

  async function toggleNode(item) {
    const {data, branch} = item;
    branch.open = !branch.open;
    if (branch.open && branch.revision !== revision() && branch.job !== revision()) await loadBranch(item);
    else draw(item.key);
  }

  async function collect(route, params, field, count) {
    const rows = [];
    let page = await call(route, params);
    if (!page) return null;
    rows.push(...page[field]);
    while (page.next_offset !== null && rows.length < count) {
      page = await call(route, {...params, revision: page.revision, offset: page.next_offset});
      if (!page) return null;
      rows.push(...page[field]);
    }
    return {...page, [field]: rows};
  }

  async function loadBranch(item, more = null) {
    const {data, branch, key} = item;
    const at = revision();
    if (branch.job === at) return;
    branch.job = at;
    branch.error = null;
    branch.errorView = null;
    draw(key);
    const live = () => branches.get(data.name) === branch && branch.job === at && revision() === at;
    try {
      const views = more ? [more] : data.type === "Concept" ? ["children", "files"] : ["children"];
      const pages = await Promise.all(views.map(view => collect("inspect", {
        name: data.name, view, revision: at, offset: more ? branch.next[view] : 0,
      }, view, more ? 0 : branch[view].length)));
      if (!live() || pages.some(page => !page)) return;
      views.forEach((view, index) => {
        const page = pages[index];
        branch[view] = more ? [...branch[view], ...page[view]] : page[view];
        branch.next[view] = page.next_offset;
      });
      branch.revision = at;
    } catch (error) {
      if (live()) {
        branch.error = error;
        branch.errorView = more;
      }
    } finally {
      if (live()) {
        delete branch.job;
        draw(key);
      }
    }
  }

  async function nextRoot() {
    const owner = root;
    if (!owner || owner.job || owner.next === null) return;
    const offset = owner.next;
    owner.job = true;
    draw("root");
    try {
      const data = await call("project", {offset, revision: revision()});
      if (data && root === owner && data.revision === revision()) publishRoots(data, offset);
    } catch (error) {
      if (root === owner) owner.error = error;
    } finally {
      if (root === owner) {
        delete owner.job;
        draw("root");
      }
    }
  }

  async function retryBranch(item) {
    if (item.branch.error?.code === "revision_conflict" || item.root && root.next === null) await refresh();
    else if (item.root) await nextRoot();
    else await loadBranch(item, item.branch.errorView);
  }

  async function refresh(changes = []) {
    const owner = root;
    if (!owner) return;
    for (const change of changes) {
      const branch = branches.get(change.name);
      if (branch && change.op === "rename") {
        delete branch.job;
        branches.delete(change.name);
        branches.set(change.new_name, branch);
      } else if (change.op === "delete") {
        branches.delete(change.name);
      }
      if (change.op === "move" || change.op === "delete") {
        for (const cached of branches.values()) {
          cached.children = cached.children.filter(entry => entry.name !== change.name);
        }
      }
    }
    try {
      const data = await collect("project", {}, "modules", owner.modules.length);
      if (!data || root !== owner || data.revision < revision()) return;
      useRevision(data);
      publishRoots(data);
      const activeItems = [];
      const seen = new Set();
      function gather(entry) {
        const branch = branches.get(entry.name);
        if (!branch?.open || seen.has(entry.name)) return;
        seen.add(entry.name);
        activeItems.push({data: entry, branch, key: "node:" + entry.name});
        branch.children.forEach(gather);
      }
      data.modules.forEach(entry => gather({...entry, type: "Module"}));
      await Promise.all(activeItems.map(item => loadBranch(item)));
    } catch (error) {
      if (root === owner) {
        owner.error = error;
        draw("root");
      }
    }
  }

  document.fonts?.addEventListener("loadingdone", () => draw("node:" + selected()));
  function clearPaint() {
    for (const card of painted.values()) card.remove();
    painted.clear();
    edges.replaceChildren();
  }
  return {
    setRoots: publishRoots, draw, clearPaint, refresh,
    title: () => root?.data.name,
    mark(name) {
      for (const card of painted.values()) {
        card.classList.toggle("selected", Boolean(!card.item.root && name && card.dataset.name === name));
      }
    },
    reset() { root = null; branches.clear(); painted.clear(); },
  };
}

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

export function restoreFocus(...targets) {
  for (const target of targets) {
    if (!target?.isConnected || target.disabled || !target.getClientRects().length) continue;
    target.focus({preventScroll: true});
    if (document.activeElement === target) return;
  }
}

function cardText(host) {
  const heading = element("span", "graph-card-head");
  const title = element("strong", "graph-card-name");
  const type = element("span", "graph-card-type");
  const summary = element("span", "graph-card-sub");
  heading.append(title, type);
  host.append(heading, summary);
  return {title, type, summary};
}

export function createGraphCard() {
  let item;
  const card = element("article", "graph-card graph-element-card");
  const choice = button("", () => item.actions.open(), "graph-card-choice");
  const text = cardText(choice);
  const controls = element("div", "graph-card-controls");
  const feedback = element("span", "graph-card-feedback");
  feedback.setAttribute("role", "status");
  controls.append(feedback);
  card.append(choice, controls);
  const buttons = new Map();

  choice.addEventListener("keydown", event => {
    if (event.key !== "ArrowLeft" || !item.state.expanded || !item.actions.collapse) return;
    event.preventDefault();
    item.actions.collapse();
  });

  function select(selected) {
    card.classList.toggle("selected", selected);
    if (selected) choice.setAttribute("aria-current", "true");
    else choice.removeAttribute("aria-current");
  }

  return {
    card, controls, select,
    update(entry) {
      item = entry;
      const {key, resource, content, presentation, state, actions} = entry;
      card.dataset.position = key;
      card.dataset.name = resource.name || "";
      card.dataset.kind = resource.kind;
      if (resource.path) card.dataset.path = resource.path;
      else delete card.dataset.path;
      card.dataset.density = presentation.density;
      card.style.setProperty("--card-max-width", presentation.maxWidth == null ? "" : `${presentation.maxWidth}px`);
      card.style.setProperty("--card-summary-lines", presentation.summaryLines ?? "");
      card.classList.toggle("file-node", resource.kind === "File");
      card.classList.toggle("graph-card-match", Boolean(state.matched));
      card.classList.toggle("graph-card-focus", Boolean(state.focused));
      select(Boolean(state.selected));

      text.title.textContent = content.title;
      text.type.textContent = content.type;
      text.summary.textContent = [content.summary, content.detail].filter(Boolean).join("\n");
      text.summary.hidden = presentation.density === "compact" || !text.summary.textContent;
      if (state.expanded == null) choice.removeAttribute("aria-expanded");
      else choice.setAttribute("aria-expanded", String(state.expanded));

      const previous = document.activeElement;
      const focused = controls.contains(previous);
      const current = new Set();
      for (const action of actions.controls || []) {
        current.add(action.key);
        let control = buttons.get(action.key);
        if (!control) {
          control = button("", () => control.run());
          buttons.set(action.key, control);
          controls.insertBefore(control, feedback);
        }
        control.run = action.run;
        control.textContent = action.label;
        control.hidden = !action.visible;
        control.disabled = Boolean(action.disabled);
      }
      for (const [key, control] of buttons) {
        if (current.has(key)) continue;
        control.remove();
        buttons.delete(key);
      }
      feedback.textContent = state.feedback || "";
      controls.hidden = !feedback.textContent && [...buttons.values()].every(control => control.hidden);
      if (focused && (!previous.isConnected || previous.hidden || controls.hidden)) restoreFocus(choice);
    },
  };
}

const svg = "http://www.w3.org/2000/svg";
export function workbenchIcon(path) {
  const art = document.createElementNS(svg, "svg");
  art.setAttribute("class", "workbench-icon");
  art.setAttribute("viewBox", "0 0 24 24");
  art.setAttribute("aria-hidden", "true");
  const line = document.createElementNS(svg, "path");
  line.setAttribute("d", path);
  art.append(line);
  return art;
}

export const directoryIcons = {
  folder: "M3 6h6l2 2h10v12H3z",
  file: "M5 3h9l5 5v13H5zM14 3v6h5",
};
const gear = "M9 3h6l.6 2.5 2 .9 2.3-.8 2.1 3.7-1.8 1.7v2l1.8 1.7-2.1 3.7-2.3-.8-2 .9L15 21H9l-.6-2.5-2-.9-2.3.8L2 14.7l1.8-1.7v-2L2 9.3l2.1-3.7 2.3.8 2-.9zM15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0z";

export function folderAction(label, activate) {
  const action = button("", activate, "file-folder-action");
  action.setAttribute("aria-label", label);
  action.title = label;
  action.append(workbenchIcon(gear));
  return action;
}

export function directoryRow({name, icon, activate, expand, expandable = Boolean(expand), depth = 0, hint = name,
  status, action}) {
  const row = element("div", "tree-row");
  row.style.setProperty("--tree-depth", depth);
  const toggle = button("", expand || (() => {}), "tree-toggle");
  toggle.append(workbenchIcon("M9 5l7 7-7 7"));
  toggle.classList.toggle("empty", !expandable);
  toggle.disabled = !expand;
  if (expand) {
    toggle.setAttribute("aria-label", "展开或收起 " + name);
    toggle.setAttribute("aria-expanded", "false");
  }
  const choose = button("", activate, "tree-select");
  const label = element("span", "tree-name", name);
  label.title = name;
  choose.title = hint;
  choose.append(workbenchIcon(icon), label);
  row.append(toggle, choose);
  if (status) {
    const state = element("span", "tree-state", status);
    state.title = status;
    choose.setAttribute("aria-description", status);
    row.append(state);
  }
  if (action) row.append(action);
  return {row, choose, toggle};
}

export function markDirectoryRow(row, current) {
  row.classList.toggle("selected", current);
  row.querySelector(".tree-select").setAttribute("aria-current", String(current));
}

const treeIcons = {
  Module: "M3 6h6l2 2h10v11H3z",
  Concept: "M6 4h12v16H6zM9 8h6m-6 4h6m-6 4h4",
};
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
  let loading = null;
  let zoom = 1;

  function retainViewport(left = stage.scrollLeft, top = stage.scrollTop) {
    canvas.style.setProperty("--viewport-left", left + "px");
    canvas.style.setProperty("--viewport-top", top + "px");
  }
  stage.addEventListener("scroll", () => retainViewport(), {passive: true});

  function setViewport(scale, left, top) {
    retainViewport(left, top);
    zoom = scale;
    canvas.style.setProperty("--graph-zoom", zoom);
    stage.scrollTo(left, top);
  }

  const structure = structureGraph({canvas, cards, edges, call, select, showFile, revision, useRevision, retainViewport,
    visible: () => !current, selected: () => selected});

  function mark(name) {
    selected = name;
    for (const [rowName, row] of treeRows) {
      markDirectoryRow(row, name === rowName);
    }
    for (const card of graphCards.values()) {
      card.classList.toggle("selected", card.dataset.name === name);
    }
    structure.mark(name);
  }

  function updateTreeDepth(item, depth) {
    item.firstElementChild.style.setProperty("--tree-depth", depth);
    for (const child of item.lastElementChild.children) {
      if (child.firstElementChild?.classList.contains("tree-row")) updateTreeDepth(child, depth + 1);
    }
  }

  function putTreeRow(list, item) {
    list.append(item);
    const parent = list.previousElementSibling;
    updateTreeDepth(item, parent ? Number(parent.style.getPropertyValue("--tree-depth")) + 1 : 0);
  }

  const treeCount = list => list.querySelectorAll(":scope > li > .tree-row").length;

  async function restorePages(list, target, live) {
    while (live() && treeCount(list) < target) {
      const more = list.lastElementChild?.querySelector(".tree-load-more");
      if (!more || !await more.resumePage()) break;
    }
  }

  function appendTree(list, entries) {
    for (const entry of entries) {
      if (treeRows.has(entry.name)) {
        const known = treeRows.get(entry.name).parentElement;
        if (!known.isConnected) putTreeRow(list, known);
        continue;
      }
      const item = element("li");
      const children = element("ul", "tree-list");
      const {row, toggle, choose} = directoryRow({
        name: entry.name, icon: treeIcons[entry.type] || treeIcons.Concept, hint: entry.summary,
        activate: () => select(entry.name), expandable: entry.has_children,
        async expand() {
          if (toggle.getAttribute("aria-expanded") === "true") {
            toggle.setAttribute("aria-expanded", "false");
            children.hidden = true;
          } else await openBranch();
        },
      });
      row.dataset.type = entry.type || "Concept";
      row.treeEntry = entry;
      row.restoreBranch = async (count, live) => {
        await openBranch();
        if (live()) await restorePages(children, count, live);
      };
      treeRows.set(entry.name, row);
      item.append(row, children);
      children.hidden = true;
      putTreeRow(list, item);

      async function openBranch() {
        if (toggle.classList.contains("empty")) return;
        toggle.setAttribute("aria-expanded", "true");
        children.hidden = false;
        if (!children.dataset.loaded) await loadChildren(0);
      }

      async function loadChildren(offset, more) {
        if (more) more.disabled = true;
        else toggle.disabled = true;
        try {
          const result = await call("inspect", {name: entry.name, view: "children", offset, revision: revision()});
          if (!result) return;
          more?.parentElement.remove();
          appendTree(children, result.children);
          children.dataset.loaded = "true";
          if (!result.children.length && offset === 0) {
            if (document.activeElement === toggle) restoreFocus(choose);
            toggle.classList.add("empty");
          }
          if (result.next_offset !== null) {
            addMore(children, "更多子节点", control => loadChildren(result.next_offset, control));
          }
          return true;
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
    const control = button(text, () => control.resumePage(), "text-button tree-load-more");
    control.resumePage = () => next(control);
    item.append(control);
    list.append(item);
  }

  function setRoots(project, loadMore, offset = 0, oldControl = null) {
    oldControl?.parentElement.remove();
    appendTree(roots, project.modules.map(row => ({...row, type: "Module", has_children: true})));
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
      node.cardText = cardText(node);
      graphCards.set(key, node);
      cards.append(node);
    }
    node.classList.toggle("file-node", Boolean(data.path));
    node.cardText.title.textContent = data.name || data.path;
    node.cardText.type.textContent = role || data.type;
    node.cardText.summary.textContent = data.note || data.summary || "";
    node.title = [data.summary, data.note].filter(Boolean).join("\n");
    node.style.left = x + "px";
    node.style.top = y + "px";
  }

  function draw() {
    if (!current) return;
    retainViewport();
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
    canvas.style.setProperty("--graph-width", "822px");
    canvas.style.setProperty("--graph-height", (height + 24) + "px");
    mark(selected);
  }

  function center(card) {
    retainViewport();
    if (!current) structure.clearPaint();
    current = {...card, parent: card.parent ? [{name: card.parent}] : [], offsets: {}, pages: {}};
    for (const group of ["children", "used_by", "depends_on", "related_to", "files"]) {
      if (card[group]) current[group] = [...card[group]];
    }
    title.textContent = card.name;
    summary.textContent = card.summary;
    returnButton.hidden = false;
    draw();
    updateMore();
  }

  function clearCenter() {
    retainViewport();
    current = null;
    graphCards.clear();
    cards.replaceChildren();
    edges.replaceChildren();
    status.replaceChildren();
    returnButton.hidden = true;
    title.textContent = structure.title() || "项目结构";
    summary.textContent = "";
    structure.draw();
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
        const label = row.querySelector(".tree-name");
        label.textContent = label.title = change.new_name;
        row.querySelector(".tree-toggle").setAttribute("aria-label", "展开或收起 " + change.new_name);
      } else if (change.op === "move" && row) {
        const item = row.parentElement;
        const target = listFor(change.parent);
        item.remove();
        if (target) putTreeRow(target, item);
      } else if (change.op === "create") {
        const target = listFor(change.parent || null);
        if (target) {
          target.querySelector(".tree-message")?.remove();
          appendTree(target, [{name: change.name, type: change.type, summary: change.summary, has_children: false}]);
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
      status.append(button(label, () => loadNeighborhood(shown, view)));
    }
  }

  async function loadNeighborhood(shown, view) {
    if (loading || shown.offsets[view] === null) return;
    loading = shown;
    try {
      const data = await call("inspect", {name: shown.name, view, offset: shown.offsets[view] || 0, revision: shown.revision});
      if (!data || shown !== current) return;
      for (const row of data[view]) {
        const group = view === "relations" ? ({outgoing: "depends_on", incoming: "used_by", undirected: "related_to"})[row.direction] : view;
        const key = row.name || row.path;
        if (!shown[group].some(existing => (existing.name || existing.path) === key)) shown[group].push(row);
      }
      shown.offsets[view] = data.next_offset;
      shown.pages[view] = (shown.pages[view] || 0) + 1;
      draw();
      updateMore();
      return true;
    } catch (error) {
      report(error);
    } finally {
      if (loading === shown) loading = null;
    }
  }

  let pan = null;
  stage.addEventListener("wheel", event => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage.clientHeight : 1;
    const nextZoom = Math.max(0.5, Math.min(2, zoom * Math.exp(-event.deltaY * unit * 0.0015)));
    if (nextZoom === zoom) return;
    const {left, top} = stage.getBoundingClientRect();
    const x = event.clientX - left;
    const y = event.clientY - top;
    const ratio = nextZoom / zoom;
    setViewport(nextZoom, Math.max(0, (stage.scrollLeft + x) * ratio - x),
      Math.max(0, (stage.scrollTop + y) * ratio - y));
    if (pan) pan = [event.clientX, event.clientY, stage.scrollLeft, stage.scrollTop];
  }, {passive: false});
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
    capture() {
      return {
        rootCount: treeCount(roots),
        openTree: [...roots.querySelectorAll('.tree-toggle[aria-expanded="true"]')].map(toggle => {
          const row = toggle.parentElement;
          return [row.treeEntry.name, treeCount(row.nextElementSibling)];
        }),
        structure: structure.capture(),
        canvas: [stage.scrollLeft, stage.scrollTop],
        zoom,
        neighborhood: current ? {...current.pages} : null,
      };
    },
    async restore(snapshot, live) {
      await restorePages(roots, snapshot.rootCount, live);
      for (const [name, count] of snapshot.openTree) {
        if (!live()) return;
        await treeRows.get(name)?.restoreBranch(count, live);
      }
      if (live()) await structure.restore(snapshot.structure, live);
    },
    async restoreCanvas(snapshot, live) {
      if (current) {
        const shown = current;
        for (const [view, pages] of Object.entries(snapshot.neighborhood || {})) {
          for (let page = 0; page < pages && live(); page++) {
            if (!await loadNeighborhood(shown, view)) break;
          }
        }
      }
      if (live()) setViewport(snapshot.zoom, ...snapshot.canvas);
    },
    hasVisible(name) { return [...graphCards.values()].some(card => card.dataset.name === name); },
    reset() {
      current = null;
      loading = null;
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
      returnButton.hidden = true;
      setViewport(1, 0, 0);
    },
  };
}

function structureGraph({canvas, cards, edges, call, select, showFile, revision, useRevision, retainViewport, visible, selected}) {
  const branches = new Map();
  const painted = new Map();
  let root = null;
  let entryIntent = 0;
  let refreshJob = null;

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
    draw();
  }

  function sceneElement(item, graphRevision) {
    const {data, branch} = item;
    const current = branch?.revision === graphRevision;
    const empty = !item.root && current &&
      !branch.children.length && !branch.files.length && branch.next.children == null && branch.next.files == null;
    const state = {
      selected: Boolean(!item.root && data.name && data.name === selected()),
      expanded: branch && !empty ? branch.open : null,
      feedback: branch?.open ? branch.error?.message || (branch.job != null ? "加载中…" :
        item.root && !root.modules.length && root.next === null ? "暂无模块" : "") : "",
    };
    const actions = {open: () => void enterCard(item)};
    if (branch) {
      const control = (key, label, visible, run) => ({key, label, visible, run, disabled: branch.job != null});
      actions.collapse = () => {
        entryIntent++;
        void setOpen(item, false);
      };
      actions.controls = [
        control("retry", "重试", branch.open && branch.error, () => void retryBranch(item)),
        control("children", "更多子项", !item.root && current && branch.open && branch.next.children != null,
          () => void loadBranch(item, "children")),
        control("files", "更多源码", !item.root && current && branch.open && branch.next.files != null,
          () => void loadBranch(item, "files")),
        control("roots", "更多顶层模块", item.root && branch.open && branch.next !== null, () => void nextRoot()),
      ];
    }
    return {
      key: item.key,
      resource: item.root ? {kind: "Project", name: data.name} : data.path ? {kind: "File", path: data.path} :
        {kind: data.type, name: data.name},
      content: {title: data.name || data.path, type: item.root ? "项目" : data.path ? data.roles.join(" · ") : data.type,
        summary: data.summary || data.note},
      presentation: {density: "full"},
      state, actions,
    };
  }

  function paint(item) {
    let view = painted.get(item.key);
    if (!view) {
      view = createGraphCard();
      view.card.classList.add("structure-card");
      painted.set(item.key, view);
      cards.append(view.card);
    }
    view.item = item;
    view.update(item.element);
    const {card, controls} = view;
    item.card = card;
    item.controls = controls;
    item.width = card.offsetWidth;
    item.height = card.offsetHeight;
  }

  function nodeItem(data, scene, seen, siblings, owner = null) {
    if (data.path) return {data, key: JSON.stringify(["file", owner, data.path]), children: []};
    if (seen.has(data.name)) return null;
    seen.add(data.name);
    const branch = branchFor(data.name);
    return {data, branch, siblings, key: "node:" + data.name, children: branch.open && branch.revision === scene.revision
      ? [...branch.children.map(child => nodeItem(child, scene, seen, branch.children)).filter(Boolean),
         ...branch.files.map(file => nodeItem(file, scene, seen, null, data.name))] : []};
  }

  function draw() {
    if (!root || refreshJob?.owner === root || !visible()) return;
    retainViewport();
    const scene = {projectId: root.data.project_id, revision: root.data.revision, elements: [], edges: new Map(),
      layout: {organization: "hierarchical"}};
    const seen = new Set();
    const tree = {data: root.data, branch: root, root: true, key: "root",
      children: root.open ? root.modules.map(entry => nodeItem({...entry, type: "Module"}, scene, seen, root.modules)).filter(Boolean) : []};
    function describe(item) {
      item.element = sceneElement(item, scene.revision);
      scene.elements.push(item);
      for (const child of item.children) {
        scene.edges.set(child.key, {from: item.key, to: child.key, kind: child.data.path ? "mapping" : "contains"});
        describe(child);
      }
    }
    describe(tree);
    const widths = [];
    function measure(item, depth) {
      widths[depth] = Math.max(widths[depth] || 0, item.width);
      item.children.forEach(child => measure(child, depth + 1));
    }
    cards.dataset.graphProject = scene.projectId;
    cards.dataset.graphRevision = scene.revision;
    cards.dataset.graphLayout = scene.layout.organization;
    for (const item of scene.elements) paint(item);
    measure(tree, 0);
    const wanted = new Set(scene.elements.map(item => item.key));
    for (const [key, view] of painted) {
      if (!wanted.has(key)) {
        view.card.remove();
        painted.delete(key);
      }
    }
    const columns = [24];
    widths.forEach((width, depth) => { columns[depth + 1] = columns[depth] + width + 44; });
    const paths = [];
    const columnBottoms = [];
    let right = columns.at(-1) - 20;
    function line(d, kind) {
      const edge = document.createElementNS(svg, "path");
      edge.setAttribute("d", d);
      edge.setAttribute("class", kind + "-edge");
      paths.push(edge);
    }
    function placeGroup(items, depth, start) {
      let top = Math.max(start, columnBottoms[depth] ?? 20);
      for (const item of items) {
        item.top = top;
        item.y = top + item.height / 2;
        item.card.style.left = columns[depth] + "px";
        item.card.style.top = top + "px";
        top += item.height + 16;
      }
      columnBottoms[depth] = top;
      for (const item of items) {
        const next = depth + 1;
        const childX = columns[next];
        if (item.children.length) {
          placeGroup(item.children, next, item.y - item.children[0].height / 2);
          const x = childX - 22;
          line(`M${columns[depth] + item.width} ${item.y} H${x} V${item.children.at(-1).y}`,
               item.children.every(child => scene.edges.get(child.key).kind === "mapping") ? "mapping" : "contains");
          for (const child of item.children) {
            line(`M${x} ${child.y} H${childX}`, scene.edges.get(child.key).kind);
          }
        }
        const {controls} = item;
        if (!controls.hidden) {
          const controlTop = Math.max(item.top, columnBottoms[next] ?? 20);
          controls.style.left = (childX - columns[depth] - item.card.clientLeft) + "px";
          controls.style.top = (controlTop - item.top - item.card.clientTop) + "px";
          columnBottoms[next] = controlTop + controls.offsetHeight + 16;
          right = Math.max(right, childX + controls.offsetWidth + 24);
        }
      }
    }
    placeGroup([tree], 0, 20);
    edges.replaceChildren(...paths);
    canvas.style.setProperty("--graph-width", right + "px");
    canvas.style.setProperty("--graph-height", (Math.max(...columnBottoms) + 16) + "px");
  }

  async function enterCard(entry) {
    const intent = ++entryIntent;
    if (entry.data.path) return showFile(entry.data.path);
    if (entry.root) return setOpen(entry, true);
    const view = painted.get(entry.key);
    const result = await select(entry.data.name);
    if (!result || intent !== entryIntent || painted.get(entry.key) !== view || !visible()) return;
    const item = view.item;
    for (const {name} of item.siblings) {
      const peer = branches.get(name);
      if (peer && peer !== item.branch) peer.open = false;
    }
    return setOpen(item, true);
  }

  function setOpen(item, open) {
    const {branch} = item;
    branch.open = open;
    if (!item.root && open && branch.revision !== revision() && branch.job !== revision()) return loadBranch(item);
    draw();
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

  async function loadBranch(item, more = null, counts = null) {
    const {data, branch} = item;
    const at = revision();
    if (branch.job === at) return;
    branch.job = at;
    branch.error = null;
    branch.errorView = null;
    draw();
    const live = () => branches.get(data.name) === branch && branch.job === at && revision() === at;
    try {
      const views = more ? [more] : data.type === "Concept" ? ["children", "files"] : ["children"];
      const pages = await Promise.all(views.map(view => collect("inspect", {
        name: data.name, view, revision: at, offset: more ? branch.next[view] : 0,
      }, view, more ? 0 : counts?.[view] ?? branch[view].length)));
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
        if (branch.open) draw();
      }
    }
  }

  async function nextRoot() {
    const owner = root;
    if (!owner || owner.job || owner.next === null) return;
    const offset = owner.next;
    owner.job = true;
    draw();
    try {
      const data = await call("project", {offset, revision: revision()});
      if (data && root === owner && data.revision === revision()) publishRoots(data, offset);
    } catch (error) {
      if (root === owner) owner.error = error;
    } finally {
      if (root === owner) {
        delete owner.job;
        draw();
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
    const job = refreshJob = {owner};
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
      if (!data || root !== owner || refreshJob !== job || data.revision < revision()) return;
      useRevision(data);
      publishRoots(data);
      const activeItems = [];
      const seen = new Set();
      function gather(entry) {
        const branch = branches.get(entry.name);
        if (!branch?.open || seen.has(entry.name)) return;
        seen.add(entry.name);
        activeItems.push({data: entry, branch});
        branch.children.forEach(gather);
      }
      data.modules.forEach(entry => gather({...entry, type: "Module"}));
      await Promise.all(activeItems.map(item => loadBranch(item)));
    } catch (error) {
      if (root === owner && refreshJob === job) {
        owner.error = error;
      }
    } finally {
      if (refreshJob === job) {
        refreshJob = null;
        draw();
      }
    }
  }

  document.fonts?.addEventListener("loadingdone", draw);
  function clearPaint() {
    for (const {card} of painted.values()) card.remove();
    painted.clear();
    delete cards.dataset.graphProject;
    delete cards.dataset.graphRevision;
    delete cards.dataset.graphLayout;
    edges.replaceChildren();
  }
  return {
    setRoots: publishRoots, draw, clearPaint, refresh,
    capture() {
      if (!root) return null;
      return {count: root.modules.length, open: root.open,
        branches: [...branches].filter(([, branch]) => branch.open)
          .map(([name, branch]) => [name, {children: branch.children.length, files: branch.files.length}])};
    },
    async restore(snapshot, live) {
      const owner = root;
      if (!snapshot || !owner) return;
      if (owner.modules.length < snapshot.count && owner.next !== null) {
        const page = await collect("project", {revision: revision()}, "modules", snapshot.count);
        if (!live() || !page || root !== owner) return;
        publishRoots(page);
      }
      const wanted = new Map(snapshot.branches);
      const seen = new Set();
      async function restoreBranch(data) {
        const counts = wanted.get(data.name);
        if (!live() || !counts || seen.has(data.name)) return;
        seen.add(data.name);
        const branch = branchFor(data.name);
        branch.open = true;
        await loadBranch({data, branch}, null, counts);
        for (const child of branch.children) await restoreBranch(child);
      }
      for (const row of owner.modules) await restoreBranch({...row, type: "Module"});
      if (live() && root === owner) {
        root.open = snapshot.open;
        draw();
      }
    },
    title: () => root?.data.name,
    mark(name) {
      for (const view of painted.values()) {
        const {resource} = view.item.element;
        view.select(Boolean(name && resource.kind !== "Project" && resource.name === name));
      }
    },
    reset() { root = null; refreshJob = null; branches.clear(); clearPaint(); },
  };
}

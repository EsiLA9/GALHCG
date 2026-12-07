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
  const aliases = element("span", "graph-card-aliases");
  heading.append(title, type);
  host.append(heading, summary, aliases);
  return {title, type, summary, aliases};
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

  choice.addEventListener("dblclick", () => item.actions.locate?.());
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
      card.title = presentation.density === "summary" ? text.summary.textContent : "";
      const aliases = presentation.density === "full" ? content.aliases || [] : [];
      text.aliases.hidden = !aliases.length;
      if (aliases.length !== text.aliases.childElementCount ||
          aliases.some((alias, index) => alias !== text.aliases.children[index]?.textContent)) {
        text.aliases.replaceChildren(...aliases.map(alias => element("span", "graph-card-alias", alias)));
      }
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

export function graphRenderer(stage, canvas, cards, edges) {
  const views = new Map();
  let scene = null;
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

  function render(next) {
    scene = next;
    retainViewport();
    const {elements, layout} = scene;
    const positioned = new Map();
    const layerKeys = new Set(elements.map(item => item.key));
    for (const [key, view] of views) {
      if (!layerKeys.has(key)) {
        view.card.remove();
        views.delete(key);
      }
    }
    cards.dataset.graphProject = scene.projectId;
    cards.dataset.graphRevision = scene.revision;
    cards.dataset.graphLayout = layout.organization;
    for (const item of elements) {
      let view = views.get(item.key);
      if (!view) {
        view = createGraphCard();
        views.set(item.key, view);
        cards.append(view.card);
      }
      view.item = item;
      view.card.classList.toggle("structure-card", Boolean(layout.roots));
      view.update(item);
      positioned.set(item.key, {view, width: view.card.offsetWidth, height: view.card.offsetHeight});
    }

    const outgoing = new Map();
    for (const edge of scene.edges) {
      if (!outgoing.has(edge.from)) outgoing.set(edge.from, []);
      outgoing.get(edge.from).push(edge);
    }
    const widths = [];
    function measure(key, depth) {
      widths[depth] = Math.max(widths[depth] || 0, positioned.get(key).width);
      for (const edge of outgoing.get(key) || []) measure(edge.to, depth + 1);
    }
    if (layout.roots) layout.roots.forEach(key => measure(key, 0));
    else layout.columns.forEach((keys, depth) => {
      widths[depth] = Math.max(0, ...keys.map(key => positioned.get(key).width));
    });
    const columns = [24];
    widths.forEach((width, depth) => { columns[depth + 1] = columns[depth] + width + 44; });
    const paths = [];
    const bottoms = [];
    let right = columns.at(-1) - 20;
    function line(d, kind) {
      const path = document.createElementNS(svg, "path");
      path.setAttribute("d", d);
      path.setAttribute("class", (kind === "depends_on" ? "dependency" : kind === "related_to" ? "related" : kind) + "-edge");
      if (kind === "depends_on") path.setAttribute("marker-end", "url(#codegraph-arrow)");
      paths.push(path);
    }
    function placeGroup(keys, depth, start) {
      let top = Math.max(start, bottoms[depth] ?? 20);
      const x = columns[depth];
      for (const key of keys) {
        const item = positioned.get(key);
        item.x = x;
        item.top = top;
        item.y = top + item.height / 2;
        item.view.card.style.left = x + "px";
        item.view.card.style.top = top + "px";
        top += item.height + 16;
      }
      bottoms[depth] = top;
    }
    function placeTree(keys, depth, start) {
      placeGroup(keys, depth, start);
      for (const key of keys) {
        const item = positioned.get(key);
        const children = outgoing.get(key) || [];
        const next = depth + 1;
        const childX = columns[next];
        if (children.length) {
          placeTree(children.map(edge => edge.to), next,
            item.y - positioned.get(children[0].to).height / 2);
          const turn = childX - 22;
          const kinds = new Set(children.map(edge => edge.kind));
          for (const kind of kinds) {
            const endpoints = children.filter(edge => edge.kind === kind).map(edge => positioned.get(edge.to).y);
            line(`M${item.x + item.width} ${item.y} H${turn} V${Math.min(item.y, ...endpoints)} M${turn} ${item.y} V${Math.max(item.y, ...endpoints)}`, kind);
          }
          for (const {to, kind} of children) line(`M${turn} ${positioned.get(to).y} H${childX}`, kind);
        }
        const {card, controls} = item.view;
        if (!controls.hidden) {
          const controlTop = Math.max(item.top, bottoms[next] ?? 20);
          controls.style.left = (childX - item.x - card.clientLeft) + "px";
          controls.style.top = (controlTop - item.top - card.clientTop) + "px";
          bottoms[next] = controlTop + controls.offsetHeight + 16;
          right = Math.max(right, childX + controls.offsetWidth + 24);
        }
      }
    }
    if (layout.roots) placeTree(layout.roots, 0, 20);
    else {
      const heights = layout.columns.map(keys => keys.reduce((sum, key) => sum + positioned.get(key).height + 16, 0));
      const tallest = Math.max(0, ...heights);
      layout.columns.forEach((keys, depth) => placeGroup(keys, depth,
        layout.centerColumn === depth ? 20 + (tallest - heights[depth]) / 2 : 20));
      for (const edge of scene.edges) {
        const a = positioned.get(edge.from);
        const b = positioned.get(edge.to);
        const from = a.x <= b.x ? a.x + a.width : a.x;
        const to = a.x <= b.x ? b.x : b.x + b.width;
        const turn = (from + to) / 2;
        line(`M${from} ${a.y} C${turn} ${a.y} ${turn} ${b.y} ${to} ${b.y}`, edge.kind);
      }
    }
    edges.replaceChildren(...paths);
    canvas.style.setProperty("--graph-width", right + "px");
    canvas.style.setProperty("--graph-height", (Math.max(0, ...bottoms) + 16) + "px");
  }

  function remeasure() {
    if (scene && stage.isConnected && stage.clientWidth) render(scene);
  }
  const resize = new ResizeObserver(remeasure);
  resize.observe(stage);
  document.fonts?.addEventListener("loadingdone", remeasure);

  return {
    render, setViewport,
    get zoom() { return zoom; },
    get(key) { return views.get(key); },
    mark(name) {
      for (const view of views.values()) {
        const {resource} = view.item;
        view.item.state.selected = Boolean(name && resource.kind !== "Project" && resource.name === name);
        view.select(view.item.state.selected);
      }
    },
    reveal(key, center = false) {
      const target = views.get(key)?.card;
      if (!target) return;
      const bounds = target.getBoundingClientRect();
      const area = stage.getBoundingClientRect();
      const move = (start, end, lo, hi) => center ? (start + end - lo - hi) / 2 :
        start < lo ? start - lo - 12 : end > hi ? end - hi + 12 : 0;
      setViewport(zoom, stage.scrollLeft + move(bounds.left, bounds.right, area.left, area.right),
        stage.scrollTop + move(bounds.top, bounds.bottom, area.top, area.bottom));
    },
    clear() {
      scene = null;
      views.clear();
      cards.replaceChildren();
      edges.replaceChildren();
      for (const attribute of ["graphProject", "graphRevision", "graphLayout"]) delete cards.dataset[attribute];
    },
    dispose() {
      resize.disconnect();
      document.fonts?.removeEventListener("loadingdone", remeasure);
    },
  };
}

export function pathScene({projectId, revision, projectName, paths, files = null, pick, locate, openFile, selected}) {
  const density = files ? "compact" : "full";
  const root = {key: "root", resource: {kind: "Project"}, content: {title: projectName, type: "项目"},
    presentation: {density}, state: {}, actions: {open() {}}};
  const elements = new Map([[root.key, root]]);
  const edges = new Map();
  const columns = [[root.key]];
  function connect(from, to, kind) {
    edges.set(JSON.stringify([from, to, kind]), {from, to, kind});
  }
  for (const route of paths) {
    let from = root.key;
    route.nodes.forEach((node, index) => {
      const key = "node:" + node.name;
      if (!elements.has(key)) {
        const column = columns[index + 1] ??= [];
        column.push(key);
        elements.set(key, {key, resource: {kind: node.type, name: node.name},
          content: {title: node.name, type: node.type},
          presentation: {density}, state: {selected: node.name === selected},
          actions: {open: () => pick(node.name), locate: () => locate(node.name)}});
      }
      if (index === route.nodes.length - 1 && route.hit) {
        const item = elements.get(key);
        item.content.summary = route.hit.summary;
        item.content.detail = route.hit.matched.map(match => [match.value, match.alias_note].filter(Boolean).join(" · ")).join(" / ");
        item.state.matched = true;
      }
      connect(from, key, "contains");
      from = key;
    });
    if (route.path) connect(from, "file:" + route.path, "mapping");
  }
  if (files) {
    const keys = [];
    for (const [path, file] of files) {
      const key = "file:" + path;
      keys.push(key);
      elements.set(key, {key, resource: {kind: "File", path},
        content: {title: path.split("/").at(-1), type: "文件", summary: path, detail: file?.message},
        presentation: {density: "summary"}, state: {}, actions: {open: () => openFile(path)}});
    }
    if (keys.length) columns.push(keys);
  }
  return {projectId, revision, elements: [...elements.values()], edges: [...edges.values()], layout: files ?
    {organization: "convergent", columns} : {organization: "projection", roots: [root.key]}};
}

export function graphView({call, select, locate, showFile, report, revision, useRevision}) {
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
  let current = null;
  let selected = null;
  let loading = null;
  const renderer = graphRenderer(stage, canvas, cards, edges);
  let external = null;
  const structure = structureGraph({renderer, call, select, showFile, revision, useRevision,
    visible: () => !current && !external, selected: () => selected});

  function mark(name) {
    selected = name;
    for (const [rowName, row] of treeRows) {
      markDirectoryRow(row, name === rowName);
    }
    renderer.mark(name);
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

  function draw() {
    if (!current) return;
    const left = ["parent", "used_by"], right = ["children", "depends_on", "related_to", "files"];
    const elements = [], edges = [];
    const centerKey = "center:" + current.name;
    const add = (key, data, role, focused = false) => {
      elements.push({
        key, resource: data.path ? {kind: "File", path: data.path} : {kind: data.type || "Concept", name: data.name},
        content: {title: data.name || data.path, type: role, summary: data.summary, detail: data.note,
          aliases: data.aliases?.map(alias => alias.text)},
        presentation: {density: focused ? "full" : "summary", maxWidth: 280},
        state: {selected: data.name === selected, focused},
        actions: {open: () => data.path ? showFile(data.path) : select(data.name),
          locate: data.name && (() => locate(data.name))},
      });
      return key;
    };
    add(centerKey, current, "调查中心", true);
    const groups = names => names.flatMap(group => (current[group] || []).map(data => {
      const key = add(group + ":" + (data.name || data.path), data, edgeNames[group]);
      const incoming = group === "used_by" || group === "parent";
      const kind = group === "files" ? "mapping" : group === "used_by" ? "depends_on" :
        group === "parent" || group === "children" ? "contains" : group;
      edges.push({from: incoming ? key : centerKey, to: incoming ? centerKey : key, kind});
      return key;
    }));
    const columns = [groups(left), [centerKey], groups(right)];
    renderer.render({projectId: current.project_id, revision: current.revision, elements, edges,
      layout: {organization: "centered", columns, centerColumn: 1}});
  }

  function center(card) {
    if (!current) renderer.clear();
    external = null;
    current = {...card, parent: card.parent ? [{name: card.parent}] : [], offsets: {}, pages: {}};
    for (const group of ["children", "used_by", "depends_on", "related_to", "files"]) current[group] = [...(card[group] || [])];
    title.textContent = card.name;
    summary.textContent = card.summary;
    returnButton.hidden = false;
    draw();
    updateMore();
  }

  function showScene(scene, caption, details = "") {
    if (current || !external || external.layout.organization !== scene.layout.organization) renderer.clear();
    current = null;
    external = scene;
    title.textContent = caption;
    summary.textContent = details;
    returnButton.hidden = false;
    status.replaceChildren();
    renderer.render(scene);
  }

  function clearCenter() {
    current = external = null;
    renderer.clear();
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

  return {
    mark, center, setRoots, applyTree, clearCenter, showScene,
    reveal: renderer.reveal,
    viewport: () => [renderer.zoom, stage.scrollLeft, stage.scrollTop],
    setViewport: renderer.setViewport,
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
        zoom: renderer.zoom,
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
      if (live()) renderer.setViewport(snapshot.zoom, ...snapshot.canvas);
    },
    reset() {
      current = external = null;
      loading = null;
      selected = null;
      roots.replaceChildren();
      renderer.clear();
      status.replaceChildren();
      summary.textContent = "";
      title.textContent = "项目结构";
      treeRows.clear();
      structure.reset();
      returnButton.hidden = true;
      renderer.setViewport(1, 0, 0);
    },
  };
}

function structureGraph({renderer, call, select, showFile, revision, useRevision, visible, selected}) {
  const branches = new Map();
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
        summary: data.summary || data.note, aliases: data.alias_labels},
      presentation: {density: "full"},
      state, actions,
    };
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
    const scene = {projectId: root.data.project_id, revision: root.data.revision, elements: [], edges: [],
      layout: {organization: "hierarchical", roots: ["root"]}};
    const seen = new Set();
    const tree = {data: root.data, branch: root, root: true, key: "root",
      children: root.open ? root.modules.map(entry => nodeItem({...entry, type: "Module"}, scene, seen, root.modules)).filter(Boolean) : []};
    function describe(item) {
      scene.elements.push({...sceneElement(item, scene.revision), structureItem: item});
      for (const child of item.children) {
        scene.edges.push({from: item.key, to: child.key, kind: child.data.path ? "mapping" : "contains"});
        describe(child);
      }
    }
    describe(tree);
    renderer.render(scene);
  }

  async function enterCard(entry) {
    const intent = ++entryIntent;
    if (entry.data.path) return showFile(entry.data.path);
    if (entry.root) return setOpen(entry, true);
    const view = renderer.get(entry.key);
    const result = await select(entry.data.name);
    if (!result || intent !== entryIntent || renderer.get(entry.key) !== view || !visible()) return;
    const item = view.item.structureItem;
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

  return {
    setRoots: publishRoots, draw, refresh,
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
    reset() { root = null; refreshJob = null; branches.clear(); },
  };
}

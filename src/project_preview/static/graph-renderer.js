import {button, element, restoreFocus} from "./workbench-controls.js";

const svg = "http://www.w3.org/2000/svg";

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

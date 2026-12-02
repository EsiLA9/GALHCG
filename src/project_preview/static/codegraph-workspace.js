import {button, element, graphView, restoreFocus} from "./graph-view.js";
import {sourceView} from "./source-view.js";
import {graphEditor} from "./graph-editor.js";
import {graphHealthPanel} from "./graph-health.js";
import {browseInstances, readingCache} from "./browse-instances.js";

const get = selector => document.querySelector(selector);
const projectSelect = get("#project-select");
const message = get("#workspace-message");
const inspector = get("#concept-inspector");
const searchBox = get("#concept-search");
const searchMatch = get("#search-match");
const searchResults = get("#search-results");
const searchItems = get("#search-items");
const searchStatus = get("#search-status");
const searchMore = get("#search-more");
const clearSearchButton = get("#clear-search");
const focusButton = get("#focus-selected");
const returnButton = get("#show-structure");
const sourceButton = get("#source-open");
const token = get('meta[name="local-ui-token"]').content;
const state = {project: "", revision: null, epoch: 0, selected: null, selection: 0, center: null};
let searchSequence = 0;
let nextSearch = null;
let lastSearch = null;
let directoryTop = 0;
let inspectorPages = {};
let pendingReads = new AbortController();
let rehydrating = false;
const projects = new Map();
const cache = readingCache();
const workspace = get("#workspace");
const instanceContent = get("#instance-content");
const tree = get("#concept-tree");
const navDirectory = get("#nav-directory");
const navSearch = get("#nav-search");
const layoutSelect = get("#layout-select");
const newButton = get("#instance-new");
const inspectorScroll = get("#inspector-scroll");

function setLayout(view) {
  workspace.dataset.layout = view;
  layoutSelect.value = view;
  file.updateCloseLabel();
  measurePanes();
}

function report(error) {
  message.textContent = error ? error.message : "";
}

async function request(route, body, signal) {
  const response = await fetch("/api/" + route, {
    method: "POST", headers: {"Content-Type": "application/json", "X-Local-UI-Token": token},
    body: JSON.stringify(body), signal,
  });
  return response.json();
}

async function call(route, args = {}) {
  const {epoch, project} = state;
  const signal = pendingReads.signal;
  const cacheable = route === "search" || (route === "inspect" && !args.path);
  const expected = rehydrating && cacheable ? args.revision ?? state.revision : args.revision;
  const keyParts = JSON.stringify(Object.entries(args).filter(([key]) => key !== "revision").sort());
  const cacheKey = revision => JSON.stringify([project, revision, route, keyParts]);
  let data;
  let reused = false;
  try {
    if (rehydrating && cacheable && state.revision != null && (args.revision == null || args.revision === state.revision)) {
      data = cache.get(cacheKey(state.revision));
      reused = Boolean(data);
    }
    data ??= await request(route, {...args, ...(expected == null ? {} : {revision: expected}), project_id: project},
      route === "edit" && !args.preview ? undefined : signal);
  } catch (error) {
    if (signal.aborted || epoch !== state.epoch) return null;
    throw error;
  }
  if (epoch !== state.epoch) return null;
  if (!data.ok) {
    const error = new Error(data.message);
    error.code = data.error;
    error.data = data;
    throw error;
  }
  if (!reused && cacheable && Number.isInteger(data.revision)) cache.put(cacheKey(data.revision), data);
  return data;
}

const inspectorFocus = () => [inspector.querySelector("h2"), sourceButton];
const file = sourceView(call, {select, fallbackFocus: inspectorFocus,
  closeLabel: () => workspace.dataset.layout === "three" ? "返回检查器" : "关闭源码"});

function openFile(path, symbol, {origin = document.activeElement, resume = null} = {}) {
  if (health.isBusy() || !editor.canLeave(false)) return false;
  state.selection++;
  if (!resume) health.reset(false);
  revealPane("right");
  file.open(path, symbol, {origin, resume});
  return true;
}

function openEditor(...args) {
  if (health.isBusy() || !editor.open(...args)) return;
  state.selection++;
  health.reset(false);
  file.reset();
}

function openHealth(card) {
  if (health.isBusy() || !editor.canLeave(false)) return;
  state.selection++;
  file.reset();
  health.reset(false);
  if (card) void health.review(card);
  else health.open();
}
function useRevision(data) {
  state.revision = data.revision;
  get("#project-meta").textContent = "修订 " + data.revision + (data.root_available ? "" : " · 源码离线");
}

const graph = graphView({call, select, showFile: openFile, report, revision: () => state.revision, useRevision});
const editor = graphEditor({host: get("#workspace-dialogs"), call, revision: () => state.revision,
  committed: afterCommit, fallbackFocus: inspectorFocus});
const health = graphHealthPanel({host: get("#workspace-dialogs"), call, selected: () => state.selected, select,
  committed: afterCommit, showFile: openFile, fallbackFocus: inspectorFocus});
const createButton = get("#create-node");
const healthButton = get("#graph-health");
createButton.addEventListener("click", () => openEditor("create", state.selected));
healthButton.addEventListener("click", () => openHealth());

async function roots(offset = 0, control = null) {
  if (control) control.disabled = true;
  try {
    const data = await call("project", offset ? {offset, revision: state.revision} : {});
    if (!data || (state.revision !== null && data.revision < state.revision)) {
      if (control?.isConnected) control.disabled = false;
      return;
    }
    useRevision(data);
    graph.setRoots(data, roots, offset, control);
    return true;
  } catch (error) {
    report(error);
    if (control) control.disabled = false;
  }
}

function clearSearch() {
  searchSequence++;
  nextSearch = null;
  lastSearch = null;
  searchItems.replaceChildren();
  searchStatus.textContent = "";
  searchResults.hidden = true;
  const wasHidden = tree.hidden;
  tree.hidden = false;
  if (wasHidden) tree.scrollTop = directoryTop;
  navDirectory.setAttribute("aria-pressed", "true");
  navSearch.setAttribute("aria-pressed", "false");
  syncDirectoryThumb();
  clearSearchButton.hidden = true;
  searchMore.hidden = true;
}

function captureReading() {
  return {
    selected: state.selected?.name || null, center: state.center, revision: state.revision,
    graph: graph.capture(), treeTop: tree.hidden ? directoryTop : tree.scrollTop, inspectorTop: inspectorScroll.scrollTop,
    inspectorPages: {...inspectorPages}, source: file.capture(),
    search: {input: searchBox.value, match: searchMatch.value, args: lastSearch,
      top: searchResults.scrollTop, count: searchItems.childElementCount},
  };
}

async function restoreReading(instance, {live}) {
  const saved = instance.reading;
  if (!await roots() || !live()) return;
  if (!saved) {
    if (instance.kind === "search") {
      searchBox.value = instance.ref.query;
      searchMatch.value = instance.ref.match || "all";
      await search(0, instance.ref);
    }
    if (instance.ref.start && live()) await select(instance.ref.start);
    return;
  }
  await graph.restore(saved.graph, live);
  if (!live()) return;
  if (saved.selected) await select(saved.selected);
  if (!live()) return;
  for (const [view, pages] of Object.entries(saved.inspectorPages || {})) {
    for (let page = 0; page < pages && live(); page++) {
      const next = inspector.querySelector(`[data-inspect-more="${view}"]`);
      if (!next || !await next.continuePage()) break;
    }
  }
  if (!live()) return;
  if (saved.center) {
    try {
      const card = state.selected?.name === saved.center ? state.selected : await call("inspect", {name: saved.center});
      if (card && live()) {
        state.center = card.name;
        graph.center(card);
        updateTab();
      }
    } catch (error) {
      if (live()) report(error);
    }
  }
  if (!live()) return;
  await graph.restoreCanvas(saved.graph, live);
  if (!live()) return;
  tree.scrollTop = saved.treeTop;
  searchBox.value = saved.search.input || "";
  searchMatch.value = saved.search.match || "all";
  if (saved.search.args) {
    await search(0, saved.search.args);
    while (live() && searchItems.childElementCount < saved.search.count && nextSearch?.offset != null) {
      if (!await search(nextSearch.offset, saved.search.args)) break;
    }
    if (!live()) return;
    searchResults.scrollTop = saved.search.top;
    if (saved.revision !== state.revision && saved.selected) {
      const row = [...searchItems.children].find(item => item.dataset.name === saved.selected);
      if (row) searchResults.scrollTop = row.offsetTop;
    }
  }
  if (saved.source) await file.restore(saved.source, live);
  else inspectorScroll.scrollTop = saved.inspectorTop;
}

const graphProvider = {capture: captureReading, restore: restoreReading};
const providers = {
  project: {...graphProvider, icon: "M3 5h18v14H3zM3 9h18m-13 0v10", title: item => {
    const name = projects.get(item.ref.project) || item.ref.project;
    return item.caption ? name + " · " + item.caption : name;
  }},
  search: {...graphProvider, icon: "M16 10a6 6 0 1 1-12 0 6 6 0 1 1 12 0m-2 5 6 6", title: item =>
    (projects.get(item.ref.project) || item.ref.project) + " · 搜索「" + item.ref.query + "」"},
};

async function mountReading(instance, provider) {
  pendingReads.abort();
  pendingReads = new AbortController();
  const epoch = ++state.epoch;
  const live = () => state.epoch === epoch;
  state.project = instance?.ref.project || "";
  state.selection++;
  state.selected = null;
  state.center = null;
  state.revision = null;
  projectSelect.value = state.project;
  focusButton.disabled = sourceButton.disabled = createButton.disabled = healthButton.disabled = true;
  file.reset();
  health.reset(false);
  inspector.replaceChildren();
  inspectorPages = {};
  inspector.hidden = true;
  inspectorScroll.scrollTop = 0;
  get("#inspector-empty").hidden = false;
  get("#project-meta").textContent = "";
  searchBox.value = "";
  searchMatch.value = "all";
  directoryTop = 0;
  clearSearch();
  graph.reset();
  tree.scrollTop = 0;
  searchResults.scrollTop = 0;
  report(null);
  workspace.dataset.surface = provider?.surface === "custom" ? "custom" : "graph";
  instanceContent.replaceChildren();
  instanceContent.hidden = workspace.dataset.surface !== "custom";
  workspace.hidden = !instance;
  get("#workspace-empty").hidden = Boolean(instance);
  workspace.inert = rehydrating = Boolean(instance);
  workspace.setAttribute("aria-busy", String(rehydrating));
  if (!instance) return;
  try {
    await provider.restore(instance, {live, signal: pendingReads.signal, content: instanceContent});
  } catch (error) {
    if (live()) report(error);
  } finally {
    if (live()) {
      workspace.inert = rehydrating = false;
      workspace.setAttribute("aria-busy", "false");
      focusButton.disabled = !state.selected;
      sourceButton.disabled = createButton.disabled = healthButton.disabled =
        !state.project || workspace.dataset.surface === "custom";
    }
  }
}

const instances = browseInstances({
  tabs: get("#instance-tabs"), workspace, newButton, providers,
  beforeLeave: () => !health.isBusy() && editor.canLeave(false),
  mount: mountReading, onError: report,
});

function changeProject(project) {
  if (!project || !projects.has(project)) {
    projectSelect.value = state.project;
    return;
  }
  const existing = instances.recent("project", project);
  const switched = existing ? instances.activate(existing) : instances.open("project", {project}, null, false);
  if (!switched) projectSelect.value = state.project;
}

function openSearchInstance() {
  const query = searchBox.value.trim();
  if (!query) {
    searchBox.focus();
    return;
  }
  const ref = {project: state.project, query, match: searchMatch.value};
  const current = instances.capture();
  const saved = current ? {...current} : null;
  if (saved) {
    const same = saved.search.args?.query === query && saved.search.args.match === ref.match;
    saved.search = {input: query, match: ref.match, args: ref, top: same ? saved.search.top : 0,
      count: same ? saved.search.count : 0};
  }
  instances.open("search", ref, saved);
}

function updateTab() {
  const active = instances.current();
  if (active?.kind === "project") {
    active.caption = state.center || state.selected?.name || active.ref.start;
    instances.update();
  }
}

newButton.addEventListener("click", () => {
  const active = instances.current();
  if (active) instances.open(active.kind, active.ref, instances.capture());
  else {
    const [project] = projects.keys();
    if (project) instances.open("project", {project});
  }
});

function entry(title, details, action) {
  const row = button("", action, "codegraph-entry");
  row.append(element("strong", "", title));
  if (details) row.append(element("small", "", details));
  return row;
}

async function search(offset = 0, criteria = lastSearch && offset ? lastSearch : null) {
  const query = criteria?.query || searchBox.value.trim();
  if (!query || !state.project) {
    clearSearch();
    return;
  }
  const own = ++searchSequence;
  const match = criteria?.match || searchMatch.value;
  const scope = Object.fromEntries(["under", "type"].filter(key => criteria?.[key]).map(key => [key, criteria[key]]));
  lastSearch = {query, match, ...scope};
  const active = instances.current();
  if (active?.kind === "search" && !offset) {
    active.ref = {project: state.project, ...lastSearch};
    instances.update();
  }
  const args = {...lastSearch, offset};
  if (offset) args.revision = nextSearch?.revision;
  if (!offset) searchItems.replaceChildren();
  searchResults.hidden = false;
  clearSearchButton.hidden = false;
  if (!tree.hidden) directoryTop = tree.scrollTop;
  tree.hidden = true;
  navDirectory.setAttribute("aria-pressed", "false");
  navSearch.setAttribute("aria-pressed", "true");
  syncDirectoryThumb();
  searchMore.hidden = true;
  searchStatus.textContent = "查询中…";
  try {
    const data = await call("search", args);
    if (!data || own !== searchSequence) return;
    for (const candidate of data.results) {
      const details = [
        candidate.parent, candidate.summary, ...candidate.matched.map(hit => [hit.value, hit.alias_note].filter(Boolean).join(" · ")),
      ].filter(Boolean).join("\n");
      const row = entry(candidate.name, details, () => select(candidate.name));
      row.dataset.name = candidate.name;
      row.setAttribute("aria-current", String(candidate.name === state.selected?.name));
      searchItems.append(row);
    }
    searchStatus.textContent = data.ambiguous_terms.length
      ? data.ambiguous_terms.map(term => `${term.query} 有 ${term.count} 个精确候选`).join(" · ")
      : searchItems.childElementCount ? "" : "未找到候选。";
    nextSearch = {offset: data.next_offset, revision: data.revision};
    searchMore.hidden = data.next_offset === null;
    return true;
  } catch (error) {
    if (own !== searchSequence) return;
    report(error);
    searchStatus.textContent = error.message;
  }
}

function section(title) {
  const host = element("section", "inspect-section");
  const heading = element("div", "section-heading");
  heading.append(element("h3", "", title));
  host.append(heading);
  return host;
}

function renderInspector(card) {
  inspectorPages = {};
  const restore = inspector.contains(document.activeElement);
  const head = element("div", "inspect-head");
  const title = element("h2", "", card.name);
  title.tabIndex = -1;
  head.append(title, element("span", "type-mark", card.type));
  if (card.ancestors.length) {
    const ancestry = element("div", "codegraph-actions");
    card.ancestors.forEach((name, index) => {
      if (card.ancestors_omitted && index === Math.ceil(card.ancestors.length / 2)) ancestry.append(element("span", "", "…"));
      ancestry.append(button(name, () => select(name)));
    });
    head.append(ancestry);
  }
  head.append(element("p", "node-summary", card.summary));
  if (card.type === "Concept") {
    head.append(element("p", "section-hint",
      (card.reviewed_at ? "已复核于 " + card.reviewed_at : "尚未记录复核") + " · 本次未检查文件"));
  }
  if (card.aliases.length) {
    const aliases = section("别名");
    for (const alias of card.aliases) {
      aliases.append(entry(alias.text, alias.note, () => {
        searchBox.value = alias.text;
        searchMatch.value = "names";
        if (workspace.dataset.layout === "focus") setLayout("browse");
        revealPane("left");
        searchBox.focus({preventScroll: true});
        void search();
      }));
    }
    head.append(aliases);
  }
  const editing = element("div", "codegraph-actions");
  for (const [action, caption] of [
    ["node", "编辑节点"], ["delete", "删除节点"], ["link", "添加关系"],
    ...(card.type === "Concept" ? [["map", "添加映射"]] : []),
  ]) editing.append(button(caption, () => openEditor(action, card), "quiet-button"));
  if (card.type === "Concept" && card.files?.length) {
    editing.append(button("显式复核", () => openHealth(card), "quiet-button"));
  }
  head.append(editing);
  const sections = {children: section("直接子节点"), relations: section("直接关系"), files: section("源码入口")};
  const keys = new Set();
  const groupLabels = {outgoing: "依赖", incoming: "被依赖", undirected: "相关"};
  function add(view, row) {
    const key = JSON.stringify([view, row.direction, row.path || row.name]);
    if (keys.has(key)) return;
    keys.add(key);
    const host = sections[view];
    if (view === "files") {
      host.append(entry(row.path, [...row.roles, row.note].filter(Boolean).join(" · "), () => openFile(row.path)));
      const symbols = element("div", "codegraph-actions");
      for (const symbol of row.symbols) symbols.append(button(symbol, () => openFile(row.path, symbol)));
      symbols.append(button("编辑映射", () => openEditor("map", card, row)),
                     button("解绑源码", () => openEditor("unmap", card, row)));
      host.append(symbols);
    } else {
      const label = view === "relations" ? groupLabels[row.direction] + " · " + row.name : row.name;
      host.append(entry(label, [row.summary, row.note].filter(Boolean).join("\n"), () => select(row.name)));
      if (view === "relations") {
        const from = row.direction === "incoming" ? row.name : card.name;
        const to = row.direction === "incoming" ? card.name : row.name;
        const context = {from, to, relation: row.direction === "undirected" ? "related_to" : "depends_on", note: row.note};
        const controls = element("div", "codegraph-actions");
        controls.append(button("编辑关系", () => openEditor("link", card, context)),
                        button("移除关系", () => openEditor("unlink", card, context)));
        host.append(controls);
      }
    }
  }
  card.children.forEach(row => add("children", row));
  for (const [group, direction] of Object.entries({depends_on: "outgoing", used_by: "incoming", related_to: "undirected"})) {
    card[group].forEach(row => add("relations", {...row, direction}));
  }
  card.files?.forEach(row => add("files", row));
  function continuation(view, offset) {
    const control = button("更多", () => control.continuePage());
    control.dataset.inspectMore = view;
    control.continuePage = async () => {
      if (control.disabled) return;
      control.disabled = true;
      try {
        const data = await call("inspect", {name: card.name, view, offset, revision: card.revision});
        if (!data || state.selected !== card) return;
        control.remove();
        data[view].forEach(row => add(view, row));
        if (data.next_offset !== null) continuation(view, data.next_offset);
        inspectorPages[view] = (inspectorPages[view] || 0) + 1;
        return true;
      } catch (error) {
        report(error);
        control.disabled = false;
      }
    };
    sections[view].append(control);
  }
  for (const [view, groups] of Object.entries({children: ["children"], relations: ["depends_on", "used_by", "related_to"], files: ["files"]})) {
    if (groups.some(group => card.more[group])) continuation(view, 0);
  }
  inspector.replaceChildren(head, ...Object.values(sections).filter(host => host.childElementCount > 1));
  inspector.hidden = false;
  get("#inspector-empty").hidden = true;
  if (restore) title.focus({preventScroll: true});
}

async function select(name) {
  if (health.isBusy() || (name !== state.selected?.name && !editor.canLeave(false))) return;
  const serial = ++state.selection;
  try {
    const card = await call("inspect", {name});
    if (!card || serial !== state.selection) return;
    const jumpFromTool = file.isOpen() || health.isOpen();
    if (jumpFromTool) setLayout("three");
    const newNode = card.name !== state.selected?.name;
    file.reset();
    if (jumpFromTool) health.reset(false);
    state.selected = card;
    graph.mark(card.name);
    for (const row of searchItems.children) row.setAttribute("aria-current", String(row.dataset.name === card.name));
    updateTab();
    focusButton.disabled = false;
    renderInspector(card);
    if (newNode || jumpFromTool) get("#inspector-scroll").scrollTop = 0;
    if (jumpFromTool) restoreFocus(...inspectorFocus());
    report(null);
    return card;
  } catch (error) {
    if (serial === state.selection) report(error);
  }
}

async function afterCommit(result, changes) {
  const epoch = state.epoch;
  state.revision = result.revision;
  get("#project-meta").textContent = "修订 " + result.revision;
  graph.applyTree(changes);
  const refreshStructure = graph.refreshStructure(changes);
  const renamed = name => changes.reduce((current, change) =>
    change.op === "rename" && change.name === current ? change.new_name : current, name);
  const previous = state.selected?.name;
  const selected = renamed(previous);
  if (previous && (selected !== previous || result.affected.includes(selected))) {
    try {
      const card = await call("inspect", {name: selected});
      if (card && state.selected?.name === previous) {
        state.selected = card;
        graph.mark(card.name);
        renderInspector(card);
      }
    } catch (error) {
      if (error.code !== "name_not_found") throw error;
      if (state.selected?.name !== previous) return;
      state.selected = null;
      inspector.replaceChildren();
      inspector.hidden = true;
      get("#inspector-empty").hidden = false;
      focusButton.disabled = true;
      graph.mark(null);
    }
  }
  if (epoch !== state.epoch) return;
  if (state.center && (renamed(state.center) !== state.center || result.affected.some(graph.hasVisible))) {
    try {
      const card = await call("inspect", {name: renamed(state.center)});
      if (card) {
        state.center = card.name;
        graph.center(card);
      }
    } catch (error) {
      if (error.code !== "name_not_found") throw error;
      state.center = null;
      graph.clearCenter();
    }
  }
  if (!searchResults.hidden && searchBox.value.trim()) {
    const scroll = searchResults.scrollTop;
    await search();
    searchResults.scrollTop = scroll;
  }
  if (epoch === state.epoch) {
    updateTab();
    report(null);
    health.refresh();
  }
  await refreshStructure;
}

focusButton.addEventListener("click", () => {
  if (!state.selected) return;
  state.center = state.selected.name;
  graph.center(state.selected);
  updateTab();
});
returnButton.addEventListener("click", () => {
  state.center = null;
  graph.clearCenter();
  updateTab();
  get("#graph-stage").focus({preventScroll: true});
});
sourceButton.addEventListener("click", () => openFile());
get("#project-reload").addEventListener("click", () => instances.reload());
projectSelect.addEventListener("change", () => changeProject(projectSelect.value));
get("#concept-search-form").addEventListener("submit", event => { event.preventDefault(); void search(); });
get("#search-new").addEventListener("click", openSearchInstance);
searchMatch.addEventListener("change", () => { if (searchBox.value.trim()) void search(); });
clearSearchButton.addEventListener("click", () => { searchBox.value = ""; clearSearch(); searchBox.focus(); });
searchMore.addEventListener("click", () => { if (nextSearch?.offset != null) void search(nextSearch.offset); });

const ribbon = get(".workbench-ribbon");
const ribbonGrip = get(".ribbon-grip");
function setRibbon(density) {
  ribbon.dataset.density = density;
  const expanded = density === "expanded";
  ribbonGrip.setAttribute("aria-valuenow", expanded ? "1" : "0");
  ribbonGrip.setAttribute("aria-valuetext", expanded ? "展开" : "紧凑");
}

function bindDrag(handle, begin, move, cancel = () => {}, finish = () => {}) {
  let drag = null;
  handle.addEventListener("pointerdown", event => {
    if (event.button !== 0 || drag) return;
    drag = {pointer: event.pointerId, original: begin(event)};
    handle.setPointerCapture(event.pointerId);
    handle.dataset.dragging = "";
    event.preventDefault();
  });
  handle.addEventListener("pointermove", event => {
    if (event.pointerId === drag?.pointer) move(drag.original, event);
  });
  handle.addEventListener("pointerup", event => {
    if (event.pointerId === drag?.pointer) finish(drag.original, event);
  });
  handle.addEventListener("pointercancel", event => {
    if (event.pointerId === drag?.pointer) cancel(drag.original);
  });
  handle.addEventListener("lostpointercapture", event => {
    if (event.pointerId !== drag?.pointer) return;
    drag = null;
    delete handle.dataset.dragging;
  });
}

bindDrag(ribbonGrip, event => ({y: event.clientY, density: ribbon.dataset.density}), (start, event) => {
  const dy = event.clientY - start.y;
  setRibbon(dy > 20 ? "expanded" : dy < -20 ? "compact" : start.density);
}, start => setRibbon(start.density));
ribbonGrip.addEventListener("keydown", event => {
  if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
  event.preventDefault();
  setRibbon(event.key === "ArrowUp" ? "compact" : "expanded");
});
ribbonGrip.addEventListener("dblclick", () => setRibbon(ribbon.dataset.density === "expanded" ? "compact" : "expanded"));

// The left track includes the 39 px tool rail; the editor's default widths refer to its content panels.
const preferred = {left: 336, right: 317};
const tucked = {left: false, right: false};
const isTucked = side => workspace.dataset.layout === "three" && tucked[side];
const railTrack = 39;
const foldedTrack = side => side === "left" ? railTrack : 0;
const foldedSideLimit = (both, side) => Math.min(720, both + 6 - foldedTrack(side));

function revealPane(side) {
  if (!isTucked(side)) return;
  tucked[side] = false;
  measurePanes();
}
const gripLeft = get("#navigator-grip");
const gripRight = get("#inspector-grip");
function paneMetrics() {
  const width = workspace.clientWidth;
  const center = Math.min(340, Math.floor(width / 2));
  const single = Math.min(720, Math.max(0, width - center - 6));
  const both = Math.max(0, width - center - 12);
  const min = Math.min(150, Math.floor(both / 2));
  const left = Math.max(min, Math.min(preferred.left, both - min,
    Math.round(both * preferred.left / (preferred.left + preferred.right))));
  return {min, single, both, left, right: Math.min(preferred.right, both - left)};
}
function measurePanes() {
  const {min, single, both, left, right} = paneMetrics();
  const browse = Math.min(preferred.left, single);
  const source = Math.min(preferred.right, single);
  for (const [property, value] of Object.entries({
    "--navigator-width": left, "--inspector-width": right, "--browse-width": browse, "--source-width": source,
  })) workspace.style.setProperty(property, value + "px");
  const browseOnly = workspace.dataset.layout === "browse" && !file.isOpen();
  const sourceOnly = workspace.dataset.layout === "focus";
  for (const [grip, side, size, one, other] of [
    [gripLeft, "left", browseOnly ? browse : left, browseOnly, "right"],
    [gripRight, "right", sourceOnly ? source : right, sourceOnly, "left"],
  ]) {
    const collapsed = isTucked(side);
    const oppositeCollapsed = isTucked(other);
    const singleLimit = oppositeCollapsed ? foldedSideLimit(both, other) : single;
    const otherWidth = side === "left" ? right : left;
    const max = one || oppositeCollapsed ? singleLimit : Math.min(720, both - otherWidth);
    const current = collapsed ? 0 : oppositeCollapsed ? Math.min(preferred[side], singleLimit) : size;
    const pane = get("#" + grip.getAttribute("aria-controls"));
    pane.toggleAttribute("data-tucked", collapsed);
    grip.toggleAttribute("data-tucked", collapsed);
    workspace.style.setProperty("--" + side + "-track", (collapsed ? foldedTrack(side) : current) + "px");
    grip.setAttribute("aria-valuenow", current);
    grip.setAttribute("aria-valuemin", workspace.dataset.layout === "three" ? 0 : min);
    grip.setAttribute("aria-valuemax", Math.max(0, max));
    grip.setAttribute("aria-valuetext", collapsed ? "已折叠，按 Enter 展开" : current + " 像素");
    grip.title = collapsed ? "点击或向外拖动展开" : "拖动调整宽度，向内拖到底折叠";
  }
}
for (const [grip, side, other, sign, initial] of [
  [gripLeft, "left", "right", 1, preferred.left], [gripRight, "right", "left", -1, preferred.right],
]) {
  const singleSide = () => workspace.dataset.layout === "focus" || (workspace.dataset.layout === "browse" && !file.isOpen());
  const update = desired => {
    const m = paneMetrics();
    if (singleSide() || isTucked(other)) {
      const limit = isTucked(other) ? foldedSideLimit(m.both, other) : m.single;
      preferred[side] = Math.max(m.min, Math.min(limit, desired));
    } else {
      const actual = Math.max(m.min, Math.min(720, m.both - m[other], desired));
      // Keep the opposite track stable when its stored width was compressed to fit.
      preferred[side] = Math.min(720, Math.max(actual, Math.ceil(actual * preferred[other] / Math.max(1, m.both - actual))));
    }
    measurePanes();
  };
  const current = () => Number(grip.getAttribute("aria-valuenow"));
  const setTucked = value => { tucked[side] = value; measurePanes(); };
  const reset = () => { preferred[side] = initial; setTucked(false); };
  const delta = (start, event) => sign * (event.clientX - start.x);
  bindDrag(grip, event => ({x: event.clientX, width: current(), previous: preferred[side], folded: tucked[side]}),
    (start, event) => {
      const change = delta(start, event);
      if (start.folded && workspace.dataset.layout === "three") {
        if (change > 8 && isTucked(side)) setTucked(false);
        return;
      }
      const desired = start.width + change;
      const min = paneMetrics().min;
      if (workspace.dataset.layout === "three" && desired <= min - (isTucked(side) ? 4 : 12)) {
        if (!isTucked(side)) {
          preferred[side] = start.previous;
          setTucked(true);
        }
      } else {
        if (isTucked(side)) tucked[side] = false;
        update(desired);
      }
    },
    start => { preferred[side] = start.previous; setTucked(start.folded); },
    (start, event) => { if (isTucked(side) && start.folded && Math.abs(delta(start, event)) < 5) setTucked(false); });
  grip.addEventListener("dblclick", reset);
  grip.addEventListener("keydown", event => {
    if (!["Home", "ArrowLeft", "ArrowRight", "Enter", " "].includes(event.key)) return;
    const collapsed = isTucked(side);
    if (["Enter", " "].includes(event.key) && !collapsed) return;
    event.preventDefault();
    if (event.key === "Home") { reset(); return; }
    const change = sign * (event.key === "ArrowLeft" ? -24 : 24);
    if (collapsed) {
      if (change > 0 || event.key === "Enter" || event.key === " ") setTucked(false);
    } else if (workspace.dataset.layout === "three" && change < 0 && current() <= paneMetrics().min) {
      setTucked(true);
    } else update(current() + change);
  });
}
layoutSelect.addEventListener("change", () => setLayout(layoutSelect.value));
const toolbar = get("#workbench-toolbar");
const layoutObserver = new ResizeObserver(() => {
  measurePanes();
  toolbar.parentElement.style.setProperty("--toolbar-bottom", toolbar.getBoundingClientRect().bottom + "px");
});
layoutObserver.observe(workspace);
layoutObserver.observe(toolbar);
new MutationObserver(measurePanes).observe(get("#source-inspector"), {attributes: true, attributeFilter: ["hidden"]});

const scrollHost = get(".directory-scroll");
const thumb = get(".directory-thumb");
const currentViewport = () => tree.hidden ? searchResults : tree;
function syncDirectoryThumb() {
  const viewport = currentViewport();
  const height = viewport.clientHeight;
  const overflow = viewport.scrollHeight - height;
  thumb.hidden = height <= 24 || overflow <= 1;
  if (thumb.hidden) return;
  const length = Math.max(24, Math.round(height * height / viewport.scrollHeight));
  const top = viewport.scrollTop / overflow * (height - length);
  thumb.style.height = length + "px";
  thumb.style.transform = "translateY(" + top + "px)";
}
const directoryObserver = new ResizeObserver(syncDirectoryThumb);
for (const target of [scrollHost, get("#tree-roots"), searchItems, searchStatus, searchMore]) directoryObserver.observe(target);
for (const viewport of [tree, searchResults]) viewport.addEventListener("scroll", syncDirectoryThumb, {passive: true});
bindDrag(thumb, event => {
  const viewport = currentViewport();
  return {viewport, y: event.clientY, top: viewport.scrollTop, travel: viewport.clientHeight - thumb.offsetHeight,
    range: viewport.scrollHeight - viewport.clientHeight};
}, (start, event) => {
  if (start.viewport === currentViewport() && start.travel > 0) {
    start.viewport.scrollTop = start.top + (event.clientY - start.y) * start.range / start.travel;
  }
});
navDirectory.addEventListener("click", () => {
  revealPane("left");
  clearSearch();
});
navSearch.addEventListener("click", () => {
  revealPane("left");
  searchBox.focus();
  if (tree.hidden) return;
  const current = instances.current();
  if (!searchBox.value.trim() && current?.kind === "search") {
    searchBox.value = current.ref.query;
    searchMatch.value = current.ref.match || "all";
    void search(0, current.ref);
  } else if (searchBox.value.trim()) void search();
});

request("projects", {}).then(data => {
  if (!data.ok) throw new Error(data.message);
  const placeholder = element("option", "", "选择项目");
  placeholder.value = "";
  placeholder.disabled = true;
  projectSelect.append(placeholder);
  for (const project of data.projects) {
    projects.set(project.project_id, project.name);
    const option = element("option", "", project.name);
    option.value = project.project_id;
    projectSelect.append(option);
  }
  projectSelect.disabled = newButton.disabled = !data.projects.length;
  if (data.projects.length) return changeProject(data.projects[0].project_id);
  get("#workspace-empty").hidden = false;
  report(new Error("请先用 project add 登记项目。"));
}).catch(report);

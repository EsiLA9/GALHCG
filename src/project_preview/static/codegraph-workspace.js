import {button, element, folderAction, graphView, pathScene, restoreFocus} from "./graph-view.js";
import {sourceView} from "./source-view.js";
import {graphEditor} from "./graph-editor.js";
import {graphHealthPanel} from "./graph-health.js";
import {fileReverse} from "./file-reverse.js";
import {readWork, workDirectory} from "./work-monitor.js";
import {fileDirectory} from "./file-directory.js";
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
const locateButton = get("#locate-selected");
const returnButton = get("#show-structure");
const sourceButton = get("#source-open");
const token = get('meta[name="local-ui-token"]').content;
const state = {project: "", revision: null, epoch: 0, selected: null, selection: 0, center: null};
let searchSequence = 0;
let focusSequence = 0;
let focusReading = null;
let searchProjection = null;
let projectionViewport = null;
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
const workButton = get("#project-work");
const tree = get("#concept-tree");
const navDirectory = get("#nav-directory");
const navSearch = get("#nav-search");
const navFiles = get("#nav-files");
const navWork = get("#nav-work");
const workTree = get("#work-tree");
const filesTree = get("#file-tree");
const navigatorTitle = get("#navigator-title");
const rootFileAction = folderAction("查看项目根文件", () => openFileReverse({path: "", type: "directory"}));
rootFileAction.hidden = true;
navigatorTitle.after(rootFileAction);
const searchForm = get("#concept-search-form");
const toast = get("#workspace-toast");
let toastTimeout;
let reverseReading;
let workReading;
let navigatorMode = "directory";
let graphJump;
let focusSearchOnMount = false;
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

function showToast(text, tone = "info") {
  clearTimeout(toastTimeout);
  toast.dataset.tone = tone;
  toast.textContent = text;
  toastTimeout = setTimeout(() => { toast.textContent = ""; }, 4200);
}

const files = fileDirectory({
  roots: get("#file-roots"), toast: showToast,
  async call(route, args) {
    const data = await request(route, {...args, project_id: state.project});
    if (!data.ok) throw new Error(data.message);
    return data;
  },
  open: openFileReverse,
});
const work = workDirectory({
  host: workTree, open: openWork,
  request: (project_id, args, signal) => request("work-monitor", {...args, project_id}, signal),
});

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

const graph = graphView({call, select, locate: locateHierarchy, showFile: openFile, report, revision: () => state.revision, useRevision});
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

function showNavigator(mode) {
  navigatorMode = mode;
  const wasHidden = tree.hidden;
  const workWasHidden = workTree.hidden;
  if (!wasHidden && mode !== "directory") directoryTop = tree.scrollTop;
  tree.hidden = mode !== "directory";
  if (wasHidden && !tree.hidden) tree.scrollTop = directoryTop;
  searchResults.hidden = mode !== "search";
  filesTree.hidden = rootFileAction.hidden = mode !== "files";
  workTree.hidden = mode !== "work";
  searchForm.hidden = mode === "files" || mode === "work";
  navDirectory.setAttribute("aria-pressed", String(mode === "directory"));
  navSearch.setAttribute("aria-pressed", String(mode === "search"));
  navFiles.setAttribute("aria-pressed", String(mode === "files"));
  navWork.setAttribute("aria-pressed", String(mode === "work"));
  navigatorTitle.textContent = mode === "files" ? "项目文件" : mode === "work" ? "工作目录" : "概念目录";
  syncDirectoryThumb();
  if (mode === "files" && state.project) void files.show();
  if (mode === "work" && workWasHidden) void work.show();
}

function clearSearch(showDirectory = true) {
  searchSequence++;
  nextSearch = null;
  lastSearch = searchProjection = projectionViewport = null;
  state.center = focusReading = null;
  focusSequence++;
  graph.clearCenter();
  searchItems.replaceChildren();
  searchStatus.textContent = "";
  if (showDirectory) showNavigator("directory");
  clearSearchButton.hidden = true;
  searchMore.hidden = true;
}

function captureReading() {
  return {
    selected: state.selected?.name || null, center: state.center, revision: state.revision,
    focus: focusReading?.target.name, focusPages: focusReading && Object.fromEntries(
      Object.entries(focusReading.groups).map(([key, group]) => [key, group.items.length])),
    projectionViewport,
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
  tree.scrollTop = directoryTop = saved.treeTop;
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
  if (saved.center && state.center) returnButton.textContent = searchProjection ? "返回搜索汇总" : "返回项目结构";
  if (!live()) return;
  projectionViewport = saved.projectionViewport;
  if (saved.focus) {
    await locateHierarchy(saved.focus, {reveal: false, counts: saved.focusPages});
    if (!live()) return;
  }
  if (saved.focus || saved.search.args && !saved.center) await graph.restoreCanvas(saved.graph, live);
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
  fileReverse: {
    surface: "file-reverse",
    icon: "M5 3h9l5 5v13H5zM14 3v6h5",
    title: ({ref}) => (projects.get(ref.project) || ref.project) + " · " + (ref.path.split("/").at(-1) || "项目根"),
    capture: () => reverseReading?.capture(),
    restore(instance, {live, content, signal}) {
      reverseReading = fileReverse({host: content, call, ref: instance.ref, saved: instance.reading, live, signal,
        locate: locateHierarchy, openFile(path) {
          graphJump = {project: instance.ref.project, path};
          changeProject(instance.ref.project);
        }});
      return reverseReading.start();
    },
  },
  work: {
    surface: "work",
    icon: "M4 5h16v15H4zM8 3v4m8-4v4M4 10h16m-12 5 2 2 5-5",
    title: ({ref}) => (projects.get(ref.project) || ref.project) + " · " +
      (ref.id || (ref.view === "overview" ? "公开 Focus" : "读取诊断")),
    capture: () => workReading?.(),
    async restore(instance, {live}) {
      const capture = await readWork({
        center: get("#work-center"), relations: get("#work-relations"), ref: instance.ref,
        saved: instance.reading, call, live, open: openWork,
        openSource(path, symbol) {
          graphJump = {project: instance.ref.project, path, symbol};
          changeProject(instance.ref.project);
        },
        locate: () => {
          revealPane("left");
          showNavigator("work");
          void work.locate(instance.ref);
        },
        reconcile(owners) {
          const previous = instance.ref.group;
          if (!owners.includes(previous)) instance.ref.group = owners[0] ?? null;
          if (previous !== instance.ref.group) work.reconcile(instance.ref, previous);
        },
      });
      if (live()) workReading = capture;
    },
  },
};

async function mountReading(instance, provider) {
  const mode = navigatorMode;
  const previousWork = workspace.dataset.surface === "work";
  const workSurface = provider?.surface === "work";
  const previousSearch = previousWork && mode === "search" ? lastSearch : null;
  const targetProject = instance?.ref.project || "";
  const sameProject = targetProject === state.project;
  if (!sameProject) {
    files.reset();
    filesTree.scrollTop = 0;
  }
  reverseReading = null;
  workReading = null;
  pendingReads.abort();
  pendingReads = new AbortController();
  const epoch = ++state.epoch;
  const live = () => state.epoch === epoch;
  state.project = targetProject;
  work.projectChanged(targetProject);
  workButton.disabled = !targetProject;
  state.selection++;
  projectSelect.value = state.project;
  locateButton.disabled = focusButton.disabled = sourceButton.disabled = createButton.disabled = healthButton.disabled = true;
  file.reset();
  health.reset(false);
  if (!workSurface || !sameProject) {
    state.selected = null;
    state.center = null;
    state.revision = null;
    inspector.replaceChildren();
    inspectorPages = {};
    inspector.hidden = true;
    inspectorScroll.scrollTop = 0;
    get("#inspector-empty").hidden = false;
    get("#project-meta").textContent = "";
    searchBox.value = "";
    searchMatch.value = "all";
    directoryTop = 0;
    clearSearch(mode !== "work" && mode !== "files");
    graph.reset();
    tree.scrollTop = 0;
    searchResults.scrollTop = 0;
  }
  clearTimeout(toastTimeout);
  toast.textContent = "";
  report(null);
  workspace.dataset.surface = provider?.surface || "graph";
  instanceContent.replaceChildren();
  instanceContent.hidden = workspace.dataset.surface !== "file-reverse";
  get("#map-panel").hidden = workSurface;
  get("#work-center").hidden = get("#work-relations").hidden = !workSurface;
  get("#project-meta").hidden = workSurface;
  if (!workSurface) {
    get("#work-center").replaceChildren();
    get("#work-relations").replaceChildren();
  }
  workspace.hidden = !instance;
  get("#workspace-empty").hidden = Boolean(instance);
  workspace.inert = rehydrating = Boolean(instance) && !workSurface;
  workspace.setAttribute("aria-busy", String(rehydrating));
  if (!instance) return;
  if (mode === "work" && !sameProject && provider.surface !== "file-reverse") void work.show();
  if (workSurface) {
    // A work tab changes the center and inspector only. The current rail owns navigation.
    if (!sameProject) showNavigator(mode === "search" ? "directory" : mode);
    if (mode === "directory" && !get("#tree-roots").childElementCount) void roots();
  }
  const focusSearch = focusSearchOnMount;
  focusSearchOnMount = false;
  try {
    await provider.restore(instance, {live, signal: pendingReads.signal, content: instanceContent});
    if (live() && !workSurface) {
      if (mode === "work") showNavigator("work");
      else if (mode === "files") showNavigator("files");
      else if (previousWork && mode === "directory") showNavigator("directory");
      else if (sameProject && previousSearch) {
        searchBox.value = previousSearch.query;
        searchMatch.value = previousSearch.match;
        await search(0, previousSearch);
      }
      if (workspace.dataset.surface === "graph" && graphJump?.project === targetProject) {
        const {name, path, symbol, locate} = graphJump;
        graphJump = null;
        if (path) openFile(path, symbol);
        else if (locate) await locateHierarchy(name);
        else await select(name);
      }
    }
  } catch (error) {
    if (live()) report(error);
  } finally {
    if (live()) {
      workspace.inert = rehydrating = false;
      workspace.setAttribute("aria-busy", "false");
      locateButton.disabled = focusButton.disabled = workSurface || !state.selected;
      sourceButton.disabled = createButton.disabled = healthButton.disabled =
        !state.project || workspace.dataset.surface !== "graph";
      if (focusSearch) restoreFocus(searchBox);
    }
  }
}

const instances = browseInstances({
  tabs: get("#instance-tabs"), workspace, newButton, providers,
  beforeLeave: () => !health.isBusy() && editor.canLeave(false),
  mount: mountReading, onError: report,
});

const devReadingKey = "galhcg.dev.reading.v1";
const devPreview = Boolean(document.querySelector("script[data-dev-page]"));
if (devPreview) {
  window.addEventListener("pagehide", () => {
    const active = instances.current();
    if (!active) return;
    try {
      sessionStorage.setItem(devReadingKey, JSON.stringify({
        kind: active.kind, ref: active.ref, reading: instances.capture(),
        navigator: navigatorMode, layout: workspace.dataset.layout,
      }));
    } catch {
      // Browsing still works when storage is disabled or full.
    }
  });
}

function restoreDevReading() {
  if (!devPreview) return false;
  let saved;
  try {
    saved = JSON.parse(sessionStorage.getItem(devReadingKey));
    sessionStorage.removeItem(devReadingKey);
  } catch {
    return false;
  }
  if (!saved?.ref || !projects.has(saved.ref.project) || !Object.hasOwn(providers, saved.kind)) return false;
  if (["directory", "search", "files", "work"].includes(saved.navigator)) showNavigator(saved.navigator);
  if (["three", "browse", "focus"].includes(saved.layout)) setLayout(saved.layout);
  return instances.open(saved.kind, saved.ref, saved.reading, false);
}

function openWork(view, id, group) {
  const existing = instances.recent("work", state.project, item => item.ref.view === view && item.ref.id === id);
  if (existing) {
    if (group) existing.ref.group = group;
    instances.activate(existing, true);
  } else {
    instances.open("work", {project: state.project, view, id, group});
  }
}

function openFileReverse(entry) {
  if (!state.project) {
    showToast("请先选择项目。", "error");
    return;
  }
  const ref = {project: state.project, path: entry.path, kind: entry.type};
  const existing = instances.recent("fileReverse", ref.project, item => item.ref.path === ref.path && item.ref.kind === ref.kind);
  if (existing) instances.activate(existing, true);
  else instances.open("fileReverse", ref);
}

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
  const saved = current?.search ? {...current} : null;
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
  if (active?.kind === "work") instances.open("project", {project: active.ref.project});
  else if (active) instances.open(active.kind, active.ref, instances.capture());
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

async function readPaths(names, revision, live) {
  const paths = [];
  let offset = 0;
  do {
    const data = await call("hierarchy-paths", {names, revision, offset});
    if (!data || !live()) return null;
    const nodes = new Map(data.nodes.map(node => [node.name, node]));
    for (const name of data.targets) {
      const chain = [];
      for (let node = nodes.get(name); node; node = nodes.get(node.parent)) chain.push(node);
      paths.push({name, nodes: chain.reverse()});
    }
    offset = data.next_offset;
  } while (offset != null);
  return paths;
}

function drawProjection() {
  if (!searchProjection) return;
  const {revision, paths, complete} = searchProjection;
  graph.showScene(pathScene({projectId: state.project, revision, projectName: projects.get(state.project),
    paths: [...paths.values()], pick: selectProjected, locate: locateHierarchy, selected: state.selected?.name}),
  "搜索汇总", paths.size ? `已加载 ${paths.size} 项${complete ? "" : " · 还有结果"}` : "未找到候选。");
  returnButton.textContent = "返回项目结构";
}

async function selectProjected(name) {
  if (focusReading) return locateHierarchy(name);
  focusSequence++;
  const selection = await select(name, searchProjection?.revision);
  if (selection && searchProjection && !state.center) graph.reveal("node:" + selection.name);
}

async function search(offset = 0, criteria = lastSearch && offset ? lastSearch : null, preserveScene = false) {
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
  if (!offset) {
    searchItems.replaceChildren();
    searchProjection = null;
    if (!rehydrating && !preserveScene) {
      state.center = null;
      focusReading = null;
      focusSequence++;
      projectionViewport = null;
      graph.clearCenter();
    }
  }
  if (!rehydrating || (navigatorMode !== "work" && navigatorMode !== "files")) showNavigator("search");
  clearSearchButton.hidden = false;
  searchMore.hidden = true;
  searchStatus.textContent = "查询中…";
  try {
    const data = await call("search", args);
    if (!data || own !== searchSequence) return;
    const candidates = new Map(data.results.map(item => [item.name, item]));
    const paths = candidates.size ? await readPaths([...candidates.keys()], data.revision, () => own === searchSequence) : [];
    if (!paths || own !== searchSequence) return;
    searchProjection ??= {revision: data.revision, paths: new Map(), complete: false};
    if (searchProjection.revision !== data.revision) return;
    searchProjection.complete = data.complete;
    for (const path of paths) searchProjection.paths.set(path.name, {...path, hit: candidates.get(path.name)});
    for (const candidate of data.results) {
      const details = [
        candidate.parent, candidate.summary, ...candidate.matched.map(hit => [hit.value, hit.alias_note].filter(Boolean).join(" · ")),
      ].filter(Boolean).join("\n");
      const row = entry(candidate.name, details, () => selectProjected(candidate.name));
      row.addEventListener("dblclick", () => void locateHierarchy(candidate.name));
      row.dataset.name = candidate.name;
      row.setAttribute("aria-current", String(candidate.name === state.selected?.name));
      searchItems.append(row);
    }
    searchStatus.textContent = data.ambiguous_terms.length
      ? data.ambiguous_terms.map(term => `${term.query} 有 ${term.count} 个精确候选`).join(" · ")
      : searchItems.childElementCount ? "" : "未找到候选。";
    nextSearch = {offset: data.next_offset, revision: data.revision};
    searchMore.hidden = data.next_offset === null;
    if (!state.center && !focusReading) {
      drawProjection();
      if (!offset && !rehydrating && !preserveScene && data.complete && data.results.length === 1) {
        await selectProjected(data.results[0].name);
      }
    }
    return true;
  } catch (error) {
    if (own !== searchSequence) return;
    report(error);
    searchStatus.textContent = error.message;
    if (offset) searchMore.hidden = false;
  }
}

function section(title) {
  const host = element("section", "inspect-section");
  const heading = element("div", "section-heading");
  heading.append(element("h3", "", title));
  host.append(heading);
  return host;
}

function drawFocus(reading) {
  const {target, chain, groups} = reading;
  const parent = chain.at(-2);
  const parentKey = parent ? "node:" + parent.name : "root";
  const targetKey = "node:" + target.name;
  const cards = new Map();
  const edges = [];
  function add(key, row, kind, density, focused = false) {
    const name = row.name;
    cards.set(key, {key, resource: row.path ? {kind, path: row.path} : {kind, name},
      content: {title: row.path || name, type: kind === "Project" ? "项目" : kind, summary: row.summary || row.note,
        aliases: row.aliases?.map(alias => alias.text)},
      presentation: {density}, state: {selected: name === state.selected?.name && kind !== "Project", focused},
      actions: {open: () => row.path ? openFile(row.path) : kind !== "Project" && select(name),
        locate: name && kind !== "Project" ? () => locateHierarchy(name) : null}});
  }
  add(parentKey, parent || {name: projects.get(state.project)}, parent?.type || "Project", "compact");
  add(targetKey, target, target.type, "full", true);
  edges.push({from: parentKey, to: targetKey, kind: "contains"});
  for (const [view, group] of Object.entries(groups)) {
    for (const row of group.items) {
      const key = row.path ? "file:" + row.path : "node:" + row.name;
      if (cards.has(key)) continue;
      add(key, row, row.path ? "File" : row.type || "Module", view === "siblings" ? "compact" : "summary");
      edges.push({from: view === "siblings" ? parentKey : targetKey, to: key, kind: row.path ? "mapping" : "contains"});
    }
  }
  graph.showScene({projectId: state.project, revision: target.revision, elements: [...cards.values()], edges,
    layout: {organization: "focus", roots: [parentKey]}}, "层级定位 · " + target.name);
  const place = get("#graph-completeness");
  place.append(...chain.slice(0, -1).map(node => button(node.name, () => locateHierarchy(node.name))));
  for (const [view, label] of [["siblings", "更多兄弟节点"], ["children", "更多子节点"], ["files", "更多源码"]]) {
    if (groups[view].next != null) place.append(button(label, async event => {
      const previous = event.currentTarget;
      try {
        await loadFocusGroup(reading, view);
        if (focusReading === reading) {
          const focused = document.activeElement === previous;
          drawFocus(reading);
          if (focused) restoreFocus([...place.querySelectorAll("button")].find(control => control.textContent === label),
            get("#graph-stage"));
        }
      } catch (error) {
        if (focusReading === reading) report(error);
      }
    }));
  }
  returnButton.textContent = searchProjection ? "返回搜索汇总" : "返回项目结构";
}

async function loadFocusGroup(reading, view) {
  const group = reading.groups[view];
  if (group.busy || group.next == null) return;
  const {target, chain} = reading;
  const parent = chain.at(-2);
  const root = view === "siblings" && !parent;
  const type = view === "siblings" ? "children" : view;
  group.busy = true;
  try {
    const data = await call(root ? "project" : "inspect", {revision: target.revision, offset: group.next,
      ...(root ? {} : {view: type, name: view === "siblings" ? parent.name : target.name})});
    if (!data || reading !== focusReading || reading.intent !== focusSequence) return;
    group.items.push(...data[root ? "modules" : type]);
    group.next = data.next_offset;
  } finally {
    group.busy = false;
  }
}

async function locateHierarchy(name, {reveal = true, counts = null} = {}) {
  if (workspace.dataset.surface !== "graph") {
    graphJump = {project: state.project, name, locate: true};
    changeProject(state.project);
    return;
  }
  const intent = ++focusSequence;
  const epoch = state.epoch;
  const live = () => state.epoch === epoch && focusSequence === intent;
  try {
    const target = await select(name);
    if (!target || !live()) return;
    const paths = await readPaths([target.name], target.revision, live);
    if (!paths || !live()) return;
    if (!focusReading && !state.center && searchProjection) projectionViewport = graph.viewport();
    state.center = null;
    const reading = {target, chain: paths[0].nodes, intent, groups: {
      siblings: {items: [], next: 0}, children: {items: [], next: 0},
      files: {items: [], next: target.type === "Concept" ? 0 : null},
    }};
    focusReading = reading;
    const views = Object.keys(reading.groups);
    const results = await Promise.allSettled(views.map(async view => {
      const group = reading.groups[view];
      await loadFocusGroup(reading, view);
      while (live() && group.next != null && group.items.length < (counts?.[view] || 0)) await loadFocusGroup(reading, view);
    }));
    if (!live()) return;
    drawFocus(reading);
    if (reveal) graph.reveal("node:" + target.name, true);
    const failed = results.find(result => result.status === "rejected");
    if (failed) report(failed.reason);
  } catch (error) {
    if (live()) {
      if (focusReading?.intent === intent) drawFocus(focusReading);
      report(error);
    }
  }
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
      const related = entry(label, [row.summary, row.note].filter(Boolean).join("\n"), () => select(row.name));
      related.addEventListener("dblclick", () => void locateHierarchy(row.name));
      host.append(related);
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

async function select(name, revision) {
  if (workspace.dataset.surface === "work") {
    graphJump = {project: state.project, name};
    changeProject(state.project);
    return;
  }
  if (health.isBusy() || (name !== state.selected?.name && !editor.canLeave(false))) return;
  const serial = ++state.selection;
  try {
    const card = await call("inspect", {name, revision});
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
    locateButton.disabled = focusButton.disabled = false;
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
  const activeFocus = focusReading;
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
      locateButton.disabled = focusButton.disabled = true;
      graph.mark(null);
    }
  }
  if (epoch !== state.epoch) return;
  if (state.center) {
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
  if (lastSearch) {
    const scroll = searchResults.scrollTop;
    const count = searchItems.childElementCount;
    const criteria = lastSearch;
    if (await search(0, criteria, true)) {
      while (epoch === state.epoch && lastSearch?.query === criteria.query &&
          searchItems.childElementCount < count && nextSearch?.offset != null) {
        if (!await search(nextSearch.offset, criteria, true)) break;
      }
    }
    searchResults.scrollTop = scroll;
  }
  if (epoch === state.epoch && activeFocus && focusReading === activeFocus) {
    const name = renamed(activeFocus.target.name);
    const deleted = changes.some(change => change.op === "delete" &&
      (change.name === name || activeFocus.chain.some(node => node.name === change.name)));
    if (deleted) {
      focusReading = null;
      if (searchProjection) drawProjection();
      else graph.clearCenter();
      report(new Error("原层级定位目标已删除。"));
    } else {
      await locateHierarchy(name, {reveal: false, counts: Object.fromEntries(
        Object.entries(activeFocus.groups).map(([key, group]) => [key, group.items.length]))});
    }
  }
  if (epoch === state.epoch) {
    updateTab();
    health.refresh();
  }
  await refreshStructure;
}

focusButton.addEventListener("click", () => {
  if (!state.selected) return;
  if (!state.center && !focusReading && searchProjection) projectionViewport = graph.viewport();
  focusReading = null;
  focusSequence++;
  state.center = state.selected.name;
  graph.center(state.selected);
  returnButton.textContent = searchProjection ? "返回搜索汇总" : "返回项目结构";
  updateTab();
});
locateButton.addEventListener("click", () => {
  if (state.selected) void locateHierarchy(state.selected.name);
});
returnButton.addEventListener("click", () => {
  state.center = focusReading = null;
  focusSequence++;
  if (searchProjection && returnButton.textContent === "返回搜索汇总") {
    drawProjection();
    if (projectionViewport) graph.setViewport(...projectionViewport);
  } else if (searchProjection) {
    clearSearch();
  } else graph.clearCenter();
  updateTab();
  get("#graph-stage").focus({preventScroll: true});
});
sourceButton.addEventListener("click", () => openFile());
get("#project-reload").addEventListener("click", () => {
  if (navigatorMode === "work" || instances.current()?.kind === "work") void work.refresh();
  instances.reload();
});
function showWorkDirectory() {
  revealPane("left");
  showNavigator("work");
}
workButton.addEventListener("click", showWorkDirectory);
navWork.addEventListener("click", showWorkDirectory);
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
const currentViewport = () => !workTree.hidden ? workTree : !filesTree.hidden ? filesTree : tree.hidden ? searchResults : tree;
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
for (const target of [scrollHost, get("#tree-roots"), get("#file-roots"), workTree, searchItems, searchStatus, searchMore]) directoryObserver.observe(target);
for (const viewport of [tree, searchResults, filesTree, workTree]) viewport.addEventListener("scroll", syncDirectoryThumb, {passive: true});
new MutationObserver(syncDirectoryThumb).observe(workTree, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"]});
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
  if (workspace.dataset.surface === "file-reverse") changeProject(state.project);
  else if (workspace.dataset.surface === "work" && !get("#tree-roots").childElementCount) void roots();
});
navFiles.addEventListener("click", () => {
  revealPane("left");
  showNavigator("files");
});
navSearch.addEventListener("click", () => {
  revealPane("left");
  if (workspace.dataset.surface === "file-reverse") {
    showNavigator("directory");
    focusSearchOnMount = true;
    changeProject(state.project);
    return;
  }
  if (!filesTree.hidden || !workTree.hidden) showNavigator(lastSearch ? "search" : "directory");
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
  if (restoreDevReading()) return;
  if (data.projects.length) return changeProject(data.projects[0].project_id);
  get("#workspace-empty").hidden = false;
  report(new Error("请先用 project add 登记项目。"));
}).catch(report);

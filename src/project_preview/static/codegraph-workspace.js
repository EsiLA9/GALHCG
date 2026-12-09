import {attachScrollThumb, button, element, folderAction, restoreFocus} from "./workbench-controls.js";
import {graphView} from "./graph-view.js";
import {conceptDirectory} from "./concept-directory.js";
import {pathScene} from "./graph-renderer.js";
import {workbenchLayout} from "./workbench-layout.js";
import {sourceView} from "./source-view.js";
import {graphEditor} from "./graph-editor.js";
import {graphHealthPanel} from "./graph-health.js";
import {fileReverse} from "./file-reverse.js";
import {readWork, workDirectory} from "./work-monitor.js";
import {isMarkdown, readMarkdown} from "./work-markdown.js";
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
let structureFromSearch = false;
let searchProjection = null;
let projectionViewport = null;
let nextSearch = null;
let lastSearch = null;
let directorySequence = 0;
let inspectorPages = {};
let pendingReads = new AbortController();
let rehydrating = false;
const projects = new Map();
const projectRoots = new Map();
const cache = readingCache();
const markdownCache = readingCache(32, 8 * 1024 * 1024);
const workspace = get("#workspace");
const instanceContent = get("#instance-content");
const workButton = get("#project-work");
const workLocateButton = get("#work-locate");
const workWidthButton = get("#work-width");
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
let markdownReading;
let navigatorMode = "directory";
let graphJump;
let focusSearchOnMount = false;
const newButton = get("#instance-new");
const inspectorScroll = get("#inspector-scroll");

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
  viewport: filesTree, roots: get("#file-roots"), toast: showToast, readDirectory,
  open: openFileReverse,
  openMarkdown,
});
const work = workDirectory({
  host: workTree, open: openWork,
  request: (project_id, args, signal) => request("work-monitor", {...args, project_id}, signal),
  readDirectory,
  async readTree(project_id, path, version, signal) {
    const data = await request("initiative-tree", {project_id, path, version}, signal);
    if (!data.ok) throw new Error(data.message);
    return data;
  },
  openFile: openReadingFile, openMarkdown, openReverse: openFileReverse,
  activeWork: () => instances.current()?.kind === "work" && instances.current().ref.view !== "archive_task",
});

async function request(route, body, signal) {
  const response = await fetch("/api/" + route, {
    method: "POST", headers: {"Content-Type": "application/json", "X-Local-UI-Token": token},
    body: JSON.stringify(body), signal,
  });
  return response.json();
}

async function readDirectory(project_id, path, offset, signal) {
  const data = await request("directory", {path, offset, project_id}, signal);
  if (!data.ok) throw new Error(data.message);
  return data;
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

function openFile(path, symbol, {origin = document.activeElement, resume = null, mapping} = {}) {
  if (health.isBusy() || !editor.canLeave(false)) return false;
  state.selection++;
  if (!resume) health.reset(false);
  revealPane("right");
  file.open(path, symbol, {origin, resume, mapping});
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

const graph = graphView({call, locate: locateHierarchy, openGraphCard, cancelLocate: () => { focusSequence++; },
  report, revision: () => state.revision, useRevision});
const concepts = conceptDirectory({
  viewport: tree, roots: get("#tree-roots"), request, locate: locateHierarchy, report,
  select: name => {
    if (workspace.dataset.surface === "graph") return select(name, state.revision, {quiet: true});
    return true;
  },
  onInteract(choose) {
    directorySequence++;
    if (choose) state.selection++;
  },
});
const editor = graphEditor({host: get("#workspace-dialogs"), call, revision: () => state.revision,
  committed: afterCommit, fallbackFocus: inspectorFocus});
const health = graphHealthPanel({host: get("#workspace-dialogs"), call, selected: () => state.selected, select,
  committed: afterCommit, showFile: openFile, fallbackFocus: inspectorFocus});
const createButton = get("#create-node");
const healthButton = get("#graph-health");
createButton.addEventListener("click", () => openEditor("create", state.selected));
healthButton.addEventListener("click", () => openHealth());

async function roots() {
  try {
    const data = await call("project");
    if (!data || (state.revision !== null && data.revision < state.revision)) return;
    useRevision(data);
    await Promise.all([graph.setRoots(data), concepts.mount(data)]);
    return true;
  } catch (error) {
    report(error);
  }
}

function showNavigator(mode) {
  navigatorMode = mode;
  const workWasHidden = workTree.hidden;
  concepts.show(mode === "directory");
  searchResults.hidden = mode !== "search";
  filesTree.hidden = rootFileAction.hidden = mode !== "files";
  workTree.hidden = mode !== "work";
  searchForm.hidden = mode === "files" || mode === "work";
  navDirectory.setAttribute("aria-pressed", String(mode === "directory"));
  navSearch.setAttribute("aria-pressed", String(mode === "search"));
  navFiles.setAttribute("aria-pressed", String(mode === "files"));
  navWork.setAttribute("aria-pressed", String(mode === "work"));
  navigatorTitle.textContent = mode === "files" ? "项目文件" : mode === "work" ? "工作目录" : "概念目录";
  if (mode === "files" && state.project) void files.show();
  if (mode === "work" && workWasHidden) void work.show();
}

function clearSearch(showDirectory = true) {
  searchSequence++;
  nextSearch = null;
  lastSearch = searchProjection = projectionViewport = null;
  state.center = null;
  structureFromSearch = false;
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
    structureFromSearch,
    projectionViewport,
    graph: graph.capture(), inspectorTop: inspectorScroll.scrollTop,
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
  structureFromSearch = Boolean(saved.structureFromSearch);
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
  if (structureFromSearch && searchProjection && !state.center) {
    returnButton.hidden = false;
    returnButton.textContent = "返回搜索汇总";
  }
  if (saved.search.args && !saved.center) await graph.restoreCanvas(saved.graph, live);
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
  markdown: {
    surface: "work",
    icon: "M5 3h9l5 5v13H5zM14 3v6h5",
    title: ({ref}) => (projects.get(ref.project) || ref.project) + " · " + ref.path.split("/").at(-1),
    capture: () => markdownReading?.(),
    restore(instance, {live, signal}) {
      const anchor = instance.anchor ?? (typeof instance.reading === "string" ? instance.reading : null);
      instance.anchor = null;
      markdownReading = readMarkdown({
        center: get("#work-center"), ref: instance.ref, anchor, saved: instance.reading, call, live, signal,
        cache: markdownCache, cacheKey: JSON.stringify([instance.ref.project, projectRoots.get(instance.ref.project), instance.ref.path]),
        open(target, anchor) {
          if (target.view) openWork(target.view, target.id);
          else openReadingFile(target.path, anchor);
        },
      });
    },
  },
  work: {
    surface: "work",
    icon: "M4 5h16v15H4zM8 3v4m8-4v4M4 10h16m-12 5 2 2 5-5",
    title: ({ref}) => (projects.get(ref.project) || ref.project) + " · " +
      (ref.id || (ref.view === "overview" ? "公开 Focus" : "读取诊断")),
    capture: () => workReading?.(),
    async restore(instance, {live, signal}) {
      const capture = await readWork({
        center: get("#work-center"), relations: get("#work-relations"), ref: instance.ref,
        saved: instance.reading, call, live, signal, open: openWork,
        openFile: openReadingFile,
        onChange() {
          if (navigatorMode === "work") void work.refresh(false);
          instances.reload();
        },
        onLocatable: () => { if (live()) workLocateButton.disabled = false; },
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
  const workSurface = provider?.surface === "work";
  const targetProject = instance?.ref.project || "";
  const sameProject = targetProject === state.project;
  const mode = navigatorMode;
  const previousSearch = sameProject && mode === "search" && lastSearch
    ? {args: lastSearch, top: searchResults.scrollTop} : null;
  reverseReading = null;
  workReading = null;
  markdownReading = null;
  pendingReads.abort();
  pendingReads = new AbortController();
  const epoch = ++state.epoch;
  const live = () => state.epoch === epoch;
  state.project = targetProject;
  concepts.projectChanged(targetProject);
  files.projectChanged(targetProject);
  work.projectChanged(targetProject);
  workButton.disabled = !targetProject;
  workLocateButton.disabled = true;
  workWidthButton.disabled = !workSurface;
  state.selection++;
  projectSelect.value = state.project;
  locateButton.disabled = focusButton.disabled = returnButton.disabled =
    sourceButton.disabled = createButton.disabled = healthButton.disabled = true;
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
    clearSearch(false);
    graph.reset();
    searchResults.scrollTop = 0;
  }
  clearTimeout(toastTimeout);
  toast.textContent = "";
  report(null);
  workspace.dataset.surface = provider?.surface || "graph";
  instanceContent.replaceChildren();
  instanceContent.hidden = workspace.dataset.surface !== "file-reverse";
  get("#map-panel").hidden = workSurface;
  get("#work-center").hidden = !workSurface;
  get("#work-center").setAttribute("aria-label", instance?.kind === "markdown" ? "Markdown 阅读" : "工作阅读");
  get("#work-relations-scroll").hidden = instance?.kind !== "work";
  get("#project-meta").hidden = workSurface;
  if (!workSurface) get("#work-center").replaceChildren();
  if (instance?.kind !== "work") get("#work-relations").firstElementChild.replaceChildren();
  workspace.hidden = !instance;
  get("#workspace-empty").hidden = Boolean(instance);
  workspace.inert = rehydrating = Boolean(instance) && !workSurface;
  workspace.setAttribute("aria-busy", String(rehydrating));
  if (!instance) return;
  showNavigator(mode);
  if (mode === "work" && !sameProject && provider.surface !== "file-reverse") void work.show();
  if (workSurface) {
    if (mode === "directory" && !get("#tree-roots").childElementCount) void roots();
  }
  const focusSearch = focusSearchOnMount;
  focusSearchOnMount = false;
  try {
    await provider.restore(instance, {live, signal: pendingReads.signal, content: instanceContent});
    if (live() && !workSurface) {
      if (previousSearch && navigatorMode === "search" && !lastSearch) {
        searchBox.value = previousSearch.args.query;
        searchMatch.value = previousSearch.args.match;
        await search(0, previousSearch.args, {railOnly: true});
        if (live()) searchResults.scrollTop = previousSearch.top;
      }
      if (workspace.dataset.surface === "graph" && graphJump?.project === targetProject) {
        const {name, path, symbol, locate, directoryOrigin} = graphJump;
        graphJump = null;
        if (locate) await locateHierarchy(name, {path, directoryOrigin});
        else if (path) openFile(path, symbol);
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
      returnButton.disabled = workspace.dataset.surface !== "graph";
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

workLocateButton.addEventListener("click", () => {
  const instance = instances.current();
  if (instance?.kind !== "work") return;
  const live = directoryLocation();
  showLocatedDirectory("work");
  void work.locate(instance.ref, true, live);
});

workWidthButton.addEventListener("click", () => {
  const full = workspace.toggleAttribute("data-full-work-width");
  workWidthButton.setAttribute("aria-pressed", String(full));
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

function openMarkdown(path, anchor) {
  const existing = instances.recent("markdown", state.project, item => item.ref.path === path);
  if (!existing) return instances.open("markdown", {project: state.project, path}, anchor || null);
  if (anchor) existing.anchor = anchor;
  return instances.activate(existing, true, Boolean(anchor));
}

function openReadingFile(path, anchor) {
  if (isMarkdown(path)) return openMarkdown(path, anchor);
  graphJump = {project: state.project, path, symbol: anchor?.length <= 160 ? anchor : undefined};
  changeProject(state.project);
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
  if (instances.open("search", ref, saved)) showNavigator("search");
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

function directoryLocation() {
  const intent = ++directorySequence;
  const epoch = state.epoch;
  return () => epoch === state.epoch && intent === directorySequence;
}

function showLocatedDirectory(mode) {
  if (workspace.dataset.layout === "focus") setLayout("browse");
  revealPane("left");
  showNavigator(mode);
}

async function locateInDirectory(name, {path, revision, chain, live = directoryLocation()} = {}) {
  try {
    if (!Number.isInteger(revision)) revision = (await call("project"))?.revision;
    if (!live() || !Number.isInteger(revision)) return;
    if (!chain) chain = (await readPaths([name], revision, live))?.[0]?.nodes;
    if (!live()) return;
    if (!concepts.hasRevision(revision)) {
      const project = await call("project", {revision});
      if (!project || !live()) return;
      await concepts.mount(project);
    }
    if (!live()) return;
    if (!concepts.hasRevision(revision)) {
      showToast("概念目录已更新，请重试定位。", "error");
      return;
    }
    const names = chain?.map(node => node.name) || [];
    const row = names.length && live() ? await concepts.findPath(names, path, live) : null;
    if (!live()) return;
    if (!row) {
      showToast("无法在概念目录定位 " + (path || name) + "。", "error");
      return;
    }
    showLocatedDirectory("directory");
    concepts.activate({name: names.at(-1), path}, row);
  } catch (error) {
    if (live()) showToast(error.message, "error");
  }
}

function drawProjection() {
  if (!searchProjection) return;
  const {revision, paths, complete} = searchProjection;
  graph.showScene(pathScene({projectId: state.project, revision, projectName: projects.get(state.project),
    paths: [...paths.values()], pick: name => selectProjected(name, true), locate: locateHierarchy,
    selected: state.selected?.name}),
  "搜索汇总", paths.size ? `已加载 ${paths.size} 项${complete ? "" : " · 还有结果"}` : "未找到候选。");
  returnButton.textContent = "返回项目结构";
}

async function selectProjected(name, syncDirectory = false) {
  const directoryLive = syncDirectory ? directoryLocation() : null;
  focusSequence++;
  const selection = await select(name, searchProjection?.revision);
  if (!selection || !searchProjection || state.center || structureFromSearch) return;
  graph.reveal("node:" + selection.name);
  const serial = state.selection;
  if (directoryLive?.()) await locateInDirectory(selection.name, {revision: selection.revision,
    live: () => directoryLive() && state.selection === serial,
  });
}

async function search(offset = 0, criteria = lastSearch && offset ? lastSearch : null,
                      {preserveScene = false, railOnly = false} = {}) {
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
      structureFromSearch = false;
      focusSequence++;
      projectionViewport = null;
      graph.clearCenter();
    }
  }
  if (!rehydrating) showNavigator("search");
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
    if (!railOnly && !state.center && !structureFromSearch) {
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

async function openGraphCard(name, path) {
  const directoryLive = directoryLocation();
  const intent = ++focusSequence;
  const at = state.revision;
  if (!(path ? openFile(path) : await select(name, at))) return;
  const selection = state.selection;
  const live = () => directoryLive() && intent === focusSequence && selection === state.selection && state.revision === at;
  if (live()) await locateInDirectory(name, {path, revision: at, live});
}

async function locateHierarchy(name, {card, path, directoryOrigin} = {}) {
  if (workspace.dataset.surface !== "graph") {
    graphJump = {project: state.project, name, path, locate: true, directoryOrigin};
    changeProject(state.project);
    return;
  }
  if (health.isBusy() || (name !== state.selected?.name && !editor.canLeave(false))) return;
  const intent = ++focusSequence;
  const directoryLive = directoryLocation();
  const epoch = state.epoch;
  const at = state.revision;
  const selection = state.selection;
  const current = () => state.epoch === epoch && state.revision === at && focusSequence === intent &&
    (!directoryOrigin || directoryLive());
  const live = () => current() && state.selection === selection;
  try {
    const chain = (await readPaths([name], at, live))?.[0]?.nodes;
    if (!live()) return;
    const fromSearch = searchProjection && !state.center && !structureFromSearch;
    const previousViewport = fromSearch && graph.viewport();
    if (!await graph.locateInStructure(chain, path, live)) {
      if (live()) showToast("无法在层级图定位 " + (path || name) + "。", "error");
      return;
    }
    if (!live()) return;
    if (fromSearch) projectionViewport = previousViewport;
    structureFromSearch = Boolean(searchProjection);
    state.center = null;
    returnButton.hidden = !structureFromSearch;
    returnButton.textContent = structureFromSearch ? "返回搜索汇总" : "返回项目结构";
    const keepInspector = directoryOrigin
      ? state.selected?.name === name && (path || (!file.isOpen() && !health.isOpen()))
      : path && file.isOpen() || card === state.selected && card?.name === name;
    if (!keepInspector && !await select(name, at, {quiet: Boolean(directoryOrigin)})) return;
    if (!current()) return;
    if (directoryOrigin) {
      if (path) openFile(path, undefined, {origin: directoryOrigin, mapping: name});
      else {
        if (workspace.dataset.layout !== "three") setLayout("three");
        revealPane("right");
        inspectorScroll.scrollTop = 0;
        if ([directoryOrigin, document.body].includes(document.activeElement)) restoreFocus(...inspectorFocus());
      }
    }
    const selected = state.selection;
    await locateInDirectory(name, {path, revision: at, chain,
      live: () => current() && directoryLive() && state.selection === selected,
    });
  } catch (error) {
    if (live()) showToast(error.message, "error");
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
  editing.append(button("在概念目录定位", () => locateHierarchy(card.name, {card}), "quiet-button"));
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
      const locateFile = button("在目录定位", () => locateHierarchy(card.name, {card, path: row.path}));
      locateFile.setAttribute("aria-label", "在概念目录定位 " + row.path);
      symbols.append(locateFile, button("编辑映射", () => openEditor("map", card, row)),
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

async function select(name, revision, {quiet = false} = {}) {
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
    if (jumpFromTool && !quiet) setLayout("three");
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
    if (jumpFromTool && !quiet) restoreFocus(...inspectorFocus());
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
  const refreshTree = concepts.applyTree(result.revision, changes);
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
    if (await search(0, criteria, {preserveScene: true})) {
      while (epoch === state.epoch && lastSearch?.query === criteria.query &&
          searchItems.childElementCount < count && nextSearch?.offset != null) {
        if (!await search(nextSearch.offset, criteria, {preserveScene: true})) break;
      }
    }
    searchResults.scrollTop = scroll;
  }
  if (epoch === state.epoch) {
    updateTab();
    health.refresh();
  }
  await Promise.all([refreshTree, refreshStructure]);
}

focusButton.addEventListener("click", () => {
  if (!state.selected) return;
  if (!state.center && !structureFromSearch && searchProjection) projectionViewport = graph.viewport();
  structureFromSearch = false;
  focusSequence++;
  state.center = state.selected.name;
  graph.center(state.selected);
  graph.reveal("center:" + state.center, true);
  returnButton.textContent = searchProjection ? "返回搜索汇总" : "返回项目结构";
  updateTab();
});
locateButton.addEventListener("click", () => {
  if (state.selected) void locateHierarchy(state.selected.name);
});
returnButton.addEventListener("click", () => {
  state.center = null;
  structureFromSearch = false;
  focusSequence++;
  if (searchProjection && returnButton.textContent === "返回搜索汇总") {
    showNavigator("search");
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
  directorySequence++;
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

const {setLayout, revealPane} = workbenchLayout({
  workspace,
  sourceInspector: get("#source-inspector"),
  sourceOpen: () => file.isOpen(),
  updateSourceCloseLabel: () => file.updateCloseLabel(),
});

attachScrollThumb(get(".directory-scroll"));
attachScrollThumb(get("#work-relations-scroll"));

navDirectory.addEventListener("click", () => {
  directorySequence++;
  revealPane("left");
  showNavigator("directory");
  if (workspace.dataset.surface === "file-reverse") changeProject(state.project);
  else if (workspace.dataset.surface === "work" && !get("#tree-roots").childElementCount) void roots();
});
navFiles.addEventListener("click", () => {
  directorySequence++;
  revealPane("left");
  showNavigator("files");
});
navSearch.addEventListener("click", () => {
  directorySequence++;
  revealPane("left");
  if (workspace.dataset.surface === "file-reverse") {
    showNavigator("directory");
    focusSearchOnMount = true;
    changeProject(state.project);
    return;
  }
  if (lastSearch && searchBox.value.trim() === lastSearch.query && searchMatch.value === lastSearch.match) {
    showNavigator("search");
    searchBox.focus();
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
    projectRoots.set(project.project_id, project.root);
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

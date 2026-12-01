import {button, element, graphView} from "./graph-view.js";
import {sourceView} from "./source-view.js";
import {graphEditor} from "./graph-editor.js";
import {graphHealthPanel} from "./graph-health.js";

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

function report(error) {
  message.textContent = error ? error.message : "";
}

async function request(route, body) {
  const response = await fetch("/api/" + route, {
    method: "POST", headers: {"Content-Type": "application/json", "X-Local-UI-Token": token},
    body: JSON.stringify(body),
  });
  return response.json();
}

async function call(route, args = {}) {
  const epoch = state.epoch;
  const data = await request(route, {project_id: state.project, ...args});
  if (epoch !== state.epoch) return null;
  if (!data.ok) {
    const error = new Error(data.message);
    error.code = data.error;
    error.data = data;
    throw error;
  }
  return data;
}

const file = sourceView(call, report);
function useRevision(data) {
  state.revision = data.revision;
  get("#project-meta").textContent = "修订 " + data.revision + (data.root_available ? "" : " · 源码离线");
}

const graph = graphView({call, select, showFile: file.open, report, revision: () => state.revision, useRevision});
const editor = graphEditor({host: get("#workspace-dialogs"), call, revision: () => state.revision, committed: afterCommit});
const health = graphHealthPanel({host: get("#workspace-dialogs"), call, selected: () => state.selected, select,
  committed: afterCommit, showFile: file.open});
const createButton = button("新增节点", () => editor.open("create", state.selected), "ribbon-tool");
const healthButton = button("图健康", () => { if (editor.canLeave()) health.open(); }, "ribbon-tool");
createButton.disabled = true;
healthButton.disabled = true;
get("#workspace-actions").append(createButton, healthButton);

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
  } catch (error) {
    report(error);
    if (control) control.disabled = false;
  }
}

function clearSearch() {
  searchSequence++;
  nextSearch = null;
  searchResults.hidden = true;
  get("#concept-tree").hidden = false;
  clearSearchButton.hidden = true;
  searchMore.hidden = true;
}

async function changeProject(projectId) {
  if (!editor.canLeave()) {
    projectSelect.value = state.project;
    return;
  }
  state.project = projectId;
  state.epoch++;
  state.selection++;
  state.selected = null;
  state.center = null;
  state.revision = null;
  focusButton.disabled = true;
  sourceButton.disabled = !projectId;
  createButton.disabled = !projectId;
  healthButton.disabled = !projectId;
  inspector.replaceChildren();
  inspector.hidden = true;
  get("#inspector-empty").hidden = false;
  get("#project-meta").textContent = "";
  searchBox.value = "";
  searchBox.disabled = !projectId;
  clearSearch();
  file.reset();
  health.reset();
  graph.reset();
  report(null);
  if (projectId) await roots();
}

function entry(title, details, action) {
  const row = button("", action, "codegraph-entry");
  row.append(element("strong", "", title));
  if (details) row.append(element("small", "", details));
  return row;
}

async function search(offset = 0) {
  const query = searchBox.value.trim();
  if (!query || !state.project) {
    clearSearch();
    return;
  }
  const own = ++searchSequence;
  const args = {query, match: searchMatch.value, offset};
  if (offset) args.revision = nextSearch?.revision;
  if (!offset) searchItems.replaceChildren();
  searchResults.hidden = false;
  clearSearchButton.hidden = false;
  get("#concept-tree").hidden = true;
  searchMore.hidden = true;
  searchStatus.textContent = "查询中…";
  try {
    const data = await call("search", args);
    if (!data || own !== searchSequence) return;
    for (const candidate of data.results) {
      const details = [
        candidate.parent, candidate.summary, ...candidate.matched.map(hit => [hit.value, hit.alias_note].filter(Boolean).join(" · ")),
      ].filter(Boolean).join("\n");
      searchItems.append(entry(candidate.name, details, () => select(candidate.name)));
    }
    searchStatus.textContent = data.ambiguous_terms.length
      ? data.ambiguous_terms.map(term => `${term.query} 有 ${term.count} 个精确候选`).join(" · ")
      : searchItems.childElementCount ? "" : "未找到候选。";
    nextSearch = {offset: data.next_offset, revision: data.revision};
    searchMore.hidden = data.next_offset === null;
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
  const restore = inspector.contains(document.activeElement);
  const head = element("div", "inspect-head");
  const title = element("h2", "", card.name);
  title.tabIndex = -1;
  head.append(element("span", "type-mark", card.type), title);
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
        void search();
      }));
    }
    head.append(aliases);
  }
  const editing = element("div", "codegraph-actions");
  for (const [action, caption] of [
    ["node", "编辑节点"], ["delete", "删除节点"], ["link", "添加关系"],
    ...(card.type === "Concept" ? [["map", "添加映射"]] : []),
  ]) editing.append(button(caption, () => editor.open(action, card), "quiet-button"));
  if (card.type === "Concept" && card.files?.length) {
    editing.append(button("显式复核", () => { if (editor.canLeave()) void health.review(card); }, "quiet-button"));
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
      host.append(entry(row.path, [...row.roles, row.note].filter(Boolean).join(" · "), () => file.open(row.path)));
      const symbols = element("div", "codegraph-actions");
      for (const symbol of row.symbols) symbols.append(button(symbol, () => file.open(row.path, symbol)));
      symbols.append(button("编辑映射", () => editor.open("map", card, row)),
                     button("解绑源码", () => editor.open("unmap", card, row)));
      host.append(symbols);
    } else {
      const label = view === "relations" ? groupLabels[row.direction] + " · " + row.name : row.name;
      host.append(entry(label, [row.summary, row.note].filter(Boolean).join("\n"), () => select(row.name)));
      if (view === "relations") {
        const from = row.direction === "incoming" ? row.name : card.name;
        const to = row.direction === "incoming" ? card.name : row.name;
        const context = {from, to, relation: row.direction === "undirected" ? "related_to" : "depends_on", note: row.note};
        const controls = element("div", "codegraph-actions");
        controls.append(button("编辑关系", () => editor.open("link", card, context)),
                        button("移除关系", () => editor.open("unlink", card, context)));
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
    const control = button("更多", async () => {
      control.disabled = true;
      try {
        const data = await call("inspect", {name: card.name, view, offset, revision: card.revision});
        if (!data || state.selected !== card) return;
        control.remove();
        data[view].forEach(row => add(view, row));
        if (data.next_offset !== null) continuation(view, data.next_offset);
      } catch (error) {
        report(error);
        control.disabled = false;
      }
    });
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
  if (name !== state.selected?.name && !editor.canLeave()) return;
  const serial = ++state.selection;
  try {
    const card = await call("inspect", {name});
    if (!card || serial !== state.selection) return;
    state.selected = card;
    graph.mark(card.name);
    focusButton.disabled = false;
    renderInspector(card);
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
        graph.center(card, false);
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
    report(null);
    health.refresh();
  }
  await refreshStructure;
}

focusButton.addEventListener("click", () => {
  if (!state.selected) return;
  state.center = state.selected.name;
  graph.center(state.selected);
});
returnButton.addEventListener("click", () => {
  state.center = null;
  graph.clearCenter();
  get("#graph-stage").focus({preventScroll: true});
});
sourceButton.addEventListener("click", () => file.open());
get("#project-reload").addEventListener("click", () => changeProject(state.project));
projectSelect.addEventListener("change", () => changeProject(projectSelect.value));
get("#concept-search-form").addEventListener("submit", event => { event.preventDefault(); void search(); });
searchMatch.addEventListener("change", () => { if (searchBox.value.trim()) void search(); });
clearSearchButton.addEventListener("click", () => { searchBox.value = ""; clearSearch(); searchBox.focus(); });
searchMore.addEventListener("click", () => { if (nextSearch?.offset != null) void search(nextSearch.offset); });

for (const [id, variable, direction, initial] of [
  ["navigator-grip", "--navigator-width", 1, 258], ["inspector-grip", "--inspector-width", -1, 368],
]) {
  const grip = get("#" + id);
  const workspace = get("#workspace");
  let width = initial;
  const resize = next => {
    width = Math.max(0, Math.min(Math.max(180, workspace.clientWidth - 280), next < 24 ? 0 : next));
    workspace.style.setProperty(variable, width + "px");
    grip.setAttribute("aria-valuenow", width);
  };
  let anchor = null;
  grip.addEventListener("pointerdown", event => {
    anchor = [event.clientX, width];
    grip.setPointerCapture(event.pointerId);
  });
  grip.addEventListener("pointermove", event => {
    if (anchor) resize(anchor[1] + direction * (event.clientX - anchor[0]));
  });
  grip.addEventListener("lostpointercapture", () => { anchor = null; });
  grip.addEventListener("keydown", event => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight" || event.key === "Home") {
      event.preventDefault();
      resize(event.key === "Home" ? initial : Math.max(30, width + direction * (event.key === "ArrowLeft" ? -24 : 24)));
    }
  });
}

request("projects", {}).then(data => {
  if (!data.ok) throw new Error(data.message);
  for (const project of data.projects) {
    const option = element("option", "", project.name);
    option.value = project.project_id;
    projectSelect.append(option);
  }
  projectSelect.disabled = !data.projects.length;
  if (data.projects.length) return changeProject(projectSelect.value);
  report(new Error("请先用 project add 登记项目。"));
}).catch(report);

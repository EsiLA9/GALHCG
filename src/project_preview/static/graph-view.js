import {button, directoryRow, element, markDirectoryRow, restoreFocus} from "./workbench-controls.js";
import {graphRenderer} from "./graph-renderer.js";

const treeIcons = {
  Module: "M3 6h6l2 2h10v11H3z",
  Concept: "M6 4h12v16H6zM9 8h6m-6 4h6m-6 4h4",
};
const edgeNames = {parent: "父节点", children: "子节点", used_by: "被依赖", depends_on: "依赖", related_to: "相关", files: "源码"};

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

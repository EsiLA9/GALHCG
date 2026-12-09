import {button} from "./workbench-controls.js";
import {graphRenderer} from "./graph-renderer.js";

const edgeNames = {parent: "父节点", children: "子节点", used_by: "被依赖", depends_on: "依赖", related_to: "相关", files: "源码"};

export function graphView({call, locate, openGraphCard, cancelLocate, report, revision, useRevision}) {
  const stage = document.querySelector("#graph-stage");
  const canvas = document.querySelector("#graph-canvas");
  const cards = document.querySelector("#graph-nodes");
  const edges = document.querySelector("#graph-edges");
  const status = document.querySelector("#graph-completeness");
  const title = document.querySelector("#selected-title");
  const summary = document.querySelector("#selected-summary");
  const returnButton = document.querySelector("#show-structure");
  let current = null;
  let selected = null;
  let loading = null;
  const renderer = graphRenderer(stage, canvas, cards, edges);
  let external = null;
  let structureViewport = null;
  const structure = structureGraph({renderer, call, openCard: openGraphCard, cancelLocate, revision, useRevision,
    visible: () => !current && !external, selected: () => selected});

  const viewport = () => [renderer.zoom, stage.scrollLeft, stage.scrollTop];

  function rememberStructureViewport() {
    if (!current && !external) structureViewport ??= viewport();
  }

  function mark(name) {
    selected = name;
    renderer.mark(name);
  }

  function setRoots(project) {
    if (!current) {
      title.textContent = project.name;
      summary.textContent = "";
    }
    return structure.setRoots(project);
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
        actions: {open: () => openGraphCard(data.name || current.name, data.path),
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
    rememberStructureViewport();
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
    rememberStructureViewport();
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
    if (structureViewport) renderer.setViewport(...structureViewport);
    structureViewport = null;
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
    mark, center, setRoots, clearCenter, showScene,
    reveal: renderer.reveal,
    viewport,
    setViewport: renderer.setViewport,
    refreshStructure: structure.refresh,
    async locateInStructure(chain, path, live) {
      const key = await structure.expandPath(chain, path, live);
      if (!key || !live()) return false;
      if (current || external) clearCenter();
      structure.focus(key);
      renderer.reveal(key, true);
      return true;
    },
    capture() {
      return {
        structure: structure.capture(),
        structureViewport,
        canvas: [stage.scrollLeft, stage.scrollTop],
        zoom: renderer.zoom,
        neighborhood: current ? {...current.pages} : null,
      };
    },
    restore(snapshot, live) {
      structureViewport = snapshot.structureViewport ?? null;
      return structure.restore(snapshot.structure, live);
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
      structureViewport = null;
      renderer.clear();
      status.replaceChildren();
      summary.textContent = "";
      title.textContent = "项目结构";
      structure.reset();
      returnButton.hidden = true;
      renderer.setViewport(1, 0, 0);
    },
  };
}

function structureGraph({renderer, call, openCard, cancelLocate, revision, useRevision, visible, selected}) {
  const branches = new Map();
  let root = null;
  let focusedKey = null;
  let refreshJob = null;
  const nodeKey = name => "node:" + name;
  const fileKey = (owner, path) => JSON.stringify(["file", owner, path]);

  function branchFor(name) {
    if (!branches.has(name)) branches.set(name, {
      open: false, revision: null, children: [], files: [], error: null,
    });
    return branches.get(name);
  }

  async function setRoots(data) {
    if (root?.data.revision === data.revision && root.data.project_id === data.project_id) return loadRoots();
    if (!root) root = {open: true, modules: [], next: null, error: null};
    root.data = data;
    root.modules = [...data.modules];
    root.next = data.next_offset;
    root.error = null;
    draw();
    await loadRoots();
  }

  function sceneElement(item, graphRevision) {
    const {data, branch} = item;
    const current = branch?.revision === graphRevision;
    const empty = !item.root && current && !branch.children.length && !branch.files.length;
    const state = {
      selected: Boolean(!item.root && data.name && data.name === selected()),
      focused: item.key === focusedKey,
      expanded: branch && !empty ? branch.open : null,
      feedback: branch?.open ? branch.error?.message || (branch.job != null ? "加载中…" :
        item.root && !root.modules.length && root.next === null ? "暂无模块" : "") : "",
    };
    const actions = {open: () => void enterCard(item)};
    if (branch) {
      const control = (key, label, visible, run) => ({key, label, visible, run, disabled: branch.job != null});
      actions.collapse = () => {
        cancelLocate();
        void setOpen(item, false);
      };
      actions.controls = [
        control("retry", "重试", branch.open && branch.error, () => void retryBranch(item)),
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

  function nodeItem(data, scene, seen, peers, owner = null) {
    if (data.path) return {data, owner, key: fileKey(owner, data.path), children: []};
    if (seen.has(data.name)) return null;
    seen.add(data.name);
    const branch = branchFor(data.name);
    return {data, branch, peers, key: nodeKey(data.name), children: branch.open && branch.revision === scene.revision
      ? [...branch.children.map(child => nodeItem(child, scene, seen, branch.children)).filter(Boolean),
         ...branch.files.map(file => nodeItem(file, scene, seen, null, data.name))] : []};
  }

  function draw() {
    if (!root || refreshJob?.owner === root || !visible()) return;
    const scene = {projectId: root.data.project_id, revision: root.data.revision, elements: [], edges: [],
      layout: {organization: "hierarchical", roots: ["root"]}};
    const seen = new Set();
    const tree = {data: root.data, branch: root, root: true, key: "root",
      children: root.open ? root.modules.map(entry =>
        nodeItem({...entry, type: "Module"}, scene, seen, root.modules)).filter(Boolean) : []};
    function describe(item) {
      scene.elements.push(sceneElement(item, scene.revision));
      for (const child of item.children) {
        scene.edges.push({from: item.key, to: child.key, kind: child.data.path ? "mapping" : "contains"});
        describe(child);
      }
    }
    describe(tree);
    renderer.render(scene);
  }

  function enterCard(entry) {
    if (entry.root) {
      cancelLocate();
      return setOpen(entry, true);
    }
    focusedKey = entry.key;
    if (entry.branch) void setOpen(entry, true);
    else draw();
    return openCard(entry.owner || entry.data.name, entry.data.path);
  }

  function setOpen(item, open) {
    const {branch} = item;
    if (open) openBranch(branch, item.peers);
    else branch.open = false;
    draw();
    if (open && item.root) return loadRoots();
    if (open && branch.revision !== revision()) return loadBranch(item);
  }

  function openBranch(branch, peers = []) {
    for (const {name} of peers) {
      const peer = branches.get(name);
      if (peer && peer !== branch) peer.open = false;
    }
    branch.open = true;
  }

  async function collect(route, params, field, live) {
    const rows = [];
    let page = await call(route, params);
    if (!page) return null;
    rows.push(...page[field]);
    while (page.next_offset !== null && live()) {
      page = await call(route, {...params, revision: page.revision, offset: page.next_offset});
      if (!page) return null;
      rows.push(...page[field]);
    }
    return {...page, [field]: rows};
  }

  function loadBranch(item) {
    const {data, branch} = item;
    const at = revision();
    if (branch.job?.revision === at) return branch.job.promise;
    const job = branch.job = {revision: at};
    branch.error = null;
    draw();
    const live = () => branches.get(data.name) === branch && branch.job === job && revision() === at;
    job.promise = read();
    return job.promise;

    async function read() {
      try {
        const views = data.type === "Concept" ? ["children", "files"] : ["children"];
        const pages = await Promise.all(views.map(view => collect("inspect", {
          name: data.name, view, revision: at,
        }, view, live)));
        if (!live() || pages.some(page => !page)) return;
        views.forEach((view, index) => { branch[view] = pages[index][view]; });
        branch.revision = at;
      } catch (error) {
        if (live()) branch.error = error;
      } finally {
        if (live()) {
          delete branch.job;
          if (branch.open) draw();
        }
      }
    }
  }

  function loadRoots() {
    const owner = root;
    if (!owner || owner.next === null) return;
    if (owner.job) return owner.job;
    const at = owner.data.revision;
    const live = () => root === owner && owner.data.revision === at && revision() === at;
    owner.error = null;
    owner.job = read();
    draw();
    return owner.job;

    async function read() {
      try {
        const data = await collect("project", {offset: owner.next, revision: at}, "modules", live);
        if (data && live()) {
          owner.modules.push(...data.modules);
          owner.next = data.next_offset;
        }
      } catch (error) {
        if (live()) owner.error = error;
      } finally {
        if (root === owner && owner.data.revision === at) {
          delete owner.job;
          draw();
        }
      }
    }
  }

  async function retryBranch(item) {
    if (item.branch.error?.code === "revision_conflict" || item.root && root.next === null) await refresh();
    else if (item.root) await loadRoots();
    else await loadBranch(item);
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
      if (branch && change.op === "move") branch.open = false;
      if (change.op === "move" || change.op === "delete") {
        for (const cached of branches.values()) {
          cached.children = cached.children.filter(entry => entry.name !== change.name);
        }
      }
    }
    try {
      const data = await collect("project", {}, "modules", () => root === owner && refreshJob === job);
      if (!data || root !== owner || refreshJob !== job || data.revision < revision()) return;
      useRevision(data);
      delete owner.job;
      await setRoots(data);
      const seen = new Set();
      async function update(entry) {
        const branch = branches.get(entry.name);
        if (!branch || (!branch.open && branch.revision == null) || seen.has(entry.name) ||
            root !== owner || refreshJob !== job) return;
        seen.add(entry.name);
        await loadBranch({data: entry, branch});
        if (branch.revision === data.revision) await Promise.all(branch.children.map(update));
      }
      await Promise.all(data.modules.map(entry => update({...entry, type: "Module"})));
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
    setRoots, draw, refresh,
    async expandPath(chain, path, live) {
      const owner = root;
      if (!owner || !chain?.length) return null;
      const at = revision();
      await loadRoots();
      if (!live() || root !== owner || revision() !== at) return null;
      if (owner.error) throw owner.error;
      let entries = owner.modules;
      const route = [];
      for (const node of chain) {
        const entry = entries.find(row => row.name === node.name);
        if (!entry) return null;
        const branch = branchFor(entry.name);
        if (branch.revision !== at) await loadBranch({data: {...entry, type: node.type}, branch});
        if (!live() || root !== owner || revision() !== at) return null;
        if (branch.error) throw branch.error;
        if (branch.revision !== at) return null;
        route.push({branch, peers: entries});
        entries = branch.children;
      }
      if (path && !route.at(-1).branch.files.some(file => file.path === path)) return null;
      owner.open = true;
      for (const {branch, peers} of route) openBranch(branch, peers);
      const name = chain.at(-1).name;
      return path ? fileKey(name, path) : nodeKey(name);
    },
    focus(key) { focusedKey = key; draw(); },
    capture() {
      if (!root) return null;
      return {open: root.open, focusedKey, branches: [...branches]
        .filter(([, branch]) => branch.open || branch.revision != null)
        .map(([name, branch]) => [name, branch.open])};
    },
    async restore(snapshot, live) {
      const owner = root;
      if (!snapshot || !owner) return;
      const wanted = new Map(snapshot.branches.map(entry =>
        Array.isArray(entry) ? [entry[0], Boolean(entry[1])] : [entry, true]));
      const seen = new Set();
      async function restoreBranch(data, peers) {
        if (!live() || !wanted.has(data.name) || seen.has(data.name)) return;
        seen.add(data.name);
        const branch = branchFor(data.name);
        if (wanted.get(data.name)) openBranch(branch, peers);
        await loadBranch({data, branch});
        await Promise.all(branch.children.map(child => restoreBranch(child, branch.children)));
      }
      await Promise.all(owner.modules.map(row => restoreBranch({...row, type: "Module"}, owner.modules)));
      if (live() && root === owner) {
        root.open = snapshot.open;
        focusedKey = snapshot.focusedKey ?? null;
        draw();
      }
    },
    title: () => root?.data.name,
    reset() { root = focusedKey = refreshJob = null; branches.clear(); },
  };
}

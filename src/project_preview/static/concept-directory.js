import {button, directoryIcons, directoryRow, element, markDirectoryRow, restoreFocus, scrollTreeRow} from "./workbench-controls.js";

const treeIcons = {
  Module: "M3 6h6l2 2h10v11H3z",
  Concept: "M6 4h12v16H6zM9 8h6m-6 4h6m-6 4h4",
};

export function conceptDirectory({viewport, roots, request, select, locate, onInteract, report}) {
  const records = new Map();
  const treeRows = new Map();
  const storageKey = "galhcg.concept-directory.v1";
  let owner = null;
  let active = null;
  let top = 0;
  let selection = 0;
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey));
    if (Array.isArray(saved)) for (const [project, snapshot] of saved) records.set(project, snapshot);
  } catch {
    // Storage is optional.
  }

  function fileRow(list, path) {
    return [...list.children].map(item => item.firstElementChild).find(row => row?.dataset.path === path);
  }

  function mark(position) {
    active = position;
    const node = treeRows.get(position?.name);
    const selected = position?.path && node ? fileRow(node.nextElementSibling.lastElementChild, position.path) : node;
    const previous = roots.querySelector(".tree-row.selected");
    if (previous && previous !== selected) markDirectoryRow(previous, false);
    if (selected) markDirectoryRow(selected, true);
  }

  async function activate(position, event, explicit = false) {
    onInteract(true);
    const current = owner;
    const intent = ++selection;
    const {name, path} = position;
    const selected = active?.name === name && active.path === path;
    if (explicit || event.detail > 1 || selected) {
      void locate(name, {path, directoryOrigin: event.currentTarget});
    } else if (path || await select(name)) {
      if (owner === current && intent === selection) mark(position);
    }
  }

  async function read(record, route, args) {
    try {
      const data = await request(route, {...args, project_id: record.project}, record.abort.signal);
      if (owner !== record || record.abort.signal.aborted) return null;
      if (!data.ok) throw new Error(data.message);
      return data;
    } catch (error) {
      if (owner === record && !record.abort.signal.aborted) throw error;
      return null;
    }
  }

  function updateTreeDepth(item, depth) {
    item.firstElementChild.style.setProperty("--tree-depth", depth);
    for (const list of item.children[1]?.children ?? []) {
      for (const child of list.children) {
        if (child.firstElementChild?.classList.contains("tree-row")) updateTreeDepth(child, depth + 1);
      }
    }
  }

  function putTreeRow(list, item) {
    list.append(item);
    const parent = list === roots ? null : list.parentElement.previousElementSibling;
    updateTreeDepth(item, parent ? Number(parent.style.getPropertyValue("--tree-depth")) + 1 : 0);
  }

  const treeCount = list => list.querySelectorAll(":scope > li > .tree-row").length;

  const restorePages = (list, target, live) => findInList(list, () => treeCount(list) >= target, live);

  function appendTreeFiles(list, files) {
    for (const {path} of files) {
      const item = element("li");
      const parent = list.parentElement.previousElementSibling;
      const position = () => ({name: parent.treeEntry.name, path});
      const {row} = directoryRow({
        name: path.split("/").at(-1), icon: directoryIcons.file, hint: path,
        activate: event => activate(position(), event),
        locate: event => activate(position(), event, true),
      });
      row.dataset.type = "File";
      row.dataset.path = path;
      item.append(row);
      putTreeRow(list, item);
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
      const branch = element("div");
      const children = element("ul", "tree-list");
      const files = element("ul", "tree-list");
      const jobs = new Map();
      const {row, toggle, choose} = directoryRow({
        name: entry.name, icon: treeIcons[entry.type] || treeIcons.Concept, hint: entry.summary,
        activate: event => activate({name: entry.name}, event),
        locate: event => activate({name: entry.name}, event, true),
        expandable: entry.has_children || entry.has_files,
        async expand() {
          onInteract();
          if (toggle.getAttribute("aria-expanded") === "true") {
            toggle.setAttribute("aria-expanded", "false");
            branch.hidden = true;
          } else await openBranch();
        },
      });
      row.dataset.type = entry.type || "Concept";
      row.treeEntry = entry;
      row.restoreBranch = async (counts, live) => {
        await openBranch(counts.expanded);
        await restorePages(children, counts.children, live);
        await restorePages(files, counts.files, live);
      };
      row.openTreeBranch = openBranch;
      row.refreshFiles = async () => {
        const count = treeCount(files);
        const record = owner;
        const revision = record.revision;
        if (await loadPage("files", 0, null, true)) {
          await restorePages(files, count, () => owner === record && record.revision === revision && row.isConnected);
        }
      };
      row.syncBranch = syncBranch;
      treeRows.set(entry.name, row);
      branch.append(children, files);
      item.append(row, branch);
      branch.hidden = true;
      putTreeRow(list, item);

      function syncBranch() {
        if (children.dataset.loaded) entry.has_children = Boolean(children.childElementCount);
        if (files.dataset.loaded) entry.has_files = Boolean(files.childElementCount);
        const empty = !entry.has_children && !entry.has_files;
        if (empty) {
          if (document.activeElement === toggle) restoreFocus(choose);
          toggle.setAttribute("aria-expanded", "false");
          branch.hidden = true;
        }
        toggle.classList.toggle("empty", empty);
      }

      async function openBranch(expanded = true) {
        if (toggle.classList.contains("empty")) return;
        if (expanded) {
          toggle.setAttribute("aria-expanded", "true");
          branch.hidden = false;
        }
        if (children.dataset.loaded && (!entry.has_files || files.dataset.loaded)) return;
        toggle.disabled = true;
        try {
          await Promise.all([
            !children.dataset.loaded && loadPage("children", 0),
            entry.has_files && !files.dataset.loaded && loadPage("files", 0),
          ]);
        } finally {
          toggle.disabled = false;
        }
      }

      function loadPage(view, offset, more, replace = false) {
        const record = owner;
        const revision = record.revision;
        const key = JSON.stringify([revision, view, offset, replace]);
        if (jobs.has(key)) return jobs.get(key);
        const job = load().finally(() => jobs.delete(key));
        jobs.set(key, job);
        return job;

        async function load() {
          const list = view === "children" ? children : files;
          const focused = document.activeElement === more;
          if (more) more.disabled = true;
          try {
            const result = await read(record, "inspect", {name: entry.name, view, offset, revision});
            if (!result || record.revision !== revision || treeRows.get(entry.name) !== row) return;
            const replaceControl = focused && [document.body, more].includes(document.activeElement);
            if (replace) list.replaceChildren();
            more?.parentElement.remove();
            if (view === "children") appendTree(list, result.children);
            else appendTreeFiles(list, result.files);
            list.dataset.loaded = "true";
            if (result.next_offset !== null) {
              addMore(list, view === "children" ? "更多子节点" : "更多源码",
                control => loadPage(view, result.next_offset, control));
            }
            syncBranch();
            mark(active);
            if (replaceControl) restoreFocus(list.lastElementChild?.querySelector(".tree-load-more"), choose);
            return true;
          } catch (error) {
            if (owner === record && record.revision === revision && treeRows.get(entry.name) === row) report(error);
          } finally {
            if (more) more.disabled = false;
          }
        }
      }
    }
    mark(active);
  }

  function addMore(list, text, next) {
    const item = element("li");
    const control = button(text, () => control.resumePage(), "text-button tree-load-more");
    let job;
    control.resumePage = () => job ??= Promise.resolve(next(control)).finally(() => { job = null; });
    item.append(control);
    list.append(item);
  }

  function listFor(parent) {
    if (parent === null) return roots;
    const row = treeRows.get(parent);
    if (!row) return null;
    row.treeEntry.has_children = true;
    row.querySelector(".tree-toggle").classList.remove("empty");
    const list = row.nextElementSibling.firstElementChild;
    return list.dataset.loaded ? list : null;
  }

  async function applyTree(revision, changes) {
    if (!owner || owner.revision === null) return;
    owner.revision = revision;
    const refreshFiles = new Set();
    for (const change of changes) {
      const row = treeRows.get(change.name);
      if (change.op === "rename" && row) {
        treeRows.delete(change.name);
        treeRows.set(change.new_name, row);
        row.treeEntry.name = change.new_name;
        if (active?.name === change.name) active = {...active, name: change.new_name};
        const label = row.querySelector(".tree-name");
        label.textContent = label.title = change.new_name;
        row.querySelector(".tree-toggle").setAttribute("aria-label", "展开或收起 " + change.new_name);
        const locate = row.querySelector(".tree-locate");
        locate.title = "展开并定位 " + change.new_name;
        locate.setAttribute("aria-label", locate.title);
      } else if (change.op === "move" && row) {
        const item = row.parentElement;
        const oldList = item.parentElement;
        const target = listFor(change.parent);
        item.remove();
        if (target) putTreeRow(target, item);
        if (oldList && oldList !== roots) oldList.parentElement.previousElementSibling.syncBranch();
      } else if (change.op === "create") {
        const target = listFor(change.parent || null);
        if (target) {
          target.querySelector(".tree-message")?.remove();
          appendTree(target, [{name: change.name, type: change.type, summary: change.summary,
            has_children: false, has_files: Boolean(change.sources?.length)}]);
        }
      } else if (change.op === "delete" && row) {
        const item = row.parentElement;
        const list = item.parentElement;
        for (const child of item.querySelectorAll(".tree-row")) {
          if (child.treeEntry) {
            treeRows.delete(child.treeEntry.name);
            if (active?.name === child.treeEntry.name) active = null;
          }
        }
        item.remove();
        if (list && list !== roots) list.parentElement.previousElementSibling.syncBranch();
      } else if (change.op === "update" && row && "summary" in change) {
        row.treeEntry.summary = change.summary;
        row.querySelector(".tree-select").title = change.summary;
      } else if (row && (change.op === "map" || change.op === "unmap")) {
        refreshFiles.add(row);
      }
    }
    mark(active);
    await Promise.all([...refreshFiles].filter(row => treeRows.get(row.treeEntry.name) === row)
      .map(row => row.refreshFiles()));
  }

  function capture() {
    const branches = [...roots.querySelectorAll(".tree-row")].flatMap(row => {
      if (!row.treeEntry) return [];
      const [children, files] = row.nextElementSibling.children;
      const expanded = !row.nextElementSibling.hidden;
      if (!expanded && !children.dataset.loaded && !files.dataset.loaded) return [];
      return [[row.treeEntry.name, {expanded, children: treeCount(children), files: treeCount(files)}]];
    });
    return {branches, active, top, rootCount: treeCount(roots)};
  }

  function remember() {
    if (owner?.revision != null && !owner.restoring) {
      if (!viewport.hidden && viewport.clientHeight) top = viewport.scrollTop;
      records.set(owner.project, capture());
    }
  }

  function reset(project, revision = null) {
    owner?.abort.abort();
    owner = project ? {project, revision, abort: new AbortController(), restoring: null} : null;
    roots.replaceChildren();
    treeRows.clear();
    active = null;
    top = viewport.scrollTop = 0;
  }

  function addRootPage(record, page, control) {
    control?.parentElement.remove();
    appendTree(roots, page.modules.map(row => ({...row, type: "Module", has_children: true})));
    if (page.next_offset !== null) {
      addMore(roots, "更多顶层模块", async next => {
        next.disabled = true;
        const revision = record.revision;
        try {
          const result = await read(record, "project", {offset: page.next_offset, revision});
          if (!result || record.revision !== revision) return false;
          addRootPage(record, result, next);
          return true;
        } catch (error) {
          report(error);
        } finally {
          next.disabled = false;
        }
      });
    }
  }

  async function mount(page) {
    if (page.project_id !== owner?.project) return;
    if (owner.revision === page.revision) return owner.restoring;
    if (owner.revision > page.revision) return;
    remember();
    reset(page.project_id, page.revision);
    const record = owner;
    const live = () => owner === record;
    addRootPage(record, page);
    if (!page.modules.length) roots.append(element("li", "tree-message", "当前项目还没有节点。"));
    const saved = records.get(record.project);
    if (!Array.isArray(saved?.branches)) return;
    record.restoring = restore().finally(() => { record.restoring = null; });
    return record.restoring;

    async function restore() {
      await restorePages(roots, saved.rootCount, live);
      for (const [name, counts] of saved.branches) {
        if (!live()) return;
        await treeRows.get(name)?.restoreBranch(counts, live);
      }
      if (!live()) return;
      mark(saved.active);
      top = saved.top;
      if (!viewport.hidden && viewport.clientHeight) viewport.scrollTop = top;
    }
  }

  async function findInList(list, find, live) {
    while (live()) {
      const row = find();
      if (row) return row;
      const more = list.lastElementChild?.querySelector(".tree-load-more");
      if (!more || !await more.resumePage()) return null;
    }
    return null;
  }

  async function findPath(names, path, live) {
    const record = owner;
    const revision = record?.revision;
    const current = () => live() && owner === record && record?.revision === revision;
    await record?.restoring;
    let list = roots;
    let row;
    for (const [index, name] of names.entries()) {
      const find = () => {
        const node = treeRows.get(name);
        return node?.parentElement.parentElement === list ? node : null;
      };
      row = await findInList(list, find, current);
      if (!row || !current()) return null;
      if (index < names.length - 1 || path) {
        await row.openTreeBranch();
        list = row.nextElementSibling.firstElementChild;
      }
    }
    if (path && row) {
      list = row.nextElementSibling.lastElementChild;
      row = await findInList(list, () => fileRow(list, path), current);
    }
    return current() ? row : null;
  }

  viewport.addEventListener("scroll", () => {
    if (!viewport.hidden && viewport.clientHeight && !owner?.restoring) top = viewport.scrollTop;
  }, {passive: true});
  window.addEventListener("pagehide", () => {
    remember();
    try { sessionStorage.setItem(storageKey, JSON.stringify([...records])); }
    catch { /* Storage is optional. */ }
  });

  return {
    projectChanged(project) {
      if (project === owner?.project) return;
      remember();
      reset(project);
    },
    mount, applyTree, findPath,
    hasRevision: revision => owner?.revision === revision,
    show(visible) {
      if (!visible && !viewport.hidden && viewport.clientHeight) top = viewport.scrollTop;
      const show = visible && viewport.hidden;
      viewport.hidden = !visible;
      if (show) viewport.scrollTop = top;
    },
    activate(position, row) {
      mark(position);
      scrollTreeRow(viewport, row);
      top = viewport.scrollTop;
    },
  };
}

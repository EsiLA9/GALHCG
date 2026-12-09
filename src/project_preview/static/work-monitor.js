import {button, directoryIcons, directoryRow, element, folderAction, markDirectoryRow, pollVisible, restoreFocus, scrollTreeRow} from "./workbench-controls.js";
import {markdownPanel, renderProjectMarkdown} from "./work-markdown.js";
import {fileTree} from "./file-directory.js";

const groupStates = {active: "有效", deferred: "暂缓", completed: "已结项", retired: "已退役"};
const focusStates = {empty: "未选择", missing: "缺少 Focus 文件", invalid: "Focus 格式无效",
  unreadable: "无法读取 Focus", unresolved: "无法确认 Focus 引用"};
const archiveModes = {hidden: "不显示", grouped: "仅组内", all: "全部"};
const initiativeFolder = item => item.path.slice(0, item.path.lastIndexOf("/"));
function taskOrder(left, right) {
  const a = left.slice(5).replace(/^0+/, "");
  const b = right.slice(5).replace(/^0+/, "");
  return a.length - b.length || a.localeCompare(b) || left.localeCompare(right);
}

function taskName(item) {
  const title = item.title.replace(/^Task\s+[0-9]+\s*·\s*/i, "");
  return title === item.id ? item.id : [item.id, title].join(" · ");
}

export function workDirectory({host, request, open, readDirectory, readTree, openFile, openMarkdown, openReverse, activeWork}) {
  const records = new Map();
  const otherArchive = Symbol("other archive");
  let project;
  let abort;
  let pending;
  let groups;
  let fileBranches;
  let directorySession;
  let archiveAbort;
  let archivePending;
  let record;
  const switcher = element("div", "work-archive-switch");
  switcher.setAttribute("role", "group");
  switcher.setAttribute("aria-label", "归档展示");
  const modes = Object.entries(archiveModes).map(([mode, label]) => {
    const control = button(label, () => void selectArchiveMode(mode), "quiet-button");
    control.dataset.archiveMode = mode;
    switcher.append(control);
    return control;
  });
  const notice = element("p", "tree-message");
  notice.hidden = true;
  const content = element("div");
  let placement = 0;

  function projectChanged(next) {
    if (project === next) return;
    if (record && !host.hidden) record.top = host.scrollTop;
    abort?.abort();
    abort = null;
    archiveAbort?.abort();
    archiveAbort = archivePending = null;
    project = next;
    pending = null;
    directorySession?.abort();
    directorySession = new AbortController();
    content.className = "";
    content.replaceChildren();
    notice.hidden = true;
    host.firstElementChild.replaceChildren(...(next ? [switcher, notice, content] : []));
    record = next ? records.get(next) : null;
    if (next && !record) {
      record = {expanded: new Set(), expandedFiles: new Set(), position: null, top: 0, data: null,
        archiveMode: "hidden", trees: new Map()};
      records.set(next, record);
    }
    if (record) syncModes();
    if (record?.data) render();
    const {signal} = directorySession;
    if (record) pollVisible(signal, async () => {
      if (!host.hidden && record.data && !pending) {
        await syncTrees();
        if (signal.aborted || pending || activeWork()) return;
        try {
          await read({snapshot: record.data.snapshot, limit: 1}, signal);
        } catch (error) {
          if (!signal.aborted && error.code === "snapshot_changed") void refresh(false);
        }
      }
    });
  }

  function directoryFor(owner, path, signal, recheck = false, force = false) {
    let tree = owner.trees.get(path);
    if (!tree) {
      tree = {};
      owner.trees.set(path, tree);
    }
    if (tree.pending) return tree.pending;
    if (tree.data && !recheck) return tree.data;
    const previous = tree.data;
    const projectId = project;
    const request = readTree(projectId, path, previous?.version, signal).then(data => {
      if (signal.aborted) return;
      if (!data.unchanged) {
        tree.data = data;
        tree.readAt = new Date().toLocaleTimeString();
      }
      const recovered = Boolean(tree.error);
      tree.error = null;
      if (previous && (!data.unchanged || recovered || (force && !tree.data.complete))) fileBranches?.get(path)?.();
      return tree.data;
    }).catch(error => {
      if (signal.aborted) return;
      const changed = !tree.error;
      tree.error = error.message;
      if (changed && previous) fileBranches?.get(path)?.();
      return previous;
    }).finally(() => {
      if (tree.pending === request) tree.pending = null;
    });
    tree.pending = request;
    return request;
  }

  async function syncTrees(recheck = true, force = false) {
    const owner = record;
    if (!owner?.data || !directorySession) return;
    const {signal} = directorySession;
    const items = owner.data.initiatives.slice().sort((a, b) =>
      Number(owner.expanded.has(b.id)) - Number(owner.expanded.has(a.id)));
    for (const item of items) {
      if (signal.aborted || (!force && host.hidden)) return;
      const path = initiativeFolder(item);
      if (force) await owner.trees.get(path)?.pending;
      if (signal.aborted) return;
      await directoryFor(owner, path, signal, recheck, force);
    }
  }

  function syncModes() {
    for (const control of modes) {
      control.setAttribute("aria-pressed", String(control.dataset.archiveMode === record.archiveMode));
    }
  }

  function selectArchiveMode(mode) {
    if (!record || record.archiveMode === mode) return archivePending;
    record.archiveMode = mode;
    syncModes();
    if (mode === "hidden") {
      archiveAbort?.abort();
      archiveAbort = archivePending = null;
      record.archive = null;
      record.archiveError = null;
    } else if (!record.archive && !archivePending) {
      return refreshArchive();
    }
    if (record.data) render();
    return archivePending;
  }

  function refreshArchive() {
    if (!record || record.archiveMode === "hidden") return;
    archiveAbort?.abort();
    archiveAbort = new AbortController();
    const {signal} = archiveAbort;
    const owner = record;
    owner.archiveError = null;
    archivePending = (async () => {
      try {
        const data = await read({view: "archive"}, signal);
        for (let next = data.next_offset; next != null;) {
          if (signal.aborted) return;
          const page = await read({view: "archive", offset: next, snapshot: data.snapshot}, signal);
          data.tasks.push(...page.tasks);
          next = page.next_offset;
        }
        if (!signal.aborted) owner.archive = data;
      } catch (error) {
        if (!signal.aborted) {
          owner.archive = null;
          owner.archiveError = error.message;
        }
      } finally {
        if (!signal.aborted) {
          archivePending = null;
          if (owner.data) render();
        }
      }
    })();
    if (owner.data) render();
    return archivePending;
  }

  async function read(args, signal) {
    const result = await request(project, args, signal);
    if (!result.ok) throw Object.assign(new Error(result.message), {code: result.error});
    return result;
  }

  function refresh(force = true) {
    if (!record) return;
    abort?.abort();
    abort = new AbortController();
    const {signal} = abort;
    const owner = record;
    if (!record.data) content.replaceChildren(element("p", "tree-message", "正在读取工作目录…"));
    if (force) void refreshArchive();
    pending = (async () => {
      try {
        const data = await read({}, signal);
        for (let next = data.next_offset; next != null;) {
          if (signal.aborted) return;
          const page = await read({offset: next, snapshot: data.snapshot}, signal);
          data.initiatives.push(...page.initiatives);
          data.ungrouped.push(...page.ungrouped);
          next = page.next_offset;
        }
        if (signal.aborted) return;
        if (owner.data?.root !== data.root) owner.trees.clear();
        const changed = owner.data?.snapshot !== data.snapshot || !host.querySelector(".work-directory-body");
        if (changed) {
          const valid = new Set(data.initiatives.map(initiativeFolder));
          for (const path of owner.trees.keys()) if (!valid.has(path)) owner.trees.delete(path);
        }
        owner.data = data;
        notice.hidden = true;
        if (!host.hidden) owner.top = host.scrollTop;
        if (changed || host.querySelector("[data-work-loading]")) render();
        void syncTrees(true, force);
      } catch (error) {
        if (signal.aborted) return;
        if (owner.data) {
          notice.textContent = "工作目录刷新失败，显示 " + new Date(owner.data.read_at).toLocaleString() + " 读取的内容。";
          notice.hidden = false;
        } else {
          content.className = "";
          content.replaceChildren(element("p", "tree-message", error.message), button("重试读取", () => refresh()));
        }
      } finally {
        if (!signal.aborted) pending = null;
      }
    })();
    return pending;
  }

  const controls = () => host.querySelectorAll("[data-work-position], [data-file-path]");
  const positionOf = control => control?.dataset.workPosition ?? (control?.dataset.filePath && "file:" + control.dataset.filePath);

  function mark(position, scroll = false) {
    if (!record) return;
    record.position = position;
    for (const control of controls()) {
      const current = positionOf(control) === position;
      markDirectoryRow(control.parentElement, current);
      if (current && scroll && !host.hidden) scrollTreeRow(host, control.parentElement);
    }
  }

  function workRow(view, id, group, {actionLabel, ...options}) {
    const position = [view, group || "", id || ""].join(":");
    const activate = () => {
      placement++;
      mark(position);
      open(view, id, group);
    };
    const action = actionLabel ? folderAction(actionLabel, activate) : undefined;
    const {row, choose, toggle} = directoryRow({...options, activate, action});
    choose.dataset.workPosition = position;
    const entry = element("li");
    entry.append(row);
    return {entry, toggle};
  }

  function taskRow(member, group, archived = false) {
    return workRow(archived ? "archive_task" : "task", member.id, group, {
      name: member.item ? taskName(member.item) : member.id, icon: directoryIcons.file, depth: group ? 1 : 0,
      status: archived ? "已归档" : member.item ? member.item.state ?? "状态无效" : "无法定位",
    }).entry;
  }

  function render() {
    const data = record.data;
    const body = document.createDocumentFragment();
    groups = new Map();
    fileBranches = new Map();
    const focused = host.contains(document.activeElement) && positionOf(document.activeElement);
    const list = element("ul", "tree-list");
    const viewingArchive = record.archiveMode !== "hidden";
    const archivedByGroup = new Map(data.initiatives.map(item => [item.id, []]));
    const otherArchived = [];
    for (const item of viewingArchive ? record.archive?.tasks || [] : []) {
      const owners = item.initiatives.filter(id => archivedByGroup.has(id));
      for (const owner of owners) archivedByGroup.get(owner).push(item);
      if (!owners.length) otherArchived.push(item);
    }
    if (!data.configured) body.append(element("p", "tree-message", "工作流未配置。"));
    if (data.configured) {
      list.append(workRow("overview", null, null, {
        name: "公开 Focus", icon: "M4 5h16v15H4zM8 3v4m8-4v4M4 10h16m-12 5 2 2 5-5",
      }).entry);
      const items = [
        ...data.initiatives.map(item => ({item, group: true, anchor: item.anchor_task})),
        ...data.ungrouped.map(item => ({item, group: false, anchor: item.id})),
      ];
      items.sort((a, b) => {
        if (Boolean(a.anchor) !== Boolean(b.anchor)) return a.anchor ? -1 : 1;
        return (a.anchor ? taskOrder(a.anchor, b.anchor) : 0) || a.item.id.localeCompare(b.item.id);
      });
      for (const {item, group} of items) {
        list.append(group ? groupRow(item, data.snapshot, archivedByGroup.get(item.id), focused) :
          taskRow({id: item.id, item}, null));
      }
      if (!items.length) list.append(element("li", "tree-message", "暂无正式工作项。"));
    }
    if (viewingArchive) {
      if (record.archiveError) {
        const error = element("li", "tree-message");
        error.append(element("span", "", record.archiveError), button("重试归档", refreshArchive, "quiet-button"));
        list.append(error);
      } else if (archivePending && !record.archive) {
        list.append(element("li", "tree-message", "正在读取任务归档…"));
      } else if (record.archive && !record.archive.tasks.length && !record.archive.diagnostic_count) {
        list.append(element("li", "tree-message", "暂无归档任务。"));
      } else if (record.archiveMode === "grouped" && record.archive?.tasks.length &&
                 record.archive.tasks.length === otherArchived.length) {
        list.append(element("li", "tree-message", "暂无组内归档任务。"));
      }
      if (record.archive?.diagnostic_count) {
        const diagnostics = element("li", "tree-message");
        const details = element("details");
        details.append(element("summary", "", "归档诊断（" + record.archive.diagnostic_count + "）"));
        for (const issue of record.archive.diagnostics) {
          details.append(element("div", "", issue.message + " " + issue.path));
        }
        diagnostics.append(details);
        list.append(diagnostics);
      }
      if (record.archiveMode === "all" && otherArchived.length) list.append(otherArchiveBranch(otherArchived));
    }
    if (data.configured || data.diagnostics.count) {
      list.append(workRow("diagnostics", null, null, {
        name: "读取诊断（" + data.diagnostics.count + "）", icon: "M3 12h4l3-6 4 12 3-6h4",
      }).entry);
    }
    if (list.childElementCount) body.append(list);
    content.className = "work-directory-body";
    content.replaceChildren(body);
    host.scrollTop = record.top;
    mark(record.position);
    if (focused) {
      const match = [...controls()].find(node => positionOf(node) === focused);
      restoreFocus(match, host);
    }
    for (const [id, change] of groups) if (record.expanded.has(id)) void change(true);
  }

  function otherArchiveBranch(items) {
    const children = element("ul", "tree-list");
    children.hidden = true;
    const {row, toggle} = directoryRow({
      name: "其他归档任务", icon: directoryIcons.folder, activate: () => change(children.hidden),
      expand: () => change(children.hidden),
    });
    const entry = element("li");
    entry.append(row, children);
    groups.set(otherArchive, change);
    function change(show) {
      children.hidden = !show;
      toggle.setAttribute("aria-expanded", String(show));
      if (show) {
        record.expanded.add(otherArchive);
        if (!children.childElementCount) {
          children.append(...items.map(item => taskRow({id: item.id, item}, null, true)));
          mark(record.position);
        }
      } else record.expanded.delete(otherArchive);
    }
    return entry;
  }

  function groupRow(item, snapshot, archived, focused) {
    const owner = record;
    const root = initiativeFolder(item);
    const files = element("ul", "tree-list");
    const membersList = element("ul", "tree-list");
    files.hidden = membersList.hidden = true;
    const {entry, toggle} = workRow("initiative", item.id, null, {
      name: item.title, icon: directoryIcons.folder, status: groupStates[item.state],
      actionLabel: "查看任务组 " + item.title,
      expand: () => void change(files.hidden),
    });
    groups.set(item.id, change);
    fileBranches.set(root, resetFiles);
    entry.append(files, membersList);
    let loadFiles;
    let fileGeneration = 0;
    let loaded = false;
    let loading;
    return entry;

    function resetFiles() {
      loadFiles = null;
      fileGeneration++;
      const top = host.scrollTop;
      const active = files.contains(document.activeElement) && positionOf(document.activeElement);
      files.replaceChildren();
      if (files.hidden) return;
      void showFiles(active);
      host.scrollTop = top;
    }

    function showFiles(active) {
      if (!loadFiles) {
        const generation = fileGeneration;
        const {signal} = directorySession;
        const live = () => !signal.aborted && record === owner && entry.isConnected && generation === fileGeneration;
        const loadFolder = fileTree({
          entriesOf: path => owner.trees.get(root)?.data?.directories[path],
          async read(path, offset) {
            const data = await directoryFor(owner, root, signal);
            if (!live()) return;
            const entries = data?.directories[path];
            return entries ? {entries, next_offset: null} : readDirectory(project, path, offset, signal);
          },
          select(row) {
            placement++;
            mark(positionOf(row.querySelector(".tree-select")));
          },
          open: openReverse, openFile, openMarkdown, current: live, live, expanded: owner.expandedFiles,
          onLoad() {
            mark(owner.position);
            if (owner.trees.get(root)?.data?.complete === false && !files.querySelector(":scope > [data-tree-partial]")) {
              const partial = element("li", "tree-message", "部分子目录在展开时读取。");
              partial.dataset.treePartial = "";
              files.append(partial);
            }
            const target = (document.activeElement === document.body && active) ||
              (document.activeElement === host && focused);
            if (target) {
              const control = [...controls()].find(control => positionOf(control) === target);
              if (control) restoreFocus(control);
            }
          },
        });
        loadFiles = loadFolder(files, root, 1, toggle);
        const tree = owner.trees.get(root);
        if (tree?.error && tree.data) files.append(element("li", "tree-message",
          "目录刷新失败，显示 " + tree.readAt + " 读取的内容。"));
      }
      return loadFiles();
    }

    async function change(show) {
      files.hidden = !show;
      membersList.hidden = !show || !(item.task_count || archived.length);
      toggle.setAttribute("aria-expanded", String(show));
      if (!show) {
        record.expanded.delete(item.id);
        return;
      }
      record.expanded.add(item.id);
      const signal = (abort ??= new AbortController()).signal;
      void showFiles();
      if (membersList.hidden) return;
      if (loaded) return;
      if (loading) return loading;
      const placeholder = element("li", "tree-message", "正在读取成员…");
      placeholder.dataset.workLoading = "";
      membersList.replaceChildren(placeholder);
      loading = (async () => {
        try {
          const data = item.task_count ? await read({view: "initiative", id: item.id, snapshot}, signal) : null;
          if (signal.aborted || (!entry.isConnected && item.task_count)) return;
          const members = data?.members.slice().sort((a, b) => taskOrder(a.id, b.id)) || [];
          membersList.replaceChildren(...members.map(member => taskRow(member, item.id)),
            ...archived.map(task => taskRow({id: task.id, item: task}, item.id, true)));
          loaded = true;
          mark(record.position);
        } catch (error) {
          if (!signal.aborted && entry.isConnected) membersList.replaceChildren(element("li", "tree-message", error.message));
        } finally {
          loading = null;
        }
      })();
      return loading;
    }
  }

  function show() {
    if (record?.data) {
      host.scrollTop = record.top;
      void syncTrees();
      return pending;
    }
    return pending || refresh();
  }

  async function locate(ref, scroll = true, live = () => true) {
    const owner = record;
    const request = ++placement;
    const {view, id} = ref;
    let {group} = ref;
    await show();
    if (!owner || owner !== record || !owner.data || request !== placement || !live()) return;
    if (view === "archive_task") {
      if (record.archiveMode === "hidden") await selectArchiveMode("all");
      else await archivePending;
      if (owner !== record || request !== placement || !live()) return;
      const archived = record.archive?.tasks.find(item => item.id === id);
      const owners = archived?.initiatives.filter(item => groups.has(item)) || [];
      if (!owners.includes(group)) group = owners[0] || null;
      if (!group) {
        await selectArchiveMode("all");
        if (owner !== record || request !== placement || !live()) return;
        groups.get(otherArchive)?.(true);
      }
    }
    if (group) await groups.get(group)?.(true);
    if (owner === record && request === placement && live()) {
      const position = [view, group || "", id || ""].join(":");
      if ([...host.querySelectorAll("[data-work-position]")].some(control => control.dataset.workPosition === position)) {
        mark(position, scroll);
      }
    }
  }

  function reconcile(ref, previous) {
    if (record?.position === ["task", previous || "", ref.id].join(":")) void locate(ref, false);
  }

  host.addEventListener("scroll", () => { if (record && !host.hidden) record.top = host.scrollTop; });
  return {projectChanged, show, refresh, locate, reconcile};
}

export async function readWork({center, relations: relationViewport, call, ref, saved, live, signal, open, openFile, onChange,
  onLocatable, reconcile}) {
  const {title, path, status, prose, flow, scroll} = markdownPanel(center, signal, "工作正文与诊断");
  title.textContent = "正在读取…";
  const context = element("details", "work-reading-context");
  const provenance = element("p", "work-meta");
  context.append(element("summary", "", "工作树信息"), provenance);
  context.hidden = true;
  path.after(context);
  const more = button("继续读取", () => void loadMore(), "quiet-button");
  more.hidden = true;
  const relations = relationViewport.firstElementChild;
  flow.append(more);
  relations.replaceChildren();
  const {view, id} = ref;
  const archived = view === "archive_task";
  const args = {view, ...(id ? {id} : {})};
  let data;
  let body;
  let next;
  let busy = false;
  let shownDiagnostics = 0;
  const collapsed = new Set(saved?.collapsed);

  const capture = () => ({top: scroll.scrollTop, relationTop: relationViewport.scrollTop,
    bodyLength: body?.length || 0, shownDiagnostics, collapsed: [...collapsed]});
  const groupLink = item => button(item.title || item.id, () => open("initiative", item.id), "tree-select work-task");

  function listMembers(list, members, group, depth) {
    const ordered = members.slice().sort((a, b) => taskOrder(a.id, b.id));
    if (!ordered.length) {
      list.append(element("li", "tree-message", "暂无正式成员。"));
      return;
    }
    for (const member of ordered) {
      const current = view === "task" && member.id === id;
      const {row} = directoryRow({
        name: member.item ? taskName(member.item) : member.id, icon: directoryIcons.file, depth,
        status: member.item ? member.item.state ?? "状态无效" : "无法定位",
        activate: () => open("task", member.id, group),
      });
      markDirectoryRow(row, current);
      const entry = element("li");
      entry.append(row);
      list.append(entry);
    }
  }

  function ownerBranch(owner, list) {
    const entry = element("li");
    const children = element("ul", "tree-list");
    children.hidden = true;
    const {row, toggle} = directoryRow({
      name: owner.title, icon: directoryIcons.folder, status: groupStates[owner.state],
      activate: () => open("initiative", owner.id), expand: () => void expand(children.hidden),
    });
    entry.append(row, children);
    list.append(entry);
    let ready = false;
    let loading = false;
    if (!collapsed.has(owner.id)) void expand(true);

    async function expand(show) {
      children.hidden = !show;
      toggle.setAttribute("aria-expanded", String(show));
      if (show) collapsed.delete(owner.id);
      else collapsed.add(owner.id);
      if (!show || ready || loading) return;
      loading = true;
      children.replaceChildren(element("li", "tree-message", "正在读取成员…"));
      try {
        const group = await call("work-monitor", {view: "initiative", id: owner.id, snapshot: data.snapshot});
        if (!group || !live()) return;
        children.replaceChildren();
        listMembers(children, group.members, owner.id, 1);
        ready = true;
      } catch (error) {
        if (live()) children.replaceChildren(element("li", "tree-message", error.message));
      } finally {
        loading = false;
      }
    }
  }

  function diagnostics(items) {
    shownDiagnostics += items.length;
    for (const issue of items) {
      const card = element("div", "work-diagnostic");
      card.append(element("strong", "", issue.message), element("p", "work-meta",
        [issue.code, issue.path, issue.initiative, issue.task, ...(issue.related_paths || [])].filter(Boolean).join(" · ")));
      prose.append(card);
    }
  }

  function renderBody() {
    renderProjectMarkdown(prose, body, {
      headline: data.item.title, path: data.item.path, call, archived, live,
      open(target, anchor) {
        if (target.view) open(target.view, target.id, view === "initiative" && target.view === "task" ? id : null);
        else openFile(target.path, anchor);
      },
    });
  }

  async function loadMore(focus = true) {
    if (busy || next == null) return false;
    busy = true;
    more.setAttribute("aria-busy", "true");
    try {
      const page = await call("work-monitor", {...args, offset: next, snapshot: data.snapshot});
      if (!page || !live()) return false;
      if (view === "diagnostics") diagnostics(page.diagnostics);
      else {
        body += page.body;
        renderBody();
      }
      next = page.next_offset;
      more.hidden = next == null;
      if (more.hidden && focus) restoreFocus(scroll);
      return true;
    } catch (error) {
      if (live()) status.textContent = error.message;
      return false;
    } finally {
      busy = false;
      more.removeAttribute("aria-busy");
    }
  }

  try {
    data = await call("work-monitor", args);
    if (!data || !live()) return capture;
    status.textContent = data.partial ? "读取不完整" : "";
    provenance.textContent = [data.root,
      data.git_head ? "Git " + data.git_head.slice(0, 10) : "", new Date(data.read_at).toLocaleString()].filter(Boolean).join(" · ");
    context.hidden = false;
    if (!data.configured && !data.count) {
      title.textContent = "工作流未配置";
      return capture;
    }

    if (view === "overview") {
      title.textContent = "公开 Focus";
      relations.append(element("h2", "work-relations-title", "焦点工作项"));
      if (data.focus.state === "selected") {
        if (data.focus.initiative) {
          const group = data.initiatives.find(item => item.id === data.focus.initiative);
          relations.append(groupLink(group || {id: data.focus.initiative}));
        }
        if (data.focus.task) relations.append(button(data.focus.task,
          () => open("task", data.focus.task, data.focus.initiative), "tree-select work-task"));
        prose.append(element("p", "", [data.focus.initiative, data.focus.task].filter(Boolean).join(" · ")));
      } else {
        prose.append(element("p", "", focusStates[data.focus.state]));
      }
      const distribution = Object.entries(data.task_states).filter(([, count]) => count)
        .map(([state, count]) => state + " " + count);
      prose.append(element("p", "work-meta", [data.task_count + " 项 Task", ...distribution].join(" · ")));
    } else if (view === "diagnostics") {
      title.textContent = "读取诊断";
      prose.append(element("p", "", data.count ? "共 " + data.count + " 项" : "未发现读取问题。"));
      diagnostics(data.diagnostics);
      next = data.next_offset;
    } else {
      title.title = title.textContent = data.item.title;
      const state = (view === "initiative" ? groupStates[data.item.state] : data.item.state) ?? "状态无效";
      path.textContent = [archived ? "归档" : "", state, id, data.archive_path, data.item.path].filter(Boolean).join(" · ");
      if (view === "initiative") {
        relations.append(element("h2", "work-relations-title", "成员 Task"));
        const list = element("ul", "tree-list");
        relations.append(list);
        listMembers(list, data.members, id, 0);
      } else if (archived) {
        relations.append(element("h2", "work-relations-title", "历史归属"));
        if (!data.item.initiatives.length) relations.append(element("p", "", "无归属记录"));
        else {
          const list = element("ul", "tree-list");
          for (const group of data.item.initiatives) {
            const entry = element("li");
            const {row} = directoryRow({
              name: group, icon: directoryIcons.folder, activate: () => open("initiative", group),
            });
            entry.append(row);
            list.append(entry);
          }
          relations.append(list);
        }
        const invalidState = data.diagnostics.find(issue => issue.code === "archive_task_state");
        if (invalidState) status.textContent = invalidState.message;
      } else {
        reconcile(data.item.initiatives);
        relations.append(element("h2", "work-relations-title", "收录此 Task 的 Initiative"));
        if (!data.owners.length) relations.append(element("p", "", "未归组"));
        else {
          const list = element("ul", "tree-list");
          relations.append(list);
          for (const owner of data.owners) ownerBranch(owner, list);
        }
      }
      onLocatable();
      body = data.body;
      if (body === null) prose.append(element("p", "", "正文不可读取，请查看读取诊断。"));
      else renderBody();
      next = data.next_offset;
    }
    more.hidden = next == null;
    while (live() && next != null && ((body?.length || 0) < (saved?.bodyLength || 0) ||
      shownDiagnostics < (saved?.shownDiagnostics || 0))) {
      if (!await loadMore(false)) break;
    }
    if (!live()) return capture;
    scroll.scrollTop = saved?.top || 0;
    relationViewport.scrollTop = saved?.relationTop || 0;
  } catch (error) {
    if (live()) {
      title.textContent = "读取失败";
      prose.append(element("p", "", error.message));
      if (!archived) prose.append(button("读取诊断", () => open("diagnostics"), "quiet-button"));
    }
  } finally {
    if (!archived && live()) pollVisible(signal, async () => {
      try {
        if (data?.snapshot) await call("work-monitor", {snapshot: data.snapshot, limit: 1});
        else if (await call("work-monitor", args) && live()) onChange();
      } catch (error) {
        if (error.code === "snapshot_changed" && live()) onChange();
      }
    }, 5000);
  }
  return capture;
}

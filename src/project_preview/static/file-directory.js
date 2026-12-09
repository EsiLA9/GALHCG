import {button, directoryIcons, directoryRow, element, folderAction, markDirectoryRow, restoreFocus} from "./workbench-controls.js";
import {isMarkdown} from "./work-markdown.js";

const fileNames = new Intl.Collator("en", {numeric: true, sensitivity: "base"});
const nameOf = path => path.split("/").at(-1);

export function fileTree({read, entriesOf, select, open, openFile, openMarkdown, toast, current, live = () => true, expanded, onLoad}) {

  function folderLoader(list, path, depth, fallback) {
    let loaded = false;
    let busy = false;
    let offset = 0;
    let control;
    return async function load(more = false) {
      if (busy || loaded && !more) return;
      busy = true;
      const focused = control?.contains(document.activeElement);
      control?.remove();
      control = element("li", "tree-message", "正在读取目录…");
      list.append(control);
      try {
        const cached = offset === 0 ? entriesOf?.(path) : null;
        let data = cached ? {entries: cached, next_offset: null} : await read(path, offset);
        if (!live()) return;
        const entries = [...data.entries];
        if (expanded) {
          while (data.next_offset !== null) {
            data = await read(path, data.next_offset);
            if (!live()) return;
            entries.push(...data.entries);
          }
          entries.sort((a, b) => Number(a.type !== "directory") - Number(b.type !== "directory") ||
            fileNames.compare(nameOf(a.path), nameOf(b.path)) || (a.path > b.path ? 1 : a.path < b.path ? -1 : 0));
        }
        const rows = entries.map(entry => makeRow(entry, depth));
        control.remove();
        list.append(...rows);
        loaded = true;
        offset = data.next_offset;
        if (offset !== null) addControl("更多文件和文件夹", () => load(true));
        else if (!list.childElementCount) list.append(element("li", "tree-message", "此目录为空。"));
        onLoad?.();
        if (focused && current()) restoreFocus(rows[0]?.querySelector(".tree-select"), control.querySelector("button"), fallback, list.parentElement);
      } catch (error) {
        if (!live()) return;
        control.remove();
        addControl("重试读取目录", () => load(true));
        if (current()) {
          toast?.(error.message || "无法读取目录。", "error");
          if (focused) restoreFocus(control.firstElementChild);
        }
      } finally {
        busy = false;
      }
    };

    function addControl(label, action) {
      control = element("li", "file-directory-control");
      control.append(button(label, action));
      list.append(control);
    }
  }

  function makeRow(entry, depth) {
    const {path, type} = entry;
    const name = nameOf(path);
    const item = element("li");
    const isFolder = type === "directory";
    const markdown = !isFolder && isMarkdown(path);
    const {row, choose, toggle} = directoryRow({
      name, depth, hint: path, icon: isFolder ? directoryIcons.folder : directoryIcons.file,
      activate: isFolder ? toggleFolder : activate,
      expand: isFolder ? toggleFolder : undefined,
      action: isFolder ? folderAction("查看文件夹 " + name, reverse) :
        markdown ? folderAction("查看关联概念 " + name, reverse) : undefined,
    });
    choose.dataset.filePath = path;
    item.append(row);
    if (!isFolder) return item;

    const list = element("ul", "tree-list");
    list.hidden = true;
    item.append(list);
    const load = folderLoader(list, path, depth + 1, choose);
    if (expanded?.has(path)) setExpanded(true);
    return item;

    function toggleFolder() {
      select(row);
      setExpanded(list.hidden);
    }

    function setExpanded(show) {
      list.hidden = !show;
      toggle.setAttribute("aria-expanded", String(show));
      if (show) {
        expanded?.add(path);
        void load();
      } else expanded?.delete(path);
    }

    function activate() {
      if (!markdown && !openFile) return reverse();
      select(row);
      (markdown ? openMarkdown : openFile)(path);
    }

    function reverse() {
      select(row);
      open(entry);
    }
  }
  return folderLoader;
}

export function fileDirectory({viewport, roots, readDirectory, open, openMarkdown, toast}) {
  const projects = new Map();
  let record = null;

  viewport.addEventListener("scroll", () => {
    if (record && !viewport.hidden && viewport.clientHeight) record.top = viewport.scrollTop;
  }, {passive: true});

  return {
    projectChanged(project) {
      if (record?.project === project) return;
      if (record && !viewport.hidden && viewport.clientHeight) record.top = viewport.scrollTop;
      record = projects.get(project) || null;
      if (!record && project) {
        const owner = record = {project, list: element("ul", "tree-list"), top: 0, selected: null};
        const folderLoader = fileTree({
          read: (path, offset) => readDirectory(project, path, offset),
          select(row) {
            if (owner.selected) markDirectoryRow(owner.selected, false);
            owner.selected = row;
            markDirectoryRow(row, true);
          },
          open, openMarkdown, toast, current: () => record === owner,
        });
        owner.load = folderLoader(owner.list, "", 0, null);
        projects.set(project, owner);
      }
      roots.replaceChildren(...(record ? [record.list] : []));
      if (!viewport.hidden) viewport.scrollTop = record?.top || 0;
    },
    show() {
      if (!record) return;
      viewport.scrollTop = record.top;
      return record.load();
    },
  };
}

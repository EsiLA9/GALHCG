import {button, directoryIcons, directoryRow, element, folderAction, markDirectoryRow, restoreFocus} from "./workbench-controls.js";

export function fileDirectory({roots, call, open, toast}) {
  let selected = null;
  let root = null;

  function select(row) {
    if (selected) markDirectoryRow(selected, false);
    selected = row;
    markDirectoryRow(row, true);
  }

  function folderLoader(list, path, depth, fallback) {
    let loaded = false;
    let busy = false;
    let offset = 0;
    let control;
    return async function load(more = false) {
      if (busy || loaded && !more) return;
      busy = true;
      const owner = root;
      const focused = control?.contains(document.activeElement);
      control?.remove();
      control = element("li", "tree-message", "正在读取目录…");
      list.append(control);
      try {
        const data = await call("directory", {path, offset});
        if (owner !== root || !data) return;
        const rows = data.entries.map(entry => makeRow(entry, depth));
        control.remove();
        list.append(...rows);
        loaded = true;
        offset = data.next_offset;
        if (offset !== null) addControl("更多文件和文件夹", () => load(true));
        else if (!list.childElementCount) list.append(element("li", "tree-message", "此目录为空。"));
        if (focused) restoreFocus(rows[0]?.querySelector(".tree-select"), control.querySelector("button"), fallback, list.parentElement);
      } catch (error) {
        if (owner !== root) return;
        control.remove();
        addControl("重试读取目录", () => load(true));
        toast(error.message || "无法读取目录。", "error");
        if (focused) restoreFocus(control.firstElementChild);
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
    const name = path.split("/").at(-1);
    const item = element("li");
    const isFolder = type === "directory";
    const {row, choose, toggle} = directoryRow({
      name, depth, hint: path, icon: isFolder ? directoryIcons.folder : directoryIcons.file,
      activate: isFolder ? toggleFolder : activate,
      expand: isFolder ? toggleFolder : undefined,
      action: isFolder ? folderAction("查看文件夹 " + name, activate) : undefined,
    });
    item.append(row);
    if (!isFolder) return item;

    const list = element("ul", "tree-list");
    list.hidden = true;
    item.append(list);
    const load = folderLoader(list, path, depth + 1, choose);
    return item;

    function toggleFolder() {
      select(row);
      list.hidden = !list.hidden;
      toggle.setAttribute("aria-expanded", String(!list.hidden));
      if (!list.hidden) void load();
    }

    function activate() {
      select(row);
      open(entry);
    }
  }

  return {
    show() {
      root ??= folderLoader(roots, "", 0, null);
      return root();
    },
    reset() {
      root = selected = null;
      roots.replaceChildren();
    },
  };
}

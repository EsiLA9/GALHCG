export function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

export function button(text, action, className = "text-button") {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

export function restoreFocus(...targets) {
  for (const target of targets) {
    if (!target?.isConnected || target.disabled || !target.getClientRects().length) continue;
    target.focus({preventScroll: true});
    if (document.activeElement === target) return;
  }
}

const svg = "http://www.w3.org/2000/svg";
export function workbenchIcon(path) {
  const art = document.createElementNS(svg, "svg");
  art.setAttribute("class", "workbench-icon");
  art.setAttribute("viewBox", "0 0 24 24");
  art.setAttribute("aria-hidden", "true");
  const line = document.createElementNS(svg, "path");
  line.setAttribute("d", path);
  art.append(line);
  return art;
}

export const directoryIcons = {
  folder: "M3 6h6l2 2h10v12H3z",
  file: "M5 3h9l5 5v13H5zM14 3v6h5",
};
const gear = "M9 3h6l.6 2.5 2 .9 2.3-.8 2.1 3.7-1.8 1.7v2l1.8 1.7-2.1 3.7-2.3-.8-2 .9L15 21H9l-.6-2.5-2-.9-2.3.8L2 14.7l1.8-1.7v-2L2 9.3l2.1-3.7 2.3.8 2-.9zM15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0z";

export function folderAction(label, activate) {
  const action = button("", activate, "file-folder-action");
  action.setAttribute("aria-label", label);
  action.title = label;
  action.append(workbenchIcon(gear));
  return action;
}

export function directoryRow({name, icon, activate, expand, expandable = Boolean(expand), depth = 0, hint = name,
  status, action}) {
  const row = element("div", "tree-row");
  row.style.setProperty("--tree-depth", depth);
  const toggle = button("", expand || (() => {}), "tree-toggle");
  toggle.append(workbenchIcon("M9 5l7 7-7 7"));
  toggle.classList.toggle("empty", !expandable);
  toggle.disabled = !expand;
  if (expand) {
    toggle.setAttribute("aria-label", "展开或收起 " + name);
    toggle.setAttribute("aria-expanded", "false");
  }
  const choose = button("", activate, "tree-select");
  const label = element("span", "tree-name", name);
  label.title = name;
  choose.title = hint;
  choose.append(workbenchIcon(icon), label);
  row.append(toggle, choose);
  if (status) {
    const state = element("span", "tree-state", status);
    state.title = status;
    choose.setAttribute("aria-description", status);
    row.append(state);
  }
  if (action) row.append(action);
  return {row, choose, toggle};
}

export function markDirectoryRow(row, current) {
  row.classList.toggle("selected", current);
  row.querySelector(".tree-select").setAttribute("aria-current", String(current));
}

export function bindDrag(handle, begin, move, cancel = () => {}, finish = () => {}) {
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

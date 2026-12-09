import {button, element, restoreFocus, workbenchIcon} from "./workbench-controls.js";

// A provider supplies a title plus capture/restore for its own content reference.
// The host owns the single mounted workbench and the lifetime of its requests.
export function browseInstances({tabs, workspace, newButton, providers, beforeLeave, mount, onError}) {
  const records = [];
  let active = null;
  let ready = false;
  let visited = 0;
  let lastId = 0;
  let activation = 0;

  function updateCaptions() {
    const seen = new Map();
    for (const record of records) {
      const base = providers[record.kind].title(record);
      const index = (seen.get(base) || 0) + 1;
      seen.set(base, index);
      const name = index > 1 ? base + "（" + index + "）" : base;
      if (record.label.textContent === name) continue;
      record.label.textContent = name;
      record.trigger.title = name;
      record.close.title = "关闭 " + name;
      record.close.setAttribute("aria-label", record.close.title);
    }
  }

  function sync() {
    for (const record of records) {
      const current = record === active;
      record.tab.toggleAttribute("data-current", current);
      record.trigger.setAttribute("aria-selected", String(current));
      record.trigger.tabIndex = current ? 0 : -1;
      record.close.tabIndex = current ? 0 : -1;
    }
    updateCaptions();
    if (active) workspace.setAttribute("aria-labelledby", active.trigger.id);
    else workspace.removeAttribute("aria-labelledby");
  }

  function activate(next, focus = false, force = false) {
    if (active === next && !force) {
      if (focus) restoreFocus(next?.trigger, newButton);
      return true;
    }
    if (active && !beforeLeave()) return false;
    if (active && ready) active.reading = providers[active.kind].capture(active);
    active = next;
    ready = false;
    if (next) next.visited = ++visited;
    sync();
    if (focus) {
      restoreFocus(next?.trigger, newButton);
      next?.trigger.scrollIntoView({block: "nearest", inline: "nearest"});
    }
    const currentActivation = ++activation;
    Promise.resolve(mount(next, next ? providers[next.kind] : null)).catch(error => {
      if (currentActivation === activation) onError(error);
    }).finally(() => {
      if (currentActivation === activation) ready = true;
    });
    return true;
  }

  function close(record) {
    const index = records.indexOf(record);
    if (index < 0) return;
    if (active === record && !activate(records[index + 1] || records[index - 1] || null, true)) return;
    if (record.tab.contains(document.activeElement)) restoreFocus(active?.trigger, newButton);
    records.splice(index, 1);
    record.tab.remove();
    sync();
  }

  function open(kind, ref, reading = null, focus = true) {
    if (!providers[kind]) return false;
    const id = ++lastId;
    const record = {id, kind, ref: {...ref}, reading, visited: 0};
    const tab = element("div", "instance-tab");
    tab.setAttribute("role", "presentation");
    const trigger = button("", () => activate(record, true), "instance-tab-trigger");
    trigger.setAttribute("role", "tab");
    trigger.id = "browse-tab-" + id;
    trigger.setAttribute("aria-controls", workspace.id);
    const label = element("span", "instance-tab-label");
    if (providers[kind].icon) trigger.append(workbenchIcon(providers[kind].icon));
    trigger.append(label);
    const dismiss = button("×", () => close(record), "instance-tab-close");
    Object.assign(record, {tab, trigger, label, close: dismiss});
    tab.append(trigger, dismiss);
    tabs.append(tab);
    records.push(record);
    if (!activate(record, focus)) {
      records.pop();
      tab.remove();
      return false;
    }
    trigger.addEventListener("keydown", event => {
      const index = records.indexOf(record);
      const next = {ArrowLeft: (index + records.length - 1) % records.length,
        ArrowRight: (index + 1) % records.length, Home: 0, End: records.length - 1}[event.key];
      if (event.key === "Delete") {
        event.preventDefault();
        close(record);
      } else if (typeof next === "number") {
        event.preventDefault();
        records[next].trigger.focus();
      }
    });
    return true;
  }

  return {
    open,
    current: () => active,
    recent(kind, project, matches = () => true) {
      return records.filter(item => item.kind === kind && item.ref.project === project && matches(item))
        .reduce((latest, item) => !latest || latest.visited < item.visited ? item : latest, null);
    },
    capture: () => active && (ready ? providers[active.kind].capture(active) : active.reading),
    activate,
    reload() { if (active) activate(active, false, true); },
    update: updateCaptions,
  };
}

export function readingCache(maxEntries = 64, maxBytes = 2 * 1024 * 1024) {
  const entries = new Map();
  let bytes = 0;
  function remove(key) {
    const item = entries.get(key);
    if (item) {
      bytes -= item.bytes;
      entries.delete(key);
    }
    return item;
  }
  return {
    delete(key) { remove(key); },
    get(key) {
      const item = remove(key);
      if (!item) return;
      entries.set(key, item);
      bytes += item.bytes;
      return structuredClone(item.data);
    },
    put(key, data) {
      // Count UTF-16 storage conservatively and leave room for the key.
      const size = (key.length + JSON.stringify(data).length) * 2;
      remove(key);
      if (maxEntries < 1 || size > maxBytes) return;
      while (entries.size >= maxEntries || bytes + size > maxBytes) remove(entries.keys().next().value);
      entries.set(key, {data: structuredClone(data), bytes: size});
      bytes += size;
    },
  };
}

import {button, element, restoreFocus} from "./workbench-controls.js";

export function sourceView(call, {select, fallbackFocus, closeLabel}) {
  const get = selector => document.querySelector(selector);
  const host = get("#source-inspector");
  const scroll = get("#inspector-scroll");
  const form = get("#source-form");
  const status = get("#source-status");
  const candidates = get("#source-candidates");
  const lines = get("#source-lines");
  const more = get("#source-more");
  const back = get("#source-close");
  const matchBack = get("#source-match-back");
  const mappings = get("#source-mappings");
  const mappingToggle = get("#source-mappings-open");
  const mappingStatus = get("#source-mappings-status");
  const mappingItems = get("#source-mapping-items");
  const mappingMore = get("#source-mappings-more");
  let sequence = 0;
  let mappingSequence = 0;
  let savedPath = "";
  let nextLine = null;
  let mappingNext = null;
  let mappingName;
  let matchQuery = null;
  let returnPoint = null;
  let requestSymbol = "";

  function clearMappings() {
    mappingSequence++;
    mappingNext = null;
    mappings.hidden = mappingMore.hidden = true;
    mappingMore.disabled = false;
    mappingStatus.textContent = "";
    mappingItems.replaceChildren();
    mappingToggle.textContent = "查看关联概念";
    mappingToggle.setAttribute("aria-expanded", "false");
  }

  async function readMappings(offset = 0, revision = null) {
    const own = ++mappingSequence;
    if (!offset) mappingItems.replaceChildren();
    mappingNext = null;
    mappingMore.disabled = true;
    mappingStatus.textContent = "查询映射…";
    try {
      const data = await call("inspect", {view: "files", path: savedPath, offset,
        ...(revision === null ? {} : {revision})});
      if (!data || own !== mappingSequence) return;
      for (const row of data.mappings) {
        const entry = button(row.name, () => void select(row.name), "codegraph-entry");
        if (row.name === mappingName) entry.setAttribute("aria-current", "true");
        entry.append(element("small", "", [row.roles.join(" · "), row.symbols.join(" · "), row.note]
          .filter(Boolean).join("\n")));
        mappingItems.append(entry);
      }
      mappingStatus.textContent = mappingItems.childElementCount ? "按概念打开检查器。" : "当前文件没有图映射。";
      mappingMore.hidden = data.next_offset === null;
      if (!mappingMore.hidden) mappingNext = [data.next_offset, data.revision];
    } catch (error) {
      if (own !== mappingSequence) return;
      mappingStatus.textContent = error.message;
      if (offset && error.code !== "revision_conflict") mappingNext = [offset, revision];
      if (!mappingNext) mappingMore.hidden = true;
    } finally {
      if (own === mappingSequence) mappingMore.disabled = false;
    }
  }

  async function openMappings() {
    const owner = returnPoint;
    mappings.hidden = false;
    mappingToggle.setAttribute("aria-expanded", "true");
    mappingToggle.textContent = "收起关联概念";
    await readMappings();
    while (returnPoint === owner && !mappings.hidden && mappingNext && mappingName &&
      !mappingItems.querySelector('[aria-current="true"]')) {
      const [offset, revision] = mappingNext;
      await readMappings(offset, revision);
      if (mappingNext?.[0] === offset) break;
    }
  }

  async function load(path, symbol, startLine, append = false) {
    const own = ++sequence;
    if (!append) {
      savedPath = path;
      requestSymbol = symbol;
      nextLine = null;
      clearMappings();
      mappingToggle.disabled = !path;
      lines.replaceChildren();
      lines.scrollTop = 0;
      lines.hidden = true;
      candidates.replaceChildren();
      more.hidden = true;
    }
    more.disabled = true;
    status.textContent = "读取中…";
    try {
      const args = {path};
      if (symbol) args.symbol = symbol;
      if (startLine) args.start_line = startLine;
      const data = await call("read", args);
      if (!data || own !== sequence) return;
      savedPath = data.path;
      nextLine = data.next_start_line;
      more.hidden = !nextLine;
      candidates.replaceChildren();
      if (data.matches) {
        const query = {path: data.path, symbol};
        const marker = data.match_count === undefined ? "扫描未完成" : data.match_count + " 处匹配";
        status.textContent = marker;
        for (const entry of data.matches) {
          candidates.append(button(`第 ${entry.line} 行 · ${entry.excerpt}`, async () => {
            matchQuery = query;
            matchBack.hidden = false;
            await load(data.path, "", Math.max(1, entry.line - 5));
            if (matchQuery === query && !lines.hidden) lines.focus();
          }, "codegraph-entry"));
        }
      } else {
        status.textContent = data.matched_line ? "定位到第 " + data.matched_line + " 行" :
          data.lines.length ? data.path : "已到文件末尾。";
        lines.hidden = !data.lines.length && !append;
        for (const row of data.lines) {
          const line = element("div", "source-line");
          line.append(element("span", "line-number", row.line), element("span", "", row.text + (row.clipped ? " …" : "")));
          lines.append(line);
        }
      }
    } catch (error) {
      if (own !== sequence) return;
      status.textContent = error.message;
    } finally {
      if (own === sequence) more.disabled = false;
    }
  }

  function updateCloseLabel() {
    if (returnPoint) back.textContent = returnPoint.resume ? "返回工具" : closeLabel();
  }

  function open(path = "", symbol = "", {origin = document.activeElement, resume = null,
    startLine, focus = true, mapping} = {}) {
    returnPoint = {origin, resume, top: returnPoint?.top ?? scroll.scrollTop};
    updateCloseLabel();
    host.hidden = false;
    scroll.dataset.view = "source";
    scroll.scrollTop = 0;
    form.elements.path.value = path;
    form.elements.symbol.value = symbol;
    matchQuery = null;
    mappingName = mapping;
    matchBack.hidden = true;
    if (path) {
      if (focus) get("#source-title").focus({preventScroll: true});
      const reading = load(path, symbol, startLine);
      return mapping ? Promise.all([reading, openMappings()]) : reading;
    } else {
      sequence++;
      status.textContent = "";
      lines.replaceChildren();
      candidates.replaceChildren();
      lines.hidden = more.hidden = true;
      savedPath = "";
      nextLine = null;
      clearMappings();
      mappingToggle.disabled = true;
      if (focus) form.elements.path.focus({preventScroll: true});
    }
  }

  function reset(restore = false) {
    if (host.hidden) return;
    const previous = returnPoint;
    returnPoint = null;
    sequence++;
    host.hidden = true;
    delete scroll.dataset.view;
    scroll.scrollTop = previous.top;
    status.textContent = "";
    form.reset();
    savedPath = "";
    mappingName = null;
    nextLine = null;
    matchQuery = null;
    matchBack.hidden = lines.hidden = more.hidden = true;
    lines.replaceChildren();
    candidates.replaceChildren();
    clearMappings();
    mappingToggle.disabled = true;
    if (restore) {
      if (previous.resume) previous.resume();
      else restoreFocus(previous.origin, ...fallbackFocus());
    }
  }
  function capture() {
    if (host.hidden) return null;
    const first = lines.firstElementChild;
    const visibleIndex = first ? Math.floor(lines.scrollTop / first.offsetHeight) : 0;
    const anchor = !lines.hidden ? Number(lines.children[visibleIndex]?.firstElementChild.textContent) : null;
    return {
      path: savedPath, symbol: requestSymbol, anchor, matchQuery,
      pathInput: form.elements.path.value, symbolInput: form.elements.symbol.value,
      inspectorTop: returnPoint.top, top: scroll.scrollTop, left: lines.scrollLeft,
      mappings: !mappings.hidden, mappingName,
    };
  }

  async function restore(saved, live) {
    scroll.scrollTop = saved.inspectorTop;
    const pending = open(saved.path, saved.anchor ? "" : saved.symbol, {startLine: saved.anchor || undefined, focus: false});
    const owner = returnPoint;
    await pending;
    if (!live() || returnPoint !== owner) return;
    form.elements.path.value = saved.pathInput;
    form.elements.symbol.value = saved.symbolInput;
    matchQuery = saved.matchQuery;
    matchBack.hidden = !matchQuery;
    if (saved.mappings && saved.path) {
      mappingName = saved.mappingName;
      await openMappings();
    }
    if (live() && returnPoint === owner) {
      scroll.scrollTop = saved.top;
      lines.scrollLeft = saved.left;
    }
  }

  form.addEventListener("submit", event => {
    event.preventDefault();
    matchQuery = null;
    mappingName = null;
    matchBack.hidden = true;
    void load(form.elements.path.value, form.elements.symbol.value);
  });
  more.addEventListener("click", () => { if (nextLine) void load(savedPath, "", nextLine, true); });
  matchBack.addEventListener("click", async () => {
    if (!matchQuery) return;
    const {path, symbol} = matchQuery;
    matchQuery = null;
    matchBack.hidden = true;
    await load(path, symbol);
    if (!host.hidden && !matchQuery) restoreFocus(candidates.querySelector("button"), form.elements.symbol);
  });
  mappingToggle.setAttribute("aria-controls", mappings.id);
  mappingToggle.setAttribute("aria-expanded", "false");
  mappingToggle.addEventListener("click", () => {
    if (!mappings.hidden) { clearMappings(); return; }
    void openMappings();
  });
  mappingMore.addEventListener("click", () => { if (mappingNext) void readMappings(...mappingNext); });
  back.addEventListener("click", () => reset(true));
  host.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      reset(true);
    }
  });
  return {open, reset, updateCloseLabel, capture, restore, isOpen: () => !host.hidden};
}

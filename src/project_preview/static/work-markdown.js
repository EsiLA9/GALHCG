import MarkdownIt from "./markdown-it.min.js";
import {attachScrollThumb, button, directoryIcons, element, pollVisible, restoreFocus, workbenchIcon} from "./workbench-controls.js";

export const isMarkdown = path => /\.md$/i.test(path);

const linkKinds = {
  note: ["Markdown 文档", directoryIcons.file + "M8 12h8m-8 4h8"],
  task: ["Task", "M5 4h14v16H5zM8 11l2 2 4-4m-6 7h8"],
  initiative: ["Initiative", directoryIcons.folder],
  file: ["文件", directoryIcons.file],
  heading: ["当前文档小节", "M10 4 8 20M16 4l-2 16M5 9h15M4 15h15"],
  reference: ["未解析的引用", "M9 8a3 3 0 1 1 4 3c-1 .5-1 1.3-1 2m0 4h.01"],
};

function linkCapsule(label, kind, hint, activate) {
  const className = "work-link-capsule";
  const control = activate ? button(label, activate, className) : element("span", className, label);
  const [description, icon] = linkKinds[kind];
  control.dataset.wikiKind = kind;
  control.title = hint;
  if (activate) control.setAttribute("aria-description", description);
  control.prepend(workbenchIcon(icon));
  return control;
}

export function markdownPanel(center, signal, label) {
  const title = element("h1");
  const titleGroup = element("div", "map-title-group");
  const heading = element("header", "map-toolbar");
  titleGroup.append(title);
  heading.append(titleGroup);
  const path = element("p", "work-meta");
  const status = element("p", "work-meta");
  status.setAttribute("role", "status");
  const prose = element("div", "work-markdown");
  const flow = element("div", "work-reading-flow");
  flow.append(path, status, prose);
  const scroll = element("div", "scroll-viewport work-reader");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", label);
  scroll.append(flow);
  const shell = element("div", "scroll-shell work-reader-shell");
  shell.append(scroll);
  center.replaceChildren(heading, shell);
  attachScrollThumb(shell, signal);
  return {title, path, status, prose, flow, scroll};
}

const parser = new MarkdownIt({html: false});
const escape = parser.utils.escapeHtml;

parser.inline.ruler.before("link", "work_wiki", (state, silent) => {
  const start = state.pos;
  if (!state.src.startsWith("[[", start)) return false;
  const end = state.src.indexOf("]]", start + 2);
  if (end < 0 || end + 2 > state.posMax) return false;
  const value = state.src.slice(start + 2, end);
  const separator = value.indexOf("|");
  const target = (separator < 0 ? value : value.slice(0, separator)).trim();
  if (!target || /[\r\n[\]]/.test(value)) return false;
  if (!silent) {
    const token = state.push("work_wiki", "", 0);
    token.content = separator < 0 ? target : value.slice(separator + 1).trim() || target;
    token.meta = target;
  }
  state.pos = end + 2;
  return true;
});

parser.renderer.rules.work_wiki = (tokens, index) => {
  const token = tokens[index];
  return '<span data-wiki="' + escape(token.meta) + '">' + escape(token.content) + "</span>";
};

parser.renderer.rules.image = (tokens, index) =>
  '<span class="work-image-label">' + escape(tokens[index].content) + "</span>";

parser.renderer.rules.work_checkbox = (tokens, index) => '<input type="checkbox" disabled' +
  (tokens[index].meta ? " checked" : "") + ' aria-label="检查项">';

function decorate(tokens, headline) {
  if (tokens[0]?.type === "heading_open" && tokens[1]?.content.trim() === headline) tokens.splice(0, 3);
  for (const [index, item] of tokens.entries()) {
    if (item.type !== "list_item_open" || tokens[index + 2]?.type !== "inline") continue;
    const inline = tokens[index + 2];
    const text = inline.children[0];
    const check = text?.type === "text" && /^\[([ xX])\]\s+/.exec(text.content);
    if (!check) continue;
    text.content = text.content.slice(check[0].length);
    inline.children.unshift({type: "work_checkbox", meta: check[1] !== " "});
    item.attrJoin("class", "work-checklist");
  }
}

function headingKey(value) {
  return value.trim().toLowerCase().replace(/[^\p{L}\p{N}\s-]/gu, "").replace(/\s+/g, "-");
}

function findHeading(host, anchor) {
  const key = headingKey(anchor);
  return key && [...host.querySelectorAll("h1, h2, h3, h4, h5, h6")]
    .find(heading => headingKey(heading.textContent) === key);
}

function focusHeading(heading) {
  heading.tabIndex = -1;
  heading.focus();
}

export function renderProjectMarkdown(host, text, {headline, path, archived, call, open, live}) {
  const env = {};
  const tokens = parser.parse(text, env);
  decorate(tokens, headline);
  const template = document.createElement("template");
  template.innerHTML = parser.renderer.render(tokens, parser.options, env);
  const content = template.content;
  for (const table of content.querySelectorAll("table")) {
    const wrapper = element("div", "work-table");
    wrapper.tabIndex = 0;
    wrapper.setAttribute("role", "region");
    wrapper.setAttribute("aria-label", "表格");
    table.replaceWith(wrapper);
    wrapper.append(table);
  }
  const pending = [];
  for (const node of content.querySelectorAll("a[href], [data-wiki]")) {
    const wiki = node.hasAttribute("data-wiki");
    const href = wiki ? node.dataset.wiki : node.getAttribute("href");
    if (!wiki && /^(?:https?:\/\/|mailto:)/i.test(href)) {
      node.setAttribute("rel", "noopener noreferrer");
      node.setAttribute("target", "_blank");
      continue;
    }
    const [raw, fragment] = href.split("#", 2);
    let target;
    let anchor;
    try {
      target = wiki ? raw : decodeURIComponent(raw);
      anchor = fragment && (wiki ? fragment : decodeURIComponent(fragment));
    } catch {
      node.replaceWith(document.createTextNode(node.textContent));
      continue;
    }
    const local = !target && anchor && findHeading(content, anchor);
    if (local) {
      node.replaceWith(linkCapsule(node.textContent, "heading", href, () => focusHeading(local)));
      continue;
    }
    const reference = wiki ? linkCapsule(node.textContent, "reference", href) :
      element("span", "work-reference", node.textContent);
    if (!wiki) reference.title = href;
    node.replaceWith(reference);
    if (target && target.length <= 1024) pending.push({target, wiki, anchor, node: reference});
  }
  host.replaceChildren(content);
  void connect();

  async function connect() {
    const grouped = new Map();
    for (const link of pending) {
      const key = JSON.stringify([link.target, link.wiki]);
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(link);
    }
    const links = [...grouped.values()];
    for (let start = 0; start < links.length && live(); start += 16) {
      const batch = links.slice(start, start + 16);
      if (!host.contains(batch[0][0].node)) return;
      try {
        const result = await call("work-links", {path, references: batch.map(([{target, wiki}]) => ({target, wiki})),
          ...(archived ? {archived: true} : {})});
        if (!result || !live()) return;
        for (const [index, target] of result.references.entries()) {
          if (!target) continue;
          const kind = target.view || (isMarkdown(target.path) ? "note" : "file");
          for (const link of batch[index]) {
            if (!host.contains(link.node)) continue;
            link.node.replaceWith(linkCapsule(link.node.textContent, kind, target.path,
              () => open(target, link.anchor)));
          }
        }
      } catch {
        // The text remains readable if this supplemental lookup becomes unavailable.
        return;
      }
    }
  }
}

export function readMarkdown({center, ref, anchor, saved, call, live, signal, open, cache, cacheKey}) {
  const {title, path, status, prose, flow, scroll} = markdownPanel(center, signal, "Markdown 正文");
  title.title = title.textContent = ref.path.split("/").at(-1);
  path.textContent = ref.path;
  status.textContent = "正在读取…";
  let lines = [];
  let next = null;
  let clipped = false;
  let busy = false;
  let version;
  let visibleBody = false;
  const more = button("继续读取", () => void update(true), "quiet-button");
  more.hidden = true;
  flow.append(more);

  function capture() {
    const top = scroll.getBoundingClientRect().top;
    const headings = [...prose.querySelectorAll("h1, h2, h3, h4, h5, h6")];
    const heading = headings.findLast(node => node.getBoundingClientRect().top <= top);
    return {top: scroll.scrollTop, heading: heading?.textContent,
      delta: heading?.getBoundingClientRect().top - top, lines: lines.length};
  }

  function show(text, position, message = "") {
    visibleBody = true;
    renderProjectMarkdown(prose, text, {path: path.textContent, open, call, live});
    status.textContent = message || (!text ? "文件为空。" : "");
    more.hidden = next == null;
    const target = position?.heading && findHeading(prose, position.heading);
    scroll.scrollTop = position?.top ?? 0;
    if (target) scroll.scrollTop += target.getBoundingClientRect().top - scroll.getBoundingClientRect().top - position.delta;
    const heading = anchor && findHeading(prose, anchor);
    if (heading) {
      anchor = null;
      focusHeading(heading);
    }
  }

  const cached = cache.get(cacheKey);
  if (cached) {
    version = cached.version;
    path.textContent = cached.path;
    show(cached.body, saved);
  }

  async function update(continueReading = false) {
    if (busy || (continueReading && next == null)) return;
    const focused = document.activeElement === more;
    busy = more.disabled = true;
    try {
      const result = !continueReading && await call("markdown", {path: ref.path, version});
      if (!live() || (!continueReading && !result)) return;
      if (result?.unchanged) {
        if (status.hasAttribute("data-stale")) status.textContent = next != null ? "已显示部分正文。" :
          prose.childElementCount ? "" : "文件为空。";
        delete status.dataset.stale;
        return;
      }
      if (result && !result.paged) {
        path.textContent = result.path;
        version = result.version;
        cache.put(cacheKey, result);
        const position = visibleBody ? capture() : saved;
        lines = [];
        next = null;
        show(result.body, position);
      } else {
        const loaded = continueReading ? lines.slice() : [];
        let cursor = continueReading ? next : 1;
        let truncated = continueReading && clipped;
        let reason;
        let loadedPath;
        const keepLines = continueReading ? 0 : visibleBody ? lines.length : saved?.lines || 0;
        do {
          const page = await call("read", {path: ref.path, start_line: cursor, line_count: 200});
          if (!page || !live()) return;
          loadedPath = page.path;
          loaded.push(...page.lines.map(line => line.text));
          truncated ||= page.lines.some(line => line.clipped);
          reason = page.reason;
          cursor = reason === "scan_budget" ? null : page.next_start_line;
        } while (cursor != null && loaded.length < keepLines);
        const confirmed = await call("markdown", {path: ref.path, version: result?.version ?? version});
        if (!confirmed || !live()) return;
        if (!confirmed.unchanged) throw new Error("文件在读取时发生变化，将重新校验。");
        const position = visibleBody ? capture() : saved;
        path.textContent = loadedPath;
        if (result) {
          version = result.version;
          cache.delete(cacheKey);
        }
        lines = loaded;
        next = cursor;
        clipped = truncated;
        show(lines.join("\n"), position, [
          reason === "scan_budget" ? "已达到读取上限，正文未完整显示。" : next != null ? "已显示部分正文。" : "",
          clipped ? "部分长行已截断。" : "",
        ].filter(Boolean).join(" "));
      }
      delete status.dataset.stale;
      if (more.hidden && focused && [more, document.body].includes(document.activeElement)) restoreFocus(scroll);
    } catch (error) {
      if (!live()) return;
      if (["path_missing", "path_outside", "path_excluded", "path_type", "binary_file", "invalid_encoding", "root_unavailable"].includes(error.code)) {
        prose.replaceChildren();
        cache.delete(cacheKey);
        visibleBody = false;
        version = undefined;
        next = null;
        more.hidden = true;
      }
      status.textContent = (visibleBody ? "显示上次读取的正文。 " : "") + error.message;
      status.toggleAttribute("data-stale", visibleBody);
    } finally {
      busy = more.disabled = false;
    }
  }

  void update();
  pollVisible(signal, update);
  return capture;
}

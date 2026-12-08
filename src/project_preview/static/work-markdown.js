import MarkdownIt from "./markdown-it.min.js";
import {button, element} from "./workbench-controls.js";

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

export function renderWorkMarkdown(host, text, {headline, resolve, open, live}) {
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
  const headings = [...content.querySelectorAll("h1, h2, h3, h4, h5, h6")];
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
    const local = !target && anchor && headings.find(heading => headingKey(heading.textContent) === headingKey(anchor));
    if (local) {
      node.replaceWith(button(node.textContent, () => {
        local.tabIndex = -1;
        local.focus();
      }, "work-link"));
      continue;
    }
    const reference = element("span", "work-reference", node.textContent);
    reference.title = href;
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
        const result = await resolve(batch.map(([{target, wiki}]) => ({target, wiki})));
        if (!result || !live()) return;
        for (const [index, target] of result.references.entries()) {
          if (!target) continue;
          for (const link of batch[index]) {
            if (!host.contains(link.node)) continue;
            const control = button(link.node.textContent, () => open(target, link.anchor),
              link.wiki ? "work-link work-link-capsule" : "work-link");
            control.title = target.path;
            link.node.replaceWith(control);
          }
        }
      } catch {
        // The text remains readable if this supplemental lookup becomes unavailable.
        return;
      }
    }
  }
}

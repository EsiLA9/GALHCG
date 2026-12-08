import {button, element, restoreFocus} from "./workbench-controls.js";

const labels = {create: "新增节点", node: "编辑节点", delete: "删除节点", link: "添加关系", unlink: "移除关系", map: "添加或更新映射", unmap: "解绑源码"};
const roleChoices = ["contract", "implementation", "consumer", "test", "documentation"];
const split = value => value.split(",").map(item => item.trim()).filter(Boolean);

export function graphEditor({host, call, revision, committed, fallbackFocus}) {
  const dialog = element("dialog", "codegraph-dialog");
  dialog.setAttribute("aria-labelledby", "graph-editor-title");
  const title = element("h2");
  title.id = "graph-editor-title";
  const form = element("form");
  const fields = element("div");
  const message = element("p", "section-hint");
  message.setAttribute("role", "status");
  const preview = element("pre", "codegraph-preview");
  preview.hidden = true;
  const actions = element("div", "codegraph-actions");
  const submit = element("button", "quiet-button", "提交");
  submit.type = "submit";
  const close = button("取消", () => canLeave(), "quiet-button");
  const recheck = button("对照当前修订", reconcile);
  const adopt = button("采用当前修订", () => {
    if (!draft?.comparison) return;
    draft.revision = draft.comparison.revision;
    draft.comparison = null;
    message.textContent = "已更新草稿修订，核对输入后提交。";
    adopt.hidden = true;
    preview.hidden = true;
  });
  recheck.hidden = true;
  adopt.hidden = true;
  actions.append(submit, recheck, adopt);
  form.append(fields, message, preview, actions);
  const header = element("div", "codegraph-dialog-header");
  header.append(title, close);
  dialog.append(header, form);
  host.append(dialog);
  let draft = null;

  function control(parent, caption, name, value = "", options = {}) {
    const label = element("label", "codegraph-field", caption);
    const input = element(options.choices ? "select" : options.multiline ? "textarea" : "input");
    input.name = name;
    if (options.choices) {
      for (const choice of options.choices) {
        const item = element("option", "", choice);
        item.value = choice;
        input.append(item);
      }
    } else if (options.checkbox) {
      input.type = "checkbox";
      input.checked = value === true;
    }
    if (!options.checkbox) input.value = value ?? "";
    input.required = Boolean(options.required);
    if (options.placeholder) input.placeholder = options.placeholder;
    label.append(input);
    parent.append(label);
    return input;
  }

  function addRows(caption, seed, make, buttonText) {
    const root = element("div", "codegraph-editor-row");
    root.append(element("strong", "", caption));
    const rows = [];
    const insert = value => {
      const row = element("div", "codegraph-editor-row");
      const read = make(row, value);
      const item = {row, read};
      rows.push(item);
      row.append(button("移除此行", () => { row.remove(); changed(); }));
      root.insertBefore(row, add);
    };
    const add = button(buttonText, () => { insert({}); changed(); });
    root.append(add);
    fields.append(root);
    seed.forEach(insert);
    return () => rows.filter(item => item.row.isConnected).map(item => item.read());
  }

  function sourceControls(parent, original = {}) {
    const path = control(parent, "源码路径", "path", original.path, {required: true});
    const roles = control(parent, "角色（逗号分隔）", "roles", (original.roles || []).join(", "), {
      placeholder: roleChoices.join(", "),
    });
    const symbols = control(parent, "定位词（逗号分隔）", "symbols", (original.symbols || []).join(", "));
    const note = control(parent, "阅读理由", "source_note", original.note);
    return (required = false) => ({
      path: path.value.trim(), ...(required || roles.value.trim() ? {roles: split(roles.value)} : {}),
      symbols: split(symbols.value), note: note.value,
    });
  }

  function nodeFields(action, card) {
    const create = action === "create";
    const type = create ? control(fields, "类型", "type", "Module", {choices: ["Module", "Concept"]}) : null;
    const name = control(fields, "正式名", "name", create ? "" : card.name, {required: true});
    const parent = control(fields, "父节点正式名", "parent", create ? card?.name : card.parent);
    const summary = control(fields, "摘要", "summary", create ? "" : card.summary, {required: true, multiline: true});
    const aliases = addRows("别名", create ? [] : card.aliases, (row, alias) => {
      const text = control(row, "别名词汇", "alias_text", alias.text, {required: true});
      const note = control(row, "别名语境", "alias_note", alias.note);
      return () => ({text: text.value.trim(), ...(note.value ? {note: note.value} : {})});
    }, "添加别名");
    const sources = create ? addRows("附带源码映射", [], (row, source) => {
      const read = sourceControls(row, source);
      return () => read(true);
    }, "添加源码行") : null;
    return () => {
      const formal = name.value.trim();
      const owner = parent.value.trim() || null;
      const words = aliases();
      if (create) {
        const attached = sources();
        return [{op: "create", name: formal, type: type.value, parent: owner, summary: summary.value, aliases: words,
                 ...(attached.length ? {sources: attached} : {})}];
      }
      const changes = [];
      const updates = {};
      if (summary.value !== card.summary) updates.summary = summary.value;
      if (JSON.stringify(words) !== JSON.stringify(card.aliases)) updates.aliases = words;
      if (Object.keys(updates).length) changes.push({op: "update", name: card.name, ...updates});
      if (formal !== card.name) changes.push({op: "rename", name: card.name, new_name: formal});
      if (owner !== card.parent) changes.push({op: "move", name: formal, parent: owner});
      return changes;
    };
  }

  function specialized(action, card, context) {
    const name = card.name;
    if (action === "delete") {
      const recursive = control(fields, "同时删除全部子节点", "recursive", false, {checkbox: true});
      return () => [{op: "delete", name, recursive: recursive.checked}];
    }
    if (action === "link" || action === "unlink") {
      const from = control(fields, "起点正式名", "from", context.from || name, {required: true});
      const to = control(fields, "终点正式名", "to", context.to, {required: true});
      const relation = control(fields, "关系", "relation", context.relation || "depends_on", {choices: ["depends_on", "related_to"]});
      const note = action === "link" ? control(fields, "关系注记", "edge_note", context.note) : null;
      return () => [{op: action, from: from.value.trim(), to: to.value.trim(), relation: relation.value,
                     ...(note ? {note: note.value} : {})}];
    }
    if (action === "map") {
      const read = sourceControls(fields, context);
      return () => [{op: "map", name, ...read()}];
    }
    const path = control(fields, "源码路径", "path", context.path, {required: true});
    return () => [{op: "unmap", name, path: path.value.trim()}];
  }

  function open(action, card, context = {}) {
    const origin = document.activeElement;
    if (!canLeave(false)) return false;
    draft = {action, card, origin, revision: card?.revision ?? revision(), dirty: false, busy: false, preview: null};
    title.textContent = labels[action] + (card && action !== "create" ? " · " + card.name : "");
    fields.replaceChildren();
    message.textContent = "";
    submit.textContent = action === "delete" ? "预览影响" : "提交";
    preview.hidden = true;
    recheck.hidden = true;
    adopt.hidden = true;
    submit.disabled = false;
    draft.read = action === "create" || action === "node" ? nodeFields(action, card) : specialized(action, card, context);
    dialog.show();
    restoreFocus(fields.querySelector("input, textarea, select"), close);
    return true;
  }

  function finish(restore) {
    const origin = draft?.origin;
    draft = null;
    dialog.close();
    if (restore) restoreFocus(origin, ...fallbackFocus());
  }

  function canLeave(restore = true) {
    if (!dialog.open || !draft) return true;
    if (draft.busy) return false;
    if (draft.dirty && !window.confirm("有未提交的图编辑。确定丢弃草稿并继续？")) return false;
    finish(restore);
    return true;
  }

  function changed() {
    if (!draft) return;
    draft.dirty = true;
    draft.preview = null;
    preview.hidden = true;
    submit.textContent = draft.action === "delete" ? "预览影响" : "提交";
  }

  async function reconcile() {
    if (!draft || draft.busy) return;
    const active = draft;
    try {
      const current = active.card ? await call("inspect", {name: active.card.name}) : await call("project");
      if (draft !== active || !current) return;
      draft.comparison = current;
      preview.textContent = JSON.stringify(current, null, 2);
      preview.hidden = false;
      adopt.hidden = false;
      message.textContent = "请对照最新图内容，再选择是否采用当前修订。";
    } catch (error) {
      if (draft === active) message.textContent = error.message;
    }
  }

  form.addEventListener("input", changed);
  dialog.addEventListener("cancel", event => { event.preventDefault(); canLeave(); });
  dialog.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      canLeave();
    }
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const active = draft;
    if (!active || active.busy) return;
    const changes = active.read();
    if (!changes.length) { message.textContent = "没有待提交的修改。"; return; }
    const required = changes.some(change => change.op === "delete" || change.op === "move");
    const requestPreview = required && !active.preview;
    active.busy = true;
    submit.disabled = close.disabled = true;
    fields.inert = true;
    try {
      const result = await call("edit", {revision: active.revision, changes, ...(requestPreview ? {preview: true} : {})});
      if (!result || draft !== active) return;
      if (requestPreview) {
        active.preview = result;
        preview.textContent = JSON.stringify({impact: result.preview, invalidated_reviews: result.invalidated_reviews}, null, 2);
        preview.hidden = false;
        message.textContent = "核对影响后确认提交。";
        submit.textContent = "确认提交";
      } else if (result.committed) {
        finish(true);
        await committed(result, changes);
      }
    } catch (error) {
      message.textContent = error.message;
      if (error.code === "revision_conflict") {
        recheck.hidden = false;
        active.preview = null;
        submit.textContent = required ? "预览影响" : "提交";
      }
    } finally {
      active.busy = false;
      submit.disabled = close.disabled = false;
      fields.inert = false;
    }
  });
  return {open, canLeave};
}

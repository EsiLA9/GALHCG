(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const token = document.querySelector('meta[name="local-ui-token"]')?.content || "";
  const GRAPH_CARD_WIDTH = 220;
  const MAX_BACKGROUND_LEAVES = 24;
  const GRAPH_SPACING = {
    roomy: { horizontal: 84, vertical: 44 },
    spacious: { horizontal: 144, vertical: 76 },
    wide: { horizontal: 216, vertical: 112 },
  };
  const GRAPH_PREFERENCES_KEY = "project-preview-ui.graph-preferences.v1";
  const RIBBON_PREFERENCE_KEY = "project-preview-ui.ribbon-density.v1";
  const PANE_DEFAULTS = { navigator: 258, inspector: 368 };
  const PANE_TUCK_WIDTH = 16;
  const PANE_REOPEN_ROOM = 24;
  const GRAPH_MARGIN = GRAPH_CARD_WIDTH / 2 + 32;
  const state = {
    projects: [], project: null, projectId: null, rootId: null,
    treeCache: new Map(), expanded: new Set(), treeSearch: "", searchSequence: 0,
    searchResults: [], searchNextOffset: null, searchTotal: 0, searchLoading: false, searchReason: null,
    selectedNode: null, selectedNodeId: null, context: null,
    graphMode: "structure", flatMode: false,
    flatData: { nodes: new Map() }, flatCursor: null, flatResult: null,
    flatLoading: false, flatError: null, flatSequence: 0,
    graphData: { nodes: new Map(), edges: new Map() },
    structureBranches: new Map(), structurePositions: new Map(), graphOrigin: null,
    graphCursor: null,
    graphResult: null, mappings: { nodes: new Map(), edges: new Map() }, mappingCursor: null,
    graphSpacing: "roomy", graphCardMode: "wrap", graphDepth: 1,
    paneWidths: { ...PANE_DEFAULTS }, graphPan: null,
    graphRelations: ["depends_on", "related_to", "proposes_for"], graphDirection: "both", graphFocusPending: false,
    sourcePath: null, sourceMeta: null, preview: null, previewNextLine: null, previewMode: "page",
    contextSequence: 0, graphSequence: 0, mappingSequence: 0, sourceSequence: 0,
    previewSequence: 0, fileSearchSequence: 0,
    cardMappingCache: new Map(), cardPreviewEpoch: 0, cardPreviewSequence: 0,
    activeCardPreview: null, cardPreviewCloseTimer: null, suppressCardPreviewFocus: false,
    termsSequence: 0, termsNodeId: null,
    changeSequence: 0, changeOwnerSequence: 0, changeEntries: [], changeNextOffset: null,
    changeResponse: null, changeLoading: false,
    aiSearchSequence: 0, aiSearchEntries: [],
    graphEdit: null, graphEditSequence: 0, graphEditTargetSequence: 0,
    toastTimer: null,
  };

  class ApiError extends Error {
    constructor(payload) {
      super(payload?.message || "本地查询失败。");
      this.code = payload?.error || "request_failed";
      this.payload = payload;
    }
  }

  async function getJson(url) {
    const response = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new ApiError(payload);
    return payload;
  }

  async function postJson(url, body) {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Local-UI-Token": token,
        Accept: "application/json",
      },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new ApiError(payload);
    return payload;
  }

  function el(tag, className = "", text = null) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== null && text !== undefined) node.textContent = String(text);
    return node;
  }

  function makeButton(text, className, handler, attrs = {}) {
    const button = el("button", className, text);
    button.type = "button";
    for (const [key, value] of Object.entries(attrs)) button.setAttribute(key, value);
    button.addEventListener("click", handler);
    return button;
  }

  function bindResizeGrip(grip, read, apply, commit) {
    let drag = null;
    grip.addEventListener("pointerdown", (event) => {
      if (drag || event.button !== 0 || event.isPrimary === false) return;
      drag = { id: event.pointerId, x: event.clientX, y: event.clientY, original: read() };
      grip.setPointerCapture(event.pointerId);
      grip.setAttribute("data-dragging", "");
      event.preventDefault();
    });
    grip.addEventListener("pointermove", (event) => {
      if (drag?.id === event.pointerId) apply(drag.original, event.clientX - drag.x, event.clientY - drag.y);
    });
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
      grip.addEventListener(type, (event) => {
        if (drag?.id !== event.pointerId) return;
        const original = drag.original;
        drag = null;
        grip.removeAttribute("data-dragging");
        if (grip.hasPointerCapture(event.pointerId)) grip.releasePointerCapture(event.pointerId);
        if (type === "pointercancel") apply(original, 0, 0);
        else if (read() !== original) commit();
      });
    }
  }

  function bindRibbon() {
    const toolbar = $("workbench-toolbar");
    const grip = $("ribbon-grip");
    const read = () => toolbar.dataset.density;
    const set = (density) => {
      toolbar.dataset.density = density;
      const expanded = density === "expanded";
      grip.setAttribute("aria-valuenow", expanded ? "1" : "0");
      grip.setAttribute("aria-valuetext", expanded ? "展开" : "紧凑");
      positionCardFilePreview();
    };
    const save = () => {
      try { localStorage.setItem(RIBBON_PREFERENCE_KEY, read()); }
      catch { /* Keep the current density for this session. */ }
    };
    try {
      if (localStorage.getItem(RIBBON_PREFERENCE_KEY) === "compact") set("compact");
    } catch { /* Keep the expanded default. */ }
    bindResizeGrip(grip, read, (original, _x, y) => {
      const density = y >= 20 ? "expanded" : y <= -20 ? "compact" : original;
      if (density !== read()) set(density);
    }, save);
    grip.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
      event.preventDefault();
      set(event.key === "ArrowUp" ? "compact" : "expanded");
      save();
    });
  }

  function paneWidthBudget() {
    const width = $("workspace").clientWidth;
    const center = Math.min(260, Math.round(width * .45));
    return Math.max(0, width - 16 - center);
  }

  function otherPane(name) {
    return name === "navigator" ? "inspector" : "navigator";
  }

  function paneWidthLimit(name, budget = paneWidthBudget()) {
    return Math.max(0, budget - Math.max(PANE_REOPEN_ROOM, state.paneWidths[otherPane(name)]));
  }

  function updatePaneWidths() {
    const budget = paneWidthBudget();
    for (const [name, width] of Object.entries(state.paneWidths)) {
      const pane = $(name === "navigator" ? "concept-navigator" : "node-inspector");
      const grip = $(`${name}-grip`);
      const tucked = width === 0;
      if (tucked && pane.contains(document.activeElement)) grip.focus({ preventScroll: true });
      pane.inert = tucked;
      pane.classList.toggle("is-tucked", tucked);
      grip.toggleAttribute("data-tucked", tucked);
      grip.setAttribute("aria-valuemax", String(paneWidthLimit(name, budget)));
      grip.setAttribute("aria-valuenow", String(width));
      grip.setAttribute("aria-valuetext", tucked ? "已贴边，向内拉出" : `${width} 像素`);
      $("workspace").style.setProperty(`--${name}-width`, `${width}px`);
    }
    positionCardFilePreview();
  }

  function setPaneWidth(name, width) {
    const next = Math.min(paneWidthLimit(name), Math.round(width));
    const clamped = next <= PANE_TUCK_WIDTH ? 0 : next;
    if (state.paneWidths[name] === clamped) return;
    state.paneWidths[name] = clamped;
    updatePaneWidths();
  }

  function fitPanes() {
    const widths = state.paneWidths;
    const budget = paneWidthBudget();
    const max = Math.max(0, budget - PANE_REOPEN_ROOM);
    widths.navigator = Math.min(widths.navigator, max);
    widths.inspector = Math.min(widths.inspector, max);
    const total = widths.navigator + widths.inspector;
    if (total > budget) {
      const left = Math.floor(widths.navigator * budget / total);
      const right = budget - left;
      widths.navigator = left > PANE_TUCK_WIDTH ? left : 0;
      widths.inspector = right > PANE_TUCK_WIDTH ? right : 0;
    }
    updatePaneWidths();
  }

  function refreshGraphSize() {
    if (!state.flatMode && state.graphData.nodes.size) renderGraph({ preservePreview: true });
  }

  function revealPane(name) {
    const budget = paneWidthBudget();
    const readable = Math.min(160, budget - PANE_REOPEN_ROOM);
    if (state.paneWidths[name] >= readable) return;
    const other = otherPane(name);
    const remaining = budget - readable;
    if (state.paneWidths[other] > remaining) setPaneWidth(other, remaining);
    setPaneWidth(name, PANE_DEFAULTS[name]);
    refreshGraphSize();
  }

  function bindPaneGrip(name, direction) {
    const grip = $(`${name}-grip`);
    const read = () => state.paneWidths[name];
    bindResizeGrip(grip, read, (original, x) => setPaneWidth(name, original + direction * x), refreshGraphSize);
    grip.addEventListener("pointercancel", refreshGraphSize);
    grip.addEventListener("keydown", (event) => {
      const offset = event.key === "ArrowLeft" ? -direction : event.key === "ArrowRight" ? direction : 0;
      if (!offset && event.key !== "Home" && event.key !== "End") return;
      event.preventDefault();
      const target = offset ? read() + 32 * offset : event.key === "Home" ? 0 : paneWidthBudget();
      setPaneWidth(name, target);
      if (target !== 0 && read() === 0 && (offset > 0 || event.key === "End")) revealPane(name);
      else refreshGraphSize();
    });
  }

  function bindGraphPanning() {
    const stage = $("graph-stage");
    stage.addEventListener("wheel", () => { state.graphFocusPending = false; }, { passive: true });
    stage.addEventListener("pointerdown", (event) => {
      if (![0, 1].includes(event.button) || event.isPrimary === false || event.pointerType === "touch") return;
      if (event.target.closest("button, input, select, a, .graph-card, .graph-file-preview")) return;
      state.graphFocusPending = false;
      state.graphPan = {
        pointerId: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        scrollLeft: stage.scrollLeft,
        scrollTop: stage.scrollTop,
      };
      stage.classList.add("is-panning");
      stage.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    stage.addEventListener("pointermove", (event) => {
      const pan = state.graphPan;
      if (!pan || pan.pointerId !== event.pointerId) return;
      stage.scrollLeft = pan.scrollLeft - (event.clientX - pan.x);
      stage.scrollTop = pan.scrollTop - (event.clientY - pan.y);
    });
    const finishPan = (event) => {
      if (!state.graphPan || state.graphPan.pointerId !== event.pointerId) return;
      state.graphPan = null;
      stage.classList.remove("is-panning");
      if (stage.hasPointerCapture(event.pointerId)) stage.releasePointerCapture(event.pointerId);
    };
    stage.addEventListener("pointerup", finishPan);
    stage.addEventListener("pointercancel", finishPan);
    stage.addEventListener("lostpointercapture", (event) => {
      if (state.graphPan?.pointerId === event.pointerId) {
        state.graphPan = null;
        stage.classList.remove("is-panning");
      }
    });
  }

  function bindGraphScrollbars() {
    const region = $("graph-scroll");
    const stage = $("graph-stage");
    const refreshers = [];
    const motion = (event) => {
      region.toggleAttribute("data-pointer-inside", event.pointerType !== "touch");
    };
    region.addEventListener("pointerenter", motion);
    region.addEventListener("pointermove", motion);
    region.addEventListener("pointerleave", () => region.removeAttribute("data-pointer-inside"));
    for (const track of region.querySelectorAll(".graph-scroll-track")) {
      const thumb = track.firstElementChild;
      const horizontal = track.dataset.axis === "x";
      const position = horizontal ? "scrollLeft" : "scrollTop";
      const viewportSize = horizontal ? "clientWidth" : "clientHeight";
      const scrollSize = horizontal ? "scrollWidth" : "scrollHeight";
      const coordinate = horizontal ? "clientX" : "clientY";
      let range = 0;
      let travel = 0;
      let drag = null;
      const refresh = () => {
        const length = track[viewportSize];
        range = stage[scrollSize] - stage[viewportSize];
        thumb.hidden = range <= 0 || length <= 0;
        if (thumb.hidden) return;
        const size = Math.min(length, Math.max(24, length * stage[viewportSize] / stage[scrollSize]));
        travel = length - size;
        const offset = travel * Math.max(0, Math.min(1, stage[position] / range));
        thumb.style[horizontal ? "width" : "height"] = `${size}px`;
        thumb.style.transform = `translate${horizontal ? "X" : "Y"}(${offset}px)`;
      };
      refreshers.push(refresh);
      thumb.addEventListener("pointerdown", (event) => {
        if (event.button !== 0 || event.pointerType === "touch" || !travel || drag) return;
        event.preventDefault();
        state.graphFocusPending = false;
        drag = { id: event.pointerId, start: event[coordinate], scroll: stage[position] };
        thumb.setPointerCapture(event.pointerId);
        thumb.setAttribute("data-dragging", "");
      });
      thumb.addEventListener("pointermove", (event) => {
        if (drag?.id !== event.pointerId || !travel || range <= 0) return;
        stage[position] = drag.scroll + (event[coordinate] - drag.start) * range / travel;
      });
      for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
        thumb.addEventListener(type, (event) => {
          if (drag?.id !== event.pointerId) return;
          drag = null;
          thumb.removeAttribute("data-dragging");
          if (thumb.hasPointerCapture(event.pointerId)) thumb.releasePointerCapture(event.pointerId);
          const bounds = region.getBoundingClientRect();
          region.toggleAttribute("data-pointer-inside", type === "pointerup"
            && event.clientX >= bounds.left && event.clientX < bounds.right
            && event.clientY >= bounds.top && event.clientY < bounds.bottom);
        });
      }
      thumb.addEventListener("wheel", (event) => {
        const factorX = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage.clientWidth : 1;
        const factorY = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage.clientHeight : 1;
        stage.scrollLeft += (event.deltaX || (event.shiftKey ? event.deltaY : 0)) * factorX;
        if (!event.shiftKey) stage.scrollTop += event.deltaY * factorY;
        state.graphFocusPending = false;
        event.preventDefault();
      }, { passive: false });
    }
    const refresh = () => refreshers.forEach((update) => update());
    stage.addEventListener("scroll", refresh, { passive: true });
    const observer = new ResizeObserver(refresh);
    observer.observe(stage);
    observer.observe($("graph-nodes"));
    refresh();
  }


  function showToast(message, isError = false) {
    const toast = $("toast");
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.classList.add("visible");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => toast.classList.remove("visible"), 3200);
  }

  function ensureCardPreviewHost() {
    let host = $("graph-file-preview");
    if (host) return host;
    host = el("div", "graph-file-preview");
    host.id = "graph-file-preview";
    host.hidden = true;
    host.setAttribute("role", "dialog");
    host.setAttribute("aria-modal", "false");
    host.setAttribute("aria-label", "Concept 关联文件预览");
    host.setAttribute("aria-describedby", "graph-file-preview-note");
    document.body.append(host);
    host.addEventListener("pointerenter", () => clearTimeout(state.cardPreviewCloseTimer));
    host.addEventListener("pointerleave", scheduleCardPreviewClose);
    host.addEventListener("focusout", (event) => {
      if (!host.contains(event.relatedTarget)) scheduleCardPreviewClose();
    });
    return host;
  }

  function cardPreviewCacheKey(projectId, nodeId) {
    return `${projectId}\u0000${nodeId}`;
  }

  function closeCardFilePreview({ restoreFocus = false } = {}) {
    clearTimeout(state.cardPreviewCloseTimer);
    const active = state.activeCardPreview;
    if (active?.anchor?.isConnected) active.anchor.setAttribute("aria-expanded", "false");
    state.activeCardPreview = null;
    const host = $("graph-file-preview");
    if (host) host.hidden = true;
    if (restoreFocus && active?.anchor?.isConnected) {
      state.suppressCardPreviewFocus = true;
      active.anchor.focus();
      state.suppressCardPreviewFocus = false;
    }
  }

  function invalidateCardFilePreviewCache() {
    state.cardPreviewEpoch += 1;
    state.cardMappingCache.clear();
    closeCardFilePreview();
  }

  function scheduleCardPreviewClose() {
    clearTimeout(state.cardPreviewCloseTimer);
    state.cardPreviewCloseTimer = setTimeout(() => {
      const active = state.activeCardPreview;
      const host = $("graph-file-preview");
      if (!active) return;
      const pointerInside = active.anchor?.matches(":hover") || host?.matches(":hover");
      const focusInside = document.activeElement === active.anchor || host?.contains(document.activeElement);
      if (!pointerInside && !focusInside) closeCardFilePreview();
    }, 160);
  }

  function positionCardFilePreview() {
    const active = state.activeCardPreview;
    const host = $("graph-file-preview");
    if (!active || !host || host.hidden) return;
    if (!active.anchor?.isConnected) {
      closeCardFilePreview();
      return;
    }
    const rect = active.anchor.getBoundingClientRect();
    const stage = $("graph-stage").getBoundingClientRect();
    if (rect.bottom <= stage.top || rect.top >= stage.bottom || rect.right <= stage.left || rect.left >= stage.right) {
      closeCardFilePreview();
      return;
    }
    const margin = 12;
    const width = Math.min(360, Math.max(240, window.innerWidth - margin * 2));
    const height = Math.min(host.scrollHeight || 240, window.innerHeight - margin * 2);
    const left = Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin));
    let top = rect.bottom + 8;
    if (top + height > window.innerHeight - margin) top = rect.top - height - 8;
    top = Math.max(margin, Math.min(top, window.innerHeight - height - margin));
    host.style.left = `${left}px`;
    host.style.top = `${top}px`;
  }

  function cardMappingNeedsAttention(result) {
    return Boolean(result?.next_cursor || result?.output_limited
      || (result?.stop_reason && result.stop_reason !== "depth_limit"));
  }

  function renderCardFilePreview(record) {
    const host = ensureCardPreviewHost();
    const active = state.activeCardPreview;
    if (!active) return;
    host.replaceChildren();
    host.hidden = false;

    const heading = el("div", "graph-file-preview-head");
    const titleGroup = el("div", "graph-file-preview-title");
    titleGroup.append(
      el("strong", "", active.node.name || active.node.node_id),
      el("span", "", "关联文件 · maps_to"),
    );
    const closeButton = makeButton("×", "graph-file-preview-close", () => closeCardFilePreview({ restoreFocus: true }), {
      "aria-label": "关闭关联文件预览",
    });
    heading.append(titleGroup, closeButton);
    host.append(heading);
    const note = el("p", "graph-file-preview-note", "文件映射用于导航，不代表摘要的文件级依据。");
    note.id = "graph-file-preview-note";
    host.append(note);

    if (record?.status === "loading" || !record) {
      host.append(el("div", "graph-file-preview-message", "正在读取关联文件…"));
      positionCardFilePreview();
      return;
    }
    if (record.status === "error") {
      host.append(el("div", "graph-file-preview-message is-error", `文件关联暂不可用：${record.message}`));
      host.append(makeButton("重试读取", "graph-file-preview-action", async () => {
        const key = cardPreviewCacheKey(state.projectId, active.node.node_id);
        state.cardMappingCache.delete(key);
        await showCardFilePreview(active.node, active.anchor, { forceReload: true });
      }));
      positionCardFilePreview();
      return;
    }

    const result = record.result;
    const nodes = new Map((result.nodes || []).map((node) => [node.node_id, node]));
    const edges = (result.edges || []).filter((edge) => edge.relation === "maps_to"
      && edge.source_id === active.node.node_id);
    const total = Number.isInteger(result.total_edges) ? result.total_edges : edges.length;
    const incomplete = cardMappingNeedsAttention(result);
    const traversalCut = Boolean(result.stop_reason && result.stop_reason !== "depth_limit");
    const visibleEdges = edges.slice(0, 3);
    for (const edge of visibleEdges) {
      const file = nodes.get(edge.target_id);
      if (!file) continue;
      const path = file.path || file.name || file.node_id;
      const row = makeButton("", "graph-file-preview-row", async () => {
        const projectId = state.projectId;
        closeCardFilePreview();
        await openSource(path, {});
        if (projectId === state.projectId && state.sourcePath === path) $("source-path").focus();
      }, { "aria-label": `打开文件 ${path}，角色 ${edge.roles?.join("、") || "unspecified"}` });
      const role = el("span", "graph-file-preview-role", (edge.roles?.length ? edge.roles : ["unspecified"]).join(" · "));
      row.append(el("code", "graph-file-preview-path", path), role);
      host.append(row);
    }

    if (!total && incomplete) {
      host.append(el("div", "graph-file-preview-message", "当前查询没有读到关联文件，结果不完整，暂不能确认此 Concept 没有关联。"));
    } else if (!total) {
      host.append(el("div", "graph-file-preview-message", "此 Concept 尚无关联文件。"));
    } else if (traversalCut) {
      host.append(el("div", "graph-file-preview-message is-warning", `已读取至少 ${total} 项关联；查询达到预算，未能确认完整数量。`));
    } else if (incomplete) {
      host.append(el("div", "graph-file-preview-message is-warning", `共发现 ${total} 项；当前页之后仍有结果。`));
    } else if (total > visibleEdges.length) {
      host.append(el("div", "graph-file-preview-message", `共发现 ${total} 项 · 当前显示 ${visibleEdges.length} 项`));
    }

    if (total > visibleEdges.length || incomplete) {
      const count = traversalCut ? `至少 ${total}` : total;
      host.append(makeButton(`查看全部 ${count} 个文件 →`, "graph-file-preview-action", async () => {
        const node = active.node;
        closeCardFilePreview();
        await openAllConceptFiles(node);
      }));
    }
    positionCardFilePreview();
  }

  async function fetchCardMappings(node) {
    const projectId = state.projectId;
    const nodeId = node.node_id;
    const epoch = state.cardPreviewEpoch;
    const key = cardPreviewCacheKey(projectId, nodeId);
    const record = { status: "loading", result: null, message: "", promise: null };
    state.cardMappingCache.set(key, record);
    record.promise = postJson("/api/traverse", {
      project_id: projectId,
      start_node_id: nodeId,
      relations: ["maps_to"],
      direction: "outgoing",
      max_depth: 1,
      node_limit: 50,
      edge_limit: 100,
      cursor: null,
      node_types: ["Concept", "File"],
    }).then((result) => {
      if (epoch !== state.cardPreviewEpoch || projectId !== state.projectId) return null;
      record.status = "ready";
      record.result = result;
      record.promise = null;
      return record;
    }).catch((error) => {
      if (epoch !== state.cardPreviewEpoch || projectId !== state.projectId) return null;
      record.status = "error";
      record.message = friendlyError(error);
      record.promise = null;
      return record;
    });
    return record.promise;
  }

  async function showCardFilePreview(node, anchor, { forceReload = false } = {}) {
    if (!node || node.type !== "Concept" || !node.node_id || !anchor?.isConnected) return;
    clearTimeout(state.cardPreviewCloseTimer);
    const prior = state.activeCardPreview;
    if (prior?.anchor?.isConnected && prior.anchor !== anchor) prior.anchor.setAttribute("aria-expanded", "false");
    const active = {
      node,
      anchor,
      projectId: state.projectId,
      sequence: ++state.cardPreviewSequence,
    };
    state.activeCardPreview = active;
    anchor.setAttribute("aria-expanded", "true");
    const host = ensureCardPreviewHost();
    host.hidden = false;
    host.setAttribute("aria-label", `${node.name || "Concept"} 的关联文件预览`);

    const key = cardPreviewCacheKey(state.projectId, node.node_id);
    if (forceReload) state.cardMappingCache.delete(key);
    let record = state.cardMappingCache.get(key);
    if (!record && state.selectedNodeId === node.node_id && state.mappingResult) {
      record = {
        status: "ready",
        result: {
          ...state.mappingResult,
          nodes: [...state.mappings.nodes.values()],
          edges: [...state.mappings.edges.values()],
          next_cursor: state.mappingCursor,
        },
      };
      state.cardMappingCache.set(key, record);
    }
    renderCardFilePreview(record || { status: "loading" });
    if (record?.status === "ready" || record?.status === "error") return;
    if (record?.promise) {
      await record.promise;
    } else {
      await fetchCardMappings(node);
    }
    const current = state.activeCardPreview;
    if (!current || current.sequence !== active.sequence || current.projectId !== state.projectId) return;
    renderCardFilePreview(state.cardMappingCache.get(key));
  }

  async function openAllConceptFiles(node) {
    if (!node || node.type !== "Concept") return;
    if (state.selectedNodeId !== node.node_id) await selectNode({ id: node.node_id, ...node });
    if (state.selectedNodeId !== node.node_id) return;
    await setBrowseView("files");
    $("browse-view").focus();
  }

  function friendlyError(error) {
    if (error instanceof ApiError) {
      if (error.code === "stale_cursor" || error.code === "stale_revision") return "关系图已变化，请重新载入当前范围。";
      if (error.code === "rg_unavailable") return "文件内搜索需要安装 ripgrep；源码预览仍可使用。";
      return error.message;
    }
    return "本地查询失败，请确认界面服务仍在运行。";
  }

  function formatDate(value) {
    if (!value) return "未记录";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    }).format(date);
  }

  function formatMtime(value) {
    if (value === null || value === undefined) return "清单中无记录";
    const date = new Date(Number(value) / 1_000_000);
    return Number.isNaN(date.getTime()) ? "清单中无记录" : formatDate(date.toISOString());
  }

  function changeStatusLabel(status) {
    return ({
      content_changed: "内容已变化",
      metadata_only: "仅元数据变化",
      metadata_since_refresh: "清单后有变化",
      missing: "文件缺失",
      unknown: "暂时无法判断",
      unchanged: "内容未变化",
      no_evidence: "无内容依据",
    })[status] || status || "未知状态";
  }

  function changeReasonText(reason) {
    return ({
      not_found: "文件不存在",
      unavailable: "无法读取文件元数据",
      unreadable: "文件不可读取",
      ignored: "文件受忽略规则排除",
      link_disallowed: "文件路径包含被拒绝的链接",
      not_regular_file: "目标不是普通文件",
      byte_budget: "达到本次读取字节预算",
      time_budget: "达到本次核验时间预算",
      hash_timeout: "文件版本核验超时",
      file_too_large: "文件超过版本核验大小上限",
      file_budget: "文件超过版本核验大小上限",
      metadata_unavailable: "无法读取文件修改时间",
      content_changed: "当前内容与依据记录版本不同",
    })[reason] || (reason ? String(reason).replaceAll("_", " ") : "检查预算或文件访问受限");
  }

  function changeStatusNote(entry) {
    const notes = {
      content_changed: "有 " + (entry.stale_evidence_reference_count || 0) + " 条依据的内容令牌与当前文件不同，建议复核对应概念或关系。",
      metadata_only: "文件的修改时间或大小变化，但当前内容与已记录依据相同；不表示摘要过期。",
      metadata_since_refresh: "文件元数据自上次清单扫描后变化。此文件没有 Evidence 版本基线，内容是否改变尚未确认。",
      missing: "文件当前不存在或路径已失效；关联内容需要复核。",
      unknown: "本次无法完成内容比对：" + changeReasonText(entry.reason) + "。",
      unchanged: entry.time_baseline_missing_count
        ? "内容令牌匹配；旧记录没有捕获时修改时间，无法提供精确的 mtime 对照。"
        : "内容令牌与记录版本相同。",
      no_evidence: "只有文件导航关系，没有保存该文件版本的 Evidence；不能据此判断语义内容是否变化。",
    };
    return notes[entry.status] || "当前状态需要人工查看。";
  }

  function renderChangeEntry(entry) {
    const card = el("article", "change-entry " + entry.status);
    const head = el("div", "change-entry-head");
    const pathButton = makeButton(entry.path, "change-path", () => {
      $("changes-dialog").close();
      openSource(entry.path, {
        mtime_ns: entry.current_mtime_ns,
        indexed_at: entry.manifest_indexed_at,
        size: entry.current_size,
        source_mtime: true,
      });
    });
    head.append(pathButton, el("span", "change-status-pill " + entry.status, changeStatusLabel(entry.status)));
    card.append(head);

    const captured = (entry.owners || []).filter((owner) => owner.owner_type !== "maps_to"
      && owner.captured_mtime_ns !== null && owner.captured_mtime_ns !== undefined);
    const uniqueCapturedTimes = [...new Set(captured.map((owner) => owner.captured_mtime_ns))];
    const baselineValue = entry.evidence_reference_count
      ? (uniqueCapturedTimes.length === 1
        ? formatMtime(uniqueCapturedTimes[0])
        : uniqueCapturedTimes.length > 1 ? "本页依据有多个版本" : "旧记录无捕获时间")
      : formatMtime(entry.manifest_mtime_ns);
    const pair = el("div", "change-time-pair");
    const current = el("dl", "change-time");
    current.append(el("dt", "", "文件当前修改时间"), el("dd", "", formatMtime(entry.current_mtime_ns)));
    const link = el("span", "change-time-link", "↔");
    link.setAttribute("aria-hidden", "true");
    const baseline = el("dl", "change-time");
    baseline.append(
      el("dt", "", entry.evidence_reference_count ? "依据版本捕获 mtime（当前页）" : "上次清单 mtime"),
      el("dd", "", baselineValue),
    );
    pair.append(current, link, baseline);
    card.append(pair, el("p", "change-entry-note" + (entry.needs_attention ? " warning" : ""), changeStatusNote(entry)));
    card.append(el("div", "change-owner-heading",
      "直接关联 · Evidence " + entry.evidence_reference_count + " · maps_to " + entry.maps_to_count));

    const ownerList = el("div", "change-owner-list");
    const owners = entry.owners || [];
    for (const owner of owners) {
      const row = el("div", "change-owner");
      const copy = el("div", "change-owner-copy");
      const isMapping = owner.owner_type === "maps_to";
      const ownerKind = isMapping
        ? "导航映射 · " + (owner.direction || "Concept → File")
        : owner.owner_type === "edge"
          ? "关系依据 · " + (owner.relation || "关系") + " · " + (owner.direction || "source → target")
          : "节点依据 · " + (owner.node_type || "Concept");
      copy.append(el("span", "", owner.name || owner.owner_id), el("small", "", ownerKind));
      if (!isMapping) {
        const detail = [
          owner.captured_mtime_ns !== null && owner.captured_mtime_ns !== undefined
            ? "捕获 mtime " + formatMtime(owner.captured_mtime_ns) : "捕获 mtime 不可用",
          "依据记录 " + formatDate(owner.evidence_created_at),
        ].join(" · ");
        copy.append(el("small", "", detail));
      } else if (owner.roles && owner.roles.length) {
        copy.append(el("small", "", "角色 " + owner.roles.join(" · ")));
      }
      row.append(copy);
      row.append(el("span", "change-owner-status " + (owner.status || ""),
        isMapping ? "仅导航" : changeStatusLabel(owner.status)));

      const actions = el("div", "change-owner-actions");
      const conceptId = owner.owner_type === "node" ? owner.owner_id : owner.source_id;
      const conceptType = owner.node_type;
      if (conceptId && ["Concept", "Module"].includes(conceptType)) {
        actions.append(makeButton("查看概念", "", async () => {
          const selected = {
            id: conceptId, node_id: conceptId, type: conceptType,
            name: owner.owner_type === "node" ? owner.name : owner.source_name, summary: "",
          };
          $("changes-dialog").close();
          await selectNode(selected);
        }));
      }
      if (!isMapping && ["node", "edge"].includes(owner.owner_type)) {
        actions.append(makeButton("重新核验并记录", "", async () => {
          const sequence = state.changeSequence;
          const projectId = state.projectId;
          await verifyOwner(owner.owner_type, owner.owner_id);
          if (sequence === state.changeSequence && projectId === state.projectId && $("changes-dialog").open) {
            await loadChangePath(entry.path, 0, false);
          }
        }));
      }
      if (actions.childElementCount) row.append(actions);
      ownerList.append(row);
    }
    card.append(ownerList);
    if (!owners.length) card.append(el("p", "change-entry-note", "当前没有可显示的直接关联项。"));
    if (entry.owner_next_offset !== null && entry.owner_next_offset !== undefined) {
      card.append(makeButton("继续查看直接关联（已显示 " + owners.length + " / " + entry.owner_total + "）", "text-button", () => {
        loadMoreChangeOwners(entry);
      }));
    }
    return card;
  }

  function renderChanges() {
    const host = $("changes-list");
    host.replaceChildren();
    const response = state.changeResponse;
    if (!response) return;
    for (const entry of state.changeEntries) host.append(renderChangeEntry(entry));
    const summary = $("changes-summary");
    summary.hidden = false;
    summary.textContent = "范围 " + (response.scope || ".") + " · 已检查 " + response.checked_paths
      + " / " + response.total_paths + " 个直接关联文件 · 本次读取 "
      + formatBytes(response.work?.bytes_hashed || 0) + " · 检查于 " + formatDate(response.checked_at);
    const status = $("changes-status");
    status.className = "changes-status" + (response.complete ? "" : " warning");
    if (!state.changeEntries.length && response.checked_paths) {
      status.textContent = response.next_offset !== null
        ? "本页没有发现需要注意的文件；仍有后续文件可检查。"
        : response.complete ? "检查完成；没有发现需要注意的文件。"
          : "检查未完整：" + (response.stop_reason || "结果受限") + "。可继续检查或缩小目录范围。";
    } else if (response.stop_reason) {
      status.textContent = "本次检查未完整：" + response.stop_reason + "。已明确标出已检查范围，可继续或缩小目录范围。";
    } else {
      status.textContent = response.complete
        ? "检查完成。未变化文件默认不显示，但已计入检查数量。"
        : "当前仅显示这一页；后续文件尚未检查。";
    }
    $("changes-page-note").textContent = response.complete
      ? "只覆盖所选项目与目录内有直接图关联的文件。"
      : "当前页 " + response.offset + " 起；结果范围有限，停止原因：" + (response.stop_reason || "尚有下一页") + "。";
    $("changes-next").hidden = response.next_offset === null || response.next_offset === undefined;
  }

  async function loadChangesPage(offset = 0, { append = false } = {}) {
    if (!state.projectId) return;
    const sequence = ++state.changeSequence;
    const projectId = state.projectId;
    state.changeLoading = true;
    $("changes-run").disabled = true;
    $("changes-next").disabled = true;
    $("changes-status").className = "changes-status";
    $("changes-status").textContent = append ? "继续检查下一页…" : "正在检查直接引用的文件…";
    if (!append) {
      state.changeEntries = [];
      state.changeResponse = null;
      state.changeScannedPaths = 0;
      $("changes-list").replaceChildren();
      $("changes-summary").hidden = true;
      $("changes-next").hidden = true;
    }
    try {
      const response = await postJson("/api/changes", {
        project_id: projectId,
        directory: $("changes-directory").value.trim(),
        limit: 10,
        offset,
        include_unchanged: $("changes-include-unchanged").checked,
      });
      if (sequence !== state.changeSequence || projectId !== state.projectId) return;
      state.changeScannedPaths = (state.changeScannedPaths || 0) + response.checked_paths;
      state.changeResponse = { ...response, checked_paths: state.changeScannedPaths };
      state.changeNextOffset = response.next_offset;
      state.changeEntries = append ? [...state.changeEntries, ...(response.entries || [])] : (response.entries || []);
      state.changeLoading = false;
      renderChanges();
    } catch (error) {
      if (sequence !== state.changeSequence || projectId !== state.projectId) return;
      state.changeResponse = null;
      state.changeLoading = false;
      $("changes-status").className = "changes-status warning";
      $("changes-status").textContent = friendlyError(error);
      if (!append) $("changes-list").replaceChildren();
      $("changes-next").hidden = true;
    } finally {
      if (sequence === state.changeSequence) {
        $("changes-run").disabled = false;
        $("changes-next").disabled = false;
      }
    }
  }

  async function loadChangePath(path, ownerOffset = 0, appendOwners = false) {
    const projectId = state.projectId;
    const sequence = ++state.changeOwnerSequence;
    try {
      const response = await postJson("/api/changes", {
        project_id: projectId, path, owner_offset: ownerOffset, owner_limit: 5, include_unchanged: true,
      });
      if (sequence !== state.changeOwnerSequence || projectId !== state.projectId) return;
      const updated = response.entries?.[0];
      if (!updated) return;
      const index = state.changeEntries.findIndex((entry) => entry.path === path);
      if (index >= 0) {
        const previous = state.changeEntries[index];
        state.changeEntries[index] = {
          ...updated,
          owners: appendOwners ? [...(previous.owners || []), ...(updated.owners || [])] : updated.owners,
        };
      } else {
        state.changeEntries.push(updated);
      }
      renderChanges();
    } catch (error) {
      showToast(friendlyError(error), true);
    }
  }

  async function loadMoreChangeOwners(entry) {
    await loadChangePath(entry.path, entry.owners?.length || 0, true);
  }

  function formatBytes(value) {
    if (typeof value !== "number" || !Number.isFinite(value)) return "—";
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  }

  function freshnessLabel(freshness) {
    if (!freshness) return { text: "尚无观察记录", className: "unknown" };
    if (freshness.status === "fresh") return { text: "最近观察：依据匹配", className: "fresh" };
    if (freshness.status === "stale") return { text: "最近观察：依据有变化", className: "stale" };
    if (freshness.reason === "not_checked") return { text: "尚未核验", className: "unknown" };
    if (freshness.reason === "no_evidence") return { text: "无文件依据", className: "unknown" };
    return { text: "最近观察：结果不完整", className: "unknown" };
  }

  function lifecycleLabel(lifecycle) {
    return ({
      unspecified: "未标注",
      proposed: "提案（未实施）",
      implemented: "已实施",
      historical: "历史记录",
    })[lifecycle] || "未标注";
  }

  function matchModeLabel(mode) {
    return ({
      exact: "整字段精确匹配",
      direct: "直接文字匹配",
      curated_variant: "受控词汇变体",
    })[mode] || "文字匹配";
  }

  function proposalDirectionNote(edge) {
    if (edge.relation !== "proposes_for") return "";
    if (edge.direction === "incoming") return "来源提案/历史 → 当前实现";
    if (edge.direction === "outgoing") return "当前提案/历史 → 目标实现";
    return "提案/历史 → 现行实现";
  }

  function freshnessReasonText(reason) {
    return ({
      file_count_budget: "达到文件数量预算",
      byte_budget: "达到读取字节预算",
      time_budget: "达到核验时间预算",
      evidence_count_limit: "依据数量超过单次核验范围",
      check_incomplete: "部分依据未能确认",
      not_checked: "尚未核验",
      no_evidence: "没有文件级依据",
      missing_file: "依据文件不存在",
      unreadable: "依据文件无法读取",
      ignored: "依据文件当前受忽略规则排除",
      not_regular_file: "依据目标不是普通文件",
      content_changed: "文件内容与记录版本不同",
    })[reason] || (reason ? String(reason).replaceAll("_", " ") : "");
  }

  function freshnessExplanation(freshness) {
    if (!freshness) return "";
    const perFile = [...new Set((freshness.files || []).map((item) => freshnessReasonText(item.reason)).filter(Boolean))];
    const reasons = perFile.length ? perFile : [freshnessReasonText(freshness.reason)].filter(Boolean);
    return reasons.slice(0, 2).join("；");
  }

  function scopeReason(value) {
    const reasons = {
      depth_limit: "已到当前深度上限",
      node_budget: "已达到节点访问预算",
      edge_budget: "已达到关系访问预算",
      time_budget: "已达到查询时间预算",
      page_limit: "当前页已满",
      visit_budget: "已达到访问预算",
      result_limit: "结果数量受限",
      scan_limit: "文件扫描数量受限",
      unreadable_paths: "部分路径无法读取",
      output_limit: "结果达到输出大小上限",
      output_budget: "结果达到输出预算",
      neighbor_limit: "邻居结果受限",
    };
    return reasons[value] || value || "结果完整";
  }

  function statItem(label, value) {
    const wrap = el("div");
    const displayValue = value === null || value === undefined || value === "" ? "—" : value;
    wrap.append(el("dt", "", label), el("dd", "", displayValue));
    return wrap;
  }

  function projectDisplayName(project) {
    if (project?.display_name || project?.name) return project.display_name || project.name;
    const root = String(project?.root || "").replace(/[\\/]+$/, "");
    const basename = root.split(/[\\/]/).pop();
    return basename || project?.project_id || "项目";
  }

  function projectIdentityLabel(project) {
    return project?.project_id === "default"
      ? "default（旧存储 ID）"
      : (project?.project_id || "未知 ID");
  }

  function projectOptionLabel(project) {
    const root = String(project?.root || "项目根目录不可用");
    const rootLabel = root.length > 96 ? `${root.slice(0, 46)}…${root.slice(-47)}` : root;
    const rootSuffix = project?.root_truncated && project?.root_fingerprint
      ? ` · ${project.root_fingerprint}` : "";
    return `${projectDisplayName(project)} · ID ${projectIdentityLabel(project)} · ${rootLabel}${rootSuffix}`;
  }

  function setProjectActionsEnabled(enabled) {
    for (const id of ["concept-search", "tree-reload", "tree-refresh", "changes-open", "ai-search-open", "terms-open", "node-create-open", "browse-view"]) {
      $(id).disabled = !enabled;
    }
  }

  function setProjectMeta(project) {
    const meta = $("project-meta");
    const last = project?.last_successful_refresh || project?.latest_refresh;
    const pieces = [];
    if (project) pieces.push(`${project.discovered_file_count || 0} 个文件`);
    if (last?.finished_at) pieces.push(`最近清单 ${formatDate(last.finished_at)}`);
    if (project?.refresh_incomplete) pieces.push("存在未完成刷新");
    $("project-meta-text").textContent = pieces.join(" · ") || "等待选择项目";
    meta.classList.toggle("is-warning", Boolean(project?.refresh_incomplete));
    const coverage = project?.semantic_map;
    $("concept-count").textContent = coverage?.semantic_node_count ?? "—";
  }

  function updateSelectionHeader(node) {
    if (!node) return;
    $("selected-title").textContent = node.type === "Project" ? node.name : (node.name || node.path || node.id);
    $("selected-summary").textContent = node.type === "Project"
      ? (state.project?.root || "当前项目的概念结构")
      : (node.summary || node.path || `${nodeTypeLabel(node.type)} · 选择后查看局部关系`);
  }

  async function loadProjects() {
    const select = $("project-select");
    try {
      state.projects = [];
      let offset = 0;
      let pages = 0;
      while (pages < 100) {
        const response = await getJson(`/api/status?limit=50&offset=${offset}`);
        state.projects.push(...(response.projects || []));
        pages += 1;
        if (response.next_offset === null || response.next_offset === undefined || response.next_offset <= offset) break;
        offset = response.next_offset;
      }
      select.replaceChildren();
      if (!state.projects.length) {
        select.add(new Option("没有配置项目", ""));
        select.disabled = true;
        setProjectActionsEnabled(false);
        showToast("没有可供此界面查看的已配置项目。", true);
        return;
      }
      const prompt = new Option("请选择项目…", "");
      prompt.disabled = true;
      select.add(prompt);
      for (const project of state.projects) {
        select.add(new Option(projectOptionLabel(project), project.project_id));
      }
      select.value = "";
      select.disabled = false;
      select.addEventListener("change", () => {
        if (select.value) switchProject(select.value);
      });
      setProjectActionsEnabled(false);
      $("project-meta-text").textContent = "请选择项目以查看项目图";
    } catch (error) {
      $("project-meta-text").textContent = friendlyError(error);
      showToast(friendlyError(error), true);
    }
  }

  async function switchProject(projectId) {
    const project = state.projects.find((item) => item.project_id === projectId);
    if (!project) return;
    if ($("ai-search-dialog").open) $("ai-search-dialog").close();
    if ($("terms-dialog").open) $("terms-dialog").close();
    state.aiSearchSequence += 1;
    state.aiSearchEntries = [];
    $("ai-search-results").replaceChildren();
    $("ai-search-status").textContent = "输入关键词，查看 AI 调用 graph_search 时能获得的候选内容。";
    if ($("changes-dialog").open) $("changes-dialog").close();
    if ($("graph-edit-dialog").open) $("graph-edit-dialog").close();
    state.graphEditSequence += 1;
    state.graphEditTargetSequence += 1;
    state.graphEdit = null;
    state.changeSequence += 1;
    state.changeOwnerSequence += 1;
    state.changeEntries = [];
    state.changeResponse = null;
    state.changeNextOffset = null;
    invalidateCardFilePreviewCache();
    state.projectId = projectId;
    state.contextSequence += 1;
    state.graphSequence += 1;
    state.mappingSequence += 1;
    state.sourceSequence += 1;
    state.previewSequence += 1;
    state.fileSearchSequence += 1;
    state.searchSequence += 1;
    state.searchLoading = false;
    state.project = project;
    state.rootId = project.root_node_id;
    state.treeCache.clear();
    state.expanded = new Set([state.rootId]);
    state.treeSearch = "";
    state.selectedNode = { id: state.rootId, type: "Project", name: projectId, summary: "" };
    state.selectedNodeId = state.rootId;
    state.context = null;
    state.graphMode = "structure";
    state.flatMode = false;
    state.flatSequence += 1;
    state.flatData = { nodes: new Map() };
    state.flatCursor = null;
    state.flatResult = null;
    state.flatLoading = false;
    state.flatError = null;
    state.graphDepth = 1;
    state.graphFocusPending = true;
    resetGraphData();
    state.mappings = { nodes: new Map(), edges: new Map() };
    state.mappingCursor = null;
    state.mappingResult = null;
    state.sourcePath = null;
    state.sourceMeta = null;
    state.preview = null;
    $("project-select").value = projectId;
    setProjectActionsEnabled(true);
    $("concept-search").value = "";
    setProjectMeta(project);
    state.selectedNode.name = projectDisplayName(project);
    updateSelectionHeader(state.selectedNode);
    $("footer-scope").textContent = "结果仅覆盖当前查询范围";
    renderTree();
    renderInspector();
    updateGraphTabs();
    $("flat-stream").hidden = true;
    $("graph-scroll").hidden = false;
    renderGraphEmpty("正在读取项目结构…");
    await Promise.allSettled([
      fetchTreeChildren(state.rootId, true),
      loadGraph(true).catch((error) => showToast(friendlyError(error), true)),
    ]);
  }

  function nodeTypeLabel(type) {
    return ({ Project: "PROJECT", Module: "MODULE", Concept: "CONCEPT", File: "FILE" })[type] || String(type || "NODE").toUpperCase();
  }

  function renderTree() {
    const nav = $("concept-tree");
    nav.replaceChildren();
    if (!state.project) return;
    if (state.treeSearch) {
      renderSearchResults(nav);
      return;
    }
    const root = {
      id: state.rootId, type: "Project", name: projectDisplayName(state.project),
      summary: state.project.root || "", state: null,
    };
    const list = el("ul", "tree-list");
    list.append(renderTreeEntry(root, new Set()));
    nav.append(list);
  }

  function collectLoadedParentCounts() {
    const counts = new Map();
    for (const [parentId, branch] of state.treeCache.entries()) {
      for (const edge of branch.edges.values()) {
        if (edge.relation === "contains" && edge.source_id === parentId) {
          counts.set(edge.target_id, (counts.get(edge.target_id) || 0) + 1);
        }
      }
    }
    return counts;
  }

  function renderTreeEntry(node, ancestors) {
    const li = el("li");
    li.dataset.nodeId = node.id;
    li.treeNode = node;
    li.treeAncestors = new Set(ancestors);
    const row = el("div", `tree-row${state.selectedNodeId === node.id ? " selected" : ""}`);
    const branch = state.treeCache.get(node.id);
    const canExpand = ["Project", "Module", "Concept"].includes(node.type);
    const expanded = state.expanded.has(node.id);
    const toggle = makeButton(branch?.loading ? "·" : (expanded ? "⌄" : "›"), `tree-toggle${canExpand ? "" : " empty"}`, async (event) => {
      event.stopPropagation();
      if (!canExpand) return;
      if (state.expanded.has(node.id)) {
        state.expanded.delete(node.id);
        updateTreeBranch(li);
        return;
      }
      state.expanded.add(node.id);
      updateTreeBranch(li);
      if (!state.treeCache.has(node.id)) await fetchTreeChildren(node.id, true);
    }, { "aria-expanded": canExpand ? String(expanded) : "false", "aria-label": expanded ? "收起" : "展开" });
    const select = makeButton("", "tree-select", async () => {
      await selectNode(node.id ? node : { id: node.node_id, ...node });
    });
    select.dataset.nodeId = node.id;
    const symbol = el("span", `node-symbol ${String(node.type).toLowerCase()}`);
    const name = el("span", "tree-name", node.name || node.id);
    select.append(symbol, name);
    const parentCounts = collectLoadedParentCounts();
    if ((parentCounts.get(node.id) || 0) > 1) select.append(el("span", "shared-mark", "共享"));
    row.append(toggle, select);
    li.append(row);
    appendTreeBranch(li);
    return li;
  }

  function appendTreeBranch(li) {
    const node = li.treeNode;
    if (!node || !state.expanded.has(node.id) || !["Project", "Module", "Concept"].includes(node.type)) return;
    const branch = state.treeCache.get(node.id);
    const children = branch ? getDirectChildren(node.id, branch) : [];
    if (!children.length && branch && branch.complete) {
      const message = node.id === state.rootId && !(state.project?.discovered_file_count)
        ? "还没有文件清单。点“扫描文件”即可建立；概念与关系由 ChatGPT 生成。"
        : node.id === state.rootId && !(state.project?.semantic_map?.semantic_node_count)
          ? "尚无概念与关系。请在 ChatGPT 中用 project-preview-mcp 生成；若已有内容，请检查两种入口是否使用同一 --data-dir。"
          : "此概念没有下级节点。";
      li.append(el("div", "tree-message", message));
    } else if (!children.length && !branch) {
      li.append(el("div", "tree-message", "展开以读取下级节点。"));
    }
    if (children.length) {
      const childList = el("ul", "tree-list");
      const nextAncestors = new Set(li.treeAncestors || []);
      nextAncestors.add(node.id);
      for (const child of children) {
        if (nextAncestors.has(child.id)) continue;
        childList.append(renderTreeEntry(child, nextAncestors));
      }
      li.append(childList);
    }
    if (branch?.error) {
      li.append(el("div", "tree-message", branch.error));
      li.append(makeButton("重新读取分支", "text-button tree-load-more", async () => fetchTreeChildren(node.id, true)));
      return;
    }
    if (branch?.loading) {
      li.append(el("div", "tree-message", children.length ? "继续读取子项…" : "读取直接子项…"));
      return;
    }
    if (branch?.truncated && branch.nextCursor) {
      li.append(el("div", "tree-message", `遍历范围受限：${scopeReason(branch.stopReason)}；仍可继续载入已发现的子项。`));
    }
    if (branch?.nextCursor) {
      li.append(makeButton("继续载入子项 →", "text-button tree-load-more", async () => fetchTreeChildren(node.id, false)));
    } else if (branch && !branch.complete) {
      li.append(el("div", "tree-message", `子项结果不完整：${scopeReason(branch.stopReason)}`));
    }
  }

  function updateTreeBranch(li) {
    const node = li.treeNode;
    const toggle = li.querySelector(":scope > .tree-row > .tree-toggle");
    const canExpand = ["Project", "Module", "Concept"].includes(node?.type);
    const expanded = Boolean(node && state.expanded.has(node.id));
    if (toggle) {
      toggle.textContent = state.treeCache.get(node?.id)?.loading ? "·" : (expanded ? "⌄" : "›");
      toggle.setAttribute("aria-expanded", canExpand ? String(expanded) : "false");
      toggle.setAttribute("aria-label", expanded ? "收起" : "展开");
    }
    for (const child of [...li.children].slice(1)) child.remove();
    appendTreeBranch(li);
  }

  function updateTreeBranchById(nodeId) {
    const li = [...$("concept-tree").querySelectorAll("li[data-node-id]")]
      .find((item) => item.dataset.nodeId === nodeId);
    if (li) updateTreeBranch(li);
  }

  function updateSelectedTreeRows() {
    for (const row of $("concept-tree").querySelectorAll(".tree-row")) {
      const select = row.querySelector(".tree-select");
      row.classList.toggle("selected", select?.dataset.nodeId === state.selectedNodeId);
    }
  }

  function updateSharedTreeMarks() {
    const parentCounts = collectLoadedParentCounts();
    for (const select of $("concept-tree").querySelectorAll(".tree-select[data-node-id]")) {
      const hasMultipleParents = (parentCounts.get(select.dataset.nodeId) || 0) > 1;
      const existing = select.querySelector(".shared-mark");
      if (hasMultipleParents && !existing) select.append(el("span", "shared-mark", "共享"));
      if (!hasMultipleParents && existing) existing.remove();
    }
  }

  function getDirectChildren(parentId, branch) {
    const ids = new Set();
    for (const edge of branch.edges.values()) {
      if (edge.relation === "contains" && edge.source_id === parentId) ids.add(edge.target_id);
    }
    return [...ids].map((id) => {
      const node = branch.nodes.get(id);
      return node ? { id: node.node_id, ...node } : null;
    }).filter(Boolean)
      .sort((a, b) => (a.name || "").localeCompare(b.name || "", "zh-CN") || a.id.localeCompare(b.id));
  }

  async function fetchTreeChildren(parentId, reset) {
    const previous = reset ? null : state.treeCache.get(parentId);
    if (previous?.loading || (!reset && previous && !previous.nextCursor)) return;
    const branch = reset || !previous ? {
      nodes: new Map(), edges: new Map(), loading: true, complete: false,
      nextCursor: null, stopReason: null, revision: null, error: null,
    } : previous;
    const projectId = state.projectId;
    if (reset || !previous) state.treeCache.set(parentId, branch);
    branch.loading = true;
    branch.error = null;
    updateTreeBranchById(parentId);
    try {
      const response = await postJson("/api/traverse", {
        project_id: projectId,
        start_node_id: parentId,
        relations: ["contains"],
        direction: "outgoing",
        max_depth: 1,
        node_limit: 50,
        edge_limit: 100,
        cursor: reset ? null : branch.nextCursor,
        node_types: ["Project", "Module", "Concept"],
      });
      if (projectId !== state.projectId || state.treeCache.get(parentId) !== branch) return;
      for (const node of response.nodes || []) branch.nodes.set(node.node_id, node);
      for (const edge of response.edges || []) branch.edges.set(edge.edge_id, edge);
      branch.nextCursor = response.next_cursor;
      branch.stopReason = response.stop_reason;
      branch.truncated = Boolean(response.truncated && response.stop_reason !== "depth_limit");
      branch.revision = response.revision;
      branch.loading = false;
      branch.complete = !response.next_cursor && (
        response.complete === true || response.stop_reason === "depth_limit"
      );
      if (response.stop_reason === "stale_cursor" || response.restart_required) {
        branch.error = "地图已变化，请重新展开此分支。";
        branch.complete = false;
        branch.nextCursor = null;
      }
      updateTreeBranchById(parentId);
      updateSharedTreeMarks();
    } catch (error) {
      if (projectId !== state.projectId || state.treeCache.get(parentId) !== branch) return;
      branch.loading = false;
      branch.error = friendlyError(error);
      updateTreeBranchById(parentId);
    }
  }

  function renderSearchResults(container) {
    const query = state.treeSearch;
    if (!query) return;
    if (state.searchLoading && !state.searchResults.length) {
      container.append(el("div", "tree-message", `搜索“${query}”…`));
      return;
    }
    if (!state.searchResults.length) {
      container.append(el("div", "tree-message", "语义地图未命中此概念。可以调整查询词；需要核对源码全文时，使用局部源码搜索或打开候选文件预览。"));
      return;
    }
    const list = el("ul", "tree-list");
    for (const result of state.searchResults) {
      const li = el("li");
      const row = el("div", `tree-row${state.selectedNodeId === result.id ? " selected" : ""}`);
      const spacer = el("span", "tree-toggle empty");
      const select = makeButton("", "tree-select", () => selectNode(result));
      select.dataset.nodeId = result.id;
      select.append(el("span", `node-symbol ${String(result.type).toLowerCase()}`), el("span", "tree-name", result.name));
      const matched = (result.matched_fields || []).map((field) => ({ name: "名称", summary: "摘要", aliases: "别名" }[field] || field)).join(" · ");
      const terms = (result.matched_terms || []).join("、");
      const lifecycle = ["Concept", "Module"].includes(result.type) ? ` · 生命周期 ${lifecycleLabel(result.lifecycle)}` : "";
      row.append(spacer, select);
      li.append(row, el("div", "tree-message", `${nodeTypeLabel(result.type)}${lifecycle} · ${matchModeLabel(result.match_mode)}${matched ? ` · 命中字段 ${matched}` : ""}${terms ? ` · 匹配词项 ${terms}` : ""}`));
      list.append(li);
    }
    container.append(list);
    if (state.searchNextOffset !== null) {
      container.append(makeButton(state.searchLoading ? "继续读取搜索结果…" : `继续载入 · 已显示 ${state.searchResults.length} / ${state.searchTotal}`, "text-button tree-load-more", fetchMoreConceptSearch));
    } else if (state.searchReason) {
      container.append(el("div", "tree-message", `搜索结果不完整：${scopeReason(state.searchReason)}`));
    }
  }

  async function runConceptSearch(query) {
    state.treeSearch = query.trim();
    const sequence = ++state.searchSequence;
    const projectId = state.projectId;
    state.searchResults = [];
    state.searchNextOffset = null;
    state.searchTotal = 0;
    state.searchReason = null;
    if (!state.treeSearch) {
      renderTree();
      return;
    }
    state.searchLoading = true;
    renderTree();
    try {
      const response = await postJson("/api/search-map", {
        project_id: projectId, query: state.treeSearch,
        limit: 50, offset: 0, node_types: ["Concept", "Module"],
      });
      if (sequence !== state.searchSequence || projectId !== state.projectId) return;
      state.searchResults = response.results || [];
      state.searchNextOffset = response.next_offset;
      state.searchTotal = response.total || 0;
      state.searchReason = response.truncated && response.next_offset === null ? response.reason : null;
      state.searchLoading = false;
      renderTree();
    } catch (error) {
      if (sequence !== state.searchSequence || projectId !== state.projectId) return;
      state.searchLoading = false;
      state.searchReason = friendlyError(error);
      const nav = $("concept-tree");
      nav.replaceChildren(el("div", "tree-message", friendlyError(error)));
    }
  }

  async function fetchMoreConceptSearch() {
    if (state.searchNextOffset === null || state.searchLoading) return;
    const sequence = state.searchSequence;
    const projectId = state.projectId;
    state.searchLoading = true;
    renderTree();
    try {
      const response = await postJson("/api/search-map", {
        project_id: projectId, query: state.treeSearch,
        limit: 50, offset: state.searchNextOffset, node_types: ["Concept", "Module"],
      });
      if (sequence !== state.searchSequence || projectId !== state.projectId) return;
      state.searchResults.push(...(response.results || []));
      state.searchNextOffset = response.next_offset;
      state.searchTotal = response.total || state.searchTotal;
      state.searchReason = response.truncated && response.next_offset === null ? response.reason : null;
      state.searchLoading = false;
      renderTree();
    } catch (error) {
      if (sequence !== state.searchSequence || projectId !== state.projectId) return;
      state.searchLoading = false;
      state.searchReason = friendlyError(error);
      renderTree();
    }
  }

  async function selectNode(node) {
    if (!node || !node.id) return;
    const changed = state.selectedNodeId !== node.id;
    const keepStructure = state.graphMode === "structure" && state.graphData.nodes.size > 0
      && state.structureBranches.size > 0;
    if (changed) state.graphDepth = (keepStructure && state.structureBranches.get(node.id)?.depth) || 1;
    state.contextSequence += 1;
    state.graphSequence += 1;
    state.mappingSequence += 1;
    state.selectedNode = node;
    state.selectedNodeId = node.id;
    if (changed) state.graphFocusPending = true;
    updateSelectionHeader(node);
    state.context = null;
    state.mappings = { nodes: new Map(), edges: new Map() };
    state.mappingCursor = null;
    state.mappingResult = null;
    if (changed) {
      state.sourceSequence += 1;
      state.previewSequence += 1;
      state.fileSearchSequence += 1;
      state.sourcePath = null;
      state.sourceMeta = null;
      state.preview = null;
      state.previewNextLine = null;
      $("verify-button").classList.remove("busy");
      $("verify-button").lastElementChild.textContent = "重新核验依据";
    }
    updateGraphCardSelection();
    $("footer-scope").textContent = "结果仅覆盖当前查询范围";
    const wasSearching = Boolean(state.treeSearch);
    if (wasSearching) {
      state.treeSearch = "";
      $("concept-search").value = "";
    }
    if (wasSearching) renderTree();
    else updateSelectedTreeRows();
    updateGraphTabs();
    $("graph-completeness").textContent = "正在读取局部关系…";
    $("graph-more").hidden = true;
    $("graph-status").classList.remove("is-warning");
    renderInspector();
    const tasks = [loadGraph(true, { keepStructure }).catch((error) => showToast(friendlyError(error), true))];
    if (node.type === "Concept" || node.type === "Module") {
      tasks.push(loadContext().catch((error) => showToast(friendlyError(error), true)));
    }
    if (node.type === "File") {
      tasks.push(loadContext().then(async () => {
        const metadata = state.context?.files?.find((file) => file.path === node.path) || {};
        await openSource(node.path, metadata);
      }).catch((error) => showToast(friendlyError(error), true)));
    }
    if (node.type === "Concept") tasks.push(loadMappings(true));
    await Promise.allSettled(tasks);
  }

  function updateGraphTabs() {
    const canShowRelations = ["Concept", "Module"].includes(state.selectedNode?.type);
    const canMapFiles = state.selectedNode?.type === "Concept";
    const view = $("browse-view");
    view.querySelector('[value="files"]').disabled = !canMapFiles;
    view.querySelector('[value="relations"]').disabled = !canShowRelations;
    if (!canMapFiles && state.graphMode === "files") state.graphMode = "structure";
    if (!canShowRelations && state.graphMode === "relations") state.graphMode = "structure";
    view.value = state.flatMode ? "flat" : state.graphMode;
    $("relation-controls").hidden = state.flatMode || state.graphMode !== "relations";
    $("graph-depth-toggle").hidden = state.flatMode || state.graphMode !== "structure";
    $("graph-legend").hidden = state.flatMode;
    $("graph-controls").hidden = state.flatMode;
    $("graph-status").hidden = state.flatMode;
    $("graph-scroll").hidden = state.flatMode;
    $("flat-stream").hidden = !state.flatMode;
    $("graph-depth-toggle").textContent = state.graphDepth === 1 ? "展开两层" : "收起到一层";
    const total = state.project?.semantic_map?.semantic_edge_count;
    const scopeParts = state.flatMode
      ? ["Program 结构平铺", `${state.flatData.nodes.size} 张卡片`]
      : state.graphMode === "files"
      ? ["maps_to", "1 hop"]
      : state.graphMode === "relations"
        ? [state.graphRelations.map(relationName).join("+ ") || "未选择关系", directionName(state.graphDirection), "1 hop"]
        : ["contains", "逐步展开", `当前节点向下 ${state.graphDepth} 层`];
    if (state.graphMode === "structure" && state.selectedNode?.type === "Module") scopeParts.push("模块文件 1 hop");
    scopeParts.push(`全库 ${total ?? "—"} 边`);
    $("graph-scope").textContent = scopeParts.join(" · ");
    const legendHost = $("graph-legend-lines");
    legendHost.replaceChildren();
    const legendItems = state.graphMode === "files"
      ? ["maps_to"]
      : state.graphMode === "relations"
        ? (state.graphRelations.length ? state.graphRelations : ["depends_on", "related_to"])
        : ["contains"];
    for (const relation of legendItems) {
      const item = el("span", "legend-item");
      item.append(el("i", `legend-line ${relationClass(relation)}`), document.createTextNode(relationName(relation)));
      legendHost.append(item);
    }
  }

  async function setBrowseView(view) {
    const option = [...$("browse-view").options].find((item) => item.value === view);
    if (!option || option.disabled || $("browse-view").disabled) return;
    if (view === (state.flatMode ? "flat" : state.graphMode)) return;
    closeCardFilePreview();
    if (view === "flat") {
      state.flatMode = true;
      updateGraphTabs();
      if (!state.flatResult && !state.flatLoading) await loadFlat(true);
      else renderFlatStream();
      return;
    }
    const keepStructure = state.flatMode && view === "structure" && state.graphMode === "structure";
    leaveFlatView();
    state.graphMode = view;
    updateGraphTabs();
    await loadGraph(true, { keepStructure });
  }

  function relationName(relation) {
    return ({ contains: "结构", depends_on: "依赖", related_to: "相关（无向）", proposes_for: "提案 / 历史 → 现行实现", maps_to: "文件映射" })[relation] || relation;
  }

  function relationClass(relation) {
    return ({ contains: "contains", depends_on: "dependency", related_to: "related", proposes_for: "proposal", maps_to: "mapping" })[relation] || "contains";
  }

  function directionName(direction) {
    return ({ both: "双向", outgoing: "当前节点指向", incoming: "指向当前节点" })[direction] || direction;
  }

  function selectedGraphRelations() {
    return [...state.graphRelations];
  }

  function updateGraphRelationFilters() {
    state.graphRelations = [];
    if ($("relation-depends").checked) state.graphRelations.push("depends_on");
    if ($("relation-related").checked) state.graphRelations.push("related_to");
    if ($("relation-proposes").checked) state.graphRelations.push("proposes_for");
    if ($("relation-contains").checked) state.graphRelations.push("contains");
    state.graphDirection = $("graph-direction").value;
    updateGraphTabs();
  }

  function resetGraphData() {
    state.graphData = { nodes: new Map(), edges: new Map() };
    state.structureBranches.clear();
    state.structurePositions.clear();
    state.graphOrigin = null;
    state.graphCursor = null;
    state.graphResult = null;
  }

  function structureScopes(branch) {
    const types = ["Project", "Module", "Concept"];
    return [
      { key: "ancestors", direction: "incoming", depth: 2, types },
      { key: "descendants", direction: "outgoing", depth: 1, types },
      ...(branch.depth === 2 ? [{ key: "grandchildren", direction: "outgoing", depth: 2, types }] : []),
      ...(branch.type === "Module"
        ? [{ key: "moduleFiles", direction: "outgoing", depth: 1, types: ["Module", "File"] }]
        : []),
    ];
  }

  function mergeStructureBranches() {
    const nodes = new Map();
    const edges = new Map();
    for (const branch of state.structureBranches.values()) {
      for (const { key } of structureScopes(branch)) {
        const scope = branch.scopes.get(key);
        if (!scope) continue;
        for (const [id, node] of scope.nodes) nodes.set(id, node);
        for (const [id, edge] of scope.edges) edges.set(id, edge);
      }
    }
    state.graphData = { nodes, edges };
  }

  async function readStructureScope(branch, spec, scope, isCurrent) {
    const projectId = state.projectId;
    const readPage = (cursor) => postJson("/api/traverse", {
      project_id: projectId, start_node_id: branch.id, relations: ["contains"],
      direction: spec.direction, max_depth: spec.depth, node_limit: 50, edge_limit: 100,
      cursor, node_types: spec.types,
    });
    const cursor = scope?.result?.next_cursor || null;
    try {
      return { pages: [await readPage(cursor)], replace: false };
    } catch (error) {
      if (!cursor || error.code !== "stale_cursor") throw error;
    }

    // Replay already loaded pages before replacing this scope with a current snapshot.
    const pages = [];
    let next = null;
    do {
      const page = await readPage(next);
      pages.push(page);
      next = page.next_cursor;
    } while (next && pages.length <= scope.pageCount && isCurrent());
    return { pages, replace: true };
  }

  async function loadStructure(reset, isCurrent) {
    const nodeId = state.selectedNodeId;
    let branch = state.structureBranches.get(nodeId);
    if (!branch) {
      branch = { id: nodeId, type: state.selectedNode.type, depth: state.graphDepth, scopes: new Map() };
      state.structureBranches.set(nodeId, branch);
    }
    branch.depth = state.graphDepth;

    // Finish the selected branch's pages first, then continue other visible branches.
    if (!reset) {
      const pending = (item) => structureScopes(item).some(({ key }) => {
        const scope = item.scopes.get(key);
        return scope?.error || scope?.result?.next_cursor;
      });
      branch = pending(branch) ? branch : [...state.structureBranches.values()].find(pending);
      if (!branch) return;
    }
    const requests = [];
    for (const spec of structureScopes(branch)) {
      const scope = branch.scopes.get(spec.key);
      if (scope && !scope.error && (reset || !scope.result?.next_cursor)) continue;
      requests.push({ spec, promise: readStructureScope(branch, spec, scope, isCurrent) });
    }
    const settled = await Promise.allSettled(requests.map(({ promise }) => promise));
    if (!isCurrent()) return;
    const ancestors = settled[requests.findIndex(({ spec }) => spec.key === "ancestors")];
    if (reset && state.graphData.nodes.size && !state.graphData.nodes.has(nodeId) && ancestors?.status === "fulfilled") {
      const connects = settled.some((item) => item.status === "fulfilled"
        && item.value.pages.some((page) => page.nodes?.some((node) => state.graphData.nodes.has(node.node_id))));
      if (!connects) {
        resetGraphData();
        state.structureBranches.set(branch.id, branch);
      }
    }
    let firstError = null;
    for (let index = 0; index < requests.length; index += 1) {
      const { spec } = requests[index];
      const result = settled[index];
      const scope = branch.scopes.get(spec.key) || { nodes: new Map(), edges: new Map() };
      branch.scopes.set(spec.key, scope);
      if (result.status === "rejected") {
        scope.error = true;
        firstError ||= result.reason;
        continue;
      }
      scope.error = false;
      const { pages, replace } = result.value;
      if (replace) {
        scope.nodes.clear();
        scope.edges.clear();
      }
      scope.pageCount = (replace ? 0 : scope.pageCount || 0) + pages.length;
      for (const page of pages) {
        scope.result = page;
        for (const node of page.nodes || []) scope.nodes.set(node.node_id, node);
        for (const edge of page.edges || []) scope.edges.set(edge.edge_id, edge);
      }
    }
    mergeStructureBranches();
    if (!state.flatMode) renderGraph({ preservePreview: state.structurePositions.size > 0 });
    if (firstError) throw firstError;
  }

  async function loadGraph(reset, { keepStructure = false } = {}) {
    if (!state.projectId || !state.selectedNodeId) return;
    const sequence = ++state.graphSequence;
    const projectId = state.projectId;
    const nodeId = state.selectedNodeId;
    const mode = state.graphMode;
    if (reset && !(mode === "structure" && keepStructure)) {
      invalidateCardFilePreviewCache();
      resetGraphData();
    }
    const isCurrent = () => sequence === state.graphSequence && projectId === state.projectId
      && nodeId === state.selectedNodeId && mode === state.graphMode;
    if (mode === "structure") return loadStructure(reset, isCurrent);

    const relations = mode === "files" ? ["maps_to"] : selectedGraphRelations();
    const direction = mode === "relations" ? state.graphDirection : "outgoing";
    const nodeTypes = mode === "files" ? ["Concept", "File"]
      : state.selectedNode?.type === "Module" && relations.includes("contains")
        ? ["Module", "Concept", "File"] : ["Module", "Concept"];

    const primaryPending = reset || Boolean(state.graphCursor);
    if (primaryPending) {
      const response = await postJson("/api/traverse", {
        project_id: projectId,
        start_node_id: nodeId,
        relations,
        direction,
        max_depth: 1,
        node_limit: 50,
        edge_limit: 100,
        cursor: reset ? null : state.graphCursor,
        node_types: nodeTypes,
      });
      if (!isCurrent()) return;
      for (const node of response.nodes || []) state.graphData.nodes.set(node.node_id, node);
      for (const edge of response.edges || []) state.graphData.edges.set(edge.edge_id, edge);
      state.graphCursor = response.next_cursor;
      state.graphResult = response;
    }
    if (!primaryPending) return;
    if (!state.flatMode) renderGraph();
  }

  async function loadFlat(reset) {
    if (!state.projectId || !state.rootId || state.flatLoading) return;
    const sequence = ++state.flatSequence;
    const projectId = state.projectId;
    if (reset) {
      state.flatData = { nodes: new Map() };
      state.flatData.nodes.set(state.rootId, {
        node_id: state.rootId, type: "Project", name: projectDisplayName(state.project),
        summary: state.project?.summary || "",
      });
      state.flatCursor = null;
      state.flatResult = null;
      state.flatError = null;
    }
    state.flatLoading = true;
    renderFlatStream();
    try {
      const response = await postJson("/api/traverse", {
        project_id: projectId, start_node_id: state.rootId, relations: ["contains"],
        direction: "outgoing", max_depth: 8, node_limit: 50, edge_limit: 100,
        cursor: reset ? null : state.flatCursor, node_types: ["Project", "Module", "Concept"],
      });
      if (sequence !== state.flatSequence || projectId !== state.projectId) return;
      for (const node of response.nodes || []) state.flatData.nodes.set(node.node_id, node);
      state.flatCursor = response.next_cursor;
      state.flatResult = response;
      state.flatError = null;
    } catch (error) {
      if (sequence !== state.flatSequence || projectId !== state.projectId) return;
      state.flatError = friendlyError(error);
    } finally {
      if (sequence === state.flatSequence && projectId === state.projectId) {
        state.flatLoading = false;
        renderFlatStream();
      }
    }
  }

  function renderFlatStream() {
    const host = $("flat-cards");
    const existing = new Map([...host.querySelectorAll(".flat-card")]
      .map((card) => [card.dataset.graphNodeId, card]));
    const roleMap = new Map();
    for (const node of state.flatData.nodes.values()) {
      let card = existing.get(node.node_id);
      if (card) existing.delete(node.node_id);
      else card = createGraphCard(node, true);
      updateGraphCard(card, node, { x: 0, y: 0 }, node.node_id === state.selectedNodeId, roleMap, true);
      if (!card.isConnected) host.append(card);
    }
    for (const card of existing.values()) card.remove();

    const result = state.flatResult;
    const hasMore = Boolean(state.flatCursor);
    let message = "正在读取 Program 结构…";
    if (state.flatError) message = `读取失败：${state.flatError}`;
    else if (state.flatLoading && result) message = `已载入 ${state.flatData.nodes.size} 张卡片，继续读取…`;
    else if (result?.truncated) message = `结果受限：${scopeReason(result.stop_reason)}${hasMore ? "；仍有后续页" : ""} · 已载入 ${state.flatData.nodes.size} 张卡片。`;
    else if (hasMore) message = `已载入 ${state.flatData.nodes.size} 张卡片 · 还有后续页。`;
    else if (result && result.complete === false) message = `当前范围不完整：${scopeReason(result.stop_reason)} · 已载入 ${state.flatData.nodes.size} 张卡片。`;
    else if (result) message = `当前范围完整 · ${state.flatData.nodes.size} 张卡片。`;
    else if (!state.flatLoading) message = "尚未载入结构";
    $("flat-completeness").textContent = message;
    $("flat-completeness").parentElement.classList.toggle("is-warning", Boolean(state.flatError || result?.truncated || result?.complete === false));
    $("flat-more").hidden = !hasMore && !state.flatError;
    $("flat-more").disabled = state.flatLoading;
    $("flat-more").textContent = state.flatLoading ? "读取中…" : state.flatError ? "重试" : "继续载入";
    if (state.flatMode) $("graph-scope").textContent = `Program 结构平铺 · ${state.flatData.nodes.size} 张卡片`;
  }

  async function loadMappings(reset) {
    if (!state.selectedNodeId || state.selectedNode?.type !== "Concept") return;
    const sequence = ++state.mappingSequence;
    const projectId = state.projectId;
    const nodeId = state.selectedNodeId;
    if (reset) {
      state.mappings = { nodes: new Map(), edges: new Map() };
      state.mappingCursor = null;
    }
    try {
      const response = await postJson("/api/traverse", {
        project_id: projectId, start_node_id: nodeId,
        relations: ["maps_to"], direction: "outgoing", max_depth: 1,
        node_limit: 50, edge_limit: 100, cursor: reset ? null : state.mappingCursor,
        node_types: ["Concept", "File"],
      });
      if (sequence !== state.mappingSequence || projectId !== state.projectId || nodeId !== state.selectedNodeId) return;
      for (const node of response.nodes || []) state.mappings.nodes.set(node.node_id, node);
      for (const edge of response.edges || []) state.mappings.edges.set(edge.edge_id, edge);
      state.mappingCursor = response.next_cursor;
      state.mappingResult = response;
      renderInspector();
      if (state.graphMode === "files") renderGraph();
    } catch (error) {
      showToast(friendlyError(error), true);
    }
  }

  function renderGraphEmpty(message) {
    const nodes = $("graph-nodes");
    const links = $("graph-links");
    nodes.replaceChildren();
    links.replaceChildren();
    for (const host of [nodes, links]) {
      host.style.removeProperty("width");
      host.style.removeProperty("height");
    }
    const empty = el("div", "graph-empty");
    empty.append(el("div", "map-glyph"), el("strong", "", message), el("p", "", "查询结果只覆盖当前节点与关系范围。"));
    $("graph-nodes").append(empty);
    $("graph-completeness").textContent = message;
    $("graph-status").classList.remove("is-warning");
    $("graph-more").hidden = true;
  }

  function wrappedLineCount(value, maxWidth, fontSize) {
    let total = 0;
    for (const paragraph of String(value ?? "").split(/\r?\n/)) {
      let lines = 1;
      let lineWidth = 0;
      for (const character of paragraph) {
        const code = character.codePointAt(0) || 0;
        const glyphWidth = code > 0x2e7f ? fontSize : fontSize * 0.58;
        if (lineWidth > 0 && lineWidth + glyphWidth > maxWidth) {
          lines += 1;
          lineWidth = 0;
        }
        lineWidth += glyphWidth;
      }
      total += lines;
    }
    return Math.max(1, total);
  }

  function estimateCardHeight(node, roleMap) {
    if (state.graphCardMode === "fixed") return 132;
    const title = node.name || node.path || node.node_id;
    const subtitle = node.type === "File" ? (node.path || "") : (node.summary || "");
    const contentWidth = GRAPH_CARD_WIDTH - 28;
    const titleLines = wrappedLineCount(title, contentWidth, 12);
    const subtitleLines = subtitle ? wrappedLineCount(subtitle, contentWidth, 10) : 0;
    const roleHeight = roleMap.get(node.node_id)?.length ? 20 : 0;
    return Math.max(86, 22 + 16 + titleLines * 18 + (subtitle ? 5 + subtitleLines * 15 : 0) + roleHeight);
  }

  function graphLayout(nodes, edges, mode, viewportWidth, roleMap) {
    const nodeMap = new Map(nodes.map((node) => [node.node_id, node]));
    if (state.selectedNode && !nodeMap.has(state.selectedNode.id)) {
      nodeMap.set(state.selectedNode.id, {
        node_id: state.selectedNode.id, type: state.selectedNode.type,
        name: state.selectedNode.name, summary: state.selectedNode.summary || "",
        path: state.selectedNode.path || null, state: state.selectedNode.state || null,
      });
    }
    const positions = new Map();
    const spacing = GRAPH_SPACING[state.graphSpacing] || GRAPH_SPACING.roomy;
    const cardStep = GRAPH_CARD_WIDTH + spacing.horizontal;
    const marginLeft = GRAPH_MARGIN;
    const marginRight = GRAPH_MARGIN;
    const cardHeights = new Map([...nodeMap.values()].map((node) => [node.node_id, estimateCardHeight(node, roleMap)]));
    if (mode === "files") {
      const selected = nodeMap.get(state.selectedNodeId);
      const files = [...nodeMap.values()].filter((node) => node.node_id !== state.selectedNodeId)
        .sort((a, b) => (a.path || a.name).localeCompare(b.path || b.name, "zh-CN"));
      const fileHeight = files.reduce((sum, node) => sum + cardHeights.get(node.node_id), 0)
        + Math.max(0, files.length - 1) * spacing.vertical;
      const height = Math.max(390, fileHeight + 72, cardHeights.get(selected?.node_id) + 72 || 390);
      const selectedX = marginLeft;
      const fileX = selectedX + cardStep;
      if (selected) positions.set(selected.node_id, { x: selectedX, y: height / 2 });
      let y = (height - fileHeight) / 2;
      for (const node of files) {
        const cardHeight = cardHeights.get(node.node_id);
        positions.set(node.node_id, { x: fileX, y: y + cardHeight / 2 });
        y += cardHeight + spacing.vertical;
      }
      const width = Math.max(viewportWidth, fileX + GRAPH_CARD_WIDTH / 2 + marginRight);
      return { nodeMap, positions, width, height, leftDepth: 0 };
    }

    const depth = new Map([[state.selectedNodeId, { distance: 0, side: 0 }]]);
    if (mode === "structure") {
      const directedDepths = (direction, maximum) => {
        const distances = new Map([[state.selectedNodeId, 0]]);
        const queue = [state.selectedNodeId];
        while (queue.length) {
          const current = queue.shift();
          const distance = distances.get(current);
          if (distance >= maximum) continue;
          for (const edge of edges) {
            if (edge.relation !== "contains") continue;
            const next = direction === "incoming"
              ? edge.target_id === current ? edge.source_id : null
              : edge.source_id === current ? edge.target_id : null;
            if (!next || distances.has(next)) continue;
            distances.set(next, distance + 1);
            queue.push(next);
          }
        }
        return distances;
      };
      for (const [id, distance] of directedDepths("incoming", 2)) {
        if (distance) depth.set(id, { distance, side: -1 });
      }
      for (const [id, distance] of directedDepths("outgoing", state.graphDepth)) {
        if (distance && !depth.has(id)) depth.set(id, { distance, side: 1 });
      }
    } else {
      const adjacency = new Map();
      for (const edge of edges) {
        if (!state.graphRelations.includes(edge.relation)) continue;
        if (!adjacency.has(edge.source_id)) adjacency.set(edge.source_id, []);
        if (!adjacency.has(edge.target_id)) adjacency.set(edge.target_id, []);
        adjacency.get(edge.source_id).push({ id: edge.target_id, side: 1 });
        adjacency.get(edge.target_id).push({ id: edge.source_id, side: -1 });
      }
      const queue = [state.selectedNodeId];
      while (queue.length) {
        const current = queue.shift();
        const currentValue = depth.get(current);
        for (const next of adjacency.get(current) || []) {
          if (depth.has(next.id)) continue;
          depth.set(next.id, {
            distance: currentValue.distance + 1,
            side: currentValue.side === 0 ? next.side : currentValue.side,
          });
          queue.push(next.id);
        }
      }
    }
    for (const node of nodeMap.values()) {
      if (!depth.has(node.node_id)) depth.set(node.node_id, { distance: 1, side: 1 });
    }
    const groups = new Map();
    for (const [id, value] of depth.entries()) {
      if (!nodeMap.has(id)) continue;
      const key = value.side === 0 ? "center" : `${value.side}:${value.distance}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(nodeMap.get(id));
    }
    const leftDepth = Math.max(0, ...[...depth.values()].filter((value) => value.side < 0).map((value) => value.distance));
    const rightDepth = Math.max(0, ...[...depth.values()].filter((value) => value.side > 0).map((value) => value.distance));
    const center = marginLeft + leftDepth * cardStep;
    let height = 390;
    for (const [key, group] of groups.entries()) {
      if (key === "center") continue;
      group.sort((a, b) => (a?.name || "").localeCompare(b?.name || "", "zh-CN"));
      const groupHeight = group.reduce((sum, node) => sum + cardHeights.get(node.node_id), 0)
        + Math.max(0, group.length - 1) * spacing.vertical;
      height = Math.max(height, groupHeight + 72);
    }
    for (const [key, group] of groups.entries()) {
      if (key === "center") {
        if (group[0]) positions.set(group[0].node_id, { x: center, y: height / 2 });
        continue;
      }
      const [sideText, distanceText] = key.split(":");
      const side = Number(sideText);
      const distance = Number(distanceText);
      const groupHeight = group.reduce((sum, node) => sum + cardHeights.get(node.node_id), 0)
        + Math.max(0, group.length - 1) * spacing.vertical;
      let y = (height - groupHeight) / 2;
      for (const node of group) {
        const cardHeight = cardHeights.get(node.node_id);
        positions.set(node.node_id, {
          x: center + side * cardStep * distance,
          y: y + cardHeight / 2,
        });
        y += cardHeight + spacing.vertical;
      }
    }
    const width = Math.max(viewportWidth, center + rightDepth * cardStep + GRAPH_CARD_WIDTH / 2 + marginRight);
    return { nodeMap, positions, width, height, leftDepth };
  }

  function structureFocus(nodes, edges) {
    const children = new Map();
    const hasParent = new Set();
    for (const edge of edges) {
      if (edge.relation !== "contains") continue;
      if (!children.has(edge.source_id)) children.set(edge.source_id, []);
      children.get(edge.source_id).push(edge.target_id);
      hasParent.add(edge.target_id);
    }
    const depth = new Map([[state.selectedNodeId, 0]]);
    const queue = [state.selectedNodeId];
    for (let index = 0; index < queue.length; index += 1) {
      const id = queue[index];
      for (const child of children.get(id) || []) {
        if (depth.has(child)) continue;
        depth.set(child, depth.get(id) + 1);
        queue.push(child);
      }
    }
    const backgroundLeaves = new Set(nodes.filter(({ node_id: id, path }) => !depth.has(id)
      && !children.has(id) && hasParent.has(id) && (!state.sourcePath || path !== state.sourcePath))
      .map((node) => node.node_id));
    const hideBackground = backgroundLeaves.size > MAX_BACKGROUND_LEAVES;
    return {
      depth,
      nodes: nodes.filter(({ node_id: id }) => (depth.get(id) ?? 0) <= state.graphDepth
        && !(hideBackground && backgroundLeaves.has(id))),
      hiddenBackground: hideBackground ? backgroundLeaves.size : 0,
    };
  }

  function placeStructureGroups(slots, column, saved, order, neighbors, gap, focusDepth) {
    const groups = new Map();
    for (const slot of slots) {
      const { id } = slot;
      const parents = (neighbors.get(id) || []).filter(({ id, offset }) =>
        offset === -1 && saved.get(id)?.column === column - 1).map(({ id }) => id);
      const position = saved.get(id);
      const oldParent = position.parentId;
      const parentId = parents.includes(oldParent) ? oldParent
        : parents.sort((a, b) => order.get(a) - order.get(b))[0];
      if (!oldParent || saved.has(oldParent)) position.parentId = parentId;
      const key = parentId || id;
      if (!groups.has(key)) groups.set(key, { parentId, items: [] });
      groups.get(key).items.push(slot);
    }

    const ordered = [...groups.values()];
    for (const group of ordered) {
      group.items.sort((a, b) => order.get(a.id) - order.get(b.id));
      group.height = group.items.reduce((sum, slot) => sum + slot.height, 0)
        + (group.items.length - 1) * gap;
      const first = group.items[0];
      const parent = saved.get(group.parentId);
      group.order = parent?.y ?? saved.get(first.id).y;
      group.focused = focusDepth.has(group.parentId) && group.items.some(({ id }) => focusDepth.has(id));
      group.top = parent ? parent.y - group.height / 2 : first.top;
    }
    ordered.sort((a, b) => a.order - b.order);

    const occupied = [];
    const placeGroup = (group, upwards = false) => {
      let start = group.top;
      for (const slot of upwards ? [...occupied].reverse() : occupied) {
        if (start + group.height + gap <= slot.top) {
          if (!upwards) break;
        } else if (start >= slot.bottom + gap) {
          if (upwards) break;
        } else {
          start = upwards ? slot.top - gap - group.height : slot.bottom + gap;
        }
      }
      occupied.push({ top: start, bottom: start + group.height });
      occupied.sort((a, b) => a.top - b.top);
      let top = start;
      for (const slot of group.items) {
        slot.top = top;
        slot.bottom = top + slot.height;
        saved.get(slot.id).y = top + slot.height / 2;
        top = slot.bottom + gap;
      }
    };

    const firstFocus = ordered.find((group) => group.focused);
    for (const group of ordered.filter((group) => group.focused)) placeGroup(group);
    const passive = ordered.filter((group) => !group.focused);
    const above = (group) => firstFocus && group.order < firstFocus.order;
    for (const group of passive.filter(above).reverse()) placeGroup(group, true);
    for (const group of passive.filter((group) => !above(group))) placeGroup(group);
    slots.sort((a, b) => a.top - b.top);
  }

  function structureLayout(nodes, edges, viewportWidth, roleMap, anchor) {
    const spacing = GRAPH_SPACING[state.graphSpacing] || GRAPH_SPACING.roomy;
    const step = GRAPH_CARD_WIDTH + spacing.horizontal;
    const cached = state.structurePositions;
    const focus = structureFocus(nodes, edges);
    const nodeMap = new Map(focus.nodes.map((node) => [node.node_id, node]));
    if (!cached.size) {
      const visibleEdges = edges.filter((edge) => nodeMap.has(edge.source_id) && nodeMap.has(edge.target_id));
      const initial = graphLayout(focus.nodes, visibleEdges, "structure", viewportWidth, roleMap);
      for (const [id, { x, y }] of initial.positions) {
        cached.set(id, { column: Math.round((x - GRAPH_MARGIN) / step) - initial.leftDepth, y });
      }
    }

    if (!nodeMap.has(state.selectedNodeId)) {
      nodeMap.set(state.selectedNodeId, { ...state.selectedNode, node_id: state.selectedNodeId });
    }
    // Keep the first-seen order and shared-node placement through temporary hiding.
    const order = new Map([...cached.keys()].map((id, index) => [id, index]));
    const newNodes = [...nodeMap.values()].filter((node) => !order.has(node.node_id));
    newNodes.sort((a, b) => (a.name || "").localeCompare(b.name || "", "zh-CN")
      || a.node_id.localeCompare(b.node_id));
    for (const node of newNodes) order.set(node.node_id, order.size);
    const previous = new Map([...cached].filter(([id]) => nodeMap.has(id)));
    const saved = new Map();
    const focusColumn = previous.get(state.selectedNodeId)?.column ?? 0;
    const columns = new Map();
    const place = (id, column, preferredY, keepOrder = false) => {
      const height = estimateCardHeight(nodeMap.get(id), roleMap);
      const occupied = columns.get(column) || [];
      let top = preferredY - height / 2;
      let index = keepOrder ? occupied.length : 0;
      if (index) top = Math.max(top, occupied[index - 1].bottom + spacing.vertical);
      while (index < occupied.length) {
        const slot = occupied[index];
        if (top + height + spacing.vertical <= slot.top) break;
        top = Math.max(top, slot.bottom + spacing.vertical);
        index += 1;
      }
      occupied.splice(index, 0, { id, height, top, bottom: top + height });
      columns.set(column, occupied);
      saved.set(id, { ...previous.get(id), column, y: top + height / 2 });
    };
    for (const [id, { column, y }] of [...previous].sort((a, b) => a[1].y - b[1].y)) {
      place(id, column, y + (anchor?.id === id ? anchor.shift : 0), true);
    }

    const neighbors = new Map();
    for (const { source_id: source, target_id: target, relation } of edges) {
      if (relation !== "contains" || !nodeMap.has(source) || !nodeMap.has(target)) continue;
      if (!neighbors.has(source)) neighbors.set(source, []);
      if (!neighbors.has(target)) neighbors.set(target, []);
      neighbors.get(source).push({ id: target, offset: 1 });
      neighbors.get(target).push({ id: source, offset: -1 });
    }
    const next = [...saved.keys()];
    if (saved.has(state.selectedNodeId)) next.unshift(state.selectedNodeId);
    for (let index = 0; index < next.length; index += 1) {
      const currentId = next[index];
      const { column, y } = saved.get(currentId);
      for (const { id, offset } of neighbors.get(currentId) || []) {
        if (saved.has(id)) continue;
        const depth = focus.depth.get(id);
        place(id, depth === undefined ? column + offset : focusColumn + depth, y);
        next.push(id);
      }
    }
    const focusY = saved.get(state.selectedNodeId)?.y ?? 195;
    for (const id of nodeMap.keys()) {
      if (!saved.has(id)) place(id, focusColumn + (focus.depth.get(id) ?? 1), focusY);
    }
    let leftDepth = 0;
    let rightDepth = 0;
    let height = 390;
    let topInset = 0;
    let anchorDelta = 0;
    for (const [column, slots] of [...columns].sort((a, b) => a[0] - b[0])) {
      const selectedBefore = saved.get(state.selectedNodeId)?.y;
      if (column > focusColumn || slots.some(({ id }) => !previous.has(id))) {
        placeStructureGroups(slots, column, saved, order, neighbors, spacing.vertical, focus.depth);
        anchorDelta += (saved.get(state.selectedNodeId)?.y ?? 0) - (selectedBefore ?? 0);
      }
      topInset = Math.max(topInset, 36 - slots[0].top);
      leftDepth = Math.max(leftDepth, -column);
      rightDepth = Math.max(rightDepth, column);
      height = Math.max(height, slots[slots.length - 1].bottom + 36);
    }
    for (const id of order.keys()) {
      if (saved.has(id)) cached.set(id, saved.get(id));
    }
    const positions = new Map([...saved].map(([id, { column, y }]) => [
      id, { x: GRAPH_MARGIN + (leftDepth + column) * step, y },
    ]));
    const width = Math.max(viewportWidth, GRAPH_MARGIN * 2 + (leftDepth + rightDepth) * step);
    return { nodeMap, positions, width, height: height + topInset, leftDepth, topInset, anchorDelta,
      hiddenBackground: focus.hiddenBackground };
  }

  function updateGraphCardSelection() {
    for (const card of document.querySelectorAll("#graph-nodes .graph-card, #flat-cards .graph-card")) {
      const node = card.graphNode;
      if (!node) continue;
      card.classList.toggle("selected", node.node_id === state.selectedNodeId
        || (node.type === "File" && node.path === state.sourcePath));
    }
  }

  function leaveFlatView() {
    state.flatMode = false;
    state.graphFocusPending = true;
    state.graphSequence += 1;
  }

  function createGraphCard(node, flat = false) {
    let card;
    card = makeButton("", `graph-card${flat ? " flat-card" : ""}`, async () => {
      const current = card.graphNode;
      closeCardFilePreview();
      if (card.classList.contains("flat-card")) {
        await selectNode({ id: current.node_id, ...current });
        return;
      }
      if (current.type === "File") {
        const file = state.context?.files?.find((entry) => entry.path === current.path);
        await openSource(current.path, file || {});
        return;
      }
      await selectNode({ id: current.node_id, ...current });
    });
    card.dataset.graphNodeId = node.node_id;
    if (node.type === "Concept" && !flat) {
      card.addEventListener("pointerenter", (event) => {
        if (event.pointerType !== "touch") void showCardFilePreview(card.graphNode, card);
      });
      card.addEventListener("pointerleave", scheduleCardPreviewClose);
      card.addEventListener("focus", () => {
        if (!state.suppressCardPreviewFocus) void showCardFilePreview(card.graphNode, card);
      });
      card.addEventListener("blur", (event) => {
        const host = $("graph-file-preview");
        if (!host?.contains(event.relatedTarget)) scheduleCardPreviewClose();
      });
      card.addEventListener("keydown", async (event) => {
        if (event.key !== "ArrowDown") return;
        event.preventDefault();
        const current = card.graphNode;
        await showCardFilePreview(current, card);
        if (state.activeCardPreview?.node.node_id === current.node_id) {
          $("graph-file-preview")?.querySelector(".graph-file-preview-row, .graph-file-preview-action, .graph-file-preview-close")?.focus();
        }
      });
    }
    return card;
  }

  function updateGraphCard(card, node, position, selected, roleMap, flat = false) {
    card.graphNode = node;
    card.dataset.graphNodeId = node.node_id;
    const className = `graph-card${flat ? " flat-card" : ""}${selected ? " selected" : ""}${node.type === "File" ? " file-node" : ""}`;
    if (card.className !== className) card.className = className;
    if (card.style.left !== `${position.x}px`) card.style.left = `${position.x}px`;
    if (card.style.top !== `${position.y}px`) card.style.top = `${position.y}px`;
    const title = node.type === "Concept" ? "" : [node.name || node.path || node.node_id, node.summary].filter(Boolean).join("\n");
    if (card.title !== title) card.title = title;
    const ariaLabel = flat
      ? `${nodeTypeLabel(node.type)} ${node.name || node.path}。点击后在右侧检查器查看内容。`
      : node.type === "Concept"
        ? `${nodeTypeLabel(node.type)} ${node.name || node.path}。聚焦后显示关联文件预览，按向下键进入文件列表。`
        : `${nodeTypeLabel(node.type)} ${node.name || node.path}`;
    if (card.getAttribute("aria-label") !== ariaLabel) card.setAttribute("aria-label", ariaLabel);
    if (flat) {
      card.setAttribute("aria-controls", "node-inspector");
      card.setAttribute("aria-description", "点击后在右侧检查器查看此节点的内容和关系。");
      card.removeAttribute("aria-haspopup");
      card.removeAttribute("aria-expanded");
    } else if (node.type === "Concept") {
      const attributes = {
        "data-node-id": node.node_id,
        "aria-haspopup": "dialog",
        "aria-controls": "graph-file-preview",
        "aria-expanded": String(state.activeCardPreview?.anchor === card),
        "aria-description": "聚焦后显示此概念的 maps_to 文件映射；按向下键进入预览。",
      };
      for (const [attribute, value] of Object.entries(attributes)) {
        if (card.getAttribute(attribute) !== value) card.setAttribute(attribute, value);
      }
    } else {
      for (const attribute of ["data-node-id", "aria-haspopup", "aria-controls", "aria-expanded", "aria-description"]) {
        card.removeAttribute(attribute);
      }
    }

    const roles = roleMap.get(node.node_id) || [];
    const signature = JSON.stringify([node.type, node.name, node.path, node.state, node.lifecycle, node.summary, roles]);
    if (card.dataset.graphSignature === signature) return;
    const head = el("span", "graph-card-head");
    head.append(el("span", "graph-card-type", nodeTypeLabel(node.type)));
    if (node.state) {
      const confidence = el("span", `graph-card-state${node.state === "tentative" ? " tentative" : ""}`);
      confidence.title = node.state === "confirmed" ? "依据状态：已确认" : "依据状态：待确认";
      head.append(confidence);
    }
    const children = [head, el("span", "graph-card-name", node.name || node.path || node.node_id)];
    if (node.type === "File") {
      children.push(el("span", "graph-card-sub", node.path || ""));
      if (roles.length) {
        const roleList = el("span", "graph-role");
        for (const role of roles) roleList.append(el("span", "", role));
        children.push(roleList);
      }
    } else {
      if (node.lifecycle && node.lifecycle !== "unspecified") {
        children.push(el("span", "graph-card-sub", `生命周期 · ${lifecycleLabel(node.lifecycle)}`));
      }
      if (node.summary) children.push(el("span", "graph-card-sub", node.summary));
    }
    card.replaceChildren(...children);
    card.dataset.graphSignature = signature;
  }

  function ensureGraphArrowhead(svg) {
    if (svg.querySelector("#arrowhead")) return;
    let defs = svg.querySelector("defs");
    if (!defs) {
      defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
      svg.append(defs);
    }
    const marker = document.createElementNS("http://www.w3.org/2000/svg", "marker");
    marker.id = "arrowhead";
    marker.setAttribute("markerWidth", "7"); marker.setAttribute("markerHeight", "7");
    marker.setAttribute("refX", "6"); marker.setAttribute("refY", "3.5"); marker.setAttribute("orient", "auto");
    const arrow = document.createElementNS("http://www.w3.org/2000/svg", "path");
    arrow.setAttribute("d", "M0,0 L7,3.5 L0,7 z"); arrow.setAttribute("fill", "#8eaaa0");
    marker.append(arrow);
    defs.append(marker);
  }

  function renderGraph({ preservePreview = false, anchor } = {}) {
    if (!preservePreview) closeCardFilePreview();
    const nodesHost = $("graph-nodes");
    const svg = $("graph-links");
    const graphStage = $("graph-stage");
    const completeness = $("graph-completeness");
    const more = $("graph-more");
    const mode = state.graphMode;
    const viewportWidth = Math.max(GRAPH_CARD_WIDTH, graphStage.clientWidth);
    const nodes = [...state.graphData.nodes.values()];
    const edges = [...state.graphData.edges.values()];
    const edgeRoleMap = new Map();
    for (const edge of edges) {
      if (edge.relation === "maps_to") {
        const list = edgeRoleMap.get(edge.target_id) || [];
        list.push(...(edge.roles || []));
        edgeRoleMap.set(edge.target_id, [...new Set(list)]);
      }
    }
    if (!nodes.length && state.selectedNode) nodes.push({
      node_id: state.selectedNode.id, type: state.selectedNode.type, name: state.selectedNode.name,
      summary: state.selectedNode.summary || "", path: state.selectedNode.path || null,
      state: state.selectedNode.state || null,
    });
    const continuingStructure = mode === "structure" && state.structurePositions.size > 0;
    const layout = mode === "structure"
      ? structureLayout(nodes, edges, viewportWidth, edgeRoleMap, anchor)
      : graphLayout(nodes, edges, mode, viewportWidth, edgeRoleMap);
    const marginX = Math.ceil(viewportWidth * 0.2);
    const baseHeight = Math.max(layout.height, graphStage.clientHeight);
    const marginY = Math.ceil(graphStage.clientHeight * 0.2) + (layout.topInset || 0);
    const width = Math.ceil(layout.width * 1.4);
    const height = Math.ceil(baseHeight * 1.4);
    for (const position of layout.positions.values()) {
      position.x += marginX;
      position.y += marginY;
    }
    const step = GRAPH_CARD_WIDTH + (GRAPH_SPACING[state.graphSpacing] || GRAPH_SPACING.roomy).horizontal;
    const origin = { x: marginX + (mode === "structure" ? layout.leftDepth * step : 0), y: marginY };
    const oldOrigin = state.graphOrigin;
    const oldScroll = { left: graphStage.scrollLeft, top: graphStage.scrollTop };
    state.graphOrigin = origin;
    nodesHost.querySelector(".graph-empty")?.remove();
    if (nodesHost.style.width !== `${width}px`) nodesHost.style.width = `${width}px`;
    if (nodesHost.style.height !== `${height}px`) nodesHost.style.height = `${height}px`;
    if (nodesHost.dataset.cardMode !== state.graphCardMode) nodesHost.dataset.cardMode = state.graphCardMode;
    if (nodesHost.style.getPropertyValue("--graph-card-width") !== `${GRAPH_CARD_WIDTH}px`) {
      nodesHost.style.setProperty("--graph-card-width", `${GRAPH_CARD_WIDTH}px`);
    }
    if (svg.style.width !== `${width}px`) svg.style.width = `${width}px`;
    if (svg.style.height !== `${height}px`) svg.style.height = `${height}px`;
    const viewBox = `0 0 ${width} ${height}`;
    if (svg.getAttribute("viewBox") !== viewBox) svg.setAttribute("viewBox", viewBox);
    ensureGraphArrowhead(svg);

    const existingPaths = new Map([...svg.querySelectorAll("path[data-graph-edge-id]")]
      .map((path) => [path.dataset.graphEdgeId, path]));
    const existingLabels = new Map([...svg.querySelectorAll("text[data-graph-edge-id]")]
      .map((label) => [label.dataset.graphEdgeId, label]));
    for (const edge of edges) {
      const source = layout.positions.get(edge.source_id);
      const target = layout.positions.get(edge.target_id);
      if (!source || !target) continue;
      const edgeId = String(edge.edge_id);
      const sx = source.x + (target.x >= source.x ? GRAPH_CARD_WIDTH / 2 : -GRAPH_CARD_WIDTH / 2);
      const tx = target.x + (target.x >= source.x ? -GRAPH_CARD_WIDTH / 2 : GRAPH_CARD_WIDTH / 2);
      const mid = (sx + tx) / 2;
      let path = existingPaths.get(edgeId);
      if (!path) {
        path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.dataset.graphEdgeId = edgeId;
        svg.append(path);
      } else existingPaths.delete(edgeId);
      const pathData = `M ${sx} ${source.y} C ${mid} ${source.y}, ${mid} ${target.y}, ${tx} ${target.y}`;
      const pathClass = `${relationClass(edge.relation)}-edge`;
      if (path.getAttribute("d") !== pathData) path.setAttribute("d", pathData);
      if (path.getAttribute("class") !== pathClass) path.setAttribute("class", pathClass);
      if (edge.relation !== "related_to") {
        if (path.getAttribute("marker-end") !== "url(#arrowhead)") path.setAttribute("marker-end", "url(#arrowhead)");
      } else if (path.hasAttribute("marker-end")) path.removeAttribute("marker-end");
      let title = path.querySelector("title");
      if (!title) {
        title = document.createElementNS("http://www.w3.org/2000/svg", "title");
        path.append(title);
      }
      const roleText = edge.roles?.length ? ` · ${edge.roles.join(", ")}` : "";
      const directionText = edge.relation_semantics === "proposal_or_history_to_implementation"
        ? ` · ${edge.source_id} → ${edge.target_id}` : "";
      const titleText = `${edge.relation}${directionText}${roleText}`;
      if (title.textContent !== titleText) title.textContent = titleText;
      if (mode === "relations") {
        let label = existingLabels.get(edgeId);
        if (!label) {
          label = document.createElementNS("http://www.w3.org/2000/svg", "text");
          label.dataset.graphEdgeId = edgeId;
          label.setAttribute("text-anchor", "middle");
          label.classList.add("edge-label");
          svg.append(label);
        } else existingLabels.delete(edgeId);
        const labelX = String((source.x + target.x) / 2);
        const labelY = String((source.y + target.y) / 2 - 8);
        if (label.getAttribute("x") !== labelX) label.setAttribute("x", labelX);
        if (label.getAttribute("y") !== labelY) label.setAttribute("y", labelY);
        const labelText = relationName(edge.relation);
        if (label.textContent !== labelText) label.textContent = labelText;
      } else {
        existingLabels.get(edgeId)?.remove();
        existingLabels.delete(edgeId);
      }
    }
    for (const path of existingPaths.values()) path.remove();
    for (const label of existingLabels.values()) label.remove();

    const existingCards = new Map([...nodesHost.querySelectorAll(".graph-card")]
      .map((card) => [card.dataset.graphNodeId, card]));
    let focusedCard = null;
    for (const [nodeId, position] of layout.positions.entries()) {
      const node = layout.nodeMap.get(nodeId);
      if (!node) continue;
      const selected = nodeId === state.selectedNodeId || (node.type === "File" && node.path === state.sourcePath);
      let card = existingCards.get(nodeId);
      if (card) existingCards.delete(nodeId);
      else card = createGraphCard(node);
      updateGraphCard(card, node, position, selected, edgeRoleMap);
      if (!card.isConnected) nodesHost.append(card);
      if (nodeId === state.selectedNodeId) focusedCard = card;
    }
    for (const card of existingCards.values()) card.remove();

    const displayedNodes = state.graphData.nodes.size;
    const displayedEdges = state.graphData.edges.size;
    const loadedScopes = [...state.structureBranches.values()].flatMap((branch) => structureScopes(branch)
      .filter(({ key }) => branch.scopes.has(key)).map(({ key }) => [key, branch.scopes.get(key)]));
    const traversalResults = mode === "structure"
      ? loadedScopes.map(([, scope]) => scope.result).filter(Boolean)
      : [state.graphResult].filter(Boolean);
    const truncatedResult = traversalResults.find((item) => item.truncated && item.stop_reason !== "depth_limit");
    const reason = truncatedResult?.stop_reason;
    const truncated = Boolean(truncatedResult);
    const hasMore = traversalResults.some((item) => item.next_cursor);
    const failedScopes = [...new Set(loadedScopes.filter(([, scope]) => scope.error).map(([key]) => key))];
    const failedLabels = { ancestors: "祖先", descendants: "子级", grandchildren: "两层子孙", moduleFiles: "模块文件" };
    const databaseEdgeCount = state.project?.semantic_map?.semantic_edge_count;
    const rangeLabel = mode === "relations"
      ? `${state.graphRelations.map(relationName).join(" + ")} · ${directionName(state.graphDirection)} · 1 hop`
      : mode === "files"
        ? "maps_to · 1 hop"
        : `已展开分支 · 当前节点向下 ${state.graphDepth} 层${state.selectedNode?.type === "Module" ? " · 模块文件 1 hop" : ""}`;
    let message;
    if (failedScopes.length) {
      const limited = truncated ? `；${scopeReason(reason)}` : "";
      message = `部分查询未完成：${failedScopes.map((scope) => failedLabels[scope] || scope).join("、")}读取失败${limited}${hasMore ? "；仍有已发现结果的后续页" : "；点击“继续载入”重试"} · 已载入 ${displayedNodes} 个节点 / ${displayedEdges} 条关系。`;
    } else if (hasMore && truncated) {
      message = `查询范围受限：${scopeReason(reason)}；仍有已发现结果的后续页 · 已载入 ${displayedNodes} 个节点 / ${displayedEdges} 条关系。`;
    } else if (hasMore) {
      message = `当前查询仍有后续页 · 已载入 ${displayedNodes} 个节点 / ${displayedEdges} 条关系。`;
    } else if (truncated) {
      message = `当前视图不完整：${scopeReason(reason)} · ${displayedNodes} 节点 / ${displayedEdges} 关系。`;
    } else {
      message = `当前范围完整（${rangeLabel}）· ${displayedNodes} 节点 / ${displayedEdges} 边 · 数据库共 ${databaseEdgeCount ?? "—"} 条语义关系。`;
    }
    if (mode === "structure" && layout.positions.size < displayedNodes) {
      message += ` 画布显示 ${layout.positions.size} / ${displayedNodes} 个已载入节点。`;
    }
    if (layout.hiddenBackground) {
      message += ` 暂收起 ${layout.hiddenBackground} 个非焦点叶节点，可选中对应父节点查看。`;
    }
    completeness.textContent = message;
    $("graph-status").classList.toggle("is-warning", truncated || failedScopes.length > 0);
    more.hidden = !hasMore && failedScopes.length === 0;
    if (!state.flatMode && oldOrigin) {
      graphStage.scrollLeft = oldScroll.left + origin.x - oldOrigin.x;
      graphStage.scrollTop = oldScroll.top + origin.y - oldOrigin.y + (layout.anchorDelta || 0);
    }
    if (!state.flatMode && state.graphFocusPending) {
      const selectedPosition = layout.positions.get(state.selectedNodeId);
      if (focusedCard && continuingStructure) {
        revealGraphCard(graphStage, focusedCard);
      } else if (selectedPosition) {
        let anchorX = viewportWidth / 2;
        if (mode === "structure" && layout.leftDepth > 0) {
          const spacing = GRAPH_SPACING[state.graphSpacing] || GRAPH_SPACING.roomy;
          const maxAnchor = Math.max(GRAPH_CARD_WIDTH / 2 + 16, viewportWidth - GRAPH_CARD_WIDTH / 2 - 24);
          anchorX = Math.min(maxAnchor, Math.max(viewportWidth * 0.72,
            layout.leftDepth * (GRAPH_CARD_WIDTH + spacing.horizontal) + GRAPH_CARD_WIDTH / 2 + 32));
        }
        const maxScrollLeft = Math.max(0, graphStage.scrollWidth - graphStage.clientWidth);
        graphStage.scrollLeft = Math.max(0, Math.min(selectedPosition.x - anchorX, maxScrollLeft));
        graphStage.scrollTop = Math.max(0, selectedPosition.y - graphStage.clientHeight / 2);
      }
      state.graphFocusPending = false;
    }
    if (preservePreview) positionCardFilePreview();
  }

  function revealGraphCard(stage, card) {
    const viewport = stage.getBoundingClientRect();
    const bounds = card.getBoundingClientRect();
    const offset = (start, end, viewStart, viewEnd) => {
      if (start >= viewStart && end <= viewEnd) return 0;
      if (start < viewStart && end > viewEnd) return 0;
      return start < viewStart ? start - viewStart - 12 : end - viewEnd + 12;
    };
    stage.scrollLeft += offset(bounds.left, bounds.right, viewport.left, viewport.right);
    stage.scrollTop += offset(bounds.top, bounds.bottom, viewport.top, viewport.bottom);
  }

  async function loadContext(evidenceOffset = 0, append = false) {
    if (!state.projectId || !state.selectedNodeId || state.selectedNode?.type === "Project") return;
    const sequence = ++state.contextSequence;
    const projectId = state.projectId;
    const nodeId = state.selectedNodeId;
    const response = await postJson("/api/context", {
      project_id: projectId, node_id: nodeId,
      neighbor_limit: 20, evidence_offset: evidenceOffset, evidence_limit: 20,
    });
    if (sequence !== state.contextSequence || projectId !== state.projectId || nodeId !== state.selectedNodeId) return;
    if (append && state.context) {
      response.evidence = [...(state.context.evidence || []), ...(response.evidence || [])];
      response.evidence_page = response.evidence_page;
    }
    state.context = response;
    if (state.selectedNode) state.selectedNode = { ...state.selectedNode, ...response.node };
    renderInspector();
    $("footer-scope").textContent = response.truncated
      ? "当前检查器含有分页或预算截断内容"
      : "当前检查器查询范围完整";
  }

  function renderInspector() {
    const empty = $("inspector-empty");
    const projectPanel = $("project-inspector");
    const conceptPanel = $("concept-inspector");
    const sourcePanel = $("source-inspector");
    const node = state.selectedNode;
    empty.hidden = Boolean(node);
    projectPanel.hidden = !node || node.type !== "Project";
    conceptPanel.hidden = !node || !["Concept", "Module"].includes(node.type);
    sourcePanel.hidden = !state.sourcePath;
    if (!node) return;
    if (node.type === "Project") {
      renderProjectInspector();
    } else if (node.type === "Concept" || node.type === "Module") {
      renderConceptInspector();
    }
    if (state.sourcePath) renderSourceInspector();
  }

  function renderProjectInspector() {
    const project = state.project;
    if (!project) return;
    $("project-inspector-name").textContent = projectDisplayName(project);
    $("project-root").textContent = project.root || "项目根目录不可用";
    const last = project.last_successful_refresh;
    $("project-overview-meta").replaceChildren(
      statItem("项目 ID", projectIdentityLabel(project)),
      statItem("文件数", project.discovered_file_count ?? "—"),
      statItem("目录数", project.discovered_directory_count ?? "—"),
      statItem("最近清单刷新", formatDate(last?.finished_at || last?.started_at)),
      statItem("刷新范围", last?.scope || "—"),
    );
    const coverage = project.semantic_map || {};
    $("project-coverage-meta").replaceChildren(
      statItem("Module / Concept", coverage.semantic_node_count ?? "—"),
      statItem("语义关系", coverage.semantic_edge_count ?? "—"),
      statItem("已映射文件", coverage.mapped_file_count ?? "—"),
      statItem("依据文件", coverage.evidence_file_count ?? "—"),
      statItem("最近保存观察", formatDate(coverage.freshness?.latest_observation_at)),
      statItem("未核验项", coverage.freshness?.unchecked_owner_count ?? "—"),
    );
    const relationCounts = $("relation-counts");
    relationCounts.replaceChildren();
    for (const relation of ["contains", "depends_on", "related_to", "proposes_for", "maps_to"]) {
      const count = coverage.relation_counts?.[relation];
      if (count === undefined) continue;
      const item = el("span", "relation-count-chip");
      item.append(el("span", "", relationName(relation)), el("strong", "", count));
      relationCounts.append(item);
    }
    if (!relationCounts.childElementCount) {
      relationCounts.append(el("span", "tree-message", "后端尚未返回关系类型计数。"));
    }
  }

  function renderConceptInspector() {
    const context = state.context;
    const node = context?.node || state.selectedNode;
    if (!node) return;
    $("node-type").textContent = nodeTypeLabel(node.type);
    const stateLabel = $("node-state");
    stateLabel.textContent = node.state === "confirmed" ? "依据已确认" : node.state === "tentative" ? "依据待确认" : "依据未标注";
    stateLabel.className = `state-pill${node.state ? ` ${node.state}` : ""}`;
    $("node-lifecycle").textContent = `阶段 · ${lifecycleLabel(node.lifecycle)}`;
    $("node-name").textContent = node.name || node.id;
    $("node-id").textContent = node.id || "—";
    $("association-section").hidden = node.type !== "Concept";
    $("maps-to-create-open").hidden = node.type !== "Concept";
    $("node-summary").textContent = node.summary || "此概念尚无摘要。";
    const aliases = $("node-aliases");
    aliases.replaceChildren();
    for (const alias of node.aliases || []) aliases.append(el("span", "alias-chip", alias));
    const freshness = context?.node_freshness;
    $("node-times").replaceChildren(
      statItem("概念记录", formatDate(node.created_at)),
      statItem("摘要更新时间", formatDate(node.updated_at)),
      statItem("观察记录时间", formatDate(freshness?.observed_at)),
      statItem("最近保存观察", freshnessLabel(freshness).text),
    );

    const fileMeta = new Map((context?.files || []).map((file) => [file.path, file]));
    renderAssociations(fileMeta);
    renderEvidence(fileMeta);
    renderOtherRelations(fileMeta);
    const evidenceCount = context?.evidence_page?.total ?? context?.evidence?.length ?? 0;
    $("verify-button").disabled = evidenceCount === 0;
    const label = freshnessLabel(freshness);
    const explanation = freshnessExplanation(freshness);
    $("verify-note").textContent = evidenceCount === 0
      ? "此节点没有文件级依据可供核验。"
      : freshness?.observed_at
        ? `${label.text}${explanation ? ` · ${explanation}` : ""} · ${formatDate(freshness.observed_at)}。这是最近保存的观察，不保证文件此刻仍未变化。点击后只更新此节点的派生观察。`
        : "尚无核验观察。点击后检查此节点的文件级依据并记录结果。";
  }

  function renderAssociations(fileMeta) {
    const list = $("association-list");
    list.replaceChildren();
    const edges = [...state.mappings.edges.values()].filter((edge) => edge.relation === "maps_to");
    $("association-count").textContent = state.mappingResult?.total_edges ?? edges.length;
    for (const edge of edges) {
      const fileNode = state.mappings.nodes.get(edge.target_id);
      if (!fileNode) continue;
      const path = fileNode.path || fileNode.name;
      const card = makeButton("", "file-card", () => openSource(path, fileMeta.get(path) || {}));
      const top = el("span", "file-card-top");
      top.append(el("span", "file-icon"), el("code", "file-path", path));
      card.append(top);
      const roleList = el("span", "file-role-list");
      for (const role of edge.roles?.length ? edge.roles : ["unspecified"]) roleList.append(el("span", "file-role", role));
      card.append(roleList);
      const metadata = fileMeta.get(path) || {};
      card.append(el("span", "file-card-meta", `清单 mtime ${formatMtime(metadata.mtime_ns)} · 记录 ${formatDate(metadata.indexed_at)}`));
      const row = el("div", "file-association-row");
      row.append(card);
      if (!edge.managed) {
        const actions = el("div", "file-association-actions");
        actions.append(makeButton("角色", "text-button", () => openGraphEdit("patch_edge", edge)));
        actions.append(makeButton("删除", "text-button edge-delete", () => openGraphEdit("delete_edge", edge)));
        actions.append(makeButton("转移", "text-button", () => openGraphEdit("transfer_edge", edge)));
        row.append(actions);
      }
      list.append(row);
    }
    if (!edges.length && state.mappingResult?.complete) {
      list.append(el("div", "tree-message", "此 Concept 尚无 maps_to 文件关联。"));
    }
    if (state.mappingResult?.truncated && state.mappingCursor) {
      list.append(el("div", "tree-message", `关联范围受限：${scopeReason(state.mappingResult.stop_reason)}；仍可载入已发现的文件关联。`));
    }
    if (state.mappingCursor) {
      list.append(makeButton("继续载入关联文件 →", "text-button", async () => {
        await loadMappings(false);
      }));
    } else if (state.mappingResult?.stop_reason && state.mappingResult.stop_reason !== "depth_limit") {
      list.append(el("div", "tree-message", `文件关联结果不完整：${scopeReason(state.mappingResult.stop_reason)}`));
    }
  }

  function renderEvidence(fileMeta) {
    const list = $("evidence-list");
    list.replaceChildren();
    const evidence = state.context?.evidence || [];
    const freshness = state.context?.node_freshness;
    const ownerStatus = freshnessLabel(freshness);
    const stalePaths = new Set(freshness?.stale_paths || []);
    for (const item of evidence) {
      const meta = fileMeta.get(item.path) || {};
      const card = makeButton("", "evidence-card", () => openSource(item.path, meta));
      const top = el("span", "evidence-card-top");
      top.append(el("span", "file-icon"), el("code", "file-path", item.path));
      const pathStale = stalePaths.has(item.path);
      const pathStatus = pathStale ? "stale" : ownerStatus.className === "fresh" ? "fresh" : "unknown";
      const statusDot = el("span", `evidence-status ${pathStatus}`, "");
      statusDot.title = `${pathStale ? "最近保存观察发现此依据有变化" : ownerStatus.text}；可能已过时。`;
      statusDot.setAttribute("aria-label", statusDot.title);
      top.append(statusDot);
      card.append(top);
      const metaLine = el("span", "evidence-meta");
      metaLine.append(el("span", "", `修改时间 ${formatMtime(meta.mtime_ns)}`));
      metaLine.append(el("span", "", `依据记录 ${formatDate(item.created_at)}`));
      card.append(metaLine);
      list.append(card);
    }
    if (!evidence.length) list.append(el("div", "tree-message", "此节点没有保存文件级依据。"));
    const page = state.context?.evidence_page;
    $("evidence-count").textContent = page?.total ?? evidence.length;
    const footer = $("evidence-footer");
    footer.replaceChildren();
    if (page?.next_offset !== null && page?.next_offset !== undefined) {
      footer.append(makeButton(`继续载入 · 已显示 ${evidence.length} / ${page.total}`, "text-button", async () => {
        await loadContext(page.next_offset, true);
      }));
    } else if (page && !page.complete) {
      footer.textContent = "依据列表未完整；当前查询受输出预算限制。";
    } else if (state.context?.truncated) {
      footer.textContent = "局部关系或祖先结果存在截断，其他区域可单独继续查询。";
    }
  }

  function renderOtherRelations(fileMeta) {
    const section = $("other-relations-section");
    const list = $("other-relations-list");
    list.replaceChildren();
    const relations = (state.context?.neighbors || []).filter((edge) => edge.relation !== "maps_to");
    section.hidden = !relations.length;
    $("other-relations-count").textContent = relations.length;
    for (const edge of relations) {
      const row = el("div", "relation-card");
      row.append(el("span", "relation-line"), el("code", "relation-label", relationName(edge.relation)));
      const proposalNote = proposalDirectionNote(edge);
      if (proposalNote) row.append(el("span", "relation-freshness", proposalNote));
      const name = edge.peer?.name || edge.peer?.path || edge.peer?.id;
      row.append(makeButton(name, "relation-name", async () => {
        if (["Concept", "Module"].includes(edge.peer?.type)) await selectNode({ id: edge.peer.id, ...edge.peer });
      }));
      const edgeStatus = freshnessLabel(edge.freshness);
      const status = el("span", `relation-freshness ${edgeStatus.className}`, edgeStatus.text);
      const observationTime = edge.freshness?.observed_at
        ? `记录于 ${formatDate(edge.freshness.observed_at)}` : "没有记录观察时间";
      const explanation = freshnessExplanation(edge.freshness);
      status.title = `${edgeStatus.text} · ${observationTime}${explanation ? ` · ${explanation}` : ""}。这是最近保存的观察，可能已过时。`;
      row.append(status);
      if (!edge.managed && !["Project", "File"].includes(edge.peer?.type)) {
        row.append(makeButton("转移", "text-button", () => openGraphEdit("transfer_edge", edge)));
        row.append(makeButton("删除", "text-button edge-delete", () => openGraphEdit("delete_edge", edge)));
      }
      if (edge.evidence?.length) {
        const verify = makeButton("核验", "relation-check", async () => {
          await verifyOwner("edge", edge.edge_id);
        });
        verify.title = `重新核验 ${edge.relation} 关系的文件级依据`;
        row.append(verify);
      }
      list.append(row);
      if (edge.evidence?.length) {
        for (const item of edge.evidence) {
          const meta = fileMeta.get(item.path) || {};
          const evidenceButton = makeButton(`${item.path} · ${formatDate(item.created_at)}`, "text-button", () => openSource(item.path, meta));
          evidenceButton.style.marginLeft = "30px";
          evidenceButton.style.textAlign = "left";
          list.append(evidenceButton);
        }
        if (edge.evidence_page?.next_offset !== null && edge.evidence_page?.next_offset !== undefined) {
          list.append(makeButton(`继续载入关系依据 · 已显示 ${edge.evidence.length} / ${edge.evidence_page.total}`, "text-button", async () => {
            await loadMoreEdgeEvidence(edge.edge_id, edge.evidence_page.next_offset);
          }));
        } else if (edge.evidence_page && !edge.evidence_page.complete) {
          list.append(el("div", "tree-message", "关系依据列表不完整，当前查询受输出预算限制。"));
        }
      }
    }
    const completeness = state.context?.completeness?.neighbors;
    section.hidden = !relations.length && (!completeness || completeness.complete);
    if (completeness && !completeness.complete) {
      const note = el("div", "tree-message", `直接关系区段显示 ${completeness.returned} / ${completeness.total} 条；${scopeReason(completeness.reason)}，未返回部分可能还包含其他关系。`);
      list.append(note);
    }
  }

  const graphEditTitles = {
    create_node: "新增语义节点", patch_node: "编辑语义节点", delete_node: "删除语义节点",
    create_edge: "新增关系", patch_edge: "编辑文件关联角色", delete_edge: "删除关系",
    transfer_edge: "转移关系",
  };

  function addGraphEditField(label, id, value, { wide = false, type = "text", hint = "" } = {}) {
    const field = el("label", `graph-edit-field${wide ? " wide" : ""}`);
    field.append(el("span", "", label));
    const input = el("input");
    input.id = id;
    input.type = type;
    input.value = value ?? "";
    field.append(input);
    if (hint) field.append(el("span", "graph-edit-hint", hint));
    $("graph-edit-fields").append(field);
    return input;
  }

  function addGraphEditTextarea(label, id, value, hint = "") {
    const field = el("label", "graph-edit-field wide");
    field.append(el("span", "", label));
    const input = el("textarea");
    input.id = id;
    input.value = value ?? "";
    field.append(input);
    if (hint) field.append(el("span", "graph-edit-hint", hint));
    $("graph-edit-fields").append(field);
    return input;
  }

  function addGraphEditSelect(label, id, options, selected, { multiple = false, hint = "" } = {}) {
    const field = el("label", "graph-edit-field");
    field.append(el("span", "", label));
    const select = el("select");
    select.id = id;
    select.multiple = multiple;
    for (const [value, text] of options) {
      const option = new Option(text, value);
      option.selected = multiple ? selected.includes(value) : value === selected;
      select.add(option);
    }
    field.append(select);
    if (hint) field.append(el("span", "graph-edit-hint", hint));
    $("graph-edit-fields").append(field);
    return select;
  }

  function addGraphEditTargetSearch() {
    const field = el("div", "graph-edit-field wide");
    const label = el("label", "", "查找关系目标");
    label.htmlFor = "graph-edit-target-query";
    field.append(label);
    const row = el("div", "graph-edit-search-row");
    const input = el("input");
    input.id = "graph-edit-target-query";
    input.autocomplete = "off";
    const search = makeButton("查找", "quiet-button", searchGraphEditTargets);
    row.append(input, search);
    field.append(row);
    field.append(el("span", "graph-edit-hint", state.graphEdit?.operation === "transfer_edge"
      ? ( ["maps_to", "proposes_for"].includes(state.graphEdit.entity?.relation)
        ? "选择接收此关系的 Concept；关系类型、方向、roles 和 Evidence 会保留。"
        : "选择接收此关系的 Module 或 Concept；关系类型、方向、roles 和 Evidence 会保留。")
      : "选择搜索结果后再预览关系；maps_to 使用已进入清单的项目内相对文件路径。"));
    const selected = el("span", "graph-edit-hint");
    selected.id = "graph-edit-target-selected";
    field.append(selected);
    const results = el("div", "graph-edit-targets");
    results.id = "graph-edit-targets";
    field.append(results);
    $("graph-edit-fields").append(field);
  }

  function openGraphEdit(operation, entity = null) {
    if (!state.projectId) return;
    const node = entity || state.context?.node || state.selectedNode;
    if (operation !== "create_node" && operation !== "create_edge"
        && !node && !entity) return;
    if (["patch_node", "delete_node", "create_edge"].includes(operation)
        && !["Module", "Concept"].includes(node?.type)) return;
    if (operation === "transfer_edge" && !["Module", "Concept"].includes(state.selectedNode?.type)) return;
    state.graphEdit = {
      operation, entity: node, projectId: state.projectId, target: null,
      plan: null, changes: null, ready: false, createdNode: null,
    };
    state.graphEditSequence += 1;
    state.graphEditTargetSequence += 1;
    const fields = $("graph-edit-fields");
    fields.replaceChildren();
    $("graph-edit-title").textContent = graphEditTitles[operation] || "编辑语义图";
    $("graph-edit-intro").textContent = `${projectDisplayName(state.project)} · ${state.projectId}`;
    $("graph-edit-status").textContent = "先预览计划；未通过完整校验时不能提交。";
    $("graph-edit-status").classList.remove("error");
    $("graph-edit-summary").hidden = true;
    $("graph-edit-plan-result").replaceChildren();
    $("graph-edit-confirm-wrap").hidden = true;
    $("graph-edit-confirm").checked = false;
    $("graph-edit-apply").disabled = true;

    if (operation === "create_node") {
      const type = addGraphEditSelect("节点类型", "graph-edit-node-type", [["Concept", "Concept"], ["Module", "Module"]], "Concept");
      const id = addGraphEditField("稳定 ID", "graph-edit-node-id", "", {
        wide: true, hint: "Concept 使用 concept: 前缀，Module 使用 module: 前缀。",
      });
      type.addEventListener("change", () => {
        id.placeholder = type.value === "Module" ? "module:stable-id" : "concept:stable-id";
      });
      id.placeholder = "concept:stable-id";
      addGraphEditField("名称", "graph-edit-node-name", "", { wide: true });
      addGraphEditTextarea("摘要", "graph-edit-node-summary", "", "新节点以 tentative 状态创建；本界面保留 Evidence，不接收版本令牌。")
        .rows = 3;
      addGraphEditTextarea("别名（JSON 数组）", "graph-edit-node-aliases", "[]", "例如 [\"旧名称\", \"English name\"]").rows = 3;
      addGraphEditSelect("实施阶段", "graph-edit-node-lifecycle", [
        ["unspecified", "未标注"], ["proposed", "提案"], ["implemented", "已实施"], ["historical", "历史"],
      ], "unspecified");
      state.graphEdit.createdNode = null;
    } else if (operation === "patch_node") {
      fields.append(el("div", "graph-edit-hint wide", `节点 ID：${node.id} · 现有 Evidence 将原样保留。`));
      addGraphEditField("名称", "graph-edit-node-name", node.name || "", { wide: true });
      addGraphEditTextarea("摘要", "graph-edit-node-summary", node.summary || "").rows = 3;
      addGraphEditTextarea("别名（JSON 数组）", "graph-edit-node-aliases", JSON.stringify(node.aliases || [], null, 2), "修改其他字段时也会保留未改动的 Evidence。").rows = 3;
      addGraphEditSelect("依据状态", "graph-edit-node-state", [["tentative", "待确认"], ["confirmed", "已确认"]], node.state || "tentative");
      addGraphEditSelect("实施阶段", "graph-edit-node-lifecycle", [
        ["unspecified", "未标注"], ["proposed", "提案"], ["implemented", "已实施"], ["historical", "历史"],
      ], node.lifecycle || "unspecified");
    } else if (operation === "delete_node") {
      fields.append(el("div", "graph-edit-hint wide", `将删除 ${node.name || node.id}（${node.id}）。计划会列出级联关系与 Evidence 影响。`));
    } else if (operation === "create_edge") {
      const relationOptions = [
        ["contains", "contains · 组成"], ["depends_on", "depends_on · 直接依赖"],
        ["related_to", "related_to · 相关"], ["proposes_for", "proposes_for · 提案指向实现"],
        ["maps_to", "maps_to · 文件导航"],
      ].filter(([relation]) => (relation !== "maps_to" && relation !== "proposes_for") || node.type === "Concept");
      addGraphEditSelect("关系类型", "graph-edit-relation", [
        ...relationOptions,
      ], operation === "create_edge" && entity?.relation ? entity.relation : "depends_on");
      addGraphEditSelect("端点方向", "graph-edit-direction", [["outgoing", "当前节点 → 目标"], ["incoming", "目标 → 当前节点"]], "outgoing");
      addGraphEditTargetSearch();
      const roles = addGraphEditSelect("maps_to 角色", "graph-edit-roles", [
        ["implementation", "implementation"], ["documentation", "documentation"],
        ["test", "test"], ["unspecified", "unspecified"],
      ], ["unspecified"], { multiple: true, hint: "按住 Ctrl 可选择多项；未选择时使用 unspecified。" });
      roles.parentElement.dataset.graphEditRoles = "true";
      $("graph-edit-relation").addEventListener("change", () => {
        state.graphEdit.target = null;
        $("graph-edit-target-selected").textContent = "";
        $("graph-edit-targets").replaceChildren();
        updateGraphEditTargetHint();
        invalidateGraphEditPlan();
      });
      updateGraphEditTargetHint();
    } else if (operation === "patch_edge") {
      fields.append(el("div", "graph-edit-hint wide", `${node.source_id} — ${node.relation} → ${node.target_id} · 现有 Evidence 将保留。`));
      addGraphEditSelect("文件关联角色", "graph-edit-roles", [
        ["implementation", "implementation"], ["documentation", "documentation"],
        ["test", "test"], ["unspecified", "unspecified"],
      ], node.roles?.length ? node.roles : ["unspecified"], { multiple: true });
    } else if (operation === "delete_edge") {
      fields.append(el("div", "graph-edit-hint wide", `将删除关系：${node.source_id} — ${node.relation} → ${node.target_id}。计划会列出关联 Evidence 影响。`));
    } else if (operation === "transfer_edge") {
      fields.append(el("div", "graph-edit-hint wide", `从当前节点 ${state.selectedNodeId} 转移：${node.source_id} — ${node.relation} → ${node.target_id}。源节点保留。`));
      addGraphEditTargetSearch();
    }
    $("graph-edit-dialog").showModal();
    $("graph-edit-fields").querySelector("input, select, textarea")?.focus();
  }

  function updateGraphEditTargetHint() {
    const relation = state.graphEdit?.operation === "create_edge" ? $("graph-edit-relation")?.value : null;
    const query = $("graph-edit-target-query");
    const label = query?.closest(".graph-edit-field")?.querySelector("label");
    const hint = query?.closest(".graph-edit-field")?.querySelector(".graph-edit-hint");
    const direction = $("graph-edit-direction")?.closest(".graph-edit-field");
    const roles = $("graph-edit-roles")?.closest(".graph-edit-field");
    if (!query) return;
    const mapsTo = relation === "maps_to";
    if (label) label.textContent = mapsTo ? "项目内文件路径" : "节点名称、别名或 ID";
    query.placeholder = mapsTo ? "src/example.py" : "搜索目标节点";
    if (hint) hint.textContent = mapsTo
      ? "输入已进入清单的精确项目内相对文件路径；未索引文件需先扫描。"
      : "选择已有 Module 或 Concept；新关系端点必须属于当前项目。";
    if (direction) direction.hidden = mapsTo;
    if (roles) roles.hidden = !mapsTo;
  }

  async function searchGraphEditTargets() {
    const edit = state.graphEdit;
    const query = $("graph-edit-target-query")?.value.trim();
    if (!edit || !query) return;
    const sequence = ++state.graphEditTargetSequence;
    const results = $("graph-edit-targets");
    results.replaceChildren();
    $("graph-edit-status").classList.remove("error");
    $("graph-edit-status").textContent = "正在查找目标…";
    try {
      const relation = edit.operation === "create_edge" ? $("graph-edit-relation")?.value
        : edit.operation === "transfer_edge" ? edit.entity.relation : null;
      if (edit.operation === "create_edge" && relation === "maps_to") {
        const response = await postJson("/api/resolve-paths", { project_id: edit.projectId, paths: [query] });
        if (sequence !== state.graphEditTargetSequence || edit !== state.graphEdit) return;
        const result = response.results?.[0];
        if (!result?.ok || !result.node_id) {
          results.append(el("div", "tree-message", result?.message || "该路径尚无可用 File 节点。"));
          $("graph-edit-status").textContent = "未找到可关联的文件。";
          return;
        }
        selectGraphEditTarget({ id: result.node_id, type: "File", name: result.path || query });
      } else {
        const nodeTypes = ["maps_to", "proposes_for"].includes(relation) ? ["Concept"] : ["Concept", "Module"];
        const response = await postJson("/api/search-map", {
          project_id: edit.projectId, query, limit: 10, offset: 0, node_types: nodeTypes,
        });
        if (sequence !== state.graphEditTargetSequence || edit !== state.graphEdit) return;
        const candidates = (response.results || []).filter((item) => (item.id || item.node_id) !== state.selectedNodeId);
        if (!candidates.length) {
          results.append(el("div", "tree-message", "当前图索引中没有匹配的语义节点。"));
          $("graph-edit-status").textContent = "未找到可用关系目标。";
          return;
        }
        for (const item of candidates) {
          const candidate = { id: item.id || item.node_id, type: item.type, name: item.name || item.id };
          results.append(makeButton(`${candidate.name} · ${candidate.type} · ${candidate.id}`, "graph-edit-target-option", () => {
            selectGraphEditTarget(candidate);
          }, { "aria-pressed": String(edit.target?.id === candidate.id) }));
        }
        const total = response.total ?? response.results.length;
        $("graph-edit-status").textContent = `${candidates.length} / ${total} 个候选；选择目标后预览关系，候选过多时细化关键词。`;
      }
    } catch (error) {
      if (sequence !== state.graphEditTargetSequence || edit !== state.graphEdit) return;
      results.append(el("div", "tree-message", friendlyError(error)));
      $("graph-edit-status").textContent = friendlyError(error);
      $("graph-edit-status").classList.add("error");
    }
  }

  function selectGraphEditTarget(target) {
    if (!state.graphEdit) return;
    state.graphEdit.target = target;
    $("graph-edit-target-selected").textContent = `已选：${target.name} · ${target.id}`;
    for (const button of $("graph-edit-targets").querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.textContent.includes(target.id)));
    }
    invalidateGraphEditPlan();
  }

  function parseGraphEditAliases(value) {
    const aliases = JSON.parse(value);
    if (!Array.isArray(aliases) || aliases.some((item) => typeof item !== "string")) {
      throw new Error("别名必须是 JSON 字符串数组。");
    }
    return aliases;
  }

  function selectedGraphEditRoles() {
    const values = [...$("graph-edit-roles").selectedOptions].map((option) => option.value);
    return values.length ? values : ["unspecified"];
  }

  function buildGraphEditChanges(edit) {
    const operation = edit.operation;
    const node = edit.entity;
    if (operation === "create_node") {
      const value = {
        id: $("graph-edit-node-id").value.trim(),
        type: $("graph-edit-node-type").value,
        name: $("graph-edit-node-name").value,
        summary: $("graph-edit-node-summary").value,
        aliases: parseGraphEditAliases($("graph-edit-node-aliases").value),
        // shortcut: Evidence stays server-side; add a token-safe capture flow before supporting confirmed creation.
        state: "tentative",
        lifecycle: $("graph-edit-node-lifecycle").value,
      };
      edit.createdNode = { id: value.id, type: value.type, name: value.name };
      return [{ op: operation, node: value }];
    }
    if (operation === "patch_node") {
      const fields = {
        name: $("graph-edit-node-name").value,
        summary: $("graph-edit-node-summary").value,
        aliases: parseGraphEditAliases($("graph-edit-node-aliases").value),
        state: $("graph-edit-node-state").value,
        lifecycle: $("graph-edit-node-lifecycle").value,
      };
      for (const key of Object.keys(fields)) {
        if (JSON.stringify(fields[key]) === JSON.stringify(node[key] ?? (key === "aliases" ? [] : ""))) delete fields[key];
      }
      if (!Object.keys(fields).length) throw new Error("内容没有变化。");
      return [{ op: operation, id: node.id, fields }];
    }
    if (operation === "delete_node") return [{ op: operation, id: node.id }];
    if (operation === "create_edge") {
      if (!edit.target) throw new Error("请先查找并选择关系目标。");
      const relation = $("graph-edit-relation").value;
      const sourceId = relation === "maps_to" || $("graph-edit-direction").value === "outgoing"
        ? state.selectedNodeId : edit.target.id;
      const targetId = sourceId === state.selectedNodeId ? edit.target.id : state.selectedNodeId;
      const edge = { source_id: sourceId, relation, target_id: targetId };
      if (relation === "maps_to") edge.roles = selectedGraphEditRoles();
      return [{ op: operation, edge }];
    }
    if (operation === "patch_edge") {
      const roles = selectedGraphEditRoles();
      if (JSON.stringify([...roles].sort()) === JSON.stringify([...(node.roles?.length ? node.roles : ["unspecified"])].sort())) {
        throw new Error("关联角色没有变化。");
      }
      return [{ op: operation, source_id: node.source_id, relation: node.relation,
        target_id: node.target_id, fields: { roles } }];
    }
    if (operation === "delete_edge") return [{
      op: operation, source_id: node.source_id, relation: node.relation, target_id: node.target_id,
    }];
    throw new Error("不支持的图操作。");
  }

  function invalidateGraphEditPlan() {
    const edit = state.graphEdit;
    if (!edit) return;
    edit.plan = null;
    edit.changes = null;
    edit.ready = false;
    state.graphEditSequence += 1;
    $("graph-edit-summary").hidden = true;
    $("graph-edit-plan-result").replaceChildren();
    $("graph-edit-confirm-wrap").hidden = true;
    $("graph-edit-confirm").checked = false;
    $("graph-edit-apply").disabled = true;
    $("graph-edit-status").classList.remove("error");
    $("graph-edit-status").textContent = "表单已变化，请重新预览计划。";
  }

  function renderGraphEditErrors(error) {
    const payload = error?.payload || {};
    const errors = payload.errors || payload.validation?.errors || [];
    const list = $("graph-edit-plan-result");
    list.replaceChildren();
    $("graph-edit-summary").hidden = true;
    $("graph-edit-confirm-wrap").hidden = true;
    $("graph-edit-apply").disabled = true;
    $("graph-edit-status").classList.add("error");
    $("graph-edit-status").textContent = error?.message || friendlyError(error);
    for (const item of errors) {
      const detail = el("article", "graph-edit-change");
      detail.append(el("h3", "", item.message || item.error || "校验失败"));
      if (item.field || Number.isInteger(item.operation_index)) {
        detail.append(el("div", "graph-edit-hint", [item.field, Number.isInteger(item.operation_index) ? `操作 ${item.operation_index + 1}` : ""].filter(Boolean).join(" · ")));
      }
      if (item.details) detail.append(el("pre", "", JSON.stringify(item.details, null, 2)));
      list.append(detail);
    }
    for (const note of payload.unvalidated || []) list.append(el("div", "tree-message", note));
  }

  function renderGraphEditPlan(response, edit) {
    const list = $("graph-edit-plan-result");
    list.replaceChildren();
    for (const item of response.changes_preview || []) {
      const card = el("article", "graph-edit-change");
      card.append(el("h3", "", `${item.index + 1}. ${item.operation}`));
      const view = {
        target: item.target,
        before: item.before,
        after: item.after,
        cascade: item.cascade,
      };
      card.append(el("pre", "", JSON.stringify(view, null, 2)));
      list.append(card);
    }
    const impact = response.impact || {};
    const validation = response.validation || {};
    $("graph-edit-summary").textContent = `修订 ${response.map_revision} · ${JSON.stringify(impact)} · Evidence 文件校验 ${validation.validation_work?.files_checked ?? 0}`;
    $("graph-edit-summary").hidden = false;
    const complete = response.errors_complete !== false
      && validation.errors_complete !== false
      && impact.cascade_complete !== false
      && !response.unvalidated?.length;
    edit.ready = response.ok === true && validation.valid === true && complete;
    edit.plan = response;
    $("graph-edit-confirm").checked = false;
    $("graph-edit-confirm-wrap").hidden = !edit.ready;
    $("graph-edit-status").classList.toggle("error", !edit.ready);
    $("graph-edit-status").textContent = edit.ready
      ? "计划有效且检查完整。确认差异后可提交。"
      : "计划校验不完整或存在错误，不能提交。";
    $("graph-edit-apply").disabled = true;
  }

  async function planGraphEdit(event) {
    event.preventDefault();
    const edit = state.graphEdit;
    if (!edit) return;
    let changes = null;
    try {
      if (edit.operation === "transfer_edge") {
        if (!edit.target) throw new Error("请先查找并选择接收关系的目标节点。");
      } else changes = buildGraphEditChanges(edit);
    } catch (error) {
      renderGraphEditErrors(error);
      return;
    }
    const sequence = ++state.graphEditSequence;
    edit.changes = changes;
    edit.plan = null;
    edit.ready = false;
    $("graph-edit-plan").disabled = true;
    $("graph-edit-status").classList.remove("error");
    $("graph-edit-status").textContent = "正在校验差异和影响…";
    $("graph-edit-plan-result").replaceChildren();
    $("graph-edit-confirm-wrap").hidden = true;
    $("graph-edit-apply").disabled = true;
    try {
      const response = edit.operation === "transfer_edge"
        ? await postJson("/api/graph-transfer", {
          project_id: edit.projectId, source_id: state.selectedNodeId,
          target_id: edit.target.id, edge_id: edit.entity.edge_id, phase: "plan",
        })
        : await postJson("/api/graph-edit", { project_id: edit.projectId, changes, phase: "plan" });
      if (edit !== state.graphEdit || sequence !== state.graphEditSequence || edit.projectId !== state.projectId) return;
      renderGraphEditPlan(response, edit);
    } catch (error) {
      if (edit !== state.graphEdit || sequence !== state.graphEditSequence || edit.projectId !== state.projectId) return;
      renderGraphEditErrors(error);
    } finally {
      if (edit === state.graphEdit) $("graph-edit-plan").disabled = false;
    }
  }

  function updateGraphEditApply() {
    const edit = state.graphEdit;
    $("graph-edit-apply").disabled = !edit?.ready || !$("graph-edit-confirm").checked;
  }

  async function refreshProjectSummary(projectId) {
    const itemIndex = state.projects.findIndex((project) => project.project_id === projectId);
    if (itemIndex < 0) return;
    const offset = Math.floor(itemIndex / 50) * 50;
    const response = await getJson(`/api/status?limit=50&offset=${offset}`);
    const updated = response.projects?.find((project) => project.project_id === projectId);
    if (!updated || state.projectId !== projectId) return;
    state.projects[itemIndex] = updated;
    state.project = updated;
    setProjectMeta(updated);
  }

  async function applyGraphEdit() {
    const edit = state.graphEdit;
    if (!edit?.ready || !$("graph-edit-confirm").checked) return;
    const plan = edit.plan;
    $("graph-edit-apply").disabled = true;
    $("graph-edit-status").classList.remove("error");
    $("graph-edit-status").textContent = "正在复验修订和文件依据并提交…";
    try {
      const response = edit.operation === "transfer_edge"
        ? await postJson("/api/graph-transfer", {
          project_id: edit.projectId, source_id: state.selectedNodeId,
          target_id: edit.target.id, edge_id: edit.entity.edge_id,
          phase: "apply", expected_revision: plan.expected_revision,
        })
        : await postJson("/api/graph-edit", {
          project_id: edit.projectId, changes: edit.changes,
          phase: "apply", expected_revision: plan.expected_revision,
        });
      if (edit !== state.graphEdit || edit.projectId !== state.projectId) return;
      $("graph-edit-dialog").close();
      state.graphEdit = null;
      showToast("语义图变更已提交。");
      await refreshGraphAfterEdit(edit, response);
    } catch (error) {
      if (edit !== state.graphEdit) return;
      if (error?.payload?.committed === true) {
        $("graph-edit-dialog").close();
        state.graphEdit = null;
        showToast("变更已提交，但回执超出显示上限；当前视图已刷新。");
        await refreshGraphAfterEdit(edit, plan);
        return;
      }
      edit.plan = null;
      edit.ready = false;
      $("graph-edit-confirm").checked = false;
      renderGraphEditErrors(error);
    }
  }

  async function refreshStructureSummary(projectId, nodeId, summary) {
    const updateSummary = (nodes) => {
      const node = nodes.get(nodeId);
      if (node) node.summary = summary;
    };
    for (const branch of state.structureBranches.values()) {
      for (const scope of branch.scopes.values()) updateSummary(scope.nodes);
    }
    for (const branch of state.treeCache.values()) updateSummary(branch.nodes);
    for (const row of $("concept-tree").querySelectorAll("li[data-node-id]")) {
      if (row.treeNode?.id === nodeId) row.treeNode.summary = summary;
    }
    updateSummary(state.graphData.nodes);
    updateSummary(state.flatData.nodes);

    state.selectedNode.summary = summary;
    if (state.context?.node?.id === nodeId) {
      state.context.node.summary = summary;
      state.context.node_freshness = null;
    }
    $("node-summary").textContent = summary || "此概念尚无摘要。";

    const stage = $("graph-stage");
    const card = $("graph-nodes").querySelector(`[data-graph-node-id="${CSS.escape(nodeId)}"]`);
    const viewport = stage.getBoundingClientRect();
    const before = card?.getBoundingClientRect();
    const visible = before && before.bottom > viewport.top && before.top < viewport.bottom
      && before.right > viewport.left && before.left < viewport.right;
    let anchor;
    if (visible) {
      // Measure the new card at its current position so growth can start from its top.
      updateGraphCard(card, { ...card.graphNode, summary }, {
        x: parseFloat(card.style.left), y: parseFloat(card.style.top),
      }, true, new Map());
      anchor = { id: nodeId, shift: (card.getBoundingClientRect().height - before.height) / 2 };
    }
    state.graphSequence += 1;
    state.graphFocusPending = false;
    renderGraph({ preservePreview: true, anchor });
    if (visible) stage.scrollTop += card.getBoundingClientRect().top - before.top;

    await Promise.all([
      refreshProjectSummary(projectId).catch(() => {}),
      loadContext().catch(() => {
        if (projectId !== state.projectId || nodeId !== state.selectedNodeId) return;
        renderInspector();
        showToast("摘要已保存，检查器详情读取失败。可重新选择节点读取。", true);
      }),
      loadMappings(true),
    ]);
  }

  async function refreshGraphAfterEdit(edit, receipt) {
    const projectId = edit.projectId;
    const change = edit.changes?.[0];
    if (state.graphMode === "structure" && !state.flatMode && change?.op === "patch_node"
        && change.id === state.selectedNodeId && Object.keys(change.fields).length === 1
        && Object.hasOwn(change.fields, "summary")) {
      const summary = receipt.changes_preview?.[0]?.after?.summary ?? change.fields.summary;
      return refreshStructureSummary(projectId, change.id, summary);
    }
    const oldSelected = state.selectedNode;
    const deletedCurrent = edit.operation === "delete_node" && edit.entity?.id === state.selectedNodeId;
    const selected = deletedCurrent
      ? { id: state.rootId, type: "Project", name: projectDisplayName(state.project), summary: "" }
      : edit.operation === "create_node" ? edit.createdNode : oldSelected;
    const stage = $("graph-stage");
    const scroll = { left: stage.scrollLeft, top: stage.scrollTop };
    const flatScrollTop = $("flat-stream").scrollTop;
    await refreshProjectSummary(projectId).catch(() => {});
    const deletedId = edit.operation === "delete_node" ? edit.entity.id : null;
    if (deletedId) {
      state.treeCache.delete(deletedId);
      state.expanded.delete(deletedId);
    }
    const refreshTree = ["create_node", "patch_node", "delete_node"].includes(edit.operation)
      || (edit.operation === "create_edge" && $("graph-edit-relation")?.value === "contains")
      || (edit.operation === "transfer_edge" && edit.entity?.relation === "contains")
      || (edit.operation === "delete_edge" && edit.entity?.relation === "contains");
    if (refreshTree) {
      await Promise.all([...state.treeCache.keys()].filter((id) => id !== deletedId)
        .map((id) => fetchTreeChildren(id, true)));
    }
    resetGraphData();
    if (selected) await selectNode(selected);
    if (state.flatMode) {
      await loadFlat(true);
      $("flat-stream").scrollTop = flatScrollTop;
    }
    stage.scrollLeft = scroll.left;
    stage.scrollTop = scroll.top;
    state.graphFocusPending = false;
  }

  async function loadMoreEdgeEvidence(edgeId, offset) {
    const projectId = state.projectId;
    const nodeId = state.selectedNodeId;
    try {
      const response = await postJson("/api/context", {
        project_id: projectId, node_id: nodeId,
        neighbor_limit: 20, evidence_offset: offset, evidence_limit: 20,
      });
      if (projectId !== state.projectId || nodeId !== state.selectedNodeId) return;
      const page = response.neighbors?.find((edge) => edge.edge_id === edgeId);
      if (!page || !state.context) {
        showToast("关系依据已变化或不在当前关系页中，请重新打开此概念。", true);
        return;
      }
      state.context.neighbors = state.context.neighbors.map((edge) => edge.edge_id === edgeId
        ? { ...edge, evidence: [...(edge.evidence || []), ...(page.evidence || [])], evidence_page: page.evidence_page }
        : edge);
      renderInspector();
    } catch (error) {
      showToast(friendlyError(error), true);
    }
  }

  async function verifyOwner(ownerType, ownerId) {
    const projectId = state.projectId;
    const selectedNodeId = state.selectedNodeId;
    const verifyButton = ownerType === "node" ? $("verify-button") : null;
    if (verifyButton) {
      verifyButton.disabled = true;
      verifyButton.classList.add("busy");
      verifyButton.lastElementChild.textContent = "正在核验…";
    }
    try {
      const response = await postJson("/api/verify", {
        project_id: projectId, owner_type: ownerType, owner_id: ownerId,
      });
      const freshness = response.freshness;
      const label = freshnessLabel(freshness);
      const stats = response.freshness_check;
      const reason = freshnessExplanation(freshness);
      showToast(
        `${label.text}${reason ? ` · ${reason}` : ""} · `
        + `文件 ${freshness.checked_files}/${freshness.total_files}（上限 ${stats.file_limit}） · `
        + `读取 ${formatBytes(stats.bytes_hashed)}/${formatBytes(stats.byte_limit)} · `
        + `耗时 ${stats.elapsed_ms}/${stats.time_limit_ms} ms`
      );
      if (projectId === state.projectId && selectedNodeId === state.selectedNodeId) await loadContext();
    } catch (error) {
      showToast(friendlyError(error), true);
    } finally {
      if (verifyButton) {
        verifyButton.disabled = false;
        verifyButton.classList.remove("busy");
        verifyButton.lastElementChild.textContent = "重新核验依据";
      }
    }
  }

  async function openSource(path, metadata) {
    if (!path) return;
    const sequence = ++state.sourceSequence;
    state.previewSequence += 1;
    state.fileSearchSequence += 1;
    const projectId = state.projectId;
    state.sourcePath = path;
    updateGraphCardSelection();
    state.sourceMeta = metadata || {};
    state.preview = null;
    state.previewNextLine = null;
    state.previewMode = "page";
    $("file-search-query").value = "";
    $("search-hits").hidden = true;
    $("search-hits").replaceChildren();
    renderInspector();
    if (state.sourceMeta.mtime_ns === undefined) {
      try {
        const response = await postJson("/api/list-files", {
          project_id: projectId, directory: path, include_directories: true, limit: 1, offset: 0,
        });
        if (sequence !== state.sourceSequence || projectId !== state.projectId || state.sourcePath !== path) return;
        state.sourceMeta = response.entries?.find((entry) => entry.path === path) || state.sourceMeta;
      } catch (_error) {
        // The file may exist outside the last successful manifest refresh.
      }
      renderSourceInspector();
    }
    await loadPreview(1, sequence);
  }

  function renderSourceInspector() {
    const path = state.sourcePath;
    if (!path) return;
    $("source-path").textContent = path;
    $("source-kind").textContent = path.split(".").pop()?.toUpperCase() || "FILE";
    const meta = state.sourceMeta || {};
    $("source-meta").replaceChildren(
      statItem(meta.source_mtime ? "文件当前 mtime" : "清单记录 mtime", formatMtime(meta.mtime_ns)),
      statItem("清单记录时间", formatDate(meta.indexed_at)),
      statItem("文件大小", formatBytes(meta.size)),
      statItem("依据状态", evidenceStatusForPath(path)),
    );
    $("source-inspector").hidden = false;
  }

  function evidenceStatusForPath(path) {
    const context = state.context;
    if (!context) return "未核验";
    const nodeHasEvidence = (context.evidence || []).some((item) => item.path === path);
    if (nodeHasEvidence) {
      const freshness = context.node_freshness;
      if (freshness?.stale_paths?.includes(path)) return "Concept 依据发现变化";
      if (freshness?.status === "stale") return "Concept 有其他依据过期";
      if (freshness?.status === "unknown") return "Concept 核验结果不完整";
      return `Concept ${freshnessLabel(freshness).text}`;
    }
    for (const relation of context.neighbors || []) {
      if (!(relation.evidence || []).some((item) => item.path === path)) continue;
      const freshness = relation.freshness;
      if (freshness?.stale_paths?.includes(path)) return `${relation.relation} 依据发现变化`;
      if (freshness?.status === "stale") return `${relation.relation} 有其他依据过期`;
      if (freshness?.status === "unknown") return `${relation.relation} 核验结果不完整`;
      return `${relation.relation} ${freshnessLabel(freshness).text}`;
    }
    return "此文件不是当前已显示的文件级依据";
  }

  async function loadPreview(startLine, sequence = state.sourceSequence) {
    if (!state.sourcePath) return;
    const requestSequence = ++state.previewSequence;
    const projectId = state.projectId;
    const path = state.sourcePath;
    const mode = state.previewMode;
    $("preview-status").className = "preview-status";
    $("preview-status").textContent = "读取本地文件…";
    try {
      const response = mode === "tail"
        ? await postJson("/api/preview-tail", { project_id: projectId, path, line_count: 80 })
        : await postJson("/api/preview", { project_id: projectId, path, start_line: startLine, line_count: 80 });
      if (sequence !== state.sourceSequence || requestSequence !== state.previewSequence
        || mode !== state.previewMode || projectId !== state.projectId || path !== state.sourcePath) return;
      state.preview = response;
      state.previewNextLine = mode === "page" ? response.next_start_line : null;
      renderPreview();
    } catch (error) {
      if (sequence !== state.sourceSequence || requestSequence !== state.previewSequence
        || mode !== state.previewMode || projectId !== state.projectId || path !== state.sourcePath) return;
      state.preview = null;
      $("preview-status").className = "preview-status warning";
      $("preview-status").textContent = friendlyError(error);
      $("source-lines").replaceChildren(el("code", "", friendlyError(error)));
      $("preview-range").textContent = "读取失败";
      $("preview-next").hidden = true;
    }
  }

  function renderPreview() {
    const preview = state.preview;
    if (!preview) return;
    const host = $("source-lines");
    host.replaceChildren();
    for (const line of preview.lines || []) {
      const row = el("span", "source-line");
      row.append(el("span", "line-number", line.line_number ?? "—"), el("span", "line-text", line.content));
      host.append(row);
    }
    if (!(preview.lines || []).length) host.append(el("code", "", "文件没有可显示的文本内容。"));
    host.scrollTop = 0;
    const status = $("preview-status");
    status.className = `preview-status${preview.truncated ? " warning" : ""}`;
    if (state.previewMode === "tail") {
      const lineNote = preview.line_numbers_complete ? "行号已确认" : "行号未确认（文件较大或达到索引预算）";
      status.textContent = preview.truncated
        ? `文件尾部未完整：${scopeReason(preview.reason)} · ${lineNote}${preview.continuation ? ` · ${preview.continuation}` : ""}`
        : `文件尾部 · ${lineNote}`;
    } else if (preview.reason === "file_end") {
      status.textContent = "已到文件末尾。";
    } else if (preview.truncated) {
      status.textContent = `预览未完整：${scopeReason(preview.reason)}${preview.continuation ? ` · ${preview.continuation}` : ""}`;
    } else {
      status.textContent = "从所选项目的当前文件读取。";
    }
    const lineNumbers = (preview.lines || []).map((line) => line.line_number).filter((line) => Number.isInteger(line));
    $("preview-range").textContent = lineNumbers.length
      ? `第 ${Math.min(...lineNumbers)}–${Math.max(...lineNumbers)} 行`
      : (state.previewMode === "tail" ? "文件尾部片段" : "行号未确认");
    $("preview-next").hidden = state.previewMode !== "page" || !state.previewNextLine;
  }

  async function searchCurrentFile(query) {
    if (!state.sourcePath || !query.trim()) return;
    const sequence = ++state.fileSearchSequence;
    const projectId = state.projectId;
    const path = state.sourcePath;
    const host = $("search-hits");
    host.hidden = false;
    host.replaceChildren(el("div", "tree-message", "搜索当前文件…"));
    try {
      const response = await postJson("/api/search-file", {
        project_id: projectId, path, query: query.trim(),
        limit: 50, context_lines: 2, case_sensitive: false,
      });
      if (sequence !== state.fileSearchSequence || projectId !== state.projectId || path !== state.sourcePath) return;
      host.replaceChildren();
      if (!response.results?.length) {
        host.append(el("div", "tree-message", response.outcome === "rg_unavailable" ? friendlyError(new ApiError(response)) : "当前文件没有匹配内容。"));
      }
      for (const hit of response.results || []) {
        const button = makeButton("", "search-hit", () => {
          state.previewMode = "page";
          loadPreview(hit.line_number || 1);
        });
        button.append(el("span", "search-hit-line", `:${hit.line_number}`), el("span", "search-hit-text", hit.snippet || hit.content || "匹配行"));
        host.append(button);
      }
      if (response.truncated) host.append(el("div", "tree-message", `搜索结果不完整：${scopeReason(response.reason)}`));
      if (!response.results?.length && response.reason) host.lastChild.textContent += ` · ${scopeReason(response.reason)}`;
    } catch (error) {
      if (sequence !== state.fileSearchSequence || projectId !== state.projectId || path !== state.sourcePath) return;
      host.replaceChildren(el("div", "tree-message", friendlyError(error)));
    }
  }

  async function openExternalFile() {
    if (!state.sourcePath) return;
    try {
      await postJson("/api/open-file", { project_id: state.projectId, path: state.sourcePath });
      showToast("已请求系统编辑器打开此文件。");
    } catch (error) {
      showToast(friendlyError(error), true);
    }
  }

  function loadGraphPreferences() {
    try {
      const saved = JSON.parse(localStorage.getItem(GRAPH_PREFERENCES_KEY) || "{}");
      if (Object.hasOwn(GRAPH_SPACING, saved.spacing)) state.graphSpacing = saved.spacing;
      if (["wrap", "fixed"].includes(saved.cardMode)) state.graphCardMode = saved.cardMode;
    } catch (_error) {
      // Keep session defaults when local browser storage is unavailable.
    }
    $("graph-spacing").value = state.graphSpacing;
    $("graph-card-mode").value = state.graphCardMode;
  }

  function saveGraphPreferences() {
    try {
      localStorage.setItem(GRAPH_PREFERENCES_KEY, JSON.stringify({
        spacing: state.graphSpacing,
        cardMode: state.graphCardMode,
      }));
    } catch (_error) {
      // The controls remain usable for this page even when storage is unavailable.
    }
  }

  const aiSearchDomains = { graph: "语义图", path: "文件路径", source: "源码正文" };

  function updateAiSearchScope() {
    const target = $("ai-search-target").value;
    $("ai-search-directory").disabled = target === "graph";
    $("ai-search-hint").textContent = {
      graph: "名称、别名精确命中优先，再查摘要等字面匹配；多词组为并集去重；采用项目默认节点类型。",
      path: "按文件路径片段查找；默认区分大小写；多词组为并集去重。未搜索语义图或正文。",
      source: "按词组搜索正文中的字面文本，默认区分大小写；多词组为并集去重；遵守项目忽略规则。可限定目录以缩小范围。",
    }[target];
  }

  function makeAiSearchEntry(args) {
    const card = el("article", "ai-search-entry");
    const heading = el("h3", "", `${args.query.length} 个词组 · ${args.query.join(" / ")}`);
    const status = el("p", "section-hint", "等待查询…");
    const scope = el("p", "section-hint");
    const hits = el("div", "ai-search-hits");
    const more = makeButton("继续载入", "text-button", () => fetchAiSearchEntry(entry, Boolean(entry.continuation)));
    more.hidden = true;
    const details = el("details", "ai-search-details");
    const request = el("pre");
    details.append(el("summary", "", "查看工具调用与查询反馈"), request);
    card.append(heading, status, scope, hits, more, details);
    const entry = { args, card, status, scope, hits, more, request, count: 0, continuation: null, loading: false };
    return entry;
  }

  function renderAiSearchHit(hit, target, projectId, showQueries) {
    const row = el("article", "ai-search-hit");
    const name = hit.name || hit.path || hit.id;
    const button = makeButton(name + (hit.line_number ? ` :${hit.line_number}` : ""), "ai-search-hit-title", async () => {
      if (projectId !== state.projectId) return;
      $("ai-search-dialog").close();
      revealPane("inspector");
      if (hit.path && (target !== "graph" || hit.type === "File")) {
        await openSource(hit.path, {});
        if (projectId === state.projectId && state.sourcePath === hit.path && hit.line_number > 1) {
          await loadPreview(Math.max(1, hit.line_number - 3));
        }
        $("source-path").focus();
      } else {
        await selectNode(hit);
      }
    });
    row.append(button);
    if (showQueries && hit.matched_queries?.length) {
      row.append(el("small", "ai-search-match", `命中词组 ${hit.matched_queries.join(" / ")}`));
    }
    if (target === "graph") {
      const fields = (hit.matched_fields || []).map((field) => ({ name: "名称", aliases: "别名", summary: "摘要" })[field] || field);
      row.append(el("small", "ai-search-match", [nodeTypeLabel(hit.type),
        hit.match_mode === "exact_term" ? "精确命中" : "字面匹配", fields.join(" / ")].filter(Boolean).join(" · ")));
      if (hit.matched_aliases?.length) row.append(el("small", "ai-search-match", `命中别名 ${hit.matched_aliases.join(" / ")}`));
      if (hit.summary) row.append(el("p", "", hit.summary));
      if (hit.lifecycle && hit.lifecycle !== "unspecified") row.append(el("small", "", lifecycleLabel(hit.lifecycle)));
    } else if (hit.snippet) {
      row.append(el("pre", "ai-search-snippet", hit.snippet));
    }
    return row;
  }

  async function fetchAiSearchEntry(entry, append = false) {
    if (entry.loading || (append && !entry.continuation)) return;
    const sequence = state.aiSearchSequence;
    const args = append ? entry.continuation : entry.args;
    entry.loading = true;
    entry.more.disabled = true;
    entry.status.textContent = append ? "继续读取…" : "查询中…";
    entry.request.textContent = JSON.stringify({ tool: "graph_search", arguments: args }, null, 2);
    try {
      const response = await postJson("/api/ai-search", args);
      if (sequence !== state.aiSearchSequence || args.project_id !== state.projectId) return;
      entry.request.textContent = JSON.stringify({ tool: "graph_search", arguments: args, response }, null, 2);
      for (const hit of response.results || []) {
        entry.hits.append(renderAiSearchHit(hit, args.target, args.project_id, (args.query.length || 0) > 1));
      }
      entry.count += (response.results || []).length;
      entry.continuation = response.continuation?.arguments || null;
      entry.more.textContent = "继续载入";
      const partial = response.truncated || response.output_limited;
      const complete = response.complete === true && !partial;
      const hasMore = entry.continuation !== null;
      const total = typeof response.total === "number" ? ` / ${response.total}` : "";
      entry.status.textContent = `已显示 ${entry.count}${total} 项 · ` + (partial
        ? `结果不完整：${scopeReason(response.reason || response.stop_reason || "output_budget")}`
        : hasMore ? "还有后续页" : complete ? "当前范围已查完" : "当前范围未查完");
      if (!entry.count) entry.status.textContent += complete ? "；当前范围未命中，可换词或切换搜索范围。" : "；尚不能据此判断没有匹配。";
      if (response.ambiguous) entry.status.textContent += "；有多个精确候选，需要进一步辨别。";
      if (response.skipped_path_count) entry.status.textContent += `；跳过 ${response.skipped_path_count} 个路径。`;
      if (response.snippets_truncated) entry.status.textContent += "；部分命中片段已截短。";
      entry.status.classList.toggle("ai-search-warning", Boolean(partial || !complete && !hasMore));
      const effective = response.effective_scope || {};
      entry.scope.textContent = `${aiSearchDomains[args.target]} · ` + (args.target === "graph"
        ? `节点类型：${effective.node_types?.join(" / ") || "全部"}`
        : `目录：${effective.directory || args.directory || "."}`)
        + ` · ${effective.case_sensitive === false ? "不区分大小写" : effective.case_sensitive === true ? "区分大小写" : "工具默认大小写规则"}`
        + ` · 未搜索：${(response.unqueried_domains || []).map((domain) => aiSearchDomains[domain]).join("、")}`;
      entry.more.hidden = !hasMore;
      if (partial && !hasMore) entry.status.textContent += "；请限定目录或使用更具体的词组。";
    } catch (error) {
      if (sequence !== state.aiSearchSequence) return;
      entry.status.textContent = `${append ? "继续载入失败，已显示结果保留。" : "查询失败："}${friendlyError(error)}`;
      entry.status.classList.add("ai-search-warning");
      entry.more.hidden = false;
      entry.more.textContent = "重试";
    } finally {
      if (sequence === state.aiSearchSequence) {
        entry.loading = false;
        entry.more.disabled = false;
      }
    }
  }

  async function runAiSearch() {
    const terms = [...new Set($("ai-search-queries").value.split(/\r?\n/).map((query) => query.trim()).filter(Boolean))];
    if (!terms.length || terms.length > 8 || terms.some((term) => term.length > 512)) {
      $("ai-search-status").textContent = "请输入 1–8 个关键词或词组，每行一项，每项最多 512 字符。";
      return;
    }
    const sequence = ++state.aiSearchSequence;
    const target = $("ai-search-target").value;
    const directory = target === "graph" ? "" : $("ai-search-directory").value.trim();
    // One union request: the server searches each phrase and merges/dedupes the hits.
    const entry = makeAiSearchEntry({ project_id: state.projectId, query: terms, target, limit: 20, ...(directory ? { directory } : {}) });
    state.aiSearchEntries = [entry];
    $("ai-search-results").replaceChildren(entry.card);
    $("ai-search-results").scrollTop = 0;
    $("ai-search-status").textContent = `${aiSearchDomains[target]} · 正在查询 ${terms.length} 个词组的并集…`;
    await fetchAiSearchEntry(entry);
    if (sequence === state.aiSearchSequence) $("ai-search-status").textContent = `${aiSearchDomains[target]} · ${terms.length} 个词组的并集已返回；各项结果与边界见下方。`;
  }

  function showTermsDetail(term, projectId) {
    const detail = $("terms-detail");
    detail.replaceChildren(el("h3", "", term.name));
    const meta = [term.kind === "node" ? "语义节点" : "独立术语", term.scope].filter(Boolean);
    detail.append(el("div", "ai-search-match", meta.join(" · ")),
      el("p", "node-summary", term.definition || "该节点暂无摘要。"));
    if (term.aliases.length) detail.append(el("p", "node-summary", `别名 ${term.aliases.join("、")}`));
    if (term.matches.length) {
      const hits = [...new Set(term.matches.map((match) => `${match.query} → ${match.value}`))];
      detail.append(el("p", "node-summary", `命中 ${hits.join("、")}`));
    }
    for (const other of term.confusable_with || []) {
      detail.append(el("p", "node-summary", `易混淆 · ${other.name}\n${other.definition}`));
    }
    if (term.source.path) {
      detail.append(makeButton(`来源 · ${term.source.path}`, "text-button", async () => {
        if (projectId !== state.projectId) return;
        $("terms-dialog").close();
        revealPane("inspector");
        await openSource(term.source.path, {});
      }));
    }
    for (const node of term.nodes) {
      if (node.missing) {
        detail.append(el("p", "node-summary", `关联节点暂不可用 · ${node.id}`));
        continue;
      }
      detail.append(makeButton(`打开节点 · ${node.name}`, "text-button", async () => {
        if (projectId !== state.projectId) return;
        $("terms-dialog").close();
        revealPane("inspector");
        if (node.type === "File" && node.path) await openSource(node.path, {});
        else await selectNode(node);
      }));
    }
  }

  async function loadTerms(offset = 0, query = $("terms-query").value.trim()) {
    const projectId = state.projectId;
    const sequence = ++state.termsSequence;
    const status = $("terms-status");
    const results = $("terms-results");
    const more = $("terms-more");
    more.hidden = true;
    if (!offset) {
      results.replaceChildren();
      $("terms-detail").replaceChildren();
    }
    status.textContent = "正在读取术语…";
    try {
      const response = await postJson("/api/terms", {
        project_id: projectId, query, offset, node_id: state.termsNodeId,
      });
      if (sequence !== state.termsSequence || projectId !== state.projectId || !$("terms-dialog").open) return;
      const notes = [];
      if (state.termsNodeId) notes.push(`关联节点 · ${state.selectedNode?.name || state.termsNodeId}`);
      notes.push(response.total ? `${response.total} 个候选` : "当前范围没有命中术语。");
      if (response.ambiguous) notes.push("有多个精确候选，请按定义和作用范围区分。");
      if (response.glossary_diagnostic) notes.push(response.glossary_diagnostic.message);
      else if (!response.glossary && !query && !state.termsNodeId) notes.push("此项目未配置术语表，可输入节点名或别名查询。");
      if (response.reason === "output_budget") notes.push("当前页受输出上限限制。");
      status.textContent = notes.join(" ");
      for (const term of response.results) {
        const button = makeButton(term.name, "terms-result text-button", () => {
          for (const item of results.querySelectorAll("button")) item.setAttribute("aria-pressed", String(item === button));
          showTermsDetail(term, projectId);
        }, { "aria-pressed": "false" });
        if (term.scope) button.append(el("small", "ai-search-match", term.scope));
        if (term.kind === "node") button.append(el("small", "ai-search-match", "节点"));
        results.append(button);
      }
      more.hidden = response.next_offset === null;
      more.onclick = () => void loadTerms(response.next_offset, query);
      if (!offset && results.firstElementChild) {
        if (!query || response.total === 1) results.firstElementChild.click();
        else $("terms-detail").append(el("p", "node-summary", "选择候选查看定义和来源。"));
      }
    } catch (error) {
      if (sequence === state.termsSequence && projectId === state.projectId && $("terms-dialog").open) {
        status.textContent = friendlyError(error);
      }
    }
  }

  function openTerms(nodeId = null) {
    if (!state.projectId) return;
    closeCardFilePreview();
    state.termsNodeId = nodeId;
    $("terms-all").hidden = nodeId === null;
    $("terms-query").value = "";
    if (!$("terms-dialog").open) $("terms-dialog").showModal();
    $("terms-query").focus();
    void loadTerms();
  }

  function bindEvents() {
    ensureCardPreviewHost();
    bindGraphPanning();
    bindGraphScrollbars();
    bindRibbon();
    bindPaneGrip("navigator", 1);
    bindPaneGrip("inspector", -1);
    $("node-create-open").addEventListener("click", () => openGraphEdit("create_node"));
    $("node-edit-open").addEventListener("click", () => openGraphEdit("patch_node", state.context?.node || state.selectedNode));
    $("node-delete-open").addEventListener("click", () => openGraphEdit("delete_node", state.context?.node || state.selectedNode));
    $("edge-create-open").addEventListener("click", () => openGraphEdit("create_edge"));
    $("maps-to-create-open").addEventListener("click", () => {
      openGraphEdit("create_edge");
      if ($("graph-edit-relation")) {
        $("graph-edit-relation").value = "maps_to";
        updateGraphEditTargetHint();
      }
    });
    $("graph-edit-form").addEventListener("submit", planGraphEdit);
    $("graph-edit-form").addEventListener("input", (event) => {
      if (event.target.id === "graph-edit-target-query" && state.graphEdit) {
        state.graphEdit.target = null;
        $("graph-edit-target-selected").textContent = "";
        $("graph-edit-targets").replaceChildren();
      }
      invalidateGraphEditPlan();
    });
    $("graph-edit-form").addEventListener("change", invalidateGraphEditPlan);
    $("graph-edit-confirm").addEventListener("change", updateGraphEditApply);
    $("graph-edit-apply").addEventListener("click", applyGraphEdit);
    $("graph-edit-close").addEventListener("click", () => $("graph-edit-dialog").close());
    $("graph-edit-dialog").addEventListener("close", () => {
      state.graphEditSequence += 1;
      state.graphEditTargetSequence += 1;
      state.graphEdit = null;
    });
    $("terms-open").addEventListener("click", () => openTerms());
    $("node-terms-open").addEventListener("click", () => openTerms(state.selectedNodeId));
    $("terms-all").addEventListener("click", () => openTerms());
    $("terms-close").addEventListener("click", () => $("terms-dialog").close());
    $("terms-dialog").addEventListener("close", () => { state.termsSequence += 1; });
    $("terms-form").addEventListener("submit", (event) => { event.preventDefault(); void loadTerms(); });
    $("ai-search-open").addEventListener("click", () => {
      closeCardFilePreview();
      $("ai-search-project").textContent = `${projectDisplayName(state.project)} · ID ${state.projectId}`;
      $("ai-search-dialog").showModal();
      $("ai-search-queries").focus();
    });
    $("ai-search-close").addEventListener("click", () => $("ai-search-dialog").close());
    $("ai-search-form").addEventListener("submit", (event) => { event.preventDefault(); runAiSearch(); });
    $("ai-search-target").addEventListener("change", updateAiSearchScope);
    $("changes-open").addEventListener("click", async () => {
      if (!$("changes-dialog").open) $("changes-dialog").showModal();
      await loadChangesPage(0);
    });
    $("changes-close").addEventListener("click", () => $("changes-dialog").close());
    $("changes-dialog").addEventListener("close", () => {
      state.changeSequence += 1;
      state.changeOwnerSequence += 1;
      state.changeLoading = false;
      $("changes-run").disabled = false;
      $("changes-next").disabled = false;
    });
    $("changes-form").addEventListener("submit", (event) => {
      event.preventDefault();
      loadChangesPage(0);
    });
    $("changes-include-unchanged").addEventListener("change", () => loadChangesPage(0));
    $("changes-next").addEventListener("click", () => {
      if (state.changeNextOffset !== null && state.changeNextOffset !== undefined) {
        loadChangesPage(state.changeNextOffset, { append: true });
      }
    });
    $("graph-spacing").addEventListener("change", (event) => {
      state.graphSpacing = event.target.value;
      saveGraphPreferences();
      renderGraph();
    });
    $("graph-card-mode").addEventListener("change", (event) => {
      state.graphCardMode = event.target.value;
      saveGraphPreferences();
      renderGraph();
    });
    $("browse-view").addEventListener("change", (event) => {
      setBrowseView(event.target.value).catch((error) => showToast(friendlyError(error), true));
    });
    $("graph-depth-toggle").addEventListener("click", () => {
      state.graphDepth = state.graphDepth === 1 ? 2 : 1;
      updateGraphTabs();
      loadGraph(true, { keepStructure: true }).catch((error) => showToast(friendlyError(error), true));
    });
    for (const id of ["relation-depends", "relation-related", "relation-proposes", "relation-contains"]) {
      $(id).addEventListener("change", (event) => {
        updateGraphRelationFilters();
        if (!state.graphRelations.length) {
          event.target.checked = true;
          updateGraphRelationFilters();
          return;
        }
        loadGraph(true).catch((error) => showToast(friendlyError(error), true));
      });
    }
    $("graph-direction").addEventListener("change", () => {
      updateGraphRelationFilters();
      loadGraph(true).catch((error) => showToast(friendlyError(error), true));
    });
    $("graph-more").addEventListener("click", () => loadGraph(false).catch((error) => showToast(friendlyError(error), true)));
    $("flat-more").addEventListener("click", () => void loadFlat(false));
    $("tree-reload").addEventListener("click", async () => {
      state.treeCache.clear();
      state.expanded = new Set([state.rootId]);
      renderTree();
      await fetchTreeChildren(state.rootId, true);
    });
    $("tree-refresh").addEventListener("click", async () => {
      const button = $("tree-refresh");
      button.disabled = true;
      button.textContent = "扫描中…";
      try {
        const response = await postJson("/api/refresh", { project_id: state.projectId });
        const updated = state.projects.find((item) => item.project_id === state.projectId);
        if (updated) updated.discovered_file_count = response.discovered_file_count;
        setProjectMeta(updated || state.project);
        state.treeCache.clear();
        state.expanded = new Set([state.rootId]);
        renderTree();
        await fetchTreeChildren(state.rootId, true);
        if (state.selectedNodeId && state.selectedNodeId !== state.rootId) {
          await loadGraph(true).catch((error) => showToast(friendlyError(error), true));
        }
        showToast(`文件清单已更新：${response.discovered_file_count} 个文件。概念与关系仍需由 ChatGPT 生成。`);
      } catch (error) {
        showToast(friendlyError(error), true);
      } finally {
        button.disabled = false;
        button.textContent = "扫描文件";
      }
    });
    $("concept-search").addEventListener("input", (event) => {
      clearTimeout(state.searchTimer);
      const query = event.target.value;
      if (!query.trim()) {
        state.treeSearch = "";
        state.searchSequence += 1;
        renderTree();
        return;
      }
      state.searchTimer = setTimeout(() => runConceptSearch(query), 230);
    });
    $("verify-button").addEventListener("click", () => {
      if (state.selectedNodeId) verifyOwner("node", state.selectedNodeId);
    });
    $("source-head").addEventListener("click", () => {
      state.previewMode = "page";
      loadPreview(1);
    });
    $("source-tail").addEventListener("click", () => {
      state.previewMode = "tail";
      loadPreview(1);
    });
    $("source-open").addEventListener("click", openExternalFile);
    $("source-close").addEventListener("click", () => {
      state.sourceSequence += 1;
      state.previewSequence += 1;
      state.fileSearchSequence += 1;
      state.sourcePath = null;
      state.sourceMeta = null;
      state.preview = null;
      state.previewNextLine = null;
      updateGraphCardSelection();
      renderInspector();
    });
    $("preview-next").addEventListener("click", () => {
      if (!state.previewNextLine) return;
      state.previewMode = "page";
      loadPreview(state.previewNextLine);
    });
    $("file-search-form").addEventListener("submit", (event) => {
      event.preventDefault();
      searchCurrentFile($("file-search-query").value);
    });
    document.addEventListener("pointerdown", (event) => {
      const active = state.activeCardPreview;
      const host = $("graph-file-preview");
      if (active && !active.anchor.contains(event.target) && !host?.contains(event.target)) {
        closeCardFilePreview();
      }
    });
    document.addEventListener("keydown", (event) => {
      if ($("ai-search-dialog").open || $("changes-dialog").open || $("terms-dialog").open) return;
      if (event.key === "Escape" && state.activeCardPreview) {
        event.preventDefault();
        closeCardFilePreview({ restoreFocus: true });
        return;
      }
      if (event.key === "/" && !event.ctrlKey && !event.metaKey && !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
        event.preventDefault();
        if (!$("concept-search").disabled) revealPane("navigator");
        $("concept-search").focus();
      }
      if (event.key === "Escape" && state.sourcePath) {
        state.sourceSequence += 1;
        state.previewSequence += 1;
        state.fileSearchSequence += 1;
        state.sourcePath = null;
        state.sourceMeta = null;
        updateGraphCardSelection();
        renderInspector();
      }
    });
    window.addEventListener("resize", () => {
      fitPanes();
      refreshGraphSize();
    });
    window.addEventListener("scroll", positionCardFilePreview, true);
  }

  loadGraphPreferences();
  if (window.matchMedia("(max-width: 620px)").matches) state.paneWidths = { navigator: 0, inspector: 0 };
  fitPanes();
  bindEvents();
  loadProjects();
})();

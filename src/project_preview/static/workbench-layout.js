import {bindDrag} from "./workbench-controls.js";

export function workbenchLayout({workspace, sourceInspector, sourceOpen, updateSourceCloseLabel}) {
  const get = selector => document.querySelector(selector);
  const layoutSelect = get("#layout-select");
  function setLayout(view) {
    workspace.dataset.layout = view;
    layoutSelect.value = view;
    updateSourceCloseLabel();
    measurePanes();
  }
  layoutSelect.addEventListener("change", () => setLayout(layoutSelect.value));

  const ribbon = get(".workbench-ribbon");
  const ribbonGrip = get(".ribbon-grip");
  function setRibbon(density) {
    ribbon.dataset.density = density;
    const expanded = density === "expanded";
    ribbonGrip.setAttribute("aria-valuenow", expanded ? "1" : "0");
    ribbonGrip.setAttribute("aria-valuetext", expanded ? "展开" : "紧凑");
  }

  bindDrag(ribbonGrip, event => ({y: event.clientY, density: ribbon.dataset.density}), (start, event) => {
    const dy = event.clientY - start.y;
    setRibbon(dy > 20 ? "expanded" : dy < -20 ? "compact" : start.density);
  }, start => setRibbon(start.density));
  ribbonGrip.addEventListener("keydown", event => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    setRibbon(event.key === "ArrowUp" ? "compact" : "expanded");
  });
  ribbonGrip.addEventListener("dblclick", () => setRibbon(ribbon.dataset.density === "expanded" ? "compact" : "expanded"));

  // The left track includes the 39 px tool rail; the editor's default widths refer to its content panels.
  const preferred = {left: 336, right: 317};
  const tucked = {left: false, right: false};
  const isTucked = side => workspace.dataset.layout === "three" && tucked[side];
  const railTrack = 39;
  const foldedTrack = side => side === "left" ? railTrack : 0;
  const foldedSideLimit = (both, side) => Math.min(720, both + 6 - foldedTrack(side));

  function revealPane(side) {
    if (!isTucked(side)) return;
    tucked[side] = false;
    measurePanes();
  }
  const gripLeft = get("#navigator-grip");
  const gripRight = get("#inspector-grip");
  function paneMetrics() {
    const width = workspace.clientWidth;
    const center = Math.min(340, Math.floor(width / 2));
    const single = Math.min(720, Math.max(0, width - center - 6));
    const both = Math.max(0, width - center - 12);
    const min = Math.min(150, Math.floor(both / 2));
    const left = Math.max(min, Math.min(preferred.left, both - min,
      Math.round(both * preferred.left / (preferred.left + preferred.right))));
    return {min, single, both, left, right: Math.min(preferred.right, both - left)};
  }
  function measurePanes() {
    const {min, single, both, left, right} = paneMetrics();
    const browse = Math.min(preferred.left, single);
    const source = Math.min(preferred.right, single);
    for (const [property, value] of Object.entries({
      "--navigator-width": left, "--inspector-width": right, "--browse-width": browse, "--source-width": source,
    })) workspace.style.setProperty(property, value + "px");
    const browseOnly = workspace.dataset.layout === "browse" && !sourceOpen();
    const sourceOnly = workspace.dataset.layout === "focus";
    for (const [grip, side, size, one, other] of [
      [gripLeft, "left", browseOnly ? browse : left, browseOnly, "right"],
      [gripRight, "right", sourceOnly ? source : right, sourceOnly, "left"],
    ]) {
      const collapsed = isTucked(side);
      const oppositeCollapsed = isTucked(other);
      const singleLimit = oppositeCollapsed ? foldedSideLimit(both, other) : single;
      const otherWidth = side === "left" ? right : left;
      const max = one || oppositeCollapsed ? singleLimit : Math.min(720, both - otherWidth);
      const current = collapsed ? 0 : oppositeCollapsed ? Math.min(preferred[side], singleLimit) : size;
      const pane = get("#" + grip.getAttribute("aria-controls"));
      pane.toggleAttribute("data-tucked", collapsed);
      grip.toggleAttribute("data-tucked", collapsed);
      workspace.style.setProperty("--" + side + "-track", (collapsed ? foldedTrack(side) : current) + "px");
      grip.setAttribute("aria-valuenow", current);
      grip.setAttribute("aria-valuemin", workspace.dataset.layout === "three" ? 0 : min);
      grip.setAttribute("aria-valuemax", Math.max(0, max));
      grip.setAttribute("aria-valuetext", collapsed ? "已折叠，按 Enter 展开" : current + " 像素");
      grip.title = collapsed ? "点击或向外拖动展开" : "拖动调整宽度，向内拖到底折叠";
    }
  }
  for (const [grip, side, other, sign, initial] of [
    [gripLeft, "left", "right", 1, preferred.left], [gripRight, "right", "left", -1, preferred.right],
  ]) {
    const singleSide = () => workspace.dataset.layout === "focus" || (workspace.dataset.layout === "browse" && !sourceOpen());
    const update = desired => {
      const m = paneMetrics();
      if (singleSide() || isTucked(other)) {
        const limit = isTucked(other) ? foldedSideLimit(m.both, other) : m.single;
        preferred[side] = Math.max(m.min, Math.min(limit, desired));
      } else {
        const actual = Math.max(m.min, Math.min(720, m.both - m[other], desired));
        // Keep the opposite track stable when its stored width was compressed to fit.
        preferred[side] = Math.min(720, Math.max(actual, Math.ceil(actual * preferred[other] / Math.max(1, m.both - actual))));
      }
      measurePanes();
    };
    const current = () => Number(grip.getAttribute("aria-valuenow"));
    const setTucked = value => { tucked[side] = value; measurePanes(); };
    const reset = () => { preferred[side] = initial; setTucked(false); };
    const delta = (start, event) => sign * (event.clientX - start.x);
    bindDrag(grip, event => ({x: event.clientX, width: current(), previous: preferred[side], folded: tucked[side]}),
      (start, event) => {
        const change = delta(start, event);
        if (start.folded && workspace.dataset.layout === "three") {
          if (change > 8 && isTucked(side)) setTucked(false);
          return;
        }
        const desired = start.width + change;
        const min = paneMetrics().min;
        if (workspace.dataset.layout === "three" && desired <= min - (isTucked(side) ? 4 : 12)) {
          if (!isTucked(side)) {
            preferred[side] = start.previous;
            setTucked(true);
          }
        } else {
          if (isTucked(side)) tucked[side] = false;
          update(desired);
        }
      },
      start => { preferred[side] = start.previous; setTucked(start.folded); },
      (start, event) => { if (isTucked(side) && start.folded && Math.abs(delta(start, event)) < 5) setTucked(false); });
    grip.addEventListener("dblclick", reset);
    grip.addEventListener("keydown", event => {
      if (!["Home", "ArrowLeft", "ArrowRight", "Enter", " "].includes(event.key)) return;
      const collapsed = isTucked(side);
      if (["Enter", " "].includes(event.key) && !collapsed) return;
      event.preventDefault();
      if (event.key === "Home") { reset(); return; }
      const change = sign * (event.key === "ArrowLeft" ? -24 : 24);
      if (collapsed) {
        if (change > 0 || event.key === "Enter" || event.key === " ") setTucked(false);
      } else if (workspace.dataset.layout === "three" && change < 0 && current() <= paneMetrics().min) {
        setTucked(true);
      } else update(current() + change);
    });
  }
  const toolbar = get("#workbench-toolbar");
  const layoutObserver = new ResizeObserver(() => {
    measurePanes();
    toolbar.parentElement.style.setProperty("--toolbar-bottom", toolbar.getBoundingClientRect().bottom + "px");
  });
  layoutObserver.observe(workspace);
  layoutObserver.observe(toolbar);
  new MutationObserver(measurePanes).observe(sourceInspector, {attributes: true, attributeFilter: ["hidden"]});

  return {setLayout, revealPane};
}

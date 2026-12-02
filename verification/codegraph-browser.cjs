const assert = require("node:assert/strict");
const {execFile} = require("node:child_process");
const {readFile, unlink, writeFile} = require("node:fs/promises");
const path = require("node:path");
const {promisify} = require("node:util");
const {chromium} = require(process.env.CODEGRAPH_PLAYWRIGHT || "playwright-core");

async function verify(page) {
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(process.argv[2]);
  if (process.env.CODEGRAPH_BROWSER_DB) {
    await verifyWorkbench(page);
    await page.reload();
    await verifyBrowseInstances(page);
    await page.reload();
    await verifyStructure(page);
  }
  const tree = page.locator("#concept-tree");
  const view = page.locator("#concept-inspector");
  const center = page.locator("#selected-title");
  const click = (host, name) => host.getByRole("button", {name, exact: true}).click();
  const equal = async (locator, expected) => assert.equal(await locator.innerText(), expected);
  await page.locator("#project-select").selectOption("demo");
  await click(tree, "展开或收起 Authoring");
  await click(tree, "展开或收起 Content");
  await click(tree, "展开或收起 Working Copy");
  await click(tree, "Working Copy");
  await view.getByRole("heading", {name: "Working Copy", exact: true}).waitFor();
  await click(page, "聚焦所选节点");
  await equal(center, "Working Copy");
  const before = await page.evaluate(() => {
    window.originalHosts = ["workbench-toolbar", "concept-tree", "graph-stage", "node-inspector"]
      .map(id => document.getElementById(id));
    return document.querySelector("#graph-stage").scrollLeft;
  });
  await click(tree, "Definition Editing");
  await view.getByRole("heading", {name: "Definition Editing", exact: true}).waitFor();
  await equal(center, "Working Copy");
  assert.equal(await page.locator("#graph-stage").evaluate(stage => stage.scrollLeft), before);
  await click(tree, "展开或收起 Working Copy");
  await view.getByRole("heading", {name: "Definition Editing", exact: true}).waitFor();
  await click(tree, "展开或收起 Working Copy");
  await click(page, "聚焦所选节点");
  await equal(center, "Definition Editing");
  assert.equal(await page.evaluate(() => window.originalHosts.every(node => document.getElementById(node.id) === node)), true);

  await view.getByRole("button", {name: /保存/}).first().click();
  await page.getByText("保存 有 2 个精确候选", {exact: true}).waitFor();
  assert.equal(await page.locator("#search-items button").count(), 2);
  await page.locator("#search-items").getByRole("button", {name: /Game Save/}).click();
  await view.getByRole("heading", {name: "Game Save", exact: true}).waitFor();
  await equal(center, "Definition Editing");
  const isFocused = locator => locator.evaluate(node => node === document.activeElement);
  const source = page.locator("#source-inspector");
  await click(page, "打开源码");
  assert.equal(await view.isVisible(), false);
  assert.equal(await isFocused(page.locator('#source-form input[name="path"]')), true);
  await page.locator('#source-form input[name="path"]').fill("src/ui/large-controller.ts");
  await page.locator('#source-form input[name="symbol"]').fill("updateView");
  await click(page.locator("#source-form"), "读取");
  await source.getByText("2 处匹配", {exact: true}).waitFor();
  await source.locator("#source-candidates button").last().click();
  await source.locator("#source-lines .source-line").first().waitFor();
  await click(source, "返回匹配位置");
  await source.getByText("2 处匹配", {exact: true}).waitFor();
  assert.equal(await source.locator("#source-candidates button").count(), 2);
  await page.locator('#source-form input[name="symbol"]').fill("openPaymentEditor");
  await click(page.locator("#source-form"), "读取");
  await page.getByText("定位到第 3500 行", {exact: true}).waitFor();
  await page.locator("#source-lines .source-line").first().waitFor();
  assert.equal(await source.locator("#source-mappings").isVisible(), false);
  await click(source, "查看关联概念");
  await source.getByRole("button", {name: /Payment Editor/}).waitFor();
  await click(source, "返回检查器");
  await view.getByRole("heading", {name: "Game Save", exact: true}).waitFor();
  assert.equal(await isFocused(page.getByRole("button", {name: "打开源码", exact: true})), true);
  const savePath = view.getByRole("button", {name: /src\/runtime\/save\.ts/});
  await savePath.click();
  await source.locator("#source-lines .source-line").first().waitFor();
  if (process.env.CODEGRAPH_SCREENSHOT) await page.screenshot({path: process.env.CODEGRAPH_SCREENSHOT});
  await source.locator("#source-title").press("Escape");
  assert.equal(await isFocused(savePath), true);
  await savePath.click();
  await click(source, "查看关联概念");
  await source.getByRole("button", {name: /Game Save/}).click();
  await view.getByRole("heading", {name: "Game Save", exact: true}).waitFor();
  assert.equal(await source.isHidden(), true);
  assert.equal(await isFocused(view.getByRole("heading", {name: "Game Save", exact: true})), true);

  let release;
  const hold = new Promise(resolve => { release = resolve; });
  let intercepted;
  const requested = new Promise(resolve => { intercepted = resolve; });
  await page.route("**/api/inspect", async route => {
    if (route.request().postDataJSON().name === "Definition Editing") {
      intercepted();
      await hold;
    }
    await route.continue();
  });
  await page.locator("#search-items").getByRole("button", {name: /Definition Editing/}).click();
  await requested;
  await page.locator("#project-select").selectOption("other");
  release();
  await page.getByText("当前项目还没有节点。", {exact: true}).waitFor();
  await page.waitForResponse(response => response.url().endsWith("/api/inspect"), {timeout: 2000}).catch(() => {});
  assert.equal(await view.isHidden(), true);
  if (process.env.CODEGRAPH_BROWSER_DB) {
    await page.reload();
    await verifyEdits(page);
    if (process.env.CODEGRAPH_BROWSER_ROOT) await verifyHealth(page);
  }
  assert.deepEqual(errors, []);
}

async function verifyWorkbench(page) {
  const toolbar = page.locator("#workbench-toolbar");
  const viewbar = toolbar.getByRole("tablist", {name: "浏览实例", exact: true});
  const layout = toolbar.getByRole("combobox", {name: "浏览布局", exact: true});
  await viewbar.getByRole("tab", {selected: true}).waitFor();
  assert.equal(await viewbar.getByRole("combobox").count(), 0);
  const tree = page.locator("#concept-tree");
  const stage = page.locator("#graph-stage");
  await page.locator("#project-select").selectOption("galhcg");
  const directoryTab = page.locator("#" + await viewbar.getByRole("tab", {selected: true}).getAttribute("id"));
  const branch = tree.getByRole("button", {name: "展开或收起 Projects and Storage", exact: true});
  await branch.click();
  await tree.getByRole("button", {name: "Project Registry", exact: true}).waitFor();
  await tree.locator(".tree-load-more").first().click();
  await tree.getByRole("button", {name: "Sample 09", exact: true}).waitFor();
  assert.equal(await page.locator(".workbench-viewbar").evaluate(node => node.offsetHeight), 36);
  const left = page.locator("#concept-navigator");
  const right = page.locator("#node-inspector");
  const leftGrip = page.locator("#navigator-grip");
  const width = locator => locator.evaluate(node => node.getBoundingClientRect().width);
  assert.equal(await width(left), 336);
  assert.equal(await width(right), 317);
  assert.equal(await width(leftGrip), 6);
  assert.equal(await tree.locator(".tree-row").first().evaluate(node => node.offsetHeight), 28);
  await page.evaluate(() => {
    window.workbenchHosts = ["concept-tree", "graph-stage", "node-inspector"].map(id => document.getElementById(id));
  });

  const grip = await leftGrip.boundingBox();
  await page.mouse.move(grip.x + grip.width / 2, grip.y + grip.height / 2);
  await page.mouse.down();
  await page.mouse.move(grip.x + 58, grip.y + grip.height / 2, {steps: 5});
  await page.mouse.up();
  assert.ok(await width(left) > 380);
  await leftGrip.dblclick();
  assert.equal(await width(left), 336);

  const dragGrip = async (handle, movement) => {
    const box = await handle.boundingBox();
    const x = box.x + box.width / 2;
    const y = box.y + box.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    for (const delta of movement) await page.mouse.move(x + delta, y, {steps: 4});
    await page.mouse.up();
  };
  const rightGrip = page.locator("#inspector-grip");
  const gripWidth = await width(rightGrip);
  const gripDots = handle => handle.evaluate(node => {
    const {width, height, backgroundColor, boxShadow, opacity} = getComputedStyle(node, "::before");
    return {width, height, backgroundColor, boxShadow, opacity};
  });
  await page.mouse.move(0, 0);
  const expandedDots = await gripDots(leftGrip);
  const frameBorder = await page.locator("#map-panel").evaluate(node => getComputedStyle(node).borderLeftColor);
  const stageBeforeFold = await width(stage);
  await dragGrip(leftGrip, [-186]);
  assert.equal(await width(left), 150);
  assert.equal(await left.isVisible(), true);
  await leftGrip.dblclick();
  await dragGrip(leftGrip, [-230]);
  assert.equal(await width(left), 39);
  assert.equal(await left.locator(".workbench-rail").isVisible(), true);
  assert.equal(await tree.isVisible(), false);
  assert.equal(await width(leftGrip), 14);
  assert.equal(await leftGrip.getAttribute("aria-valuenow"), "0");
  await dragGrip(rightGrip, [220]);
  assert.equal(await right.isVisible(), false);
  assert.equal(await width(rightGrip), 14);
  assert.ok(await width(stage) > stageBeforeFold + 600);
  const map = await page.locator("#map-panel").boundingBox();
  const workbench = await page.locator("#workspace").boundingBox();
  const railFrame = await left.boundingBox();
  const leftHandle = await leftGrip.boundingBox();
  const rightHandle = await rightGrip.boundingBox();
  assert.equal(map.x - railFrame.x - railFrame.width, 0);
  assert.equal(workbench.x + workbench.width - map.x - map.width, 0);
  assert.equal(leftHandle.x, map.x);
  assert.equal(rightHandle.x + rightHandle.width, map.x + map.width);
  for (const handle of [leftGrip, rightGrip]) {
    const shape = handle.locator(".pane-grip-shape");
    assert.equal(await width(shape), gripWidth);
    assert.equal(await shape.evaluate(node => getComputedStyle(node).fill), "rgb(255, 255, 255)");
    assert.equal(await shape.evaluate(node => getComputedStyle(node).stroke), frameBorder);
    assert.deepEqual(await gripDots(handle), expandedDots);
    assert.equal(await handle.evaluate(node => getComputedStyle(node, "::after").content), "none");
  }
  if (process.env.CODEGRAPH_TUCKED_SCREENSHOT) {
    await page.screenshot({path: process.env.CODEGRAPH_TUCKED_SCREENSHOT});
  }
  await page.locator("#nav-directory").click();
  assert.equal(await width(left), 336);
  assert.equal(await tree.isVisible(), true);
  await dragGrip(leftGrip, [-230]);
  await page.locator("#nav-search").click();
  assert.equal(await width(left), 336);
  assert.equal(await page.locator("#concept-search").evaluate(node => node === document.activeElement), true);
  await dragGrip(rightGrip, [-22]);
  assert.equal(await width(right), 317);
  await dragGrip(rightGrip, [220]);
  await toolbar.getByRole("button", {name: "打开源码", exact: true}).click();
  await page.locator("#source-inspector").waitFor();
  await page.locator("#source-close").click();
  assert.equal(await width(right), 317);
  assert.equal(await tree.getByRole("button", {name: "Project Registry", exact: true}).isVisible(), true);

  const ribbon = toolbar.getByRole("separator", {name: "工具栏高度"});
  const expanded = await toolbar.evaluate(node => node.offsetHeight);
  await ribbon.press("ArrowUp");
  assert.ok(await toolbar.evaluate(node => node.offsetHeight) < expanded);
  const ribbonBox = await ribbon.boundingBox();
  await page.mouse.move(ribbonBox.x + 200, ribbonBox.y + 3);
  await page.mouse.down();
  await page.mouse.move(ribbonBox.x + 200, ribbonBox.y + 34, {steps: 4});
  await page.mouse.up();
  assert.equal(await toolbar.evaluate(node => node.offsetHeight), expanded);

  await page.setViewportSize({width: 1420, height: 560});
  const thumb = page.locator(".directory-thumb");
  await tree.hover();
  await thumb.waitFor();
  const thumbGrip = await thumb.boundingBox();
  await page.mouse.move(thumbGrip.x + 3, thumbGrip.y + 12);
  await page.mouse.down();
  await page.mouse.move(thumbGrip.x + 3, thumbGrip.y + 65, {steps: 5});
  await page.mouse.up();
  const position = await tree.evaluate(node => node.scrollTop);
  assert.ok(position > 0);
  if (process.env.CODEGRAPH_WORKBENCH_SCREENSHOT) {
    await page.screenshot({path: process.env.CODEGRAPH_WORKBENCH_SCREENSHOT});
  }

  await layout.selectOption("browse");
  assert.equal(await right.isVisible(), false);
  assert.equal(await left.isVisible(), true);
  await layout.selectOption("focus");
  assert.equal(await left.isVisible(), false);
  assert.equal(await right.isVisible(), false);
  assert.equal(await stage.isVisible(), true);
  await toolbar.getByRole("button", {name: "打开源码", exact: true}).click();
  await page.locator("#source-inspector").waitFor();
  assert.equal(await left.isVisible(), false);
  assert.equal(await right.isVisible(), true);
  assert.equal(await page.locator("#source-close").innerText(), "关闭源码");
  await page.locator("#source-close").click();
  assert.equal(await right.isVisible(), false);
  assert.equal(await layout.inputValue(), "focus");
  await layout.selectOption("three");
  assert.equal(await tree.evaluate(node => node.scrollTop), position);
  assert.equal(await page.evaluate(() => window.workbenchHosts.every(node => document.getElementById(node.id) === node)), true);

  await page.locator("#nav-search").click();
  const search = page.getByRole("searchbox", {name: "搜索工程词汇"});
  assert.equal(await search.evaluate(node => document.activeElement === node), true);
  await search.fill("Projects and Storage");
  await search.press("Enter");
  await page.locator("#search-items").getByRole("button", {name: /Projects and Storage/}).first().waitFor();
  await page.getByRole("button", {name: "在新实例中搜索", exact: true}).click();
  await viewbar.getByRole("tab", {name: /搜索「Projects and Storage」/, selected: true}).waitFor();
  await directoryTab.click();
  await page.locator("#search-items").getByRole("button", {name: /Projects and Storage/}).first().waitFor();
  await page.locator("#nav-directory").click();
  assert.equal(await tree.evaluate(node => node.scrollTop), position);
  await page.setViewportSize({width: 960, height: 760});
  await page.waitForFunction(() => document.querySelector("#concept-navigator").getBoundingClientRect().width < 336);
  assert.ok((await width(stage)) >= 338);
  await page.setViewportSize({width: 1420, height: 920});
  console.log("Verified the Advanced Workbench chrome, layouts, directory and overlay thumb.");
}

async function verifyBrowseInstances(page) {
  const tabs = page.getByRole("tablist", {name: "浏览实例", exact: true});
  const active = () => tabs.getByRole("tab", {selected: true});
  const project = page.locator("#project-select");
  const panel = page.locator("#workspace");
  const tree = page.locator("#concept-tree");
  const view = page.locator("#concept-inspector");
  const waitForRead = () => page.waitForFunction(() => document.querySelector("#workspace").getAttribute("aria-busy") === "false");
  const click = (host, name) => host.getByRole("button", {name, exact: true}).click();
  await project.selectOption("demo");
  await click(tree, "展开或收起 Authoring");
  await click(tree, "展开或收起 Working Copy");
  await click(tree, "Definition Editing");
  await view.getByRole("heading", {name: "Definition Editing", exact: true}).waitFor();
  await click(page, "聚焦所选节点");
  const stage = page.locator("#graph-stage");
  const canvas = stage.locator("#graph-canvas");
  const center = stage.getByRole("button", {name: /Definition Editing.*调查中心/});
  const beforeZoom = await center.boundingBox();
  const area = await stage.boundingBox();
  const mouse = {x: area.x + 220, y: area.y + 140};
  await page.mouse.move(mouse.x, mouse.y);
  await page.keyboard.down("Control");
  await page.mouse.wheel(0, -120);
  await page.keyboard.up("Control");
  await page.waitForFunction(() => Number(document.querySelector("#graph-canvas").style.getPropertyValue("--graph-zoom")) > 1);
  const afterZoom = await center.boundingBox();
  const zoom = afterZoom.width / beforeZoom.width;
  assert.ok(zoom > 1);
  assert.ok(Math.abs(afterZoom.x + (mouse.x - beforeZoom.x) * zoom - mouse.x) <= 1);
  assert.ok(Math.abs(afterZoom.y + (mouse.y - beforeZoom.y) * zoom - mouse.y) <= 1);
  const edgeScale = await stage.locator("#graph-edges").evaluate(node => node.getScreenCTM().a);
  assert.ok(Math.abs(edgeScale - zoom) < 0.001);
  const viewport = () => canvas.evaluate(node => [Number(node.style.getPropertyValue("--graph-zoom")),
    node.parentElement.scrollLeft, node.parentElement.scrollTop]);
  const zoomed = await viewport();
  await page.mouse.wheel(0, -80);
  await page.waitForFunction(y => document.querySelector("#graph-stage").scrollTop !== y, zoomed[2]);
  const scrolled = await viewport();
  assert.equal(scrolled[0], zoomed[0]);
  const first = await active().getAttribute("id");
  const firstTab = page.locator("#" + first);
  const oldRow = await tree.getByRole("button", {name: "Definition Editing", exact: true}).elementHandle();
  const handles = await page.locator("#graph-stage, #concept-tree, #inspector-scroll").elementHandles();

  await project.selectOption("other");
  await tree.getByText("当前项目还没有节点。", {exact: true}).waitFor();
  const other = await active().getAttribute("id");
  assert.deepEqual(await viewport(), [1, 0, 0]);
  assert.equal(await oldRow.evaluate(node => node.isConnected), false);
  await project.selectOption("demo");
  await waitForRead();
  assert.equal(await active().getAttribute("id"), first);
  assert.equal(await page.locator("#selected-title").innerText(), "Definition Editing");
  assert.equal(await tree.getByRole("button", {name: "Definition Editing", exact: true}).getAttribute("aria-current"), "true");
  assert.deepEqual(await viewport(), scrolled);
  for (const handle of handles) assert.equal(await handle.evaluate(node => node.isConnected), true);

  await click(page, "＋ 新建实例");
  await waitForRead();
  assert.deepEqual(await viewport(), scrolled);
  const copy = await active().getAttribute("id");
  assert.notEqual(copy, first);
  assert.match(await active().innerText(), /（2）$/);
  await click(page, "返回项目结构");
  assert.equal(await page.locator("#selected-title").innerText(), "DemoGame");
  await firstTab.click();
  await waitForRead();
  assert.equal(await page.locator("#selected-title").innerText(), "Definition Editing");

  const search = page.getByRole("searchbox", {name: "搜索工程词汇"});
  await search.fill("保存");
  await page.locator("#search-match").selectOption("names");
  await click(page, "在新实例中搜索");
  const searchTab = tabs.getByRole("tab", {name: "DemoGame · 搜索「保存」", exact: true});
  await searchTab.waitFor();
  await page.locator("#search-items").getByRole("button", {name: /Game Save/}).click();
  await view.getByRole("heading", {name: "Game Save", exact: true}).waitFor();

  await click(page, "打开源码");
  const form = page.locator("#source-form");
  await form.locator('input[name="path"]').fill("src/ui/large-controller.ts");
  await form.locator('input[name="symbol"]').fill("openPaymentEditor");
  await click(form, "读取");
  await page.getByText("定位到第 3500 行", {exact: true}).waitFor();
  const lines = page.locator("#source-lines");
  const anchor = await lines.evaluate(node => {
    node.scrollTop = 80;
    return node.children[Math.floor(node.scrollTop / node.firstElementChild.offsetHeight)].firstElementChild.textContent;
  });

  await page.locator("#" + other).click();
  await waitForRead();
  let searches = 0;
  const trackSearch = request => { if (request.url().endsWith("/api/search")) searches++; };
  page.on("request", trackSearch);
  await searchTab.click();
  await waitForRead();
  assert.equal(searches, 0);
  assert.equal(await page.locator("#search-match").inputValue(), "names");
  assert.equal(await lines.locator(".line-number").first().innerText(), anchor);
  assert.equal(await page.locator("#search-items").getByRole("button", {name: /Game Save/}).getAttribute("aria-current"), "true");
  await click(page, "返回检查器");

  await click(view, "编辑节点");
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("摘要").fill("实例切换保护");
  page.once("dialog", prompt => prompt.dismiss());
  await firstTab.click();
  assert.equal(await searchTab.getAttribute("aria-selected"), "true");
  assert.equal(await dialog.getByLabel("摘要").inputValue(), "实例切换保护");
  page.once("dialog", prompt => prompt.accept());
  await click(dialog, "取消");

  await page.locator("#" + other).click();
  await waitForRead();
  const previous = await mcp("graph_inspect", {name: "Game Save"});
  const changed = await mcp("graph_edit", {revision: previous.revision,
    changes: [{op: "update", name: "Game Save", summary: "跨实例修订验证"}]});
  assert.equal(changed.committed, true);
  await searchTab.click();
  await waitForRead();
  assert.equal(searches, 1);
  await view.getByText("跨实例修订验证", {exact: true}).waitFor();
  assert.equal((await mcp("graph_edit", {revision: changed.revision,
    changes: [{op: "update", name: "Game Save", summary: previous.summary}]})).committed, true);
  page.off("request", trackSearch);

  if (process.env.CODEGRAPH_INSTANCES_SCREENSHOT) {
    await page.screenshot({path: process.env.CODEGRAPH_INSTANCES_SCREENSHOT});
  }
  const card = await view.getByRole("heading", {name: "Game Save", exact: true}).elementHandle();
  await page.locator("#" + copy).press("Delete");
  assert.equal(await page.locator("#" + copy).count(), 0);
  assert.equal(await card.evaluate(node => node.isConnected), true);
  await searchTab.press("ArrowLeft");
  assert.equal(await page.locator("#" + other).evaluate(node => node === document.activeElement), true);
  await searchTab.press("Delete");
  await waitForRead();
  assert.equal(await active().getAttribute("id"), other);
  await active().press("Delete");
  await waitForRead();
  await active().press("Delete");
  await page.locator("#workspace-empty").waitFor();
  await click(page, "＋ 新建实例");
  await waitForRead();
  assert.equal(await active().count(), 1);

  assert.equal(await panel.evaluate(async () => {
    const {readingCache} = await import("/assets/browse-instances.js");
    const cache = readingCache(2, 100);
    cache.put("a", {x: 1});
    cache.put("b", {x: 2});
    cache.get("a").x = 7;
    cache.put("c", {x: 3});
    cache.put("large", {x: "x".repeat(150)});
    return cache.get("a").x === 1 && !cache.get("b") && cache.get("c").x === 3 && !cache.get("large");
  }), true);
  await project.selectOption("galhcg");
  await click(tree, "MCP and Browser Consumers");
  await view.getByRole("heading", {name: "MCP and Browser Consumers", exact: true}).waitFor();
  const childMore = view.locator('[data-inspect-more="children"]');
  while (await childMore.isVisible()) {
    const old = await childMore.elementHandle();
    await childMore.click();
    await page.waitForFunction(node => !node.isConnected, old);
  }
  await view.getByRole("button", {name: /Z Sample 17/}).waitFor();
  await project.selectOption("demo");
  await waitForRead();
  await project.selectOption("galhcg");
  await waitForRead();
  await view.getByRole("button", {name: /Z Sample 17/}).waitFor();

  console.log("Verified browsing instances, cross-project restoration, search and source anchors, revisions, and bounded cache.");
}

async function verifyStructure(page) {
  const stage = page.locator("#graph-stage");
  const box = name => stage.locator(`.structure-card[data-name=${JSON.stringify(name)}]`);
  const choice = name => box(name).locator(".structure-choice");
  const geometry = name => box(name).evaluate(node =>
    ({x: node.offsetLeft, y: node.offsetTop, width: node.offsetWidth, height: node.offsetHeight}));
  const go = id => page.locator("#project-select").selectOption(id);
  const first = "Projects and Storage", second = "Review and Health";
  const longName = "W".repeat(115);
  await go("galhcg");
  await box("GALHCG").waitFor();
  await page.getByRole("button", {name: "图健康", exact: true}).click();
  const health = page.getByRole("dialog", {name: "图健康", exact: true});
  const attention = health.getByRole("button", {name: /MCP and Browser Consumers/});
  await attention.waitFor();
  assert.equal(await health.getByRole("button", {name: "检查项目文件"}).isVisible(), false);
  assert.equal(await health.getByRole("button", {name: "继续检查"}).count(), 0);
  await attention.click();
  await page.locator("#concept-inspector").getByRole("heading", {name: "MCP and Browser Consumers"}).waitFor();
  assert.equal(await stage.locator(".structure-card").count(), 13);
  await box("GALHCG").getByRole("button", {name: "更多顶层模块"}).click();
  await box("Sample 09").waitFor();
  assert.equal(await stage.locator(".structure-card").count(), 16);
  assert.equal(await stage.locator(".structure-toggle").count(), 0);
  await choice("GALHCG").press("ArrowLeft");
  assert.equal(await stage.locator(".structure-card").count(), 1);
  await choice("GALHCG").press("Enter");
  await box("Sample 09").waitFor();
  const collapsed = await Promise.all([geometry(first), geometry(second)]);
  const header = await box(first).locator(".graph-card-head").evaluate(node => ({
    sameRow: node.firstElementChild.offsetTop <= node.lastElementChild.offsetTop + 3,
    left: node.firstElementChild.getBoundingClientRect().left,
    right: node.lastElementChild.getBoundingClientRect().left,
  }));
  assert.equal(header.sameRow, true);
  assert.ok(header.left < header.right);

  await choice(first).click();
  await box("Project Registry").waitFor();
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  const peers = await Promise.all([geometry("Project Registry"), geometry("SQLite Store")]);
  await choice("Project Registry").click();
  await page.locator("#concept-inspector").getByRole("heading", {name: "Project Registry", exact: true}).waitFor();
  await box(longName).waitFor();
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  assert.deepEqual(await Promise.all([geometry("Project Registry"), geometry("SQLite Store")]), peers);

  await choice(second).click();
  await box("Graph Health").waitFor();
  assert.equal(await box("Project Registry").count(), 0);
  assert.equal(await choice(first).getAttribute("aria-expanded"), "false");
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  await choice(second).click();
  await box("Graph Health").waitFor();
  await choice(second).press("ArrowLeft");
  await box("Graph Health").waitFor({state: "detached"});

  await choice(first).click();
  await box(longName).waitFor();
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  if (process.env.CODEGRAPH_STRUCTURE_SCREENSHOT) {
    await stage.evaluate(node => node.scrollTo(0, 0));
    await page.screenshot({path: process.env.CODEGRAPH_STRUCTURE_SCREENSHOT});
  }

  const shared = stage.locator('.structure-card[data-path="src/project_preview/codegraph/store.py"]');
  await shared.waitFor();
  await choice("SQLite Store").click();
  await box(longName).waitFor({state: "detached"});
  await shared.waitFor();
  assert.equal(await shared.count(), 1);
  await shared.locator(".structure-choice").click();
  await page.locator("#source-inspector").waitFor();
  assert.equal(await page.locator('#source-form input[name="path"]').inputValue(), "src/project_preview/codegraph/store.py");
  const source = page.locator("#source-inspector");
  await source.getByRole("button", {name: "返回检查器", exact: true}).click();
  assert.equal(await shared.locator(".structure-choice").evaluate(node => node === document.activeElement), true);
  await choice("Project Registry").click();
  await box(longName).waitFor();

  const long = await geometry(longName);
  assert.ok(long.width <= 280 && long.height > (await geometry("Project Registry")).height);
  assert.equal(await box(longName).locator(".graph-card-sub").evaluate(node => node.scrollHeight <= node.clientHeight + 1), true);
  const registry = await geometry("Project Registry");
  assert.ok(long.x >= registry.x + registry.width);
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  const position = () => stage.evaluate(node => [node.scrollLeft, node.scrollTop]);
  await stage.evaluate(node => node.scrollTo(node.scrollWidth, node.scrollHeight));
  const view = await position();
  assert.ok(view[0] > 160 && view[1] > 240);
  await page.getByRole("button", {name: "聚焦所选节点", exact: true}).click();
  await stage.getByRole("button", {name: /Project Registry.*调查中心/}).waitFor();
  assert.deepEqual(await position(), view);
  await page.getByRole("button", {name: "返回项目结构", exact: true}).click();
  await box(longName).waitFor();
  assert.deepEqual(await position(), view);

  await choice("GALHCG").evaluate(node => node.focus({preventScroll: true}));
  await page.keyboard.press("ArrowLeft");
  await box(longName).waitFor({state: "detached"});
  assert.deepEqual(await position(), view);
  assert.deepEqual(await stage.evaluate(node =>
    [node.scrollWidth - node.clientWidth, node.scrollHeight - node.clientHeight]), view);

  const area = await stage.boundingBox();
  await page.mouse.move(area.x + 40, area.y + 40);
  await page.mouse.down();
  await page.mouse.move(area.x + 120, area.y + 120);
  await page.mouse.up();
  const moved = view.map(offset => offset - 80);
  assert.deepEqual(await position(), moved);
  await page.waitForFunction(([x, y]) => {
    const node = document.querySelector("#graph-stage");
    return node.scrollWidth - node.clientWidth === x && node.scrollHeight - node.clientHeight === y;
  }, moved);

  await choice("GALHCG").evaluate(node => node.focus({preventScroll: true}));
  await page.keyboard.press("Enter");
  await box(longName).waitFor();
  assert.deepEqual(await position(), moved);

  await page.mouse.move(area.x + 180, area.y + 140);
  const graphScale = () => stage.locator("#graph-canvas").evaluate(node =>
    Number(node.style.getPropertyValue("--graph-zoom")));
  await page.keyboard.down("Control");
  await page.mouse.wheel(0, 4000);
  await page.waitForFunction(() => document.querySelector("#graph-canvas").style.getPropertyValue("--graph-zoom") === "0.5");
  assert.equal(await graphScale(), 0.5);
  await page.mouse.wheel(0, -4000);
  await page.waitForFunction(() => document.querySelector("#graph-canvas").style.getPropertyValue("--graph-zoom") === "2");
  assert.equal(await graphScale(), 2);
  await page.mouse.wheel(0, Math.log(2) / 0.0015);
  await page.keyboard.up("Control");
  await page.waitForFunction(() => Math.abs(
    Number(document.querySelector("#graph-canvas").style.getPropertyValue("--graph-zoom")) - 1) < 0.002);
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);

  await page.route("**/api/inspect", async route => {
    const {name, view} = route.request().postDataJSON();
    if (name === "MCP and Browser Consumers" && view === "children") {
      return route.fulfill({json: {ok: false, error: "busy", message: "分支测试错误"}});
    }
    return route.continue();
  });
  await choice("MCP and Browser Consumers").click();
  const branch = box("MCP and Browser Consumers");
  await branch.getByText("分支测试错误").waitFor();
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  await page.unroute("**/api/inspect");
  await branch.getByRole("button", {name: "重试"}).click();
  await box("Shared Requests").waitFor();
  await branch.getByRole("button", {name: "更多子项", exact: true}).click();
  await box("Z Sample 17").waitFor();
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  assert.equal(await box("Project Registry").count(), 0);
  await choice(second).click();
  await choice("Review Capture").waitFor();

  const change = await mcp("graph_edit", {project_id: "galhcg", revision: 2, changes: [
    {op: "update", name: longName, summary: "内容缩短"},
  ]});
  assert.equal(change.committed, true);
  await choice("Review Capture").click();
  const stale = box("Review Capture");
  await stale.getByRole("button", {name: "重试"}).waitFor();
  await stale.getByRole("button", {name: "重试"}).click();
  await stage.locator('.structure-card[data-path="src/project_preview/codegraph/review.py"]').waitFor();
  await choice(first).click();
  await choice("Project Registry").click();
  await box(longName).getByText("内容缩短", {exact: true}).waitFor();
  assert.ok((await geometry(longName)).height < long.height);

  let release, started;
  const hold = new Promise(resolve => { release = resolve; });
  const pending = new Promise(resolve => { started = resolve; });
  await page.route("**/api/inspect", async route => {
    const {name, view} = route.request().postDataJSON();
    if (name === "Discovery and Source" && view === "children") {
      started();
      await hold;
    }
    return route.continue().catch(() => {});
  });
  await choice("Discovery and Source").click();
  await pending;
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), collapsed);
  await choice(second).click();
  await box("Graph Health").waitFor();
  const response = page.waitForResponse(result => {
    const {name, view} = result.request().postDataJSON();
    return name === "Discovery and Source" && view === "children";
  });
  release();
  await response;
  assert.equal(await choice("Discovery and Source").getAttribute("aria-expanded"), "false");
  await go("other");
  await box("Other").getByText("暂无模块").waitFor();
  assert.equal(await stage.locator(".structure-card").count(), 1);
  await page.unroute("**/api/inspect");
  console.log("Verified fishbone structure, compact cards, sibling folding, and revision recovery.");
}

async function mcp(name, args) {
  const code = [
    "import asyncio,json,sys,os",
    "from mcp import Client,StdioServerParameters",
    "async def main():",
    "  params=StdioServerParameters(command=sys.executable,args=['-m','project_preview.codegraph.cli','--data-dir',os.environ['CODEGRAPH_BROWSER_DB']],env=dict(os.environ))",
    "  async with Client(params,mode='legacy',raise_exceptions=False) as client:",
    "    result=await client.call_tool(sys.argv[1],json.loads(sys.argv[2]))",
    "    print(json.dumps(result.structured_content,ensure_ascii=True))",
    "asyncio.run(main())",
  ].join("\n");
  const {stdout} = await promisify(execFile)(
    process.env.CODEGRAPH_BROWSER_PYTHON, ["-c", code, name, JSON.stringify({project_id: "demo", ...args})],
  );
  return JSON.parse(stdout);
}

async function verifyEdits(page) {
  await page.unroute("**/api/inspect");
  await page.locator("#project-select").selectOption("demo");
  const tree = page.locator("#concept-tree");
  const view = page.locator("#concept-inspector");
  const dialog = page.getByRole("dialog");
  const click = (host, name) => host.getByRole("button", {name, exact: true}).click();
  await click(tree, "展开或收起 Authoring");
  await click(tree, "展开或收起 Working Copy");
  await click(tree, "Definition Editing");
  await view.getByRole("heading", {name: "Definition Editing", exact: true}).waitFor();
  await click(page, "聚焦所选节点");
  const stable = await tree.getByRole("button", {name: "Working Copy", exact: true}).elementHandle();
  await click(page, "新增节点");
  await dialog.getByLabel("正式名", {exact: true}).waitFor();
  await click(page, "图健康");
  await page.getByRole("dialog", {name: "图健康", exact: true}).waitFor();
  assert.equal(await page.getByRole("dialog").count(), 1);
  await click(dialog, "关闭");
  assert.equal(await page.getByRole("button", {name: "图健康", exact: true})
    .evaluate(node => node === document.activeElement), true);
  await click(view, "添加关系");
  await dialog.getByLabel("终点正式名", {exact: true}).waitFor();
  await click(dialog, "取消");

  await click(view, "编辑节点");
  await dialog.getByLabel("正式名", {exact: true}).press("Escape");
  await dialog.waitFor({state: "hidden"});
  assert.equal(await view.getByRole("button", {name: "编辑节点", exact: true})
    .evaluate(node => node === document.activeElement), true);
  await click(view, "编辑节点");
  await dialog.getByLabel("别名语境", {exact: true}).last().fill("浏览器核对的语境");
  page.once("dialog", prompt => prompt.dismiss());
  await click(tree, "PackWorkingCopy");
  await view.getByRole("heading", {name: "Definition Editing", exact: true}).waitFor();
  page.once("dialog", prompt => prompt.dismiss());
  await page.locator("#project-select").selectOption("other");
  assert.equal(await page.locator("#project-select").inputValue(), "demo");
  assert.equal(await dialog.getByLabel("别名语境", {exact: true}).last().inputValue(), "浏览器核对的语境");
  await click(dialog, "提交");
  await dialog.waitFor({state: "hidden"});
  const words = await mcp("graph_search", {query: "保存", match: "names"});
  assert.equal(words.results.find(row => row.name === "Definition Editing").matched[0].alias_note, "浏览器核对的语境");
  assert.equal(await stable.evaluate(node => node.isConnected), true);
  assert.equal(await page.locator("#selected-title").innerText(), "Definition Editing");

  await click(view, "编辑节点");
  await dialog.getByLabel("摘要").fill("持久保存浏览器草稿");
  const remote = await mcp("graph_edit", {revision: words.revision, changes: [
    {op: "update", name: "Content", summary: "MCP updated this module."},
  ]});
  assert.equal(remote.committed, true);
  await click(dialog, "提交");
  await dialog.getByText("图已变化，请重新查询后提交。", {exact: true}).waitFor();
  assert.equal(await dialog.getByLabel("摘要").inputValue(), "持久保存浏览器草稿");
  await click(dialog, "对照当前修订");
  await click(dialog, "采用当前修订");
  await dialog.getByLabel("正式名", {exact: true}).fill("Definition Authoring");
  await dialog.getByLabel("父节点正式名", {exact: true}).fill("Content");
  await click(dialog, "提交");
  await dialog.getByText("核对影响后确认提交。", {exact: true}).waitFor();
  await click(dialog, "确认提交");
  await view.getByRole("heading", {name: "Definition Authoring", exact: true}).waitFor();
  assert.equal((await mcp("graph_inspect", {name: "Definition Authoring"})).parent, "Content");
  await click(view, "编辑节点");
  await dialog.getByLabel("正式名", {exact: true}).fill("Payment Editor");
  await click(dialog, "提交");
  await dialog.getByText(/项目内已有等价/).waitFor();
  page.once("dialog", prompt => prompt.accept());
  await click(dialog, "取消");

  await click(view, "添加映射");
  await dialog.getByLabel("源码路径").fill("../invalid");
  await dialog.getByLabel(/角色/).fill("documentation");
  await click(dialog, "提交");
  await dialog.getByText(/路径不能包含/).waitFor();
  await dialog.getByLabel("源码路径").fill("README.md");
  await click(dialog, "提交");
  await view.getByRole("button", {name: /README.md/}).waitFor();
  const mappingActions = view.getByRole("button", {name: /README.md/}).locator("xpath=following-sibling::*[1]");
  await click(mappingActions, "编辑映射");
  assert.equal(await dialog.getByLabel("源码路径").inputValue(), "README.md");
  await click(dialog, "取消");
  assert.equal(await mappingActions.getByRole("button", {name: "编辑映射", exact: true})
    .evaluate(node => node === document.activeElement), true);

  await view.getByRole("button", {name: /README.md/}).locator("xpath=following-sibling::*[1]")
    .getByRole("button", {name: "解绑源码", exact: true}).click();
  await click(dialog, "提交");
  await view.getByRole("button", {name: /README.md/}).waitFor({state: "detached"});
  await click(view, "添加关系");
  await dialog.getByLabel("终点正式名").fill("Game Save");
  await click(dialog, "提交");
  await view.getByRole("button", {name: /依赖 · Game Save/}).waitFor();
  const relationActions = view.getByRole("button", {name: /依赖 · Game Save/}).locator("xpath=following-sibling::*[1]");
  await click(relationActions, "编辑关系");
  assert.equal(await dialog.getByLabel("终点正式名").inputValue(), "Game Save");
  await click(dialog, "取消");
  assert.equal(await relationActions.getByRole("button", {name: "编辑关系", exact: true})
    .evaluate(node => node === document.activeElement), true);

  await view.getByRole("button", {name: /依赖 · Game Save/}).locator("xpath=following-sibling::*[1]")
    .getByRole("button", {name: "移除关系", exact: true}).click();
  await click(dialog, "提交");
  await view.getByRole("button", {name: /依赖 · Game Save/}).waitFor({state: "detached"});

  await page.locator("#concept-search").fill("保存");
  await page.locator("#concept-search-form").getByRole("button", {name: "搜索", exact: true}).click();
  await page.locator("#search-items").getByRole("button", {name: /Game Save/}).click();
  await view.getByRole("heading", {name: "Game Save", exact: true}).waitFor();
  await click(view, "删除节点");
  await click(dialog, "预览影响");
  await dialog.getByText("核对影响后确认提交。", {exact: true}).waitFor();
  await click(dialog, "取消");
  assert.equal((await mcp("graph_inspect", {name: "Game Save"})).ok, true);
  await click(view, "删除节点");
  await click(dialog, "预览影响");
  await click(dialog, "确认提交");
  await view.waitFor({state: "hidden"});
  assert.equal((await mcp("graph_inspect", {name: "Game Save"})).error, "name_not_found");
  assert.equal((await mcp("graph_read", {path: "src/runtime/save.ts"})).ok, true);
  console.log("Verified browser editing, retained conflict drafts and two-way MCP readback.");
}

async function verifyHealth(page) {
  const tree = page.locator("#concept-tree");
  const view = page.locator("#concept-inspector");
  const dialog = page.getByRole("dialog");
  const click = (host, name) => host.getByRole("button", {name, exact: true}).click();
  const world = "src/contracts/world.ts";
  const file = path.join(process.env.CODEGRAPH_BROWSER_ROOT, world);
  const original = await readFile(file);
  let current = await mcp("graph_project", {});
  current = await mcp("graph_edit", {revision: current.revision, changes: [
    {op: "review", name: "PaymentOptionDef"}, {op: "review", name: "Spot Purchase"},
  ]});
  if (await page.locator("#clear-search").isVisible()) await click(page, "返回目录");
  await click(page, "重读项目");
  const contentToggle = tree.getByRole("button", {name: "展开或收起 Content", exact: true});
  if (await contentToggle.getAttribute("aria-expanded") === "false") await contentToggle.click();
  await click(tree, "PaymentOptionDef");
  await view.getByText(/已复核于 .*本次未检查文件/).waitFor();

  async function byPath() {
    await click(page, "图健康");
    await dialog.locator("summary", {hasText: "详细检查"}).click();
    await dialog.getByLabel("健康检查路径").fill(world);
    await click(dialog, "按路径检查");
    const status = dialog.getByRole("status");
    await page.waitForFunction(() => document.querySelector(".codegraph-health-dialog [role=status]")
      .textContent !== "检查中…");
    assert.equal(await status.textContent(), "图修订 " + current.revision);
  }

  try {
    await writeFile(file, Buffer.concat([original, Buffer.from("\n// Browser changed this file.\n")]));
    await byPath();
    await dialog.getByText(/PaymentOptionDef · 内容已变化/).waitFor();
    await dialog.getByText(/Spot Purchase · 内容已变化/).waitFor();
    const changedFile = dialog.getByRole("button", {name: /world.ts.*PaymentOptionDef/});
    await changedFile.click();
    await page.locator("#source-lines .source-line").first().waitFor();
    assert.equal(await dialog.isHidden(), true);
    await click(page.locator("#source-inspector"), "返回工具");
    await dialog.getByText(/PaymentOptionDef · 内容已变化/).waitFor();
    assert.equal(await changedFile.evaluate(node => node === document.activeElement), true);
    assert.equal((await mcp("graph_project", {})).revision, current.revision);
    await click(dialog, "关闭");
    await click(view, "显式复核");
    await dialog.getByText(/核对实际源码与节点内容/).waitFor();
    await click(dialog, world);
    await page.locator("#source-lines .source-line").first().waitFor();
    await click(page.locator("#source-inspector"), "返回工具");
    await dialog.getByText(/核对实际源码与节点内容/).waitFor();
    await click(dialog, "记录本次复核");
    await dialog.waitFor({state: "hidden"});
    current = await mcp("graph_project", {});
    await byPath();
    await dialog.getByText(/PaymentOptionDef · 与基线相同/).waitFor();
    await dialog.getByText(/Spot Purchase · 内容已变化/).waitFor();
    await click(dialog, "关闭");
    await unlink(file);
    await byPath();
    await dialog.getByText(/PaymentOptionDef · 文件缺失/).waitFor();
    await click(dialog, "关闭");
    assert.equal(await view.getByRole("button", {name: /src\/contracts\/world.ts/}).isVisible(), true);
    await click(view, "显式复核");
    await click(dialog, "记录本次复核");
    await dialog.getByText(/未能捕获完整文件基线/).waitFor();
    assert.equal((await mcp("graph_project", {})).revision, current.revision);
    await click(dialog, "关闭");
  } finally {
    await writeFile(file, original);
  }
  console.log("Verified browser health observations and independent review baselines.");
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CODEGRAPH_BROWSER_EXECUTABLE, headless: true});
  try {
    const page = await browser.newPage({viewport: {width: 1420, height: 920}});
    await verify(page);
    console.log("Verified live CodeGraph browsing, shared terminology and source reading.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

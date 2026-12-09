const assert = require("node:assert/strict");
const {execFile} = require("node:child_process");
const {readFile, rename, unlink, writeFile} = require("node:fs/promises");
const path = require("node:path");
const {setTimeout: pause} = require("node:timers/promises");
const {promisify} = require("node:util");
const {chromium} = require(process.env.CODEGRAPH_PLAYWRIGHT || "playwright-core");

async function verify(page) {
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(process.argv[2]);
  if (process.env.CODEGRAPH_BROWSER_DB) {
    if (process.env.CODEGRAPH_WORK_ROOT) await verifyWorkMonitor(page);
    await verifyWorkNavigation(page);
    await verifyWorkArchive(page);
    await verifyWorkbench(page);
    await verifyFileDirectory(page);
    await page.reload();
    await verifyConceptFiles(page);
    const directoryPage = await page.context().browser().newPage({viewport: page.viewportSize()});
    try {
      await directoryPage.goto(process.argv[2]);
      await verifyDirectoryLocation(directoryPage);
    } finally {
      await directoryPage.close();
    }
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
  await openConceptBranch(tree, "Authoring");
  await openConceptBranch(tree, "Content");
  await openConceptBranch(tree, "Working Copy");
  await click(tree, "Working Copy");
  await view.getByRole("heading", {name: "Working Copy", exact: true}).waitFor();
  await click(page, "关系调查");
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
  await click(page, "关系调查");
  await equal(center, "Definition Editing");
  assert.equal(await page.evaluate(() => window.originalHosts.every(node => document.getElementById(node.id) === node)), true);

  await view.getByRole("button", {name: /保存/}).first().click();
  await page.getByText("保存 有 2 个精确候选", {exact: true}).waitFor();
  assert.equal(await page.locator("#search-items button").count(), 2);
  await page.locator("#search-items").getByRole("button", {name: /Game Save/}).click();
  await view.getByRole("heading", {name: "Game Save", exact: true}).waitFor();
  await equal(center, "搜索汇总");
  const graph = page.locator("#graph-nodes");
  assert.equal(await graph.getAttribute("data-graph-layout"), "projection");
  assert.equal(await graph.locator(".graph-card-match").count(), 2);
  await click(page, "在层级图定位");
  const focused = graph.locator('.graph-card-focus[data-name="Game Save"]');
  await focused.waitFor();
  assert.equal(await graph.getAttribute("data-graph-layout"), "hierarchical");
  const pill = focused.locator(".graph-card-alias").filter({hasText: "保存"});
  await pill.first().waitFor();
  assert.equal(await pill.first().evaluate(node => getComputedStyle(node).borderRadius), "4px");
  await graph.locator('.graph-element-card[data-name="Spot Purchase"] .graph-card-choice').click();
  await graph.locator('.graph-card-focus[data-name="Spot Purchase"]').waitFor();
  await graph.locator('.graph-element-card[data-path="src/runtime/purchase.ts"]').waitFor();
  await page.locator('#concept-tree .tree-row.selected').filter({hasText: "Spot Purchase"}).waitFor();
  assert.equal(await focused.count(), 0);
  assert.equal(await graph.locator('.structure-card[data-name="Game Save"]').count(), 1);
  const concept = page.locator("#concept-tree").getByRole("button", {name: "Game Save", exact: true});
  await concept.dblclick();
  await focused.waitFor();
  assert.equal(await graph.getAttribute("data-graph-layout"), "hierarchical");
  assert.equal(await graph.locator('.graph-element-card[data-path="src/runtime/purchase.ts"]').count(), 0);
  await graph.locator('.graph-element-card[data-path="src/runtime/save.ts"]').waitFor();
  await graph.locator('.structure-card[data-name="Spot Purchase"]').waitFor();
  await tree.getByRole("button", {name: "Definition Editing", exact: true}).dblclick();
  await graph.locator('.graph-card-focus[data-name="Definition Editing"]').waitFor();
  assert.equal(await graph.locator('.structure-card[data-name="Game Save"]').count(), 0);
  await graph.locator('.structure-card[data-name="Game Runtime"]').waitFor();
  await tree.getByRole("button", {name: "Game Save", exact: true}).waitFor();
  const leftFile = tree.getByRole("button", {name: "working-copy.ts", exact: true}).first();
  await leftFile.dblclick();
  await graph.locator('.graph-card-focus[data-path="src/authoring/working-copy.ts"]').waitFor();
  await page.locator("#source-inspector").getByRole("button", {name: /返回检查器|关闭源码/}).click();
  await click(page, "返回搜索汇总");
  assert.equal(await graph.getAttribute("data-graph-layout"), "projection");
  await page.locator("#search-items").getByRole("button", {name: /Game Save/}).click();
  await view.getByRole("heading", {name: "Game Save", exact: true}).waitFor();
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
  const savePath = view.getByRole("button", {name: /^src\/runtime\/save\.ts/});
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
  await page.locator("#nav-directory").click();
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

async function verifyWorkMonitor(page) {
  const projects = page.locator("#project-select");
  const work = page.getByRole("button", {name: "工作目录", exact: true});
  await projects.selectOption("aronaclicker");
  await work.click();
  const navigation = page.locator("#work-tree");
  const reader = page.locator("#work-center");
  const relations = page.locator("#work-relations");
  await navigation.getByRole("button", {name: "公开 Focus", exact: true}).click();
  await reader.getByText("未选择", {exact: true}).waitFor();
  await navigation.getByRole("button", {name: "查看任务组 作者数据包工程化与内容组织"}).click();
  await relations.getByText("暂无正式成员。").waitFor();
  await navigation.getByRole("button", {name: "展开或收起 作者数据包工程化与内容组织", exact: true}).click();
  await navigation.locator('[data-file-path="ai/initiatives/authoring-package/README.md"]').waitFor();
  await navigation.locator('[data-file-path="ai/initiatives/authoring-package/initiative.json"]').waitFor();
  await reader.getByRole("button", {name: "游戏内数据包管理与验收", exact: true}).click();
  await reader.getByRole("heading", {name: "游戏内数据包管理与验收", exact: true}).first().waitFor();
  await reader.getByRole("button", {name: "Task 0482", exact: true}).click();
  await reader.getByText(/暂缓 · task-0482/).waitFor();
  const expand = navigation.getByRole("button", {name: "展开或收起 游戏内数据包管理与验收"});
  assert.equal(await expand.getAttribute("aria-expanded"), "false");
  await expand.click();
  await navigation.getByRole("button", {name: /task-0484/}).click();
  await reader.getByText(/待验收 · task-0484 · ai\/plan\/other-work\//).waitFor();
  await reader.getByRole("heading", {name: /IAS 点开查看/}).first().waitFor();
  await relations.getByRole("button", {name: /task-0484/}).waitFor();
  if (process.env.CODEGRAPH_WORK_SCREENSHOT) await page.screenshot({path: process.env.CODEGRAPH_WORK_SCREENSHOT});
  await navigation.getByRole("button", {name: /task-0482/}).click();
  await reader.getByText(/暂缓 · task-0482/).waitFor();
  const refreshed = page.waitForResponse(response => response.url().endsWith("/api/work-monitor")
    && !response.request().postDataJSON()?.view);
  await page.getByRole("button", {name: "重读项目", exact: true}).click();
  await refreshed;
  await reader.getByText(/暂缓 · task-0482/).waitFor();
  await navigation.getByRole("button", {name: "读取诊断（0）"}).click();
  await reader.getByText("未发现读取问题。").waitFor();
  await page.getByRole("tab", {name: "AronaClicker", exact: true}).click();
  await page.locator("#graph-stage").waitFor();
  assert.equal(await page.locator("#nav-work").getAttribute("aria-pressed"), "true");
  assert.equal(await expand.getAttribute("aria-expanded"), "true");
  await projects.selectOption("other");
  await work.click();
  await navigation.getByText("工作流未配置。").waitFor();
  await projects.selectOption("aronaclicker");
  await work.click();
  await page.getByRole("tab", {name: "AronaClicker · 读取诊断", exact: true}).click();
  await reader.getByText("未发现读取问题。").waitFor();
  await page.reload();
  console.log("Verified the Work Monitor in Edge with the actual Initiative, Task, Focus, and project switches.");
}

async function verifyWorkArchive(page) {
  const project = page.locator("#project-select");
  const tree = page.locator("#work-tree");
  const reader = page.locator("#work-center");
  const archive = tree.getByRole("group", {name: "归档展示"});
  const mode = name => archive.getByRole("button", {name, exact: true});
  const pick = position => tree.locator(`[data-work-position="${position}"]`);
  const alpha = tree.getByRole("button", {name: "展开或收起 alpha"});
  const beta = tree.getByRole("button", {name: "展开或收起 beta"});
  const tab = page.getByRole("tab", {name: "Work Sample · task-0020", exact: true});
  await page.reload();
  await project.selectOption("work-sample");
  await page.locator("#nav-work").click();
  await alpha.waitFor();
  assert.equal(await mode("不显示").getAttribute("aria-pressed"), "true");
  await alpha.click();
  await pick("task::task-0100").click();
  await reader.getByText(/task-0100 . ai\/plan\//).waitFor();
  assert.equal(await pick("archive_task:alpha:task-0020").count(), 0);
  await mode("仅组内").click();
  await pick("archive_task:alpha:task-0020").waitFor();
  await reader.getByText(/task-0100 . ai\/plan\//).waitFor();
  assert.equal(await alpha.getAttribute("aria-expanded"), "true");
  assert.equal(await tree.getByText("其他归档任务", {exact: true}).count(), 0);
  await beta.click();
  await pick("archive_task:alpha:task-0020").click();
  await reader.getByRole("heading", {name: "双组历史正文", exact: true}).waitFor();
  await reader.getByRole("button", {name: "归档中的现行笔记", exact: true}).waitFor();
  await pick("archive_task:beta:task-0020").click();
  assert.equal(await tab.count(), 1);
  assert.equal(await beta.getAttribute("aria-expanded"), "true");
  assert.equal(await pick("archive_task:beta:task-0020").getAttribute("aria-current"), "true");
  await mode("全部").click();
  const unowned = tree.getByRole("button", {name: "展开或收起 其他归档任务"});
  assert.equal(await unowned.getAttribute("aria-expanded"), "false");
  await unowned.click();
  await pick("archive_task::task-0021").click();
  await reader.getByRole("heading", {name: "自由历史正文", exact: true}).waitFor();
  await mode("不显示").click();
  assert.equal(await pick("archive_task::task-0021").count(), 0);
  await reader.getByRole("heading", {name: "自由历史正文", exact: true}).waitFor();
  await page.locator("#work-locate").click();
  await pick("archive_task::task-0021").waitFor();
  assert.equal(await alpha.getAttribute("aria-expanded"), "true");
  assert.equal(await beta.getAttribute("aria-expanded"), "true");
  if (process.env.CODEGRAPH_ARCHIVE_SAMPLE) {
    await project.selectOption("aronaclicker");
    assert.equal(await mode("不显示").getAttribute("aria-pressed"), "true");
    await mode("全部").click();
    await unowned.click();
    const id = process.env.CODEGRAPH_ARCHIVE_SAMPLE;
    await pick(`archive_task::${id}`).click();
    await reader.locator(".work-meta").filter({hasText: id + " · ai/archive/history.zip"}).waitFor();
  }
  await page.reload();
  console.log("Verified archive visibility, retained expansion, one history tab per task, and archive body reading.");
}

async function verifyDirectoryRows(page) {
  const left = page.locator("#concept-navigator");
  const grip = page.locator("#navigator-grip");
  const long = /^long-directory-name/;
  const work = page.locator("#work-tree");
  const groupGear = work.getByRole("button", {name: /^查看任务组 long-/});
  const fileGear = page.locator("#file-tree").getByRole("button", {name: /^查看文件夹 long-/});

  async function check(button) {
    await button.waitFor();
    const geometry = await button.evaluate(control => {
      const row = control.parentElement;
      const name = control.querySelector(".tree-name");
      const gear = row.querySelector(".file-folder-action");
      const bounds = gear?.getBoundingClientRect();
      const hit = bounds && document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
      return {height: row.offsetHeight, clipped: name.scrollWidth > name.clientWidth,
        ellipsis: getComputedStyle(name).textOverflow, noWrap: getComputedStyle(name).whiteSpace,
        fullName: name.title === name.textContent, arrowSlot: row.firstElementChild.offsetWidth,
        gearClickable: !gear || gear.contains(hit)};
    });
    assert.deepEqual(geometry, {height: 28, clipped: true, ellipsis: "ellipsis", noWrap: "nowrap",
      fullName: true, arrowSlot: 16, gearClickable: true});
  }

  for (const width of [336, 150]) {
    if (width === 150) {
      const box = await grip.boundingBox();
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.down();
      await page.mouse.move(box.x - 183, box.y + box.height / 2, {steps: 5});
      await page.mouse.up();
    }
    assert.equal(await left.evaluate(node => node.offsetWidth), width);
    await page.locator("#nav-directory").click();
    await check(page.locator("#concept-tree").getByRole("button", {name: long}));
    await page.locator("#nav-files").click();
    await check(page.locator("#file-tree").getByRole("button", {name: long}));
    if (width === 150) {
      await fileGear.focus();
      await fileGear.press("Enter");
      await page.locator("#instance-content").getByRole("heading", {name: "文件夹反查"}).waitFor();
      assert.equal(await page.locator("#file-tree").getByRole("button", {name: /^展开或收起 long-/}).getAttribute("aria-expanded"), "false");
      await page.getByRole("tab", {name: "Work Sample", exact: true}).click();
    }
    await page.locator("#nav-work").click();
    await check(work.getByRole("button", {name: long}));
    await check(work.getByRole("button", {name: /^task-0002/}));
    assert.equal(await work.locator(".tree-state").first().isVisible(), width === 336);
    if (width === 150) {
      await groupGear.click();
      const relations = page.locator("#work-relations");
      await relations.getByText("暂无正式成员。").waitFor();
      assert.ok(await relations.getByRole("heading", {name: "成员 Task", exact: true}).evaluate(heading => {
        const bounds = heading.getBoundingClientRect();
        const viewport = heading.closest(".scroll-viewport").getBoundingClientRect();
        const inspector = heading.closest("#node-inspector");
        return Math.abs(bounds.left - inspector.getBoundingClientRect().left - inspector.clientLeft) < 1 &&
          Math.abs(bounds.left - viewport.left) < 1 && Math.abs(bounds.right - viewport.right) < 1 && bounds.height >= 51;
      }));
      assert.ok(await work.getByRole("button", {name: long}).evaluate(node => node.parentElement.classList.contains("selected")));
    }
  }
  await grip.press("Home");
  console.log("Verified shared directory rows at 336px and 150px, including ellipsis, selection and keyboard gear activation.");
}

async function verifyWorkNavigation(page) {
  const project = page.locator("#project-select");
  const tree = page.locator("#work-tree");
  const reader = page.locator("#work-center");
  const relations = page.locator("#work-relations");
  const alpha = tree.getByRole("button", {name: "展开或收起 alpha"});
  const beta = tree.getByRole("button", {name: "展开或收起 beta"});
  const tasks = tree.getByRole("button", {name: /task-0010/});
  const tab = page.getByRole("tab", {name: "Work Sample · task-0010", exact: true});
  const fixture = process.env.CODEGRAPH_WORK_SAMPLE;
  const betaPath = "ai/initiatives/beta";
  const prefetched = page.waitForResponse(response => response.url().endsWith("/api/initiative-tree") &&
    response.request().postDataJSON()?.path === betaPath);
  await project.selectOption("work-sample");
  const ribbon = page.locator("#workbench-toolbar").getByRole("group", {name: "工作阅读", exact: true});
  const locate = ribbon.getByRole("button", {name: "在工作目录定位", exact: true});
  const width = ribbon.getByRole("button", {name: "填满中栏", exact: true});
  assert.equal(await locate.isDisabled(), true);
  assert.equal(await width.isDisabled(), true);
  await ribbon.evaluate(node => { window.workReadingRibbon = node; });
  await verifyDirectoryRows(page);
  await page.getByRole("button", {name: "工作目录", exact: true}).click();
  await alpha.waitFor();
  assert.deepEqual(await tree.locator(".work-directory-body > ul > li [data-work-position]").evaluateAll(
    rows => rows.map(row => row.dataset.workPosition)),
  ["overview::", "task::task-0002", "initiative::alpha", "initiative::beta", "task::task-0100", "initiative::empty", "diagnostics::"]);
  assert.equal(await tasks.count(), 0);
  assert.equal(await beta.getAttribute("aria-expanded"), "false");
  const snapshot = await (await prefetched).json();
  assert.ok(snapshot.directories[betaPath + "/a2-folder/nested"].some(entry => entry.path.endsWith("/guide.md")));
  await alpha.click();
  await tasks.first().click();
  await relations.getByRole("button", {name: "alpha", exact: true}).waitFor();
  await relations.getByRole("button", {name: "beta", exact: true}).waitFor();
  assert.equal(await ribbon.evaluate(node => node === window.workReadingRibbon), true);
  assert.equal(await reader.locator(".map-toolbar button").count(), 0);
  assert.equal(await reader.locator(".map-toolbar .map-title-group h1").innerText(), "task-0010");
  const ownerToggle = relations.getByRole("button", {name: "展开或收起 alpha", exact: true});
  await relations.locator(".tree-row.selected").first().waitFor();
  assert.equal(await ownerToggle.getAttribute("aria-expanded"), "true");
  await ownerToggle.click();
  assert.equal(await ownerToggle.getAttribute("aria-expanded"), "false");
  await ownerToggle.click();
  assert.equal(await ownerToggle.getAttribute("aria-expanded"), "true");
  await reader.getByRole("table").getByRole("cell", {name: "测试值"}).waitFor();
  await reader.locator("blockquote").getByText("一段引用").waitFor();
  assert.equal(await reader.locator(".work-checklist input").isChecked(), true);
  await reader.locator("ul ol em").getByText("嵌套项").waitFor();
  assert.equal(await reader.locator("script").count(), 0);
  await reader.locator(".work-markdown").getByText(/markup must be plain text/).waitFor();
  const capsule = reader.getByRole("button", {name: "可读取笔记", exact: true});
  await capsule.waitFor();
  assert.equal(await capsule.getAttribute("title"), "ai/guide/reading-note.md");
  const headingJump = reader.getByRole("button", {name: "跳到小节", exact: true});
  const relatedTask = reader.getByRole("button", {name: "相关任务", exact: true});
  await relatedTask.waitFor();
  const pillColors = await Promise.all([capsule, headingJump, relatedTask].map(link => link.evaluate(node => {
    const style = getComputedStyle(node);
    return [node.dataset.wikiKind, style.backgroundColor, style.borderRadius, style.textDecorationLine];
  })));
  assert.deepEqual(pillColors.map(([kind, , radius, decoration]) => [kind, radius, decoration]),
    [["note", "4px", "none"], ["heading", "4px", "none"], ["task", "4px", "none"]]);
  assert.equal(new Set(pillColors.map(([, color]) => color)).size, 3);
  assert.equal(await reader.getByText("不可读取笔记", {exact: true}).getAttribute("data-wiki-kind"), "reference");
  assert.equal(await reader.getByRole("button", {name: "不可读取笔记", exact: true}).count(), 0);
  assert.equal(await reader.getByRole("link", {name: "外部链接", exact: true}).getAttribute("target"), "_blank");
  assert.equal(await reader.locator("header").getByText(/ai\/plan\//).count(), 0);
  const oldViewport = page.viewportSize();
  await page.setViewportSize({width: 2200, height: oldViewport.height});
  const geometry = () => reader.locator(".work-reading-flow").evaluate(node => {
    const flow = node.getBoundingClientRect();
    const scroll = node.parentElement.getBoundingClientRect();
    return {gap: flow.left - scroll.left, width: flow.width};
  });
  const centered = await geometry();
  assert.ok(centered.gap > 50);
  await width.click();
  assert.equal(await width.getAttribute("aria-pressed"), "true");
  const full = await geometry();
  assert.ok(full.width > centered.width && full.gap < centered.gap);
  await width.click();
  assert.equal(await width.getAttribute("aria-pressed"), "false");
  await page.setViewportSize({width: oldViewport.width, height: 390});
  const bodyViewport = reader.locator(".work-reader");
  const bodyThumb = reader.locator(".scroll-thumb");
  await bodyViewport.hover();
  await expectThumbOpacity(bodyThumb, "1");
  await dragScrollThumb(page, bodyThumb);
  assert.ok(await bodyViewport.evaluate(node => node.scrollTop) > 0);
  await page.mouse.move(0, 0);
  await expectThumbOpacity(bodyThumb, "0");
  assert.equal(await page.locator("#work-relations-scroll > .scroll-thumb").count(), 1);
  await page.setViewportSize(oldViewport);
  await headingJump.click();
  assert.equal(await reader.getByRole("heading", {name: "验收标题", exact: true}).evaluate(node => node === document.activeElement), true);
  await relatedTask.click();
  await page.getByRole("tab", {name: "Work Sample · task-0002", exact: true, selected: true}).waitFor();
  await tab.click();
  await reader.getByRole("table").waitFor();
  await capsule.click();
  const noteTab = page.getByRole("tab", {name: "Work Sample · reading-note.md", exact: true});
  await noteTab.and(page.getByRole("tab", {selected: true})).waitFor();
  await reader.getByRole("heading", {name: "已定位参考笔记", exact: true}).waitFor();
  await reader.getByRole("cell", {name: "未索引笔记", exact: true}).waitFor();
  await reader.getByText("ai/guide/reading-note.md", {exact: true}).waitFor();
  assert.equal(await page.locator("#work-relations-scroll").isVisible(), false);
  assert.equal(await locate.isDisabled(), true);
  assert.equal(await width.isEnabled(), true);
  assert.equal(await alpha.getAttribute("aria-expanded"), "true");
  const noteLinks = [
    ["下一份笔记", "note", "Markdown 文档"], ["关联任务", "task", "Task"],
    ["关联任务组", "initiative", "Initiative"], ["脚本文件", "file", "文件"],
  ];
  const styles = await Promise.all(noteLinks.map(async ([name, kind, description]) => {
    const link = reader.getByRole("button", {name, exact: true});
    await link.waitFor();
    assert.equal(await link.getAttribute("data-wiki-kind"), kind);
    assert.equal(await link.getAttribute("aria-description"), description);
    const icon = link.locator(":scope > svg:first-child");
    assert.equal(await icon.getAttribute("aria-hidden"), "true");
    return link.evaluate(node => {
      const style = getComputedStyle(node);
      const iconStyle = getComputedStyle(node.querySelector("svg"));
      const scale = value => Math.round(100 * parseFloat(value) / parseFloat(style.fontSize));
      return [style.backgroundColor, style.borderRadius, style.textDecorationLine,
        node.querySelector("svg path").getAttribute("d"), style.borderWidth, style.padding,
        scale(style.lineHeight), scale(iconStyle.height), scale(iconStyle.verticalAlign)];
    });
  }));
  assert.equal(new Set(styles.map(([color]) => color)).size, 4);
  assert.equal(new Set(styles.map(([, , , icon]) => icon)).size, 4);
  assert.ok(styles.every(([, radius, decoration, , border, padding, line, iconSize, iconAlignment]) =>
    radius === "4px" && decoration === "none" && border === "0px" && padding === "0px 5px" &&
    line === 150 && iconSize === 90 && iconAlignment === -12));
  await reader.getByRole("button", {name: "关联任务组", exact: true}).click();
  await page.getByRole("tab", {name: "Work Sample · alpha", exact: true, selected: true}).waitFor();
  await noteTab.click();
  await reader.getByRole("button", {name: "脚本文件", exact: true}).click();
  await page.locator("#source-inspector").getByText(/测试其他类型文件/).waitFor();
  await noteTab.click();
  await reader.getByRole("button", {name: "关联任务", exact: true}).click();
  await page.getByRole("tab", {name: "Work Sample · task-0002", exact: true, selected: true}).waitFor();
  await noteTab.click();
  await reader.getByRole("button", {name: "下一份笔记", exact: true}).click();
  await page.getByRole("tab", {name: "Work Sample · follow-up.MD", exact: true, selected: true}).waitFor();
  const destination = reader.getByRole("heading", {name: "相关阅读", exact: true});
  await destination.waitFor();
  assert.equal(await destination.evaluate(node => node === document.activeElement), true);
  await reader.getByText("第二页末尾。", {exact: true}).waitFor();
  assert.equal(await reader.getByRole("button", {name: "继续读取", exact: true}).isVisible(), false);

  let allowMarkdownCheck;
  const markdownCheck = new Promise(resolve => { allowMarkdownCheck = resolve; });
  const isCachedCheck = body => body?.path === "ai/guide/reading-note.md" && Boolean(body.version);
  const pauseMarkdownCheck = async route => {
    const body = route.request().postDataJSON();
    if (isCachedCheck(body)) await markdownCheck;
    await route.continue();
  };
  await page.route("**/api/markdown", pauseMarkdownCheck);
  const checked = page.waitForResponse(response => response.url().endsWith("/api/markdown") &&
    isCachedCheck(response.request().postDataJSON()));
  try {
    await noteTab.click();
    await reader.getByRole("heading", {name: "已定位参考笔记", exact: true}).waitFor();
  } finally {
    allowMarkdownCheck();
    await checked;
    await page.unroute("**/api/markdown", pauseMarkdownCheck);
  }
  const notePath = path.join(fixture, "ai/guide/reading-note.md");
  const originalNote = await readFile(notePath);
  const noteId = await noteTab.getAttribute("id");
  try {
    await writeFile(notePath, "# 磁盘更新后的笔记\n");
    await reader.getByRole("heading", {name: "磁盘更新后的笔记", exact: true}).waitFor();
    await rename(notePath, notePath + ".moved");
    try {
      await reader.getByText(/路径不存在/).waitFor();
      assert.equal(await noteTab.getAttribute("id"), noteId);
    } finally {
      await rename(notePath + ".moved", notePath);
    }
  } finally {
    await writeFile(notePath, originalNote);
  }
  await tab.click();
  await reader.getByRole("table").waitFor();
  const firstTabId = await tab.getAttribute("id");
  await beta.click();
  await tasks.nth(1).click();
  assert.equal(await tab.count(), 1);
  assert.equal(await tasks.nth(1).getAttribute("aria-current"), "true");
  await page.locator("#nav-directory").click();
  await locate.click();
  await tasks.nth(1).waitFor();
  assert.equal(await alpha.getAttribute("aria-expanded"), "true");
  assert.equal(await beta.getAttribute("aria-expanded"), "true");
  await tree.getByRole("button", {name: "公开 Focus", exact: true}).click();
  await reader.getByText("未选择", {exact: true}).waitFor();
  assert.equal(await locate.isDisabled(), true);
  assert.equal(await width.isEnabled(), true);

  const oldPath = path.join(fixture, "ai/plan/task-0010-work.md");
  const newPath = path.join(fixture, "ai/plan/task-0010-moved.md");
  await rename(oldPath, newPath);
  await writeFile(newPath, "# 更新后的正文\n状态：已完成\n");
  await writeFile(path.join(fixture, "ai/initiatives/focus.json"), '{"initiative":"beta","task":"task-0010"}');
  await relations.getByRole("button", {name: "beta", exact: true}).waitFor();
  await tab.click();
  await reader.getByText(/已完成 · task-0010 · ai\/plan\/task-0010-moved.md/).waitFor();
  assert.equal(await tab.getAttribute("id"), firstTabId);
  await locate.click();
  await tree.locator('[data-work-position="task:beta:task-0010"][aria-current="true"]').waitFor();
  assert.equal(await tasks.nth(1).getAttribute("aria-current"), "true");

  const item = name => tree.locator(`[data-file-path="${betaPath}/${name}"]`);
  await item("z-intro.md").waitFor();
  const rootNames = await item("z-intro.md").evaluate(node =>
    [...node.closest("ul").querySelectorAll(":scope > li > .tree-row > [data-file-path]")]
      .map(row => row.dataset.filePath.split("/").at(-1)));
  assert.deepEqual(rootNames, ["a2-folder", "a10-folder", "z-folder", "initiative.json", "part2.md", "part10.md", "README.md", "z-intro.md"]);
  await item("a2-folder").click();
  await item("a2-folder/nested").click();
  await item("a2-folder/nested/guide.md").click();
  await reader.getByRole("heading", {name: "Initiative 目录正文", exact: true}).waitFor();
  assert.equal(await item("a2-folder/nested/guide.md").getAttribute("aria-current"), "true");
  await writeFile(path.join(fixture, betaPath, "a2-folder", "new.txt"), "文件目录独立刷新");
  await item("a2-folder/new.txt").waitFor();
  await item("a2-folder/nested/guide.md").waitFor();
  assert.equal(await item("a2-folder/nested/guide.md").getAttribute("aria-current"), "true");
  await tab.click();
  await reader.getByText(/已完成 · task-0010/).waitFor();

  let release;
  const paused = new Promise(resolve => { release = resolve; });
  const delay = async route => {
    const request = route.request().postDataJSON();
    if (request.project_id !== "work-sample" || request.view !== "task") return route.continue();
    const response = await route.fetch();
    await paused;
    await route.fulfill({response}).catch(() => {});
  };
  await page.route("**/api/work-monitor", delay);
  const sent = page.waitForRequest(request => request.url().endsWith("/api/work-monitor") &&
    request.postDataJSON()?.id === "task-0010");
  await page.getByRole("button", {name: "重读项目", exact: true}).click();
  await sent;
  await project.selectOption("other");
  await tree.getByText("工作流未配置。").waitFor();
  release();
  await page.unroute("**/api/work-monitor", delay);
  assert.equal(await reader.isVisible(), false);
  await project.selectOption("work-sample");
  await tab.click();
  await reader.getByText(/已完成 · task-0010/).waitFor();
  // A displaced read can still be closing its file handle on Windows.
  for (let attempt = 0;; attempt++) {
    try {
      await unlink(newPath);
      break;
    } catch (error) {
      if (error.code !== "EBUSY" || attempt === 10) throw error;
      await pause(30);
    }
  }
  await page.getByRole("button", {name: "重读项目", exact: true}).click();
  await reader.getByText(/工作项已缺失/).waitFor();
  assert.equal(await tab.getAttribute("id"), firstTabId);
  await writeFile(newPath, "# 恢复\n状态：已完成\n");
  await writeFile(oldPath, "# 重复编号\n状态：待处理\n");
  await page.getByRole("button", {name: "重读项目", exact: true}).click();
  await reader.getByText(/Task 编号重复/).waitFor();
  assert.equal(await tab.getAttribute("id"), firstTabId);
  await page.reload();
  console.log("Verified mixed work directory, multi-group tab reuse, explicit locating, live refresh and stale-response isolation.");
}

async function expectThumbOpacity(thumb, opacity) {
  await thumb.page().waitForFunction(([element, value]) => getComputedStyle(element).opacity === value,
    [await thumb.elementHandle(), opacity]);
}

async function dragScrollThumb(page, thumb) {
  const box = await thumb.boundingBox();
  assert.ok(box);
  const x = box.x + box.width / 2;
  await page.mouse.move(x, box.y + 12);
  await page.mouse.down();
  await page.mouse.move(x, box.y + 65, {steps: 5});
  await page.mouse.up();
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
  const thumb = page.locator(".directory-scroll > .scroll-thumb");
  await branch.click();
  await branch.click();
  await tree.getByRole("button", {name: "Project Registry", exact: true}).waitFor();
  await tree.hover();
  await thumb.waitFor();
  await expectThumbOpacity(thumb, "1");
  await page.mouse.move(0, 0);
  assert.ok(await branch.evaluate(node => node === document.activeElement));
  await expectThumbOpacity(thumb, "0");
  await page.keyboard.press("Tab");
  assert.ok(await tree.evaluate(node => node.contains(document.activeElement)));
  await expectThumbOpacity(thumb, "1");
  await tree.hover();
  await dragScrollThumb(page, thumb);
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

async function verifyFileDirectory(page) {
  const project = page.locator("#project-select");
  const tools = page.locator(".workbench-rail");
  const tree = page.locator("#file-tree");
  const toast = page.locator("#workspace-toast");
  const tabs = page.getByRole("tablist", {name: "浏览实例"});
  await project.selectOption("demo");
  await tools.getByRole("button", {name: "浏览项目文件"}).click();
  await tree.getByRole("button", {name: "src", exact: true}).waitFor();
  assert.equal(await page.locator("#concept-search-form").isVisible(), false);
  const count = await tabs.getByRole("tab").count();
  const sourceFolder = tree.getByRole("button", {name: "展开或收起 src", exact: true});
  await tree.getByRole("button", {name: "查看文件夹 src", exact: true}).click();
  const reverse = page.locator("#instance-content");
  await reverse.getByRole("heading", {name: "文件夹反查"}).waitFor();
  await reverse.getByText(/文件覆盖/).waitFor();
  assert.equal(await reverse.getByRole("button", {name: "关键", exact: true}).getAttribute("aria-pressed"), "true");
  assert.equal(await page.locator("#node-inspector").isVisible(), false);
  assert.equal(await page.locator("#workbench-toolbar #work-locate").isDisabled(), true);
  assert.equal(await page.locator("#workbench-toolbar #work-width").isDisabled(), true);
  const coverage = await reverse.getByText(/文件覆盖/).innerText();
  const folderTab = tabs.getByRole("tab", {name: /DemoGame · src/});
  await reverse.getByRole("button", {name: "全开", exact: true}).click();
  await reverse.getByRole("checkbox", {name: "使用方", exact: true}).uncheck();
  await page.waitForFunction(() => !document.querySelector(".reverse-status[role=status]").textContent.includes("正在"));
  assert.equal(await reverse.getByText(/文件覆盖/).innerText(), coverage);
  assert.equal(await sourceFolder.getAttribute("aria-expanded"), "false");

  await tree.getByRole("button", {name: "src", exact: true}).click();
  const contracts = tree.getByRole("button", {name: "展开或收起 contracts", exact: true});
  await page.route("**/api/directory", route =>
    route.request().postDataJSON().path === "src/contracts"
      ? route.fulfill({json: {ok: false, error: "path_unreadable", message: "目录读取测试失败。"}})
      : route.continue());
  await contracts.click();
  await page.getByText("目录读取测试失败。", {exact: true}).waitFor();
  assert.equal(await toast.getAttribute("data-tone"), "error");
  await page.unroute("**/api/directory");
  await tree.getByRole("button", {name: "重试读取目录"}).click();
  const world = tree.getByRole("button", {name: "world.ts", exact: true});
  await world.click();
  assert.equal(await world.getAttribute("title"), "src/contracts/world.ts");
  await reverse.getByRole("heading", {name: "文件反查", exact: true}).waitFor();
  await reverse.getByText("已显示 2/2 条映射", {exact: true}).waitFor();
  assert.equal(await reverse.locator('.graph-element-card[data-kind="File"]').count(), 1);
  assert.equal(await reverse.locator(".mapping-edge").count(), 2);
  assert.equal(await tabs.getByRole("tab").count(), count + 2);
  assert.equal(await reverse.getByRole("button", {name: "全开", exact: true}).getAttribute("aria-pressed"), "true");
  await reverse.getByRole("button", {name: "定位文件", exact: true}).click();
  assert.equal(await page.locator("#source-inspector").isVisible(), false);
  if (process.env.CODEGRAPH_FILE_SCREENSHOT) await page.screenshot({path: process.env.CODEGRAPH_FILE_SCREENSHOT});
  await folderTab.click();
  await reverse.getByRole("heading", {name: "文件夹反查", exact: true}).waitFor();
  await reverse.getByText(/文件覆盖/).waitFor();
  assert.equal(await reverse.getByRole("checkbox", {name: "使用方", exact: true}).isChecked(), false);
  await sourceFolder.click();
  assert.equal(await world.isVisible(), false);
  await sourceFolder.click();
  await world.waitFor();
  await tools.getByRole("button", {name: "查看概念目录"}).click();
  await page.locator("#concept-tree").getByRole("button", {name: "Authoring", exact: true}).waitFor();
  assert.equal(await reverse.isVisible(), false);
  await tools.getByRole("button", {name: "浏览项目文件"}).click();
  await world.waitFor();

  const [first, second, outside] = await page.evaluate(async () => {
    const headers = {"Content-Type": "application/json",
      "X-Local-UI-Token": document.querySelector('meta[name="local-ui-token"]').content};
    const list = args => fetch("/api/directory", {method: "POST", headers,
      body: JSON.stringify({project_id: "demo", ...args})}).then(response => response.json());
    const first = await list({limit: 1});
    return [first, await list({limit: 1, offset: first.next_offset}), await list({path: "../"})];
  });
  assert.ok(first.ok && first.entries.length === 1 && first.next_offset === 1);
  assert.ok(second.ok && second.entries.length === 1 && second.entries[0].path !== first.entries[0].path);
  assert.equal(outside.error, "path_outside");
  await page.getByRole("button", {name: "查看项目根文件", exact: true}).click();
  await reverse.getByRole("heading", {name: "文件夹反查", exact: true}).waitFor();
  await reverse.getByText(/文件覆盖/).waitFor();
  const readme = tree.getByRole("button", {name: "README.md", exact: true});
  await tree.getByRole("button", {name: "查看关联概念 README.md", exact: true}).click();
  const emptyFile = reverse.locator('.graph-element-card[data-kind="File"] .graph-card-choice');
  await emptyFile.press("Enter");
  await reverse.getByText("未找到与此文件关联的工程节点。", {exact: true}).waitFor();
  assert.equal(await tabs.getByRole("tab", {selected: true}).innerText().then(text => text.includes("README.md")), true);
  await readme.click();
  const reader = page.getByRole("region", {name: "Markdown 正文", exact: true});
  await reader.getByText("README.md", {exact: true}).waitFor();
  assert.equal(await reverse.isVisible(), false);
  assert.equal(await sourceFolder.getAttribute("aria-expanded"), "true");
  await project.selectOption("other");
  await tree.getByText("此目录为空。").waitFor();
  assert.equal(await world.count(), 0);
  await project.selectOption("demo");
  await world.waitFor();
  assert.equal(await sourceFolder.getAttribute("aria-expanded"), "true");
  console.log("Verified local file explorer, folder actions, retry and toast, path boundaries, and pagination.");
}

async function verifyConceptFiles(page) {
  const projects = page.locator("#project-select");
  const tree = page.locator("#concept-tree");
  const expand = name => tree.getByRole("button", {name: "展开或收起 " + name, exact: true}).click();
  const leaf = tree.getByRole("button", {name: "展开或收起 Definition Editing", exact: true});
  const branch = leaf.locator("xpath=../..");
  const file = path => branch.locator('.tree-row[data-type="File"][data-path="' + path + '"]');
  const route = async request => {
    const args = request.request().postDataJSON();
    if (args?.name === "Definition Editing" && args.view === "files") {
      return request.continue({postData: {...args, limit: 1}});
    }
    return request.continue();
  };
  await page.route("**/api/inspect", route);
  try {
    await projects.selectOption("demo");
    await expand("Authoring");
    await expand("Working Copy");
    await expand("Definition Editing");
    await file("src/authoring/edit.ts").waitFor();
    const more = branch.getByRole("button", {name: "更多源码", exact: true});
    assert.equal(await file("src/authoring/working-copy.ts").count(), 0);
    await more.click();
    await file("src/authoring/working-copy.ts").waitFor();
    await expand("PackWorkingCopy");
    const copies = tree.locator('.tree-row[data-type="File"][data-path="src/authoring/working-copy.ts"]');
    await copies.nth(1).waitFor();
    assert.equal(await copies.count(), 2);
    const right = page.locator("#node-inspector");
    const source = page.locator("#source-inspector");
    const layout = page.locator("#layout-select");
    const inspector = page.locator("#concept-inspector");
    const graph = page.locator("#graph-nodes");
    await layout.selectOption("browse");
    const concept = branch.getByRole("button", {name: "Definition Editing", exact: true});
    await concept.click();
    await concept.and(tree.locator('[aria-current="true"]')).waitFor();
    assert.equal(await right.isVisible(), false);
    assert.ok(await concept.evaluate(node => node === document.activeElement));
    await branch.getByRole("button", {name: "展开并定位 Definition Editing", exact: true}).click();
    await graph.locator('.graph-card-focus[data-name="Definition Editing"]').waitFor();
    const title = inspector.getByRole("heading", {name: "Definition Editing", exact: true});
    await title.waitFor();
    assert.ok(await title.evaluate(node => node === document.activeElement));

    const open = file("src/authoring/working-copy.ts").getByRole("button", {name: "working-copy.ts", exact: true});
    await open.click();
    assert.equal(await open.getAttribute("aria-current"), "true");
    assert.equal(await source.isVisible(), false);
    assert.equal(await graph.locator('.graph-card-focus[data-path="src/authoring/working-copy.ts"]').count(), 0);
    await open.click();
    await page.locator("#source-lines .source-line").first().waitFor();
    assert.equal(await page.locator('#source-form input[name="path"]').inputValue(), "src/authoring/working-copy.ts");
    await graph.locator('.graph-card-focus[data-path="src/authoring/working-copy.ts"]').waitFor();
    const mappings = source.locator("#source-mapping-items");
    const currentMapping = name => mappings.getByRole("button", {name: new RegExp("^" + name)})
      .and(mappings.locator('[aria-current="true"]'));
    await currentMapping("Definition Editing").waitFor();
    await page.locator("#source-close").click();
    assert.ok(await open.evaluate(node => node === document.activeElement));
    await copies.nth(1).getByRole("button", {name: "working-copy.ts", exact: true}).dblclick();
    await currentMapping("PackWorkingCopy").waitFor();
    await page.locator("#source-close").click();
    await expand("Definition Editing");
    assert.equal(await file("src/authoring/edit.ts").isVisible(), false);
    await expand("Definition Editing");
    await projects.selectOption("other");
    await projects.selectOption("demo");
    await file("src/authoring/working-copy.ts").waitFor();
    await copies.nth(1).waitFor();
    assert.equal(await copies.count(), 2);
  } finally {
    await page.unroute("**/api/inspect", route);
  }
  console.log("Verified concept directory selection, explicit three-pane locating, exact shared-file mapping, and retained file pagination.");
}

async function openConceptBranch(tree, name) {
  const toggle = tree.getByRole("button", {name: "展开或收起 " + name, exact: true});
  if (await toggle.getAttribute("aria-expanded") === "false") await toggle.click();
}

async function verifyDirectoryLocation(page) {
  const projects = page.locator("#project-select");
  const tree = page.locator("#concept-tree");
  const inspector = page.locator("#concept-inspector");
  const toggle = name => tree.getByRole("button", {name: "展开或收起 " + name, exact: true});
  const file = name => tree.locator('.tree-row[data-type="File"][data-path="src/authoring/' + name + '"]');
  const locate = name => inspector.getByRole("button", {name: "在概念目录定位 src/authoring/" + name, exact: true});
  const size = page.viewportSize();
  await page.setViewportSize({width: size.width, height: 430});
  await projects.selectOption("other");
  await projects.selectOption("demo");
  await page.locator("#nav-directory").click();
  for (const name of ["Content", "Game Runtime"]) {
    if (await toggle(name).getAttribute("aria-expanded") === "false") await toggle(name).click();
  }
  const checkPeers = async () => {
    for (const name of ["Content", "Game Runtime"]) {
      assert.equal(await toggle(name).getAttribute("aria-expanded"), "true");
    }
  };
  if (await toggle("Authoring").getAttribute("aria-expanded") === "true") await toggle("Authoring").click();
  const parent = page.locator("#navigator-grip");
  await parent.press("Home");
  const filesPage = route => {
    const args = route.request().postDataJSON();
    return args?.name === "Definition Editing" && args.view === "files"
      ? route.continue({postData: {...args, limit: 1}}) : route.continue();
  };
  await page.route("**/api/inspect", filesPage);
  await page.locator("#concept-search").fill("Definition Editing");
  await page.locator("#concept-search-form").getByRole("button", {name: "搜索", exact: true}).click();
  await page.locator("#search-items").getByRole("button", {name: /Definition Editing/}).click();
  await locate("working-copy.ts").click();
  await file("working-copy.ts").and(tree.locator(".tree-row.selected")).first().waitFor();
  await page.locator('#graph-nodes .graph-card-focus[data-path="src/authoring/working-copy.ts"]').waitFor();
  assert.equal(await page.locator('#graph-nodes .graph-element-card[data-path="src/authoring/edit.ts"]').count(), 1);
  await checkPeers();
  assert.ok(await locate("working-copy.ts").evaluate(node => node === document.activeElement));
  const centered = await file("working-copy.ts").and(tree.locator(".tree-row.selected")).evaluate(node => {
    const bounds = node.getBoundingClientRect();
    const tree = node.closest("#concept-tree");
    const height = tree.clientHeight;
    const center = (bounds.top + bounds.bottom) / 2 - tree.getBoundingClientRect().top;
    return center >= 0 && center <= height && (center >= 0.3 * height && center <= 0.7 * height ||
      tree.scrollTop < 1 || tree.scrollHeight - height - tree.scrollTop < 1);
  });
  assert.ok(centered);

  let release, held, sent;
  const paused = new Promise(resolve => { release = resolve; });
  const firstRequest = new Promise(resolve => { held = resolve; });
  const firstDelivered = new Promise(resolve => { sent = resolve; });
  let first = true;
  const delay = async route => {
    if (!first) return route.continue();
    first = false;
    held();
    const response = await route.fetch();
    await paused;
    await route.fulfill({response});
    sent();
  };
  await page.route("**/api/hierarchy-paths", delay);
  try {
    await locate("working-copy.ts").click();
    await firstRequest;
    await locate("edit.ts").click();
    await file("edit.ts").and(tree.locator(".tree-row.selected")).waitFor();
    await page.locator('#graph-nodes .graph-card-focus[data-path="src/authoring/edit.ts"]').waitFor();
  } finally {
    release();
  }
  await firstDelivered;
  await page.unroute("**/api/hierarchy-paths", delay);
  assert.ok(await file("edit.ts").and(tree.locator(".tree-row.selected")).isVisible());
  assert.ok(await page.locator('#graph-nodes .graph-card-focus[data-path="src/authoring/edit.ts"]').isVisible());
  await page.route("**/api/hierarchy-paths", route => route.fulfill({json: {
    ok: false, error: "name_not_found", message: "定位目标已删除。",
  }}));
  await locate("working-copy.ts").click();
  await page.getByText("定位目标已删除。", {exact: true}).waitFor();
  assert.ok(await file("edit.ts").and(tree.locator(".tree-row.selected")).isVisible());
  await page.unroute("**/api/hierarchy-paths");

  const previousTab = await page.getByRole("tab", {selected: true}).getAttribute("id");
  await page.locator("#instance-new").click();
  await page.locator("#workspace[aria-busy='false']").waitFor();
  await checkPeers();
  assert.ok(await file("edit.ts").and(tree.locator(".tree-row.selected")).isVisible());
  await page.locator("#" + previousTab).click();
  await page.locator("#workspace[aria-busy='false']").waitFor();
  await checkPeers();

  await projects.selectOption("other");
  await projects.selectOption("demo");
  await file("edit.ts").and(tree.locator(".tree-row.selected")).waitFor();
  await checkPeers();
  await page.reload();
  await projects.selectOption("demo");
  await file("edit.ts").and(tree.locator(".tree-row.selected")).waitFor();
  await checkPeers();
  await page.setViewportSize(size);
  await page.unroute("**/api/inspect", filesPage);
  console.log("Verified additive left-tree locating, centering, focus, stale intents, missing targets and project/session restoration.");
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
  const startup = tabs.getByRole("tab", {name: "AronaClicker", exact: true});
  if (await startup.count()) await startup.press("Delete");
  await openConceptBranch(tree, "Authoring");
  await openConceptBranch(tree, "Working Copy");
  await click(tree, "Definition Editing");
  await view.getByRole("heading", {name: "Definition Editing", exact: true}).waitFor();
  await click(page, "关系调查");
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
  await page.locator("#nav-directory").click();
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
  const choice = name => box(name).locator(".graph-card-choice");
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

  const storeFiles = stage.locator('.structure-card[data-path="src/project_preview/codegraph/store.py"]');
  const shared = storeFiles.first();
  await shared.waitFor();
  const firstPlacement = await shared.getAttribute("data-position");
  assert.equal(await shared.getAttribute("data-kind"), "File");
  await choice("SQLite Store").click();
  await box(longName).waitFor({state: "detached"});
  await shared.waitFor();
  assert.equal(await storeFiles.count(), 1);
  assert.notEqual(await shared.getAttribute("data-position"), firstPlacement);
  await shared.locator(".graph-card-choice").click();
  await page.locator("#source-inspector").waitFor();
  assert.equal(await page.locator('#source-form input[name="path"]').inputValue(), "src/project_preview/codegraph/store.py");
  const source = page.locator("#source-inspector");
  await source.getByRole("button", {name: "返回检查器", exact: true}).click();
  assert.equal(await shared.locator(".graph-card-choice").evaluate(node => node === document.activeElement), true);
  await choice("Project Registry").click();
  await box(longName).waitFor();
  assert.equal(await box(longName).getAttribute("data-density"), "full");
  assert.deepEqual(await stage.locator("#graph-nodes").evaluate(node =>
    [node.dataset.graphProject, node.dataset.graphRevision]), ["galhcg", "2"]);
  assert.deepEqual(await page.evaluate(async () => {
    const {createGraphCard} = await import("/assets/graph-renderer.js");
    const view = createGraphCard();
    const existing = document.querySelector("#graph-nodes");
    existing.append(view.card);
    const item = {
      key: "test-placement", resource: {kind: "Concept", name: "Test"},
      content: {title: "Test", type: "Concept", summary: "One long line", detail: "Match"},
      state: {selected: true, matched: true, focused: true}, actions: {open() {}},
      presentation: {density: "compact"},
    };
    const primary = view.card.querySelector(".graph-card-choice");
    const text = view.card.querySelector(".graph-card-sub");
    try {
      view.update(item);
      const collapsed = getComputedStyle(text).display === "none";
      view.update({...item, presentation: {density: "summary", maxWidth: 210, summaryLines: 1}});
      return [collapsed, getComputedStyle(text).webkitLineClamp, getComputedStyle(view.card).maxWidth,
        primary === view.card.querySelector(".graph-card-choice"), primary.getAttribute("aria-current"),
        view.card.classList.contains("graph-card-match"), view.card.classList.contains("graph-card-focus")];
    } finally {
      view.card.remove();
    }
  }), [true, "1", "210px", true, "true", true, true]);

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
  await page.getByRole("button", {name: "关系调查", exact: true}).click();
  const investigation = stage.getByRole("button", {name: /Project Registry.*调查中心/});
  await investigation.waitFor();
  assert.notDeepEqual(await position(), view);
  assert.ok(await investigation.evaluate(node => {
    const card = node.getBoundingClientRect();
    const stage = node.closest("#graph-stage").getBoundingClientRect();
    return card.left < stage.right && card.right > stage.left && card.top < stage.bottom && card.bottom > stage.top;
  }));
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
  await (await response).finished();
  assert.equal(await box("Concept Cards").count(), 0);
  assert.equal(await choice("Discovery and Source").getAttribute("aria-expanded"), "false");
  assert.equal(await choice(second).getAttribute("aria-expanded"), "true");
  await choice("Discovery and Source").click();
  await box("Concept Cards").waitFor();
  assert.equal(await box("Graph Health").count(), 0);
  await go("other");
  await box("Other").getByText("暂无模块").waitFor();
  assert.equal(await stage.locator(".structure-card").count(), 1);
  await page.unroute("**/api/inspect");
  console.log("Verified ordered full structure, one expanded branch per level, late branch loading, and revision recovery.");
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
  await page.locator("#nav-directory").click();
  await openConceptBranch(tree, "Authoring");
  await openConceptBranch(tree, "Working Copy");
  await click(tree, "Definition Editing");
  await view.getByRole("heading", {name: "Definition Editing", exact: true}).waitFor();
  await click(page, "关系调查");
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
  const movedBranch = tree.getByRole("button", {name: "展开或收起 Definition Authoring", exact: true});
  const movedFiles = movedBranch.locator("xpath=../..");
  const contentToggle = tree.getByRole("button", {name: "展开或收起 Content", exact: true});
  if (await contentToggle.getAttribute("aria-expanded") === "false") await contentToggle.click();
  if (await movedBranch.getAttribute("aria-expanded") === "false") await movedBranch.click();
  await movedFiles.getByRole("button", {name: "edit.ts", exact: true}).waitFor();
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
  const readmeMapping = view.getByRole("button", {name: /^README\.md/});
  await readmeMapping.waitFor();
  await movedFiles.getByRole("button", {name: "README.md", exact: true}).waitFor();
  const mappingActions = readmeMapping.locator("xpath=following-sibling::*[1]");
  await click(mappingActions, "编辑映射");
  assert.equal(await dialog.getByLabel("源码路径").inputValue(), "README.md");
  await click(dialog, "取消");
  assert.equal(await mappingActions.getByRole("button", {name: "编辑映射", exact: true})
    .evaluate(node => node === document.activeElement), true);

  await mappingActions.getByRole("button", {name: "解绑源码", exact: true}).click();
  await click(dialog, "提交");
  await readmeMapping.waitFor({state: "detached"});
  await movedFiles.getByRole("button", {name: "README.md", exact: true}).waitFor({state: "detached"});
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
    assert.equal(await view.getByRole("button", {name: /^src\/contracts\/world\.ts/}).isVisible(), true);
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

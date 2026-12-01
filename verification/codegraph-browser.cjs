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
  if (process.env.CODEGRAPH_BROWSER_DB) await verifyStructure(page);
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
  await click(page, "打开源码");
  await page.locator('#source-form input[name="path"]').fill("src/ui/large-controller.ts");
  await page.locator('#source-form input[name="symbol"]').fill("openPaymentEditor");
  await click(page.locator("#source-form"), "读取");
  await page.getByText("定位到第 3500 行", {exact: true}).waitFor();
  await page.locator("#source-lines .source-line").first().waitFor();
  if (process.env.CODEGRAPH_SCREENSHOT) await page.screenshot({path: process.env.CODEGRAPH_SCREENSHOT});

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
    await verifyEdits(page);
    if (process.env.CODEGRAPH_BROWSER_ROOT) await verifyHealth(page);
  }
  assert.deepEqual(errors, []);
}

async function verifyStructure(page) {
  const stage = page.locator("#graph-stage");
  const box = name => stage.locator(`.structure-card[data-name=${JSON.stringify(name)}]`);
  const toggle = name => box(name).locator(".structure-toggle");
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
  await toggle("GALHCG").click();
  assert.equal(await stage.locator(".structure-card").count(), 1);
  await toggle("GALHCG").press("Enter");
  await box("Sample 09").waitFor();
  const collapsed = await geometry(second);
  await toggle(first).click();
  await box("Project Registry").waitFor();
  await toggle(second).click();
  await box("Graph Health").waitFor();
  const firstOrder = await Promise.all([geometry(first), geometry(second)]);
  assert.equal(firstOrder[0].x, firstOrder[1].x);
  assert.ok(firstOrder[1].y > collapsed.y);
  await toggle(first).click();
  await box("Graph Health").waitFor();
  await toggle(second).click();
  await toggle(second).click();
  await box("Graph Health").waitFor();
  await toggle(first).click();
  await box("Project Registry").waitFor();
  assert.deepEqual(await Promise.all([geometry(first), geometry(second)]), firstOrder);
  if (process.env.CODEGRAPH_STRUCTURE_SCREENSHOT) {
    await stage.evaluate(node => node.scrollTo(0, 0));
    await page.screenshot({path: process.env.CODEGRAPH_STRUCTURE_SCREENSHOT});
  }

  await box("Project Registry").locator(".structure-choice").click();
  await box(longName).waitFor();
  await toggle("SQLite Store").click();
  const shared = stage.locator('.structure-card[data-path="src/project_preview/codegraph/store.py"]');
  await shared.nth(1).waitFor();
  assert.equal(await shared.count(), 2);
  await shared.first().locator(".structure-choice").click();
  await page.locator("#source-inspector").waitFor();
  assert.equal(await page.locator('#source-form input[name="path"]').inputValue(), "src/project_preview/codegraph/store.py");
  const long = await geometry(longName);
  assert.ok(long.width <= 280 && long.height > (await geometry("Project Registry")).height);
  assert.equal(await box(longName).locator(".graph-card-sub").evaluate(node => node.scrollHeight <= node.clientHeight + 1), true);
  const registry = await geometry("Project Registry");
  assert.ok(long.x >= registry.x + registry.width && long.y >= registry.y + registry.height);
  assert.ok((await geometry(second)).y > long.y + long.height);
  await stage.evaluate(node => node.scrollTo(160, 240));
  const view = await stage.evaluate(node => [node.scrollLeft, node.scrollTop]);
  assert.ok(view[0] > 0 && view[1] > 0);
  await page.getByRole("button", {name: "聚焦所选节点", exact: true}).click();
  await page.getByRole("button", {name: "返回项目结构", exact: true}).click();
  await box(longName).waitFor();
  assert.deepEqual(await stage.evaluate(node => [node.scrollLeft, node.scrollTop]), view);

  await page.route("**/api/inspect", async route => {
    const {name, view} = route.request().postDataJSON();
    if (name === "MCP and Browser Consumers" && view === "children") {
      return route.fulfill({json: {ok: false, error: "busy", message: "分支测试错误"}});
    }
    return route.continue();
  });
  await toggle("MCP and Browser Consumers").click();
  const branch = box("MCP and Browser Consumers");
  await branch.getByText("分支测试错误").waitFor();
  await page.unroute("**/api/inspect");
  await branch.getByRole("button", {name: "重试"}).click();
  await box("Shared Requests").waitFor();
  await branch.getByRole("button", {name: "更多子项", exact: true}).click();
  await box("Z Sample 17").waitFor();
  await box("Project Registry").waitFor();

  const change = await mcp("graph_edit", {project_id: "galhcg", revision: 2, changes: [
    {op: "update", name: longName, summary: "内容缩短"},
  ]});
  assert.equal(change.committed, true);
  await toggle("Review Capture").click();
  const stale = box("Review Capture");
  await stale.getByRole("button", {name: "重试"}).waitFor();
  await stale.getByRole("button", {name: "重试"}).click();
  await box(longName).getByText("内容缩短", {exact: true}).waitFor();
  assert.ok((await geometry(longName)).height < long.height);
  await stage.locator('.structure-card[data-path="src/project_preview/codegraph/review.py"]').waitFor();

  let release, started;
  const hold = new Promise(resolve => { release = resolve; });
  const pending = new Promise(resolve => { started = resolve; });
  await page.route("**/api/inspect", async route => {
    if (route.request().postDataJSON().name === "Discovery and Source") {
      started();
      await hold;
    }
    return route.continue().catch(() => {});
  });
  await toggle("Discovery and Source").click();
  await pending;
  await go("other");
  await box("Other").getByText("暂无模块").waitFor();
  release();
  await page.waitForResponse(response => response.url().endsWith("/api/inspect"), {timeout: 2000}).catch(() => {});
  assert.equal(await stage.locator(".structure-card").count(), 1);
  await page.unroute("**/api/inspect");
  console.log("Verified fishbone structure, measured cards, independent branches, and revision recovery.");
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
  await view.getByRole("button", {name: /README.md/}).locator("xpath=following-sibling::*[1]")
    .getByRole("button", {name: "解绑源码", exact: true}).click();
  await click(dialog, "提交");
  await view.getByRole("button", {name: /README.md/}).waitFor({state: "detached"});
  await click(view, "添加关系");
  await dialog.getByLabel("终点正式名").fill("Game Save");
  await click(dialog, "提交");
  await view.getByRole("button", {name: /依赖 · Game Save/}).waitFor();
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
  await click(tree, "展开或收起 Content");
  await click(tree, "PaymentOptionDef");
  await view.getByText(/已复核于 .*本次未检查文件/).waitFor();

  async function byPath() {
    await click(page, "图健康");
    await dialog.locator("summary", {hasText: "详细检查"}).click();
    await dialog.getByLabel("健康检查路径").fill(world);
    await click(dialog, "按路径检查");
    await dialog.getByText("图修订 " + current.revision, {exact: true}).waitFor();
  }

  try {
    await writeFile(file, Buffer.concat([original, Buffer.from("\n// Browser changed this file.\n")]));
    await byPath();
    await dialog.getByText(/PaymentOptionDef · 内容已变化/).waitFor();
    await dialog.getByText(/Spot Purchase · 内容已变化/).waitFor();
    assert.equal((await mcp("graph_project", {})).revision, current.revision);
    await click(dialog, "关闭");
    await click(view, "显式复核");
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

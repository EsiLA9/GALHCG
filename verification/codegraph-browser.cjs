const assert = require("node:assert/strict");
const {chromium} = require(process.env.CODEGRAPH_PLAYWRIGHT || "playwright-core");

async function verify(page) {
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(process.argv[2]);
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
  assert.deepEqual(errors, []);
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

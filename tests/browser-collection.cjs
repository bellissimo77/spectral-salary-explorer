// Run against a local preview with Playwright and Chrome available.
// NODE_PATH=/path/to/node_modules node tests/browser-collection.cjs [http://127.0.0.1:8765]
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

async function main() {
  const origin = process.argv[2] || "http://127.0.0.1:8765";
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome" });
  try {
    const context = await browser.newContext();
    const state = await (await context.request.get(origin + "/api/state")).json();
    const run = { id: 101, state: "discovering", checked: 1, total: 2, found: 0, errors: 0, detail: "", originals: 0 };
    const jsonReply = (route, value) => route.fulfill({ json: value });
    await context.route("**/api/state?*", route => jsonReply(route, { ...state, collection: run }));
    await context.route("**/api/collection-status?*", route => jsonReply(route, run));
    // This is a read-only regression against the workspace, including on failure.
    await context.route("**/api/collect?*", route => route.abort());
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", err => errors.push(String(err)));
    await page.goto(origin + "/#page=update");
    const button = page.locator('[data-action="collect"]');
    await page.getByRole("button", { name: "Идёт сбор…" }).waitFor();
    assert(await button.isDisabled());
    await page.reload();
    await page.getByRole("button", { name: "Идёт сбор…" }).waitFor();
    assert(await button.isDisabled());
    const status = page.locator("[data-collection-progress]");
    assert.match(await status.innerText(), /1 из 2/);
    run.state = "checking";
    run.originals = 4;
    await status.filter({ hasText: "Проверяем первоисточники" }).waitFor();
    run.state = "completed";
    run.checked = 2;
    await status.filter({ hasText: "Новых объявлений за этот сбор нет" }).waitFor();
    assert(await button.isEnabled());
    run.state = "partial";
    run.errors = 1;
    await page.reload();
    await status.filter({ hasText: "Сбор завершён частично" }).waitFor();
    assert.match(await status.innerText(), /ошибками — 1/);
    assert(await button.isEnabled());
    assert.deepEqual(errors, []);
    console.log("OK: active collection, reload, phase changes, empty success and partial failure");
  } finally {
    await browser.close();
  }
}
main().catch(err => { console.error(err); process.exitCode = 1; });

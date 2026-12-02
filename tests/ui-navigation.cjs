/* Run against the supplied service: node tests/ui-navigation.cjs [http://127.0.0.1:8765].
   Requires Playwright and Google Chrome (SPECTRAL_BROWSER_CHANNEL can select another Chromium channel). */
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const origin = new URL(process.argv[2] || "http://127.0.0.1:8765").origin;
const params = page => new URLSearchParams(new URL(page.url()).hash.slice(1));
const rowIds = page => page.locator("tr[data-id]").evaluateAll(rows => rows.map(row => row.dataset.id));

async function open(page, hash) {
  await page.goto(origin + "/#" + hash);
  await page.locator("#main h1").waitFor();
}

async function checkSalaryAndFilters(page) {
  await open(page, "page=overview&snapshot=4");
  const uk = page.locator('.hr-market-row[data-market="UK"] .market-value');
  await page.getByRole("combobox",{name:"Валюта",exact:true}).selectOption("GBP");
  await uk.filter({hasText:/155\s000\s–\s215\s000/}).click();
  await page.locator("tr[data-id]").first().waitFor();
  assert.deepEqual((await rowIds(page)).sort(), [
    "uk-huxley-exchange", "uk-miller-market-data", "uk-oliver-hedge", "westren-senior-cpp-developer"
  ]);
  const search = page.getByRole("searchbox");
  await search.fill("C++");
  const latinResults = await rowIds(page);
  await search.fill("С++");
  assert.deepEqual(await rowIds(page), latinResults);
  assert.equal(latinResults.length, 4);
  await page.getByRole("button", { name: /Ещё фильтры/ }).click();
  await page.locator("[data-filter=rel]").selectOption("direct");
  await page.locator("[data-filter=range]").selectOption("both");
  await page.locator("[data-filter=status]").selectOption("active");
  assert.deepEqual(await rowIds(page), latinResults);
  await page.locator("[data-filter=status]").selectOption("archived");
  await page.getByRole("heading", { name: "Вакансий по этим условиям нет" }).waitFor();
  await page.locator("[data-filter=status]").press("Escape");
  assert.equal(await page.locator("#extra-filters").isVisible(), false);
  await page.getByRole("button", { name: "Сбросить фильтры" }).click();
  assert.equal((await rowIds(page)).length, 71);
}

async function checkCardHistory(page) {
  const openingRow = page.locator("tr[data-id]").last();
  const id = await openingRow.getAttribute("data-id");
  const opener = openingRow.getByRole("link");
  await opener.scrollIntoViewIfNeeded();
  const y = await page.evaluate(() => scrollY);
  await opener.click();
  const drawer = page.getByRole("dialog");
  await drawer.waitFor();
  await drawer.locator(".card-evidence summary").click();
  await drawer.evaluate(el => el.scrollTo(0, el.scrollHeight));
  const close = drawer.getByRole("button", { name: "Закрыть карточку" });
  const point = await close.boundingBox();
  assert.ok(point.y >= 0 && point.y + point.height <= page.viewportSize().height, "Close remains visible after scrolling the card");
  await page.reload();
  await drawer.waitFor();
  await page.goBack();
  await drawer.waitFor({ state: "hidden" });
  await page.waitForFunction(job => document.activeElement?.closest("tr")?.dataset.id === job, id);
  assert.equal(await page.evaluate(() => scrollY), y);
  assert.equal(params(page).get("snapshot"), "4");

  await open(page, "page=jobs&job=uk-huxley-exchange");
  await drawer.waitFor();
  assert.equal(params(page).get("snapshot"), "4");
  await drawer.press("Escape");
  await drawer.waitFor({ state: "hidden" });
  assert.equal(params(page).get("snapshot"), "4");
  assert.equal(await page.evaluate(() => document.activeElement?.closest("tr")?.dataset.id), "uk-huxley-exchange");
}

async function checkArchiveNavigation(page) {
  await open(page, "page=overview&snapshot=4");
  await page.getByText("Что изменилось",{exact:true}).click();
  await page.getByRole("link",{name:/^Новые объявления/}).click();
  await page.locator("tr[data-id]").first().waitFor();
  const archived=await (await page.request.get(origin+"/api/report?id=4")).json();
  assert.deepEqual((await rowIds(page)).sort(),(archived.delta||archived.changes).new.slice().sort());
  await page.getByRole("navigation").getByRole("link",{name:"Обзор"}).click();
  await page.locator("#changes > summary").waitFor();
  let release, started;
  const paused = new Promise(resolve => { release = resolve; });
  const requested = new Promise(resolve => { started = resolve; });
  const pattern = "**/api/report?*";
  const delayArchive = async route => {
    if (new URL(route.request().url()).searchParams.get("id") === "3") {
      started();
      await paused;
    }
    await route.continue();
  };
  await page.route(pattern, delayArchive);
  await page.getByText("Что изменилось", { exact: true }).click();
  await page.getByRole("link", { name: "К отчёту № 3" }).click();
  try {
    await requested;
    assert.equal(params(page).get("snapshot"), "3");
    assert.equal(await page.locator("a[href*='/export/']").count(), 0, "Previous revision exports must disappear while loading");
  } finally { release(); }
  await page.locator("#topstatus").filter({ hasText: "Архив № 3" }).waitFor();
  await page.unroute(pattern, delayArchive);
  await page.getByRole("navigation").getByRole("link", { name: "Обновление" }).click();
  await page.locator("[data-action=collect]").waitFor();
  await page.getByRole("navigation").getByRole("link", { name: "Обзор" }).click();
  await page.locator("#topstatus").filter({ hasText: "Архив № 3" }).waitFor();
  assert.equal(params(page).get("snapshot"), "3");
  await page.locator(".download-menu summary").click();
  assert.equal(new URL(await page.getByRole("link", { name: "PDF", exact: true }).getAttribute("href"), origin).searchParams.get("id"), "3");
}

async function checkCollectionView(page) {
  await open(page, "page=overview&snapshot=collection");
  const view = params(page).get("view");
  assert.match(view || "", /^[a-f0-9]{64}$/, "Opening a preview pins its contents");
  await page.locator(".download-menu summary").click();
  for (const name of ["PDF", "Excel"]) {
    const link = page.getByRole("link", { name, exact: true });
    const target = new URL(await link.getAttribute("href"), origin);
    assert.equal(target.searchParams.get("view"), view);
    assert.equal(target.searchParams.get("id"), "collection");
  }
  await page.locator(".download-menu summary").press("Escape");
  await page.locator("#changes > summary").click();
  const pinned=await (await page.request.get(origin+"/api/report?id=collection&view="+view)).json();
  for(const [market,values] of Object.entries(pinned.markets)){
    if(!values.n)continue;
    const previous=pinned.collection_coverage?.markets[market]?.previous||[];
    const removed=previous.filter(item=>!values.ids.includes(item.id));
    const note=page.locator('.market-change[data-change-market="'+market+'"]');
    assert.equal(await note.count(),removed.length?1:0);
    for(const entry of removed){
      const links=await note.getByRole("link",{name:entry.company,exact:true}).evaluateAll(items=>items.map(a=>a.hash));
      const card=links.map(hash=>new URLSearchParams(hash.slice(1))).find(params=>params.get("job")===entry.id);
      assert.equal(card?.get("snapshot"),String(entry.snapshot??"collection"));
      assert.equal(card.get("view"),entry.snapshot?null:view);
      const current=pinned.rows.find(row=>row.id===entry.id);
      const directReason=["closed","unavailable","unconfirmed"].includes(entry.outcome);
      const expected=current?.market===market&&!directReason?current.effect:entry.reason;
      assert.ok(expected&&(await note.innerText()).includes(expected),"The changed market explains the exclusion on the overview");
    }
  }
  await page.locator(".market-link[data-market=UK]").click();
  await page.locator(".cardlink").first().click();
  const drawer = page.getByRole("dialog");
  await drawer.waitFor();
  assert.equal(params(page).get("view"), view);
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], { origin });
  await drawer.getByRole("button", { name: "Скопировать ссылку на карточку" }).click();
  await page.getByText("Ссылка скопирована", { exact: true }).waitFor();
  const copied = new URL(await page.evaluate(() => navigator.clipboard.readText()));
  const shared = new URLSearchParams(copied.hash.slice(1));
  assert.equal(shared.get("snapshot"), "collection");
  assert.equal(shared.get("view"), view);
  assert.equal(shared.get("job"), params(page).get("job"));
  const apiCalls = [];
  page.on("request", req => {
    const url = new URL(req.url());
    if (url.pathname === "/api/report") apiCalls.push(url);
  });
  await page.reload();
  await drawer.waitFor();
  assert.ok(apiCalls.some(url => url.searchParams.get("view") === view && url.searchParams.get("id") === "collection"));
  await drawer.press("Escape");
  await drawer.waitFor({ state: "hidden" });
  assert.equal(params(page).get("view"), view);
  await page.getByRole("navigation").getByRole("link", { name: "Обновление" }).click();
  await page.locator("[data-action=collect]").waitFor();
  const navHref = await page.getByRole("navigation").getByRole("link", { name: "Обзор" }).getAttribute("href");
  assert.equal(new URLSearchParams(navHref.slice(1)).get("view"), view);
  const freshLink = page.locator('a[href*="snapshot=collection"]').filter({hasText:"Открыть собранные вакансии"});
  const freshHref = await freshLink.getAttribute("href");
  assert.equal(new URLSearchParams(freshHref.slice(1)).has("view"), false);
}

(async () => {
  const browser = await chromium.launch({ channel: process.env.SPECTRAL_BROWSER_CHANNEL || "chrome" });
  try {
    for (const width of [1440, 390]) {
      const page = await browser.newPage({ viewport: { width, height: width === 390 ? 844 : 900 } });
      page.setDefaultTimeout(10000);
      const errors = [];
      page.on("pageerror", err => errors.push(err.message));
      await checkSalaryAndFilters(page);
      await checkCardHistory(page);
      await checkArchiveNavigation(page);
      await checkCollectionView(page);
      assert.deepEqual(errors, []);
      console.log(width + " px: salary, filters, drawer, history, archive exports and collection version passed");
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });

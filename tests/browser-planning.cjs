// Run against a completed collection in a test database: node tests/browser-planning.cjs URL
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const path = require("node:path");
const fs = require("node:fs/promises");

async function checkArchiveSwitch(page, origin, report, view, width) {
  const hash = "#page=overview&snapshot=collection&view=" + view;
  await page.goto(origin + "/?ccy=RUB&period=month&basis=net&archive=1" + hash);
  const toggle = page.getByRole("switch", {name:"Учитывать архивные вакансии"});
  const row = page.locator('.hr-market-row[data-market="RU"]');
  await toggle.waitFor();
  assert.ok(await toggle.isChecked());
  const original = await row.innerText();
  const plan = report.planning_ranges.RU;
  const sources = [...plan.low.sources, ...plan.high.sources];
  const active = [...new Set(sources.filter(s => s.status === "active").map(s => s.id))].sort();
  const archived = sources.find(s => s.status === "archived");
  assert.ok(archived && active.length, "exercise needs both open and archived Russian vacancies");
  const archiveIds = [...new Set(sources.filter(s => s.status === "archived").map(s => s.id))].sort();
  await row.locator(".archive-members").click();
  const archiveRows = page.locator(".jobs-table tr[data-id]");
  await archiveRows.first().waitFor();
  assert.deepEqual((await archiveRows.evaluateAll(rr => rr.map(r => r.dataset.id))).sort(), archiveIds);
  await page.goBack();
  await toggle.waitFor();
  const tables = page.locator(".comparison-table");
  const metadata = await page.locator(".offer-number").innerText();
  await toggle.press("Space");
  await page.waitForURL(url => url.searchParams.get("archive")==="0");
  assert.equal(await toggle.isChecked(), false);
  assert.equal(await toggle.evaluate(el => el === document.activeElement), true);
  assert.equal(new URLSearchParams(new URL(page.url()).hash.slice(1)).get("view"), view);
  assert.equal(await page.locator(".offer-number").innerText(), metadata);
  const offUrl = page.url();
  const expected = await (await page.request.get(origin + "/api/report?id=collection&view=" + view + "&archive=0&ccy=RUB&period=month&basis=net")).json();
  const market = expected.display.markets.RU;
  assert.deepEqual(market.ids.slice().sort(), active);
  const [lo, hi] = market.rounded;
  const number = n => new Intl.NumberFormat("ru-RU").format(n);
  const shown = lo == null ? "до "+number(hi) : hi == null ? "от "+number(lo) : lo === hi ? number(lo) : number(lo)+" – "+number(hi);
  assert.equal((await row.locator(".market-value").innerText()).replace(/\s/g," "), shown.replace(/\s/g," "));
  for (const link of await page.locator(".download-menu a").all()) {
    const url = new URL(await link.getAttribute("href"), origin);
    assert.equal(url.searchParams.get("archive"), "0");
    assert.equal(url.searchParams.get("view"), view);
  }
  if (process.env.SPECTRAL_SHOTS) {
    await fs.mkdir(process.env.SPECTRAL_SHOTS,{recursive:true});
    await page.locator(".hr-markets").screenshot({path:path.join(process.env.SPECTRAL_SHOTS,"archive-open-"+width+".png")});
  }
  await row.locator(".market-link").click();
  const list = page.locator(".jobs-table tr[data-id]");
  await list.first().waitFor();
  assert.deepEqual((await list.evaluateAll(rr => rr.map(r => r.dataset.id))).sort(), active);
  await list.first().getByRole("link").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("heading",{name:"Основание расчёта"}).waitFor();
  await dialog.press("Escape");
  await dialog.waitFor({state:"hidden"});
  await page.goBack();
  await tables.waitFor();
  assert.equal(page.url(), offUrl);
  await page.reload();
  await toggle.waitFor();
  assert.equal(await toggle.isChecked(), false);
  const deep = await page.context().browser().newPage();
  try {
    await deep.goto(offUrl.replace(/#.+$/, "#page=jobs&snapshot=collection&view="+view+"&job="+encodeURIComponent(archived.id)));
    await deep.getByRole("dialog").getByRole("heading",{name:"Вне текущего ориентира"}).waitFor();
  } finally { await deep.close(); }
  await toggle.click();
  await page.waitForURL(url => url.searchParams.get("archive")==="1");
  assert.equal(await row.innerText(), original);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth), false);
  // A failed request must restore both the thumb and the currently displayed calculation.
  await page.route("**/api/report?**", route => route.fulfill({status:503,contentType:"application/json",body:JSON.stringify({error:"Недоступно"})}));
  await toggle.click();
  await page.getByText("Не удалось обновить расчёт. Недоступно",{exact:true}).waitFor();
  assert.ok(await toggle.isChecked());
  assert.equal(await row.innerText(), original);
  await page.unroute("**/api/report?**");
}

async function check(page, origin, width) {
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(origin + "/#page=overview&snapshot=collection");
  await page.getByRole("heading", { name: "Ориентиры найма по рынкам" }).waitFor();
  const view = new URLSearchParams(new URL(page.url()).hash.slice(1)).get("view");
  assert.match(view, /^[a-f0-9]{64}$/);
  const report = await (await page.request.get(origin + "/api/report?id=collection&view=" + view)).json();
  const rect = await page.locator(".comparison-table").boundingBox();
  assert.ok(rect.x >= 0 && rect.x + rect.width <= width + 1);
  for (const [market, estimate] of Object.entries(report.planning_ranges)) {
    const ids = [...new Set([...estimate.low.sources,...estimate.high.sources].map(r=>r.id))].sort();
    if(!ids.length)continue;
    await page.locator('.market-link[data-market="'+market+'"]').click();
    const rows=page.locator(".jobs-table tr[data-id]");
    await rows.first().waitFor();
    assert.deepEqual((await rows.evaluateAll(rr=>rr.map(r=>r.dataset.id))).sort(),ids);
    assert.ok((await page.locator(".selection-note").innerText()).includes("Другой профиль"));
    for (const id of ids) {
      const row = report.rows.find(r=>r.id===id);
      await page.locator('tr[data-id="'+id+'"] a').click();
      const card=page.getByRole("dialog");
      const lo=estimate.low.sources.find(s=>s.id===id), hi=estimate.high.sources.find(s=>s.id===id);
      const note=lo&&hi?"учтены обе границы":lo?"учтена нижняя граница":"учтена верхняя граница";
      await card.getByText("Для ориентира найма "+note+".",{exact:true}).waitFor();
      assert.equal(await card.getByRole("link",{name:"Открыть источник"}).getAttribute("href"),(lo||hi).url);
      if(row.published)assert.ok((await card.innerText()).includes(row.published.split("-").reverse().join(".")));
      for(const srcNote of (lo||hi).notes)assert.ok((await card.innerText()).includes(srcNote));
      await card.press("Escape");await card.waitFor({state:"hidden"});
      assert.equal(new URLSearchParams(new URL(page.url()).hash.slice(1)).get("view"),view);
    }
    await page.getByRole("navigation").getByRole("link",{name:"Обзор"}).click();
    await page.locator(".comparison-table").waitFor();
  }
  await checkArchiveSwitch(page, origin, report, view, width);
  assert.deepEqual(errors, []);
}

(async () => {
  const origin = new URL(process.argv[2] || "http://127.0.0.1:8765").origin;
  const browser = await chromium.launch({ channel: process.env.SPECTRAL_BROWSER_CHANNEL || "chrome" });
  try {
    for (const width of [1440, 390]) {
      const page = await browser.newPage({ viewport: { width, height: 900 } });
      await check(page, origin, width);
      await page.close();
      console.log(width + " px: planning evidence, archive switch, direct links and downloads passed");
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

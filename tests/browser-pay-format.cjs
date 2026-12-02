// Run against a local December collection. Set SPECTRAL_SHOTS to save the tested views.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const origin = new URL(process.argv[2] || "http://127.0.0.1:8765").origin;
const normalized = text => text.replace(/\s/g," ").trim();
const rounded = n => Math.round(n / 10**Math.max(0,Math.floor(Math.log10(n))-2))*10**Math.max(0,Math.floor(Math.log10(n))-2);
const number = n => normalized(new Intl.NumberFormat("ru-RU",{maximumFractionDigits:0}).format(n));
const hashParams = page => new URLSearchParams(new URL(page.url()).hash.slice(1));

async function setFormat(page, key, value, root=page.locator("main")) {
  const selector = root.locator('[data-pay-setting="'+key+'"]');
  await selector.selectOption(value);
  await page.waitForFunction(([k,v])=>new URLSearchParams(location.search).get(k)===v,[key,value]);
}
async function shot(page, width, name) {
  const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
  assert(overflow<=1,name+" has horizontal overflow of "+overflow+" px");
  if(process.env.SPECTRAL_SHOTS) {
    await fs.mkdir(process.env.SPECTRAL_SHOTS,{recursive:true});
    await page.screenshot({path:path.join(process.env.SPECTRAL_SHOTS,`hr-${width}-${name}.png`)});
  }
}
async function check(browser,width) {
  const context=await browser.newContext({viewport:{width,height:width===390?844:900},permissions:["clipboard-read","clipboard-write"]});
  const page=await context.newPage(),errors=[];
  page.setDefaultTimeout(10000);
  page.on("pageerror",error=>errors.push(String(error)));
  await page.goto(origin+"/#page=overview&snapshot=collection");
  await page.locator(".package-number").waitFor();
  assert.equal(await page.getByText("Проверить оффер",{exact:true}).count(),0);
  assert.equal(await page.getByText("Как считали",{exact:true}).count(),0);
  assert.equal(await page.locator("#topstatus").isVisible(),false);
  await page.evaluate(()=>document.fonts.ready);
  assert(await page.evaluate(()=>document.fonts.check('16px Onest','Предложение')));
  assert.equal(normalized(await page.locator(".offer-number").innerText()),"180 000 – 300 000 $");
  const view=hashParams(page).get("view");
  const report=await (await page.request.get(origin+"/api/report?id=collection&view="+view+"&ccy=USD")).json();
  const expected=report.display.markets;
  for(const [key,market] of Object.entries(expected)){
    const row=page.locator('.hr-market-row[data-market="'+key+'"]');
    assert.equal(normalized(await row.locator(".market-value").innerText()),[...new Set(market.rounded)].map(number).join(" – "));
    assert.ok((await row.locator(".market-link").innerText()).includes(String(market.ids.length)));
  }
  await shot(page,width,"overview");
  assert.equal(normalized(await page.locator(".package-number").innerText()),"270 000 – 600 000 $");
  await page.getByRole("link",{name:/Вакансии с суммой бонуса/}).click();
  const packages=Object.entries(report.display.rows).filter(([,v])=>v.package).map(([id])=>id).sort();
  const packageRows=page.locator(".jobs-table tr[data-id]");
  await packageRows.first().waitFor();
  assert.deepEqual((await packageRows.evaluateAll(rows=>rows.map(r=>r.dataset.id))).sort(),packages);
  const quant=page.locator('tr[data-id="quant-capital-uk-1765"]');
  const expectedPackage=report.display.rows["quant-capital-uk-1765"].package.rounded.map(number).join(" – ");
  assert.equal(normalized(await quant.locator(".job-pay strong").innerText()),expectedPackage);
  await shot(page,width,"bonuses");
  await quant.getByRole("link").click();
  await page.getByRole("dialog").getByRole("heading",{name:"Бонус и полный пакет"}).waitFor();
  assert.ok(normalized(await page.getByRole("dialog").innerText()).includes(expectedPackage));
  await page.getByRole("dialog").press("Escape");await page.getByRole("dialog").waitFor({state:"hidden"});
  await page.goBack();await page.locator(".package-number").waitFor();
  await setFormat(page,"period","month");
  assert.equal(normalized(await page.locator(".package-number").innerText()),"22 500 – 50 000 $");
  await setFormat(page,"ccy","AED");
  assert.equal(normalized(await page.locator(".offer-number").innerText()),
    [15000,25000].map(v=>number(rounded(v*report.fx.rub.USD/report.fx.rub.AED))).join(" – ")+" AED");
  await setFormat(page,"ccy","CHF");
  await setFormat(page,"basis","net");
  const swiss=page.locator('.hr-market-row[data-market="CH"]');
  await swiss.getByRole("button",{name:"Указать ставку"}).click();
  const swissForm=page.locator(".swiss-form");
  await swissForm.locator("input").fill("100");await swissForm.getByRole("button").click();
  assert.ok((await swissForm.getByRole("alert").innerText()).includes("от 0 до 99"));
  await swissForm.locator("input").fill("20");await swissForm.getByRole("button").click();
  await page.waitForFunction(()=>new URLSearchParams(location.search).get("ch")==="20");
  assert.equal(normalized(await swiss.locator(".market-value").innerText()),[report.planning_ranges.CH.low.value,report.planning_ranges.CH.high.value].map(n=>number(rounded(n*.8/12))).join(" – "));
  await page.locator(".download-menu summary").click();
  for(const kind of ["PDF","Excel"]){
    const href=await page.getByRole("link",{name:kind,exact:true}).getAttribute("href");
    const q=new URL(href,origin).searchParams;
    assert.deepEqual([q.get("view"),q.get("ccy"),q.get("basis"),q.get("period"),q.get("ch")],[view,"CHF","net","month","20"]);
  }
  await page.locator(".download-menu summary").press("Escape");
  await setFormat(page,"ccy","RUB");
  await page.locator('.hr-market-row[data-market="RU"] .market-value').click();
  const rows=page.locator(".jobs-table tr[data-id]");
  await rows.first().waitFor();
  assert.deepEqual((await rows.evaluateAll(rr=>rr.map(r=>r.dataset.id))).sort(),expected.RU.ids.slice().sort());
  await shot(page,width,"jobs");
  await page.locator("#extra-toggle").click();
  await shot(page,width,"filters");
  await page.locator("#extra-toggle").click();
  await rows.first().getByRole("link").click();
  const dialog=page.getByRole("dialog");
  await dialog.locator(".amount-origin").waitFor();
  const id=hashParams(page).get("job");
  const source=report.rows.find(row=>row.id===id);
  assert.equal(await dialog.getByRole("link",{name:"Открыть источник"}).getAttribute("href"),source.salary_url||source.url);
  await shot(page,width,"card");
  await dialog.locator(".card-format summary").first().click();
  await setFormat(page,"ccy","EUR",dialog);
  await dialog.getByRole("button",{name:"Скопировать ссылку на карточку"}).click();
  const link=new URL(await page.evaluate(()=>navigator.clipboard.readText()));
  assert.equal(link.searchParams.get("ccy"),"EUR");
  assert.equal(new URLSearchParams(link.hash.slice(1)).get("job"),id);
  await dialog.press("Escape");await dialog.waitFor({state:"hidden"});
  await page.reload();await rows.first().waitFor();
  assert.equal(await page.locator('[data-pay-setting="ccy"]').inputValue(),"EUR");
  const shared=await context.newPage();await shared.goto(link.href);
  await shared.getByRole("dialog").locator(".original-terms").waitFor();
  assert.equal(hashParams(shared).get("view"),view);
  await shared.close();
  await page.getByRole("navigation").getByRole("link",{name:"Обновление"}).click();
  await page.getByRole("button",{name:"Собрать данные"}).waitFor();
  await shot(page,width,"update");
  assert.deepEqual(errors,[]);
  await context.close();
  console.log(width+" px: units, tax assumptions, bonus scenarios, source packages, persistent format, exports, filters and pinned vacancy passed");
}
(async()=>{
  const browser=await chromium.launch({channel:process.env.SPECTRAL_BROWSER_CHANNEL||"chrome"});
  try {for(const width of [1440,390]) await check(browser,width);} finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});

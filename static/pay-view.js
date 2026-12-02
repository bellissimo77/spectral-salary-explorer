"use strict";

const displayDefaults = {ccy:"USD", period:"year", basis:"gross", ch:"", archive:"1"};
const displayCurrencies = ["USD","AED","GBP","CHF","EUR","RUB"];
const displayKey = "spectral.pay-format.v1";

function initialFormat() {
 const params = new URLSearchParams(location.search);
 let saved = {};
 try { saved = JSON.parse(localStorage.getItem(displayKey)) || {}; } catch {}
 const hasShared = Object.keys(displayDefaults).some(k => params.has(k));
 const pick = (key, values) => {
  const v = hasShared ? params.get(key) : saved[key];
  return values.includes(v) ? v : displayDefaults[key];
 };
 const rate = hasShared ? params.get("ch") : saved.ch;
 return {ccy:pick("ccy", displayCurrencies), period:pick("period", ["year","month"]),
  basis:pick("basis", ["gross","net"]), archive:pick("archive", ["1","0"]), ch:rate != null && rate !== "" && Number.isFinite(Number(rate)) &&
  Number(rate)>=0 && Number(rate)<=99 ? String(Number(rate)) : ""};
}

let payFormat = initialFormat(), wantedFormat = payFormat, formatRequest = 0;

function addFormat(params, settings=payFormat) {
 for (const [key, value] of Object.entries(settings)) {
  if (value !== "") params.set(key, value);
  else params.delete(key);
 }
 return params;
}

function sharedReportUrl(jobHash) {
 const url = new URL(location.href);
 addFormat(url.searchParams);
 url.hash = jobHash;
 return url.href;
}
window.addEventListener("popstate", () => {
 const url=new URL(location.href);
 if(!Object.keys(displayDefaults).some(k=>url.searchParams.has(k)) &&
    Object.keys(displayDefaults).every(k=>payFormat[k]===displayDefaults[k]))return;
 addFormat(url.searchParams);
 if(url.href!==location.href) {
  history.replaceState(history.state,"",url);
  // Traversing entries that had different query strings does not dispatch hashchange.
  load();
 }
});

function displayRange(values, ccy="", openUpper=false) {
 if (!values || values.every(v => v == null)) return "";
 const [lo, hi] = values;
 const sep = " – ";
 const text = lo == null ? "до "+num(hi) : hi == null ? "от "+num(lo) :
  lo === hi ? num(lo) : num(lo)+sep+num(hi);
 const symbols = {USD:"$", AED:"AED", GBP:"£", CHF:"CHF", EUR:"€", RUB:"₽"};
 return text + (openUpper && hi != null ? "+" : "") + (ccy ? " "+(symbols[ccy]||ccy) : "");
}

function formatSelect(key, label, options) {
 return '<select aria-label="'+esc(label)+'" data-pay-setting="'+key+'">'+
  Object.entries(options).map(([v, name])=>'<option value="'+esc(v)+'"'+(v===payFormat[key]?' selected':'')+'>'+esc(name)+'</option>').join("")+'</select>';
}

function formatBar(inCard=false) {
 const fx = report.fx;
 const cardMarket=inCard?report.rows.find(row=>row.id===route().get("job"))?.market:null;
 const needsSwiss = (!inCard || cardMarket==="CH") && (payFormat.basis==="net" ||
   Object.values(report.display.rows).some(item=>item.reason==="Нужна ставка удержаний"));
 const rowAction=!inCard && route().get("page")!=="jobs" && !payFormat.ch;
 const swiss = needsSwiss ? '<details class="swiss-setting'+(rowAction?' deferred-swiss':'')+'"><summary>Удержания в Швейцарии'+
  (payFormat.ch===""?"":" · "+numRate(Number(payFormat.ch))+"%")+'</summary>'+
  '<form class="swiss-form"><label>Налог и взносы сотрудника, %<input type="text" inputmode="decimal" name="withholding" '+
  'autocomplete="off" placeholder="Например, 22" value="'+esc(payFormat.ch)+'"></label><button class="btn" type="submit">Применить</button>'+
  '<p>Одна эффективная ставка для сравнения швейцарских вакансий. Пустое поле снимает допущение.</p>'+
  '<p class="form-error" role="alert"></p></form></details>' : "";
 return '<div class="paybar'+(inCard?' card-paybar':'')+'"><div class="pay-tools" role="group" aria-label="Формат сумм">'+
  '<span class="pay-tools-label">Формат сумм</span><div class="pay-selects">'+
  formatSelect("ccy","Валюта",Object.fromEntries(displayCurrencies.map(v=>[v,v])))+
  formatSelect("period","Период",{year:"В год", month:"В месяц"})+
  formatSelect("basis","Налоги",{gross:"До налогов", net:"На руки"})+'</div></div>'+
  (!inCard?'<span class="fx-date">'+a(fx.url, (report.demo && fx.url.includes("training.invalid")?"Учебный курс":"Курс ЦБ")+" · "+datefmt(fx.date))+'</span>':"")+
  swiss+'</div>';
}

function renderPayPage(page) {
 const root = document.querySelector("main");
 root.innerHTML = page==="jobs" ? jobs() : overview();
 if(page==="jobs") wireJobs();
}

// Reformat only the displayed report. Hash navigation and collection snapshots retain their identity.
async function updateFormat(patch, control) {
 const next = {...wantedFormat, ...patch}, request = ++formatRequest, original = report;
 wantedFormat = next;
 const p = addFormat(new URLSearchParams({id:report.id}), next);
 if(report.view) p.set("view", report.view);
 try {
  const scopeChanged = next.archive!==payFormat.archive;
  const result = await api((scopeChanged?"/api/report?":"/api/pay-view?")+p);
  if (request!==formatRequest || original!==report) return;
  const page = route().get("page")==="jobs" ? "jobs" : route().get("page")==="update" ? "update" : "overview";
  if(page==="update") return;
  const activeKey = control.dataset.paySetting;
  const inCard = Boolean(control.closest(".drawer"));
  const y = window.scrollY, drawerY = document.querySelector(".drawer")?.scrollTop || 0;
  const openIds = [...document.querySelectorAll("main details[id][open]")].map(el=>el.id);
  const cardFormatOpen = Boolean(document.querySelector(".drawer .card-format[open]"));
  payFormat = next;
  const url = new URL(location.href);
  addFormat(url.searchParams);
  history.replaceState(history.state,"",url);
  try { localStorage.setItem(displayKey,JSON.stringify(next)); } catch {}
  if(scopeChanged) report=result;
  else report.display=result;
  renderPayPage(page);
  for(const id of openIds) {const el=document.getElementById(id);if(el) el.open=true;}
  if(route().has("job")) drawer();
  const surface = inCard ? document.querySelector(".drawer") : document.querySelector("main");
  if(inCard && cardFormatOpen) surface.querySelector(".card-format").open=true;
  let focus = activeKey ? surface.querySelector('[data-pay-setting="'+activeKey+'"]') : surface.querySelector(".swiss-setting summary");
  if(!focus?.getClientRects().length)focus=surface.querySelector("[data-show-swiss]");
  if(inCard) surface.scrollTop=drawerY;
  window.scrollTo(0,y);
  focus?.focus({preventScroll:true});
 } catch (error) {
  if(request!==formatRequest || original!==report) return;
  wantedFormat=payFormat;
  for(const el of document.querySelectorAll("[data-pay-setting]")){
   if(el.type==="checkbox") el.checked=payFormat[el.dataset.paySetting]==="1";
   else el.value=payFormat[el.dataset.paySetting];
  }
  toast("Не удалось обновить расчёт. "+error.message);
 }
}

document.addEventListener("change", event => {
 const key=event.target.dataset.paySetting;
 if(key) updateFormat({[key]:event.target.type==="checkbox"?(event.target.checked?"1":"0"):event.target.value},event.target);
});
document.addEventListener("submit", event => {
 const form=event.target.closest(".swiss-form");
 if(!form) return;
 event.preventDefault();
 const field=form.elements.withholding, raw=field.value.trim().replace(",",".");
 if(raw && (!/^\d{1,2}(\.\d{1,2})?$/.test(raw) || Number(raw)>99)){
  form.querySelector(".form-error").textContent="Введите число от 0 до 99, до двух знаков после запятой.";
  field.focus();return;
 }
 updateFormat({ch:raw===""?"":String(Number(raw))},field);
});
document.addEventListener("click", event => {
 for(const menu of document.querySelectorAll(".download-menu[open],.more-menu[open]")){
  if(!menu.contains(event.target) || event.target.closest("a")) menu.open=false;
 }
 const action=event.target.closest("[data-show-swiss]");
 if(!action) return;
 const target=(action.closest(".drawer")||document.querySelector("main")).querySelector(".swiss-setting");
 if(target) {
  const outer=target.closest(".card-format");if(outer) outer.open=true;
  target.open=true;target.querySelector("input").focus();
 }
});
document.addEventListener("keydown", event => {
 if(event.key!=="Escape")return;
 const surface=event.target.closest(".download-menu[open],.more-menu[open],.swiss-setting[open]");
 if(surface){event.preventDefault();surface.open=false;surface.querySelector("summary").focus();}
});

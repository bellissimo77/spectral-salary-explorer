"use strict";
let report, lastBase="", lastPage="", loadCounter=0;
const labels={overview:"Обзор",jobs:"Вакансии",update:"Обновление"};
const mr={UK:"Лондон",CH:"Швейцария",RU:"Россия",AE:"Spectral · Дубай"};
const rel={direct:"Прямой аналог",adjacent:"Смежная роль",context:"Контекст"};
const stat={active:"Открыта",archived:"В архиве",unknown:"Не подтверждён"};
const hiringScope={international_remote:"Международный найм",relocation:"Релокация",multiple_locations:"Несколько локаций",unspecified:"Рынок найма не уточнён"};
const tax={gross:"До налогов",net:"На руки",unknown:"Налоги не уточнены"};
const pay={base:"Оклад",total:"Полная компенсация",unspecified:"Состав не установлен"};
const icons={overview:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',jobs:'<rect x="3" y="6" width="18" height="14" rx="2"/><path d="M8 6V4h8v2M3 11c5 3 13 3 18 0"/>',update:'<path d="M3 11a9 9 0 0 1 15-6l3 3m0-5v5h-5M21 13A9 9 0 0 1 6 19l-3-3m0 5v-5h5"/>',download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',file:'<path d="M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6"/>',close:'<path d="m6 6 12 12M18 6 6 18"/>',link:'<path d="m10 13 4-4m-5 6-1 1a4 4 0 1 1-5-5l4-4a4 4 0 0 1 6 0m-2 10a4 4 0 0 0 6 0l4-4a4 4 0 0 0-5-5l-1 1"/>'};
function icon(k){return '<svg class="ic" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+(icons[k]||icons.file)+'</svg>'}
function esc(s){return String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
const fmt=new Intl.NumberFormat("ru-RU",{maximumFractionDigits:0});
function num(n){return n==null?"—":fmt.format(n)}
const moscowDate = new Intl.DateTimeFormat("ru-RU",{timeZone:"Europe/Moscow",day:"2-digit",month:"2-digit",year:"numeric"});
function datefmt(value){
 const date = value && new Date(value);
 return date && Number.isFinite(date.getTime()) ? moscowDate.format(date) : "Не указана";
}
function mon(s){return new Date(s+"-01T12:00:00").toLocaleDateString("ru-RU",{month:"long",year:"numeric"}).replace(" г.","")}
function money(v,c="",div=1,openUpper=false){
 if(!v||v.every(x=>x==null))return "Не раскрыто";
 const [a,b]=v;
 const span=a==null?"до "+num(b/div):b==null?"от "+num(a/div):a===b?num(a/div):num(a/div)+"–"+num(b/div);
 return span+(openUpper&&b!=null?"+":"")+(c?" "+c:"");
}
function route(){return new URLSearchParams(location.hash.slice(1))}
function area(){return route().get("area")==="demo"?"demo":"live"}
function hash(obj){const p=new URLSearchParams();for(const [k,v] of Object.entries(obj)){if(v!=null&&v!==""&&!(k==="area"&&v==="live"))p.set(k,v)}return "#"+p.toString()}
function isPreviewId(id){return id==="collection"||id==="draft"}
function href(obj){
 const current=route(),params={area:area(),snapshot:current.get("snapshot"),...obj};
 if(!isPreviewId(params.snapshot))delete params.view;
 else if(params.view===undefined&&params.area===area()&&params.snapshot===current.get("snapshot")&&current.get("page")!=="update"){
  params.view=current.get("view");
 }
 return hash(params);
}
function goto(obj){const h=href(obj);if(location.hash===h){load();return}location.hash=h}
function change(obj){goto({...Object.fromEntries(route()),...obj})}
async function api(path,body){let u=new URL(path,location.origin);u.searchParams.set("area",area());const res=await fetch(u,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...body,area:area()})}:{});const data=await res.json();if(!res.ok)throw Error(data.error||"Ошибка сервиса");return data}
function toast(s){const n=document.querySelector("#notice");n.textContent=s;n.className="noticeShow";clearTimeout(toast.timer);toast.timer=setTimeout(()=>{n.className="";n.textContent=""},4000)}
function a(url,label){
 if(url==="https://demo.invalid/london-hft")url="/examples/january-source.html#london-hft";
 else if(String(url).startsWith("https://training.invalid/jobs/")){
  const section=url.split("/").pop();
  url="/examples/january-source.html#"+encodeURIComponent(section==="rate"?"rates":section);
 }
 return '<a target="_blank" rel="noopener" href="'+esc(url)+'">'+esc(label)+'</a>';
}
function dl(){
 const full=new URLSearchParams({area:area(),id:report.id,archive:payFormat.archive});
 if(isPreviewId(report.id)&&report.view)full.set("view",report.view);
 const params=addFormat(new URLSearchParams(full));
 return '<details class="download-menu"><summary class="btn">'+icon("download")+'Скачать отчёт</summary><div>'+
  '<a aria-label="PDF" href="/export/report.pdf?'+params+'">PDF<span>Обзор для согласования</span></a>'+
  '<a aria-label="Excel" href="/export/research.xlsx?'+params+'">Excel<span>Вакансии и расчёты</span></a>'+
  '<a href="/export/report.pdf?'+full+'">Полный PDF<span>Источники и методика</span></a></div></details>';
}
function heading(h,p,act=""){return '<div class="heading"><div><h1>'+h+'</h1>'+(p?'<p>'+p+'</p>':'')+'</div>'+act+'</div>'}
function pair(k,v){return '<div class="pair"><span>'+esc(k)+'</span><b>'+esc(v)+'</b></div>'}
function demoBanner(){return report.demo?'<p class="demoline">Деморежим · <a href="'+hash({page:"overview"})+'">К рабочему отчёту</a></p>':""}
function joburl(id,snapshot=report.id){return href({page:"jobs",job:id,snapshot})}
function jobAnchor(id,s,snapshot=report.id){return '<a href="'+joburl(id,snapshot)+'">'+esc(s)+'</a>'}
const pluralRules = new Intl.PluralRules("ru");
function vacancies(n){
 const forms={one:"вакансия",few:"вакансии",many:"вакансий",other:"вакансий"};
 return num(n)+" "+forms[pluralRules.select(n)];
}
function locationName(value) {
 const names={London:"Лондон","London, England":"Лондон","London Area":"Лондон и окрестности",Zurich:"Цюрих","Zürich":"Цюрих",Zug:"Цуг",Moscow:"Москва","Москва, RU":"Москва"};
 return names[value]||value||"Локация не указана";
}
function rateText(row){
 if(row.low==null&&row.high==null)return "Сумма не указана";
 return money([row.low,row.high],row.currency||row.currency_symbol,1,row.upper_open);
}
function payBasis(row) {
 return [pay[row.pay]||pay.unspecified,tax[row.tax]||tax.unknown,({month:"в месяц",year:"в год"}[row.period]||"Период не указан"),
   row.currency?"":"Валюта не уточнена"].filter(Boolean).join(" · ");
}
function planningMembership(row){
 const estimate=report.planning_ranges?.[row.market];
 if(!estimate)return "";
 const lower=estimate.low.sources.find(src=>src.id===row.id);
 const upper=estimate.high.sources.find(src=>src.id===row.id);
 if(!lower&&!upper)return "";
 const basis=lower&&upper?"учтены обе границы":lower?"учтена нижняя граница":"учтена верхняя граница";
 const notes=[...new Set([...(lower?.notes||[]),...(upper?.notes||[])])];
 return '<p>Для ориентира найма '+basis+'.</p>'+(notes.length?'<p>'+esc(notes.join(" "))+'</p>':'');
}
function collectionTable(data,snapshot=report.id){
 if(!data)return "";
 const regions=Object.entries(data.markets);
 const regional=data.source_scope?data.source_scope==="regional":!report.demo;
 const headings=regional?["Рынок","Источники","Новые за сбор"]:["Рынок","Новые за сбор"];
 if(data.parent)headings.push("Новые с № "+data.parent);
 headings.push("Проверено из прежней выборки","Свежие оклады");
 const cell=(label,value,note="")=>'<td data-label="'+esc(label)+'"><span>'+esc(value)+'</span>'+(note?'<small>'+esc(note)+'</small>':'')+'</td>';
 const newCell=(label,total,paid)=>cell(label,num(total),total&&paid!=null?num(paid)+" с оплатой":"");
 const rows=regions.map(([key,v])=>{
  const checked=v.previous.filter(p=>p.outcome!=="not_checked").length;
  return '<tr><th scope="row">'+esc(mr[key])+'</th>'+(regional?cell("Ответили источники",v.responded+" из "+v.configured):"")+
   newCell("Новые за сбор",v.new,v.priced)+(data.parent?newCell("Новые с № "+data.parent,v.since_snapshot,v.since_snapshot_priced):"")+
   cell("Проверено окладов",checked+" из "+v.previous.length)+cell("Свежие оклады",num(v.fresh))+'</tr>';
 }).join("");
 const reasons=regions.flatMap(([,v])=>v.previous.map(p=>'<li>'+jobAnchor(p.id,p.company,p.snapshot??snapshot)+' · '+esc(p.reason)+'</li>')).join("");
 const totals=data.source_totals;
 const overall=regional?"":totals?" · Ответили источники: "+num(totals.responded)+" из "+num(totals.attempted):" · Разбивка источников по рынкам не сохранена";
 return '<details class="update-disclosure collection-results"><summary>Сбор по рынкам</summary><div class="detail-body">'+
  '<table class="collection-table"><caption>Последний опрос · '+esc(updateTime(data.discovery_at))+' МСК'+esc(overall)+'</caption><thead><tr>'+
  headings.map(h=>'<th scope="col">'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+rows+'</tbody></table>'+
  (reasons?'<h3>Проверка прежних окладов</h3><ul class="check-results">'+reasons+'</ul>':'')+'</div></details>';
}
function marketGraph(market, max){
 if(!max || !market.spread?.length || !market.values.some(v=>v!=null))return "";
 const [first,last]=market.spread, [lo,hi]=market.values;
 const line=(low,high,style)=>{
  const left=100*(low??high)/max, right=100*(high??low)/max;
  const point=low!=null && low===high;
  return '<i class="'+style+(point?' band-point':'')+'" style="left:'+left+'%;width:'+Math.max(0,right-left)+'%"></i>';
 };
 const span=displayRange(market.spread_rounded,report.display.currency);
 const oneSide=lo==null||hi==null;
 const description=oneSide?(lo==null?"Опубликованы только максимумы":"Опубликованы только минимумы")+" · "+span:"Границы в объявлениях · "+span;
 return '<div class="band-plot" role="img" aria-label="'+esc(description)+'" title="'+esc(description)+'">'+
  line(first,last,"observed-band")+line(lo,hi,"median-band"+(oneSide?(lo==null?" only-maximum":" only-minimum"):""))+'</div>';
}
function marketTable(){
 const d=report.display;
 const max=Math.max(0,...Object.values(d.markets).flatMap(m=>m.values.some(v=>v!=null)?m.spread||[]:[]));
 const rows=["UK","CH","RU"].map(key=>{
  const m=d.markets[key], n=m.ids.length;
  const url=href({page:"jobs",snapshot:report.id,market:key,scope:n||!d.include_archived?m.scope:null});
  const archivedUrl=href({page:"jobs",snapshot:report.id,market:key,scope:m.scope,status:"archived"});
  const amount=displayRange(m.rounded||m.values);
  const localRows=m.ids.map(id=>report.rows.find(row=>row.id===id)).filter(Boolean);
  const cities=[...new Set(localRows.map(row=>locationName(row.location)))];
  const city=key!=="UK" && cities.length===1 && cities[0]!==mr[key]?cities[0]:"";
  const swiss=!amount && key==="CH" && m.reason==="Нужна ставка удержаний";
  return '<tr class="hr-market-row" data-market="'+key+'"><th scope="row">'+esc(mr[key])+
   (city?'<small>'+esc(city)+'</small>':'')+'</th><td class="hr-market-pay">'+
   (amount?'<a class="market-value" href="'+url+'">'+esc(amount)+'</a>':'<span class="no-comparison">'+esc(m.reason)+'</span>')+
   (n>1 && amount && m.values[0]===m.values[1]?'<small>Медианы границ совпали</small>':'')+
   (swiss?'<button class="text-action" type="button" data-show-swiss>Указать ставку</button>':'')+'</td>'+
   '<td class="hr-market-plot">'+marketGraph(m,max)+'</td>'+
   '<td class="hr-market-evidence"><a class="market-link" data-market="'+key+'" href="'+url+'">'+esc(n||!d.include_archived?vacancies(n):"Все объявления")+' <span aria-hidden="true">→</span></a>'+
   (m.archive?'<small><a class="archive-members" href="'+archivedUrl+'">'+esc(m.archive)+'</a></small>':'')+'</td></tr>';
 }).join("");
 const packages=Object.values(d.rows).some(r=>r.package);
 const archiveSwitch='<label class="archive-switch"><input type="checkbox" role="switch" aria-controls="market-comparison" data-pay-setting="archive"'+
  (d.include_archived?' checked':'')+'><span class="switch-track" aria-hidden="true"></span><span>Учитывать архивные вакансии</span></label>';
 return '<section class="hr-markets"><div class="market-heading"><h2>Ориентиры найма по рынкам</h2>'+archiveSwitch+
  '</div><table class="comparison-table" id="market-comparison"><caption>'+esc(d.unit)+'</caption><thead><tr>'+
  '<th scope="col">Рынок</th><th scope="col">'+esc(d.unit)+'</th><th scope="col" class="plot-title">Разброс сумм</th><th scope="col">Вакансии в основе</th>'+
  '</tr></thead><tbody>'+rows+'</tbody></table><div class="market-foot">'+
  (max?'<div class="plot-key"><span>Суммы в объявлениях</span><span>Медиана границ</span></div>':'')+
  (packages?'<a href="'+href({page:"jobs",snapshot:report.id,pay:"package"})+'">Вакансии с суммой бонуса или пакета →</a>':'')+'</div></section>';
}
function changedMarkets(){
 const coverage=report.collection_coverage;
 if(!coverage)return "";
 return ["UK","CH","RU"].map(key=>{
  const previous=coverage.markets[key]?.previous||[],sample=report.snapshot_sample_ids?.[key]||report.markets[key].ids;
  const removed=previous.filter(item=>!sample.includes(item.id));
  if(!removed.length)return "";
  return '<div class="market-change" data-change-market="'+key+'"><h3>'+esc(mr[key])+'</h3>'+removed.map(item=>{
   const row=report.rows.find(r=>r.id===item.id);
   const reason=!row||row.market!==key||["closed","unavailable","unconfirmed"].includes(item.outcome)?item.reason:row.effect||item.reason;
   return '<p>'+jobAnchor(item.id,item.company,item.snapshot??report.id)+' · '+esc(reason)+'</p>';
  }).join("")+'</div>';
 }).join("");
}

const changeNames={new:"Новые объявления",disclosed:"Впервые раскрыли оплату",salary:"Изменили оплату",other:"Другие изменения"};
function changesByType(){
 const v=report.delta||report.changes;
 if(!v)return {};
 const disclosed=new Set(v.disclosed||[]),salary=new Set((v.salary_changed||[]).filter(id=>!disclosed.has(id)));
 const other=(v.updated||[]).filter(id=>!disclosed.has(id)&&!salary.has(id));
 return {new:v.new||[],disclosed:[...disclosed],salary:[...salary],other};
}
function movements(){
 const v=report.delta||report.changes;
 if(!v)return '<p>Предыдущей редакции для сравнения нет.</p>';
 const groups=changesByType();
 const links=Object.entries(groups).filter(([,ids])=>ids.length).map(([key,ids])=>
  '<a href="'+href({page:"jobs",snapshot:report.id,change:key})+'">'+esc(changeNames[key])+' · '+num(ids.length)+'</a>');
 const since=v.previous?'<a href="'+href({page:"overview",snapshot:v.previous})+'">К отчёту № '+num(v.previous)+'</a>':"";
 return (v.assessment?'<p>'+esc(v.assessment)+'</p>':'')+
  (links.length?'<p class="changes-links">'+links.join(" ")+'</p>':'<p>Новых и изменившихся вакансий нет.</p>')+
  (since?'<p>'+since+'</p>':'');
}
function reportCount(n,one,few,many){
 return num(n)+" "+({one,few,many,other:many}[pluralRules.select(n)]);
}
function overview(){
 if(report.bootstrap)return heading("Вакансий пока нет","",'<a class="btnprimary" href="'+hash({page:"update",area:area()})+'">Перейти к сбору</a>');
 const d=report.display, pkg=d.offer_package;
 const period=d.period==="year"?"В год":"В месяц";
 const unit=period+" "+tax[d.basis].toLowerCase();
 const employer="https://spectraltechnologies.com/ru/careers/senior-swe";
 const bonus=pkg?'<div class="offer-bonus"><p class="offer-caption">С годовым бонусом</p>'+
  '<strong class="package-number">'+esc(displayRange(pkg.rounded||pkg.values,d.currency)||pkg.reason)+'</strong>'+
  '<p class="offer-context">'+esc((d.period==="month"?"В среднем за месяц. ":"")+"Сценарий при выплате "+pkg.percent.join("–")+"% от фикса.")+'</p>'+
  '<p class="bonus-source">'+a(pkg.source,"Условия Spectral")+' · зависит от PnL и личного результата</p></div>':"";
 return demoBanner()+heading("Оффер в Дубае","Senior C++ Software Engineer · HFT",dl())+formatBar()+
  '<section class="hr-offer" aria-label="Рекомендация по офферу"><div><p class="offer-caption">Рекомендуемый фикс</p>'+
  '<strong class="offer-number">'+esc(displayRange(d.offer.rounded||d.offer.values,d.currency)||d.offer.reason)+'</strong>'+
  '<p class="offer-context">'+esc(unit)+(pkg?'':' · '+a(employer,"Доля прибыли отдельно"))+'</p></div>'+
  bonus+'</section>'+marketTable()+
  '<details class="report-details hr-detail" id="changes"><summary>Что изменилось</summary><div class="detail-body">'+movements()+changedMarkets()+collectionTable(report.collection_coverage)+'</div></details>';
}
function numRate(n){return n.toLocaleString("ru-RU",{maximumFractionDigits:4})}
function opts(map,current,title){return '<option value="">'+title+'</option>'+Object.entries(map).map(([v,s])=>'<option value="'+esc(v)+'" '+(current===v?"selected":"")+'>'+esc(s)+'</option>').join("")}
function matchesRange(row,range){
 if(!range)return true;
 const {low,high}=row;
 const valid=[low,high].filter(n=>n!=null).every(n=>Number.isFinite(n)&&n>0);
 const priced=valid&&(low!=null||high!=null)&&(low==null||high==null||low<=high);
 if(range==="priced")return priced;
 if(range==="none")return !priced;
 if(!priced)return false;
 if(range==="one")return low==null||high==null;
 if(range==="ceiling")return low==null;
 if(range==="floor")return high==null;
 if(range==="fixed")return low===high;
 return range==="both"&&low!=null&&high!=null&&low<high;
}
function selectedJobs(){
 const p=route(), decision=decisionFilter(p);
 const normalize=value=>value.normalize("NFKC").toLocaleLowerCase("ru").replace(/ё/g,"е").replace(/с(?=\+\+)/g,"c");
 const change=p.get("change"),changed=change?new Set(changesByType()[change]||[]):null;
 const terms=normalize(p.get("q")||"").trim().split(/\s+/).filter(Boolean);
 const participants=new Set(Object.values(report.display.markets).flatMap(m=>m.ids));
 const rank=row=>participants.has(row.id)||row.included?0:report.display.rows[row.id].values.some(v=>v!=null)?1:matchesRange(row,"priced")?2:3;
 return report.rows.filter(row=>{
  if(p.get("market")&&row.market!==p.get("market"))return false;
  if(changed&&!changed.has(row.id))return false;
  if(p.get("scope")==="plan"&&!participants.has(row.id))return false;
  if(p.get("scope")==="calc"&&!row.included)return false;
  if(decision==="review"&&!row.pending_review||decision==="clarification"&&!row.clarification)return false;
  if(p.get("rel")&&row.relevance!==p.get("rel")||p.get("status")&&row.status!==p.get("status"))return false;
  if(!matchesRange(row,p.get("range")))return false;
  if(p.get("pay")==="package"?!report.display.rows[row.id].package:p.get("pay")&&(row.pay||"unspecified")!==p.get("pay"))return false;
  const searchable=normalize([row.role,row.company,row.location,locationName(row.location),mr[row.market],row.id].join(" "));
  return terms.every(term=>searchable.includes(term));
 }).sort((a,b)=>rank(a)-rank(b)||Number(b.status==="active")-Number(a.status==="active")||
  (b.published||"").localeCompare(a.published||"")||a.company.localeCompare(b.company,"ru")||a.id.localeCompare(b.id));
}
function decisionFilter(params){
 const decision=params.get("decision")||params.get("scope");
 return ["review","clarification"].includes(decision)?decision:"";
}
function jobRows(){
 const rs=selectedJobs(),p=route(),scope=p.get("scope");
 const hasFilters=["q","market","scope","decision","range","status","rel","pay","change"].some(k=>p.get(k));
 const ads=n=>reportCount(n,"объявление","объявления","объявлений");
 let title=ads(rs.length);
 if(scope==="calc")title=reportCount(rs.length,"оклад","оклада","окладов")+" в сравнении";
 if(scope==="plan")title=vacancies(rs.length)+" в ориентире";
 if(Object.hasOwn(changeNames,p.get("change")))title+=" · "+changeNames[p.get("change")].toLowerCase();
 const selection=scope==="plan" && !["q","decision","range","status","rel","pay","change"].some(k=>p.get(k)) &&
  report.display.markets[p.get("market")]?.selection;
 let explanation="";
 if(selection){
  title+=" · "+num(selection.priced)+" с опубликованной суммой";
  explanation=Object.entries({archive:"Архивные вакансии исключены",role:"Другой профиль роли",geography:"Другой рынок найма",conditions:"Недостаточно сопоставимых данных"})
   .filter(([key])=>selection[key]).map(([key,label])=>label+" — "+num(selection[key])).join(" · ");
 }
 const reset=hasFilters?'<button type="button" class="soft clear-filters" data-reset-jobs>Сбросить фильтры</button>':'';
 const packages=p.get("pay")==="package";
 const rows=rs.map(r=>{
  const salary=report.display.rows[r.id], q=packages?salary.package:salary;
  const openUpper=r.upper_open && (!packages || (r.pay==="total" || !r.total_target));
  const amount=displayRange(q.rounded||q.values,"",openUpper);
  const status=r.status==="archived"?"В архиве":r.status==="unknown"?"Набор не подтверждён":"";
  const detail=[hiringScope[r.scope],status].filter(Boolean).join(" · ");
  const kind=[packages?q.label:r.pay==="unspecified"?"Состав оплаты не уточнён":pay[r.pay],q.note].filter(Boolean).join(" · ");
  const currencyOnly=!packages && !amount && displayRange(q.fx_rounded||q.fx_only,report.display.currency,r.upper_open);
  const originalPeriod={month:"в месяц",year:"в год"}[r.period]||"период не указан";
  const context=currencyOnly?'<small>По курсу · '+esc([currencyOnly,r.period==="unknown"?"":originalPeriod,tax[r.tax]&&r.tax!=="unknown"?tax[r.tax]:""].filter(Boolean).join(" · "))+'</small>':'';
  return '<tr data-id="'+esc(r.id)+'"><td class="job-name"><a class="cardlink" href="'+href({...Object.fromEntries(route()),job:r.id,snapshot:report.id})+'">'+esc(r.role)+'</a><small class="job-company">'+esc(r.company)+'</small></td>'+
   '<td class="job-location">'+esc(locationName(r.location))+(detail?'<small>'+esc(detail)+'</small>':'')+'</td>'+
   '<td class="job-pay">'+(amount?'<strong>'+esc(amount)+'</strong><small><span class="mobile-pay-unit">'+esc(report.display.unit)+' · </span>'+esc(kind)+'</small>':
    '<span class="no-comparison">'+esc(q.reason)+'</span>'+context)+'</td></tr>';
 }).join("");
 return '<div class="jobs-result"><p class="tablestat" role="status">'+title+'</p>'+reset+'</div>'+(explanation?'<p class="selection-note">'+esc(explanation)+'</p>':'')+
  (rs.length?'<div class="jobs-list-wrap"><table class="jobs-table"><thead><tr><th scope="col">Роль и компания</th><th scope="col">Локация</th><th scope="col">'+
   esc((packages?"Пакет · ":"")+report.display.unit)+'</th></tr></thead><tbody>'+rows+'</tbody></table></div>':
   '<div class="empty"><h2>'+(hasFilters?'Вакансий по этим условиям нет':'В этом снимке нет вакансий')+'</h2></div>');
}
function jobs(){
 const p=route(),scope=p.get("scope"),panel=p.get("filters")==="1";
 const filter=(key,map,title)=>'<select data-filter="'+key+'" aria-label="'+title+'">'+opts(map,key==="decision"?decisionFilter(p):p.get(key),title)+'</select>';
 const changes=Object.fromEntries(Object.entries(changesByType()).filter(([,ids])=>ids.length).map(([k])=>[k,changeNames[k]]));
 const secondary={};if(report.ledger||report.rows.some(r=>r.pending_review))secondary.review="На проверке";
 if(report.rows.some(r=>r.clarification))secondary.clarification="Нужны сведения";
 return demoBanner()+heading("Вакансии","")+formatBar()+
 '<section class="jobs-section"><div class="filterbar"><label class="search-wrap"><svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="10" cy="10" r="6.5"/><path d="m15 15 5 5"/></svg><input id="q" type="search" placeholder="Роль, компания или город" aria-label="Поиск вакансий" value="'+esc(p.get("q"))+'"></label>'+
 filter("market",mr,"Все рынки")+'<select id="job-sample" aria-label="Выборка">'+opts({priced:"С оплатой",plan:"В ориентире найма",calc:"Полные оклады"},scope||(p.get("range")==="priced"?"priced":""),"Все вакансии")+'</select>'+
 '<button id="extra-toggle" class="btn" aria-expanded="'+panel+'" aria-controls="extra-filters" type="button">Ещё фильтры <span class="filter-num"></span><span class="chev" aria-hidden="true"></span></button></div>'+
 '<div class="extra-filters" id="extra-filters" '+(panel?'':'hidden')+'>'+
 filter("range",{priced:"Есть сумма",both:"Две суммы",one:"Одна граница",ceiling:"Только до",floor:"Только от",fixed:"Одна сумма",none:"Без суммы"},"Любая оплата")+
 filter("pay",{...pay,package:"Сумма бонуса или пакета"},"Любой состав оплаты")+filter("status",stat,"Все статусы")+filter("rel",rel,"Все типы ролей")+
 (Object.keys(changes).length?filter("change",changes,"Любые изменения"):'')+
 (Object.keys(secondary).length?filter("decision",secondary,"Любое решение"):'')+
 '</div><div id="jobrows">'+jobRows()+'</div></section>';
}
function setDrawerOpen(open){
 document.body.style.overflow=open?"hidden":"";
 for(const selector of [".shell",".sidebar",".skip"])document.querySelector(selector).inert=open;
}
function drawer(){
 const id=route().get("job"), overlay=document.querySelector("#overlay");
 overlay.replaceChildren();
 const open=Boolean(id);
 setDrawerOpen(open);
 if(!open)return;

 const row=report.rows.find(item=>item.id===id);
 const section=(title,body)=>body?'<section class="drawer-section"><h3>'+esc(title)+'</h3>'+body+'</section>':'';
 const paragraph=value=>value?'<p>'+esc(value)+'</p>':'';
 const link=(url,label)=>{
  try{
   if(!["https:","http:"].includes(new URL(url).protocol))return "";
  }catch{return ""}
  return a(url,label);
 };
 let contents="";
 if(row){
  const r=row, paid=r.low!=null||r.high!=null;
  const source=r.salary_url||r.url, check=r.verification;
  const outdated=r.salary_last_confirmed&&["closed","unavailable","unconfirmed"].includes(check?.outcome);
  const original=link(source,"Открыть источник");
  const posts=(r.telegram_posts?.length?r.telegram_posts:r.telegram_post_url?[{url:r.telegram_post_url,channel:r.telegram_channel,date:r.telegram_date,edited:r.telegram_edited,provenance:r.salary_provenance,quote:r.telegram_quote||r.quote}]:[])
   .filter(post=>/^https:\/\/t\.me\//.test(post.url));
  const payPost=posts.find(post=>post.url===source);
  const postMeta=post=>[post.channel?"@"+post.channel.replace(/^@/,""):"Telegram",post.date?datefmt(post.date):"",post.edited?"пост изменён":""].filter(Boolean).join(" · ");
  const excerpt=r.quote?.match(/CHF\s*[\d'’ ,]+\s*[-–—]\s*[\d'’ ,]+(?:\s+per year)?/)?.[0].trim()||r.quote||"";
  const stale=["closed","unavailable","unconfirmed"].includes(check?.outcome);
  const analysis=stale?"":r.review_note||r.rationale||"";
  const sentences=typeof Intl.Segmenter==="function"?[...new Intl.Segmenter("ru",{granularity:"sentence"}).segment(analysis)].map(part=>part.segment):[analysis];
  const excerpted=sentences.slice(0,2).join("").trim();
  const brief=excerpted.replace(/\bgross base\b/gi,"оклад до налогов");
  const relatedVersions=(r.possible_versions||[]).map(url=>link(url,"Похожая публикация")).filter(Boolean);
  const decision=([...new Set([r.included?"":r.effect,r.clarification,brief].filter(Boolean))].map(paragraph).join("")||paragraph(r.effect))+
   (relatedVersions.length?'<p>Независимость найма не подтверждена. '+relatedVersions.join(" · ")+'</p>':'');
  const planningNote=planningMembership(r);
  const archiveExcluded=report.excluded_archive_ids?.includes(r.id);
  const membership=archiveExcluded?"Вне текущего ориентира":planningNote?"Основание расчёта":report.planning_ranges&&!r.pending_review?(r.included?"В сравнении окладов":"Вне сравнения окладов"):
   r.included?"В расчёте":r.pending_review?"На проверке":"Вне расчёта";

  const shown=report.display?.rows[r.id], amount=shown && displayRange(shown.rounded||shown.values,report.display.currency,r.upper_open);
  const reason=shown?.reason||"";
  const salaryUnit=({year:"в год",month:"в месяц"}[r.period]||"период не указан");
  const asPublished=amount && r.currency===report.display.currency && r.period===report.display.period && r.tax===report.display.basis && [r.low,r.high].every((v,i)=>v===(shown.rounded||shown.values)[i]);
  const pkg=shown?.package;
  const packageAmount=pkg && displayRange(pkg.rounded||pkg.values,report.display.currency);
  const packageUnit=(report.display.period==="year"?"в год":"в месяц")+" "+tax[report.display.basis].toLowerCase();
  const packageLine=pkg && r.pay!=="total"?pkg.label+" · "+(packageAmount?packageAmount+" "+packageUnit:pkg.reason):"";
  let bonusText=(r.bonus||"").replace(/^Условия из источника:\s*/i,"").trim();
  if(bonusText===excerpt.trim() || /^(?:Не раскрыт[ао]?\.?|Не извлечён из API\.?|Размер и условия публикация не раскрывает\.|Нет сведений\.?)$/i.test(bonusText))bonusText="";
  const originalTerms=paid && !asPublished?'<p class="original-terms"><span>В объявлении</span> '+esc(rateText(r))+' · '+esc(payBasis(r))+'</p>':"";
  const fxOnly=paid && !amount && r.currency!==report.display?.currency && shown?.fx_only?.some(v=>v!=null)?
   '<p class="meta">По курсу отчёта · '+esc(displayRange(shown.fx_rounded||shown.fx_only,report.display.currency,r.upper_open))+' · '+esc(salaryUnit)+' · '+esc(tax[r.tax]||tax.unknown)+'</p>':"";
  const comparisonAmount=amount?(asPublished?'<span class="amount-origin">В объявлении</span>':'')+'<strong>'+esc(amount)+'</strong><small>'+esc([report.display.unit,pay[r.pay],shown.note].filter(Boolean).join(" · "))+'</small>':
   '<strong>'+esc(reason||"Оплата не раскрыта")+'</strong>';
  const sources=[];
  const related=[...new Set([r.url,...(r.links||[])])].filter(url=>url&&url!==source&&url!==check?.url&&!posts.some(p=>p.url===url));
  for(const url of related){
   let host;
   try{host=new URL(url).hostname}catch{continue}
   const anchor=link(url,host);if(anchor)sources.push(anchor);
  }
  for(const post of posts.filter(p=>p!==payPost)){
   sources.push(link(post.url,postMeta(post))+(post.quote?'<blockquote>'+esc(post.quote)+'</blockquote>':''));
  }
  let verification="";
  if(check){
   verification+='<p><strong>'+esc(check.label)+'</strong> · '+esc(updateTime(check.observed_at||check.attempted))+' МСК</p>'+paragraph(check.reason);
   if(check.quote&&check.quote.trim()!==excerpt.trim())verification+='<blockquote>'+esc(check.quote)+'</blockquote>';
   if(check.url&&check.url!==source)verification+=link(check.url,"Проверенная публикация");
   if(check.history?.length>1)verification+='<ul>'+check.history.slice(0,-1).map(event=>'<li>'+esc(updateTime(event.at))+' · '+esc(event.reason)+'</li>').join("")+'</ul>';
  }
  const history=r.pay_history?.length>1?'<ol>'+r.pay_history.map(item=>'<li>'+datefmt(item.seen)+' · '+esc(rateText(item))+' · '+esc(payBasis(item))+' · '+link(item.url,"Источник")+'</li>').join("")+'</ol>':"";
  const moreReasons=[...new Set([r.review_note,r.rationale].filter(note=>note&&note!==excerpted))];
  const past=stale&&moreReasons.length?'<p class="meta">Обоснование предыдущего снимка</p>':"";
  const references=verification+past+moreReasons.map(paragraph).join("")+paragraph(r.notes)+(sources.length?'<ul class="source-list">'+sources.map(item=>'<li>'+item+'</li>').join("")+'</ul>':"");
  const dates=[];
  if(r.published)dates.push("Опубликована "+datefmt(r.published));
  if(!check&&r.checked)dates.push("Проверена "+datefmt(r.checked));
  const first=datefmt(r.first_seen),last=datefmt(r.last_seen),checked=datefmt(check?.observed_at||check?.attempted||r.checked);
  if(r.first_seen&&first!==last&&first!==datefmt(r.published))dates.push("В реестре с "+first);
  if(r.last_seen&&last!==checked)dates.push("Последнее наблюдение "+last);

  contents='<h2 id="jobtitle">'+esc(r.role)+'</h2><p class="desc">'+esc([r.company,locationName(r.location),hiringScope[r.scope]].filter(Boolean).join(" · "))+'</p>'+
   '<div class="source-amount'+(amount?'':' no-amount')+'">'+comparisonAmount+
   (outdated?'<small>Последняя известная сумма на '+datefmt(r.salary_last_confirmed)+'</small>':'')+'</div>'+
   (paid?'<details class="card-format"><summary>Формат сумм</summary>'+formatBar(true)+'</details>':'')+originalTerms+fxOnly+
   '<div class="source-actions">'+original+'<button type="button" class="soft copy-card" id="copy" title="Скопировать ссылку на карточку" aria-label="Скопировать ссылку на карточку">'+icon("link")+'</button></div>'+
   (excerpt?'<blockquote>'+esc(excerpt)+'</blockquote>':'')+
   (payPost?'<p class="meta">'+esc(payPost.provenance||"Оплата указана в посте рекрутера.")+' '+esc(postMeta(payPost))+'</p>':'')+
   section("Бонус и полный пакет",paragraph(packageLine)+paragraph(bonusText))+
   section(membership,archiveExcluded?paragraph("Учитываются только открытые вакансии."):planningNote?(planningNote+paragraph(r.clarification)):decision)+
   section("История оплаты",history)+
   (references?'<details class="card-evidence"><summary>Источники и проверка</summary><div>'+references+'</div></details>':'')+
   (dates.length?'<p class="card-foot">'+esc(dates.join(" · "))+'</p>':'');
 }else{
  contents='<h2 id="jobtitle">Вакансия не найдена в этом снимке</h2><button class="btn" type="button" data-close>К списку вакансий</button>';
 }
 const lastCheck=row?.verification;
 const status=lastCheck?.label?lastCheck.label+" · "+datefmt(lastCheck.observed_at||lastCheck.attempted):
  row?.status==="unknown"?"Статус не подтверждён":stat[row?.status]||"";
 overlay.innerHTML='<div class="scrim" data-close></div><section class="drawer" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="jobtitle"><div class="drawerhead"><span class="drawer-context">'+esc(status)+'</span><button type="button" class="iconbtn" data-close aria-label="Закрыть карточку">'+icon("close")+'</button></div>'+contents+'</section>';
 overlay.querySelector("button").focus({preventScroll:true});
 overlay.querySelectorAll("[data-close]").forEach(el=>el.onclick=closeDrawer);
 const copy=overlay.querySelector("#copy");
 if(copy)copy.onclick=async()=>{
  try{await navigator.clipboard.writeText(sharedReportUrl(joburl(id)));toast("Ссылка скопирована")}
  catch{toast("Ссылку можно скопировать из адресной строки")}
 };
}
function closeDrawer(){
 const p=route();
 if(history.state?.cardFromList){history.back();return}
 const rowId=p.get("job");
 p.delete("job");history.replaceState(history.state,"","#"+p);
 load().then(()=>{
  if(route().has("job"))return;
  const target=document.querySelector('[data-id="'+CSS.escape(rowId)+'"] a')||document.querySelector("#q")||document.querySelector("#main");
  target?.focus({preventScroll:true});
  if(target&&target.getBoundingClientRect().top>=innerHeight)target.scrollIntoView({block:"center"});
 });
}
function wireJobs(){
 const q=document.querySelector("#q"),panel=document.querySelector("#extra-filters"),button=document.querySelector("#extra-toggle"),sample=document.querySelector("#job-sample");
 function sync(){
  const p=route(),n=["status","rel","pay","change"].filter(k=>p.get(k)).length+(decisionFilter(p)?1:0)+
   (p.get("range") && (p.get("range")!=="priced"||p.has("scope"))?1:0);
  button.querySelector(".filter-num").textContent=n?"("+num(n)+")":"";
  const swiss=document.querySelector("main .swiss-setting");
  if(swiss)swiss.hidden=Boolean(p.get("market") && p.get("market")!=="CH");
  sample.value=["plan","calc"].includes(p.get("scope"))?p.get("scope"):(p.get("range")==="priced"?"priced":"");
  if(q.value!==(p.get("q")||""))q.value=p.get("q")||"";
  document.querySelectorAll("[data-filter]").forEach(el=>{
   el.value=(el.dataset.filter==="decision"?decisionFilter(p):p.get(el.dataset.filter))||"";
  });
 }
 function write(values){
  const p=route();
  if(["review","clarification"].includes(p.get("scope"))){
   p.set("decision",p.get("scope"));p.delete("scope");
  }
  for(const [k,v] of Object.entries(values)){if(v)p.set(k,v);else p.delete(k)}
  history.replaceState(null,"","#"+p);sync();
  const next=document.createElement("template");next.innerHTML=jobRows();
  const current=document.querySelector("#jobrows");
  current.querySelector("[role=status]").textContent=next.content.querySelector("[role=status]").textContent;
  const previousReset=current.querySelector("[data-reset-jobs]"),newReset=next.content.querySelector("[data-reset-jobs]");
  if(!previousReset&&newReset)current.querySelector(".jobs-result").append(newReset);
  if(previousReset&&!newReset)previousReset.remove();
  current.lastElementChild.replaceWith(next.content.lastElementChild);
 }
 button.onclick=()=>{
  panel.hidden=!panel.hidden;button.setAttribute("aria-expanded",String(!panel.hidden));write({filters:panel.hidden?null:"1"});
 };
 panel.onkeydown=e=>{if(e.key==="Escape"){e.preventDefault();button.click();button.focus();}};
 q.oninput=()=>write({q:q.value});
 sample.onchange=()=>{
  const value=sample.value;
  write({scope:value==="plan"||value==="calc"?value:null,range:value==="priced"?"priced":route().get("range")==="priced"?null:route().get("range")});
 };
 document.querySelectorAll("[data-filter]").forEach(el=>el.onchange=()=>write({[el.dataset.filter]:el.value}));
 sync();
 document.querySelector("#jobrows").onclick=e=>{
  if(e.target.closest("[data-reset-jobs]")){
   write({q:null,market:null,range:null,status:null,rel:null,scope:null,decision:null,pay:null,change:null});
   q.focus();return;
  }
  const tr=e.target.closest("[data-id]");
  if(!tr||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||e.button!==0)return;
  e.preventDefault();
  const url=tr.querySelector("a").getAttribute("href");
  history.replaceState({listJob:tr.dataset.id,listY:scrollY},"");
  history.pushState({cardFromList:true},"",url);load();
 };
}

function renderNav(page,snapshot,view){
 document.querySelector("#nav").innerHTML=Object.entries(labels).map(([k,v])=>'<a class="navlink '+(k===page?"active":"")+'" '+
  (k===page?'aria-current="page"':'')+' href="'+href({page:k,snapshot,view})+'">'+v+'</a>').join("");
}
async function load(){
 const seq=++loadCounter,p=route(),page=Object.hasOwn(labels,p.get("page"))?p.get("page"):"overview";
 const sid=page==="update"?null:p.get("snapshot"),view=isPreviewId(sid)?p.get("view"):null;
 const reportKey=(id,token)=>[area(),id||"latest",token||""].join(":");
 const key=reportKey(sid,view),was=lastPage;
 if(was && was!==page){clearTimeout(toast.timer);document.querySelector("#notice").replaceChildren();}
 const main=document.querySelector("#main"),status=document.querySelector("#topstatus");
 const needsFocus=!!was&&(was!==page||lastBase!==key)&&!p.get("job");
 document.title=labels[page]+" · Spectral Technologies";
 renderNav(page,p.get("snapshot"),p.get("view"));
 try{
  if(lastBase!==key||!report||page==="update"||was==="update"){
   status.hidden=true;
   document.querySelector("#overlay").replaceChildren();
   setDrawerOpen(false);
   main.innerHTML='<p role="status">Загружаем данные…</p>';
   const params=new URLSearchParams();
   if(sid)params.set("id",sid);
   if(page!=="update")addFormat(params);
   if(view)params.set("view",view);
   const value=await api("/api/report?"+params);
   if(seq!==loadCounter)return;
   report=value;lastBase=key;wantedFormat=payFormat;formatRequest++;
  }
  const resolvedId=String(report.id),resolvedView=isPreviewId(resolvedId)?report.view||null:null;
  if(page!=="update"&&!report.bootstrap&&(sid!==resolvedId||p.get("view")!==resolvedView)){
   p.set("snapshot",resolvedId);
   if(resolvedView)p.set("view",resolvedView);else p.delete("view");
   history.replaceState(history.state,"","#"+p);
   lastBase=reportKey(resolvedId,resolvedView);
   renderNav(page,resolvedId,resolvedView);
  }
  if(page!=="update" && payFormat.archive==="0" && !new URLSearchParams(location.search).has("archive")){
   const url=new URL(location.href);
   addFormat(url.searchParams);
   history.replaceState(history.state,"",url);
  }
  const archived=!report.preview&&report.history?.length&&String(report.history[0].id)!==String(report.id);
  const stage=report.preview?"Черновик":(archived?"Архив № ":"Опубликован № ")+num(report.id);
  const lastLink=archived?'<a href="'+hash({area:area(),page:"overview"})+'">К текущему отчёту</a>':"";

  const asof=new Date(report.asof+"T12:00:00").toLocaleDateString("ru-RU",{day:"numeric",month:"long",year:"numeric"}).replace(" г.","");
  status.hidden=page==="update"||Boolean(report.bootstrap)||Boolean(report.ledger);
  const period=report.month!==report.asof.slice(0,7)?' · '+mon(report.month):'';
  status.innerHTML=status.hidden?'':'<span>'+esc(stage+period)+'</span><time datetime="'+esc(report.asof)+'">'+esc(asof)+'</time>'+lastLink;
  lastPage=page;
  if(page==="overview"||page==="jobs")renderPayPage(page);
  if(page==="update"){await updateScreen();if(seq!==loadCounter)return}
  drawer();
  if(page==="jobs"&&!p.get("job")&&history.state?.listJob){
   const target=document.querySelector('[data-id="'+CSS.escape(history.state.listJob)+'"] a');
   window.scrollTo(0,history.state.listY);(target||main).focus({preventScroll:true});
  }else if(needsFocus){
   window.scrollTo(0,0);main.focus({preventScroll:true});
  }
 }catch(e){
  if(seq!==loadCounter)return;
  document.querySelector("#overlay").replaceChildren();
  setDrawerOpen(false);
  status.hidden=true;lastBase="";lastPage=page;
  main.innerHTML='<section><h1>Не удалось открыть отчёт</h1><p>'+esc(e.message)+'</p><div class="actions">'+
   '<button class="btn" id="retry-report" type="button">Попробовать снова</button>'+
   (sid?'<a href="'+hash({page:"overview",area:area()})+'">К текущему отчёту</a>':'')+'</div></section>';
  main.querySelector("#retry-report").onclick=load;
  main.focus({preventScroll:true});
 }
}
window.addEventListener("hashchange",load);
window.addEventListener("keydown",event=>{
 const dialog=document.querySelector(".drawer");
 if(!dialog||event.defaultPrevented)return;
 if(event.key==="Escape"){
  event.preventDefault();
  if(!event.repeat)closeDrawer();
  return;
 }
 if(event.key!=="Tab")return;
 const focusable=[...dialog.querySelectorAll("a[href],button:not(:disabled),input:not(:disabled),select:not(:disabled),summary")].filter(el=>{
  const closed=el.closest("details:not([open])");
  return el.getClientRects().length&&(!closed||el===closed.querySelector(":scope > summary"));
 });
 const first=focusable[0],last=focusable.at(-1);
 if(!dialog.contains(document.activeElement)||document.activeElement===(event.shiftKey?first:last)){
  event.preventDefault();(event.shiftKey?last:first)?.focus();
 }
});
window.addEventListener("DOMContentLoaded",()=>{
 document.querySelector(".skip").addEventListener("click",event=>{
  event.preventDefault();
  document.querySelector("#main").focus();
 });
 load();
});

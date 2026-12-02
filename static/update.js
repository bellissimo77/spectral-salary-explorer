/* Each area has its own draft and immutable snapshot history. */
const updateStatus = {
  ready: "Готова", approved: "Подтверждена", review: "На проверке",
  duplicate: "Точный дубль", excluded: "Исключена"
};
const updateFields = {
  tax: ["Сумма до или после налогов", {unknown:"Не подтверждено",gross:"До налогов (gross)",net:"На руки (net)"}],
  pay: ["Состав оплаты", {base:"Оклад",total:"Полная компенсация",unspecified:"Не установлен"}],
  low: ["Нижняя граница", "number"], high: ["Верхняя граница", "number"],
  currency: ["Валюта", {RUB:"RUB",GBP:"GBP",CHF:"CHF",USD:"USD",EUR:"EUR",AED:"AED"}],
  period: ["Период", {month:"За месяц",year:"За год",unknown:"Период не указан"}],
  status: ["Статус вакансии", {active:"Открыта", archived:"В архиве",unknown:"Не подтверждён"}],
  relevance: ["Соответствие роли", {direct:"Прямой аналог",adjacent:"Смежная роль",context:"Контекст"}],
  checked: ["Дата проверки", "date"], published: ["Дата публикации", "date"],
  role: ["Должность", "text"], company: ["Компания или рекрутер", "text"],
  market: ["Рынок", {UK:"Лондон",CH:"Швейцария",RU:"Россия"}],location:["Локация", "text"],
  url: ["Первоисточник", "url"], scope: ["География и источник", {local:"Локальный рынок",international_remote:"Международная удалёнка",relocation:"Релокация",multiple_locations:"Несколько городов или стран",unspecified:"География не уточнена",historical:"Историческая публикация",same_employer:"Собственный найм"}],
  clarification: ["Что ещё уточнить", "long"], quote: ["Цитата с суммой", "long"], bonus: ["Бонус", "long"], rationale: ["Обоснование релевантности", "long"]
};
function updateTime(iso) {
  if (!iso) return "Ещё не запускался";
  const time = new Date(iso);
  return Number.isNaN(time.getTime()) ? String(iso) : time.toLocaleString("ru-RU", {timeZone:"Europe/Moscow",day:"2-digit",month:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit"});
}
function updateMonth(m) {
  const d = new Date(m+"-01T12:00:00Z");
  return Number.isNaN(d.getTime()) ? m : d.toLocaleString("ru-RU", {month:"long",year:"numeric"});
}
function updateNext(m) {
  const d = new Date(m+"-01T12:00:00Z");
  d.setUTCMonth(d.getUTCMonth()+1);
  return d.toISOString().slice(0,7);
}
function updateField(key, data) {
  const [label,type] = updateFields[key], value = data[key] ?? "";
  let control;
  if (typeof type==="object") {
    const choices = {...type};
    if (!(value in choices)) choices[value] = value || "Не указано";
    control = '<select name="'+key+'">'+Object.entries(choices).map(([v,t])=>'<option value="'+esc(v)+'"'+(v===String(value)?' selected':'')+'>'+esc(t)+'</option>').join("")+'</select>';
  } else if (type==="long") {
    control = '<textarea rows="2" name="'+key+'">'+esc(value)+'</textarea>';
  } else {
    control = '<input name="'+key+'" class="field" type="'+type+'" '+(type==="number"?'step="any" ':'')+'value="'+esc(value)+'">';
  }
  return '<label class="control">'+label+control+'</label>';
}
function updateEntry(e) {
  const d=e.data, conflict=e.state==="review"||e.state==="duplicate";
  const editable=!e.issues.some(issue=>issue.startsWith("Дубль опубликованной"));
  const url=d.salary_url||d.url;
  const source=/^https?:\/\//i.test(String(url||""))?a(url,"Открыть источник"):"";
  const original=d.low!=null||d.high!=null?"В объявлении "+rateText(d)+" · "+payBasis(d):"Оплата не раскрыта";
  const sourceLine=[esc(original),source].filter(Boolean).join(" · ");
  return '<details class="reviewrow" data-entry="'+e.id+'"><summary><span><strong>'+
    esc(d.role||"Вакансия без названия")+'</strong><small>'+esc(d.company||"Компания не указана")+
    '</small></span><span class="entry-status">'+esc(updateStatus[e.state]||e.state)+'</span></summary>'+
    '<div class="entry-body">'+(e.issues.length?'<ul class="issue-list">'+e.issues.map(x=>'<li>'+esc(x)+'</li>').join("")+'</ul>':'')+
    '<p class="entry-evidence">'+sourceLine+'</p>'+(d.quote?'<blockquote>'+esc(d.quote)+'</blockquote>':'')+
    (!conflict && e.note?'<p class="entry-note">'+esc(e.note)+'</p>':'')+
    '<form data-review="'+e.id+'" novalidate>'+
    (editable?'<details class="edit-fields" '+(conflict && d.tax==="unknown" && (d.low!=null||d.high!=null)?"open":"")+'><summary>Уточнить условия оплаты</summary>'+
      '<div class="reviewgrid">'+["tax","pay"].map(k=>updateField(k,d)).join("")+'</div></details>'+
      '<details class="edit-fields"><summary>Другие поля вакансии</summary><div class="reviewgrid">'+
      Object.keys(updateFields).filter(k=>k!=="tax"&&k!=="pay").map(k=>updateField(k,d)).join("")+'</div></details>':'')+
    '<label class="control">Причина решения<textarea name="reason" required rows="2">'+esc(e.note||"")+'</textarea></label>'+
    '<p data-form-error class="error" role="alert"></p><div class="actions">'+
    (editable?'<button class="btnprimary" type="submit" value="approve">Подтвердить</button>':'')+
    '<button class="btn" type="submit" value="exclude">Исключить</button></div></form>'+
    '<details class="raw-entry"><summary>Исходная запись</summary><p class="meta">'+esc(e.batch)+' · строка '+esc(e.line)+
    '</p><pre>'+esc(JSON.stringify(e.raw,null,2))+'</pre></details></div></details>';
}
function updateImport(demo, selectedArea) {
  return '<details class="update-disclosure" id="update-import"><summary>Импорт вакансий</summary>'+
    '<div class="update-disclosure-body"><div id="update-drop"><p>CSV в UTF-8 или первый лист XLSX, до 8 МБ.</p>'+
    '<div class="actions"><button type="button" class="btn" data-action="choose">Выбрать файл</button>'+
    '<input id="update-file" class="hidden" type="file" accept=".csv,.xlsx">'+
    '<a href="/examples/template.csv?area='+selectedArea+'" download>Скачать шаблон CSV</a></div></div>'+
    (demo?'<div class="actions demo-import"><button type="button" class="btn" data-action="demo">Загрузить учебный пакет</button>'+
      '<a href="/examples/demo.csv?area=demo" download>Учебный CSV</a></div>':'')+
    '<p id="update-import-error" data-form-error class="error" role="alert"></p></div></details>';
}
function updateHistory(s) {
  const publications=s.history.filter(v=>!v.bootstrap);
  if(!publications.length)return '<p>Публикаций пока нет.</p>';
  return publications.map(v=>'<div class="update-history-line"><div><strong>'+esc(updateMonth(v.month))+
      '</strong><small>'+esc(updateTime(v.created))+' МСК · №'+esc(v.id)+'</small></div>'+
      '<a href="'+href({page:"overview",snapshot:v.id})+'">Открыть отчёт</a></div>').join("");
}
function updateFeedRow(feed) {
  const states = {
    changes:"Есть изменения", no_new:"Без новых объявлений", unavailable:"Источник недоступен",
    format:"Изменился формат", legacy:"Последняя проверка", idle:"Ожидает сбора"
  };
  const error = ["unavailable","format"].includes(feed.outcome);
  const isFx = feed.source==="cbr" || (feed.label||"").includes("Банк России");
  const count = v => Number.isInteger(v) ? v.toLocaleString("ru-RU") : "—";
  const outcome = isFx && ["no_new","changes"].includes(feed.outcome) ? "Курс получен" : states[feed.outcome] || "Проверено";
  return '<div class="feed-row"><div class="feed-name"><strong>'+esc(feed.label||feed.source)+'</strong><small>'+
    (feed.last_success?'Успешный сбор '+esc(updateTime(feed.last_success))+' МСК':'Успешных сборов пока нет')+'</small></div>'+
    '<div class="feed-result"><span class="'+(error?'error-state':'')+'">'+esc(outcome)+'</span>'+
    (!isFx&&feed.viewed!=null?'<small>Новых с оплатой за месяц · '+count(feed.month_priced)+'</small>':'')+
    (error&&feed.detail?'<small>'+esc(feed.detail)+'</small>':'')+'</div></div>';
}
function updateSourceList(s,coverage,snapshot) {
  const feeds=s.feed_metrics||[];
  const errors=feeds.filter(f=>["unavailable","format"].includes(f.outcome)).length;
  const sources=(s.collection?.detail?'<p class="meta">'+esc(s.collection.detail)+'</p>':'')+
    (s.schedule?.daily_next?'<p class="meta">Следующий сбор — '+esc(updateTime(s.schedule.daily_next))+' МСК</p>':'')+
    (feeds.length?feeds.map(updateFeedRow).join(""):'<p>Сборов пока не было.</p>')+
    (s.has_collection?'<p><a href="'+href({page:"jobs",snapshot:"collection"})+'">Открыть собранные вакансии</a></p>':'');
  const panels=[["sources","Источники",sources],["log","Действия",updateLogs(s)],["history","Публикации",updateHistory(s)]];
  return '<details class="update-disclosure update-sources"><summary>Источники и журнал'+
    (errors?' <span class="detail-note">С ошибками: '+errors+'</span>':'')+'</summary><div class="update-disclosure-body">'+
    collectionTable(coverage,snapshot)+'<div class="journal-tabs" role="tablist" aria-label="Источники и журнал">'+
    panels.map(([id,label],i)=>'<button type="button" role="tab" id="tab-'+id+'" aria-controls="panel-'+id+'" aria-selected="'+(i===0)+'" tabindex="'+(i===0?0:-1)+'">'+label+'</button>').join("")+'</div>'+
    panels.map(([id,,content],i)=>'<div class="journal-panel" role="tabpanel" tabindex="0" aria-labelledby="tab-'+id+'" id="panel-'+id+'"'+(i?' hidden':'')+'>'+content+'</div>').join("")+'</div></details>';
}
function updateMetrics(s,unresolved) {
  const feeds=s.feed_metrics||[];
  const attempts=feeds.map(f=>f.attempted).filter(Boolean).sort();
  const monthOf=t=>new Date(t).toLocaleDateString("sv-SE",{timeZone:"Europe/Moscow"}).slice(0,7);
  const month=attempts.length?monthOf(attempts.at(-1)):null;
  const inPeriod=month?feeds.filter(f=>f.attempted && monthOf(f.attempted)===month):[];
  const total=inPeriod.reduce((a,f)=>a+(f.month_unique||0),0);
  const priced=inPeriod.reduce((a,f)=>a+(f.month_priced||0),0);
  const name=month?new Date(month+"-01T12:00:00Z").toLocaleDateString("ru-RU",{day:"numeric",month:"long"}).replace(/^\d+\s+/,""):"месяца";
  return '<div class="update-metrics"><p>С начала '+esc(name)+' — '+reportCount(total,"новая вакансия","новые вакансии","новых вакансий")+', <span>из них с оплатой '+num(priced)+'</span></p>'+
    (unresolved&&!s.read_only?'<button class="text-action" type="button" data-review-jump>':'<p>')+
    reportCount(unresolved,"запись","записи","записей")+(pluralRules.select(unresolved)==="one"?' ждёт':' ждут')+' проверки'+(unresolved&&!s.read_only?' →</button>':'</p>')+'</div>';
}
function stagingButton(draft) {
  return '<button class="btn" data-action="prepare" type="button">'+(draft?"Пересчитать черновик":"Подготовить черновик")+'</button>';
}
function updateReports(s) {
  const latest=s.history[0],draft=s.draft,ref=s.schedule?.monthly_due;
  const next=ref?'По расписанию — '+esc(updateTime(ref))+' МСК':'Следующий месяц — '+esc(updateMonth(updateNext(latest.month)));
  const publication=latest.bootstrap?'<span>Публикаций пока нет</span>':'<span class="published-label">Опубликован</span><a href="'+
    href({page:"overview",snapshot:latest.id})+'">'+esc(updateMonth(latest.month))+' · №'+esc(latest.id)+'</a>';
  const collection=latest.bootstrap&&s.has_collection?'<a href="'+href({page:"overview",snapshot:"collection"})+'">Открыть последний сбор</a>':'';
  return '<section class="update-reports" id="update-preview"><h2>Отчёт</h2><div class="report-statuses"><div class="report-state">'+publication+collection+'</div>'+
    (draft?'<div class="report-state"><span class="draft-label">Черновик</span><a href="'+href({page:"overview",snapshot:"draft"})+'">'+esc(updateMonth(draft.month))+'</a><small>'+
      reportCount(s.draft_report.n,"оклад","оклада","окладов")+' в расчёте</small></div>':'')+
    '<div class="report-action">'+(s.read_only?'':stagingButton(Boolean(draft)))+(draft?'':'<small>'+next+'</small>')+'</div></div><p class="error" data-form-error role="alert"></p></section>';
}
function updateQueue(s,ledger,latest) {
  const waiting=s.entries.filter(isUnresolved),done=s.entries.filter(e=>!isUnresolved(e));
  const pending=(ledger?.rows||[]).filter(r=>r.pending_review);
  const questions=(latest?.rows||[]).filter(r=>r.clarification);
  const questionGroup=questions.every(r=>!r.included)?" к исключённым вакансиям":" к вакансиям отчёта";
  let rows='';
  if (s.draft) rows=waiting.map(updateEntry).join("");
  else if (pending.length) rows='<p class="meta">Решения можно принять в черновике.</p>'+
    pending.map(r=>'<div class="pending-row"><a href="'+href({page:"jobs",snapshot:"collection",job:r.id})+'">'+esc(r.role)+'</a><small>'+esc(r.company)+'</small>'+
    '<p>'+esc((r.review_reasons||[]).filter(Boolean).join(" ")||(r.effect||"").replace(/^На проверке[. ]*/,''))+'</p></div>').join("");
  const queue=rows||done.length?'<section class="update-section" id="update-draft" tabindex="-1"><h2>Очередь проверки</h2>'+rows+
    (done.length?'<details class="queue-resolved"><summary>Разобранные и готовые записи · '+num(done.length)+
      '</summary><div data-resolved-entries></div></details>':'')+'</section>':'';
  return queue+(questions.length?'<details class="update-disclosure clarification-list"><summary>'+reportCount(questions.length,"вопрос","вопроса","вопросов")+questionGroup+
      '</summary><div class="update-disclosure-body">'+questions.map(r=>'<div><a href="'+href({page:"jobs",snapshot:latest.id,job:r.id})+
      '">'+esc(r.company)+' · '+esc(r.role)+'</a><p>'+esc(r.clarification)+'</p></div>').join("")+'</div></details>':'');
}
function isUnresolved(e) {return e.state==="review"||e.state==="duplicate";}
function updatePublish(s,month) {
  const blocked=s.entries.some(isUnresolved);
  return '<details class="update-disclosure" id="update-month-panel"><summary>Отчётный месяц</summary><div class="update-disclosure-body">'+
    '<form id="update-month"><label class="control">Месяц<input required type="month" name="month" min="'+esc(s.history[0].month)+'" value="'+esc(month)+'"></label>'+
    '<button class="btn" type="submit">Сохранить месяц</button><p class="error" role="alert" data-form-error></p></form></div></details>'+
    (s.draft?'<section class="update-section" id="publish-section"><h2>Публикация</h2>'+
    '<form id="update-publish">'+(s.flags.length?'<div class="flagbox"><strong>Проверьте изменения</strong><ul class="issue-list">'+
      s.flags.map(v=>'<li>'+esc(v)+'</li>').join("")+'</ul></div>':'')+
    '<label class="control">'+(s.flags.length?'Объяснение для истории':'Комментарий к публикации (необязательно)')+
    '<textarea name="reason" rows="2" '+(s.flags.length?'required':'')+'></textarea></label>'+
    (s.flags.length?'<label class="confirm"><input type="checkbox" required> Отклонения проверены</label>':'')+
    '<p data-form-error class="error" role="alert"></p><div class="actions"><button type="submit" class="btnprimary" '+(blocked?'disabled':'')+
    '>Опубликовать снимок</button>'+(blocked?'<span class="meta">Сначала разберите очередь.</span>':'')+'</div></form></section>':'');
}
function updateLogs(s) {
  return '<h3>Сборы и импорт</h3>'+(s.runs.length?s.runs.map(r=>'<div class="log-row"><strong>'+esc(r.source)+
    '</strong><small>'+esc(updateTime(r.created))+' МСК</small><p>'+esc(r.detail)+'</p></div>').join(""):'<p>Записей пока нет.</p>')+
    '<h3>Решения аналитика</h3>'+(s.audit.length?s.audit.map(a=>'<div class="log-row"><strong>'+esc({approve:"Подтверждено",exclude:"Исключено",publish:"Опубликовано"}[a.action]||a.action)+
    '</strong><small>'+esc(updateTime(a.created))+' МСК</small><p>'+esc(a.reason||"Без комментария")+'</p></div>').join(""):'<p>Решений пока нет.</p>');
}
function updateBase64(file) {
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onerror=()=>reject(new Error("Не удалось прочитать файл. Выберите его повторно."));
    reader.onload=()=>resolve(String(reader.result).split(",")[1]);
    reader.readAsDataURL(file);
  });
}
function collectionMessage(run) {
  if (!run) return "";
  switch(run.state) {
    case "discovering": return "Собираем данные. Источников проверено " + num(run.checked) + " из " + num(run.total) + ".";
    case "checking": return "Проверяем первоисточники вакансий. Проверено " + num(run.originals) + ".";
    case "partial": return ["Сбор завершён частично.",run.errors?"Источников с ошибками — "+num(run.errors)+".":"","Новых объявлений — "+num(run.found)+"."].filter(Boolean).join(" ");
    case "failed": return "Не удалось завершить сбор. " + run.detail;
    case "interrupted": return "Сбор прерван. Можно запустить его снова.";
    default:
      if (!run.checked && !run.originals) return "Все проверки выполнены ранее по расписанию.";
      return run.found ? "Сбор завершён. Новых объявлений: " + num(run.found) + "." : "Сбор завершён. Новых объявлений за этот сбор нет.";
  }
}
function collecting(run) {return run?.state==="discovering" || run?.state==="checking";}

async function updateScreen() {
  const main=document.querySelector("#main"), selectedArea=area(), demo=selectedArea==="demo", generation=loadCounter;
  const stillHere=()=>loadCounter===generation && area()===selectedArea && route().get("page")==="update";
  let s,ledger,latest;
  async function syncReports() {
    latest=(report && String(report.id)===String(s.latest) && Boolean(report.demo)===demo) ? report : await api("/api/report?id="+s.latest);
    ledger=!s.draft && s.has_collection?await api("/api/report?id=collection"):null;
  }
  try {
    s=await api("/api/state");
    await syncReports();
  } catch(err) {
    if (stillHere()) {
      main.innerHTML='<section><h1>Обновление</h1><p class="error" role="alert">'+esc(err.message)+'</p><button id="update-retry" class="btn">Повторить</button></section>';
      main.querySelector("#update-retry").addEventListener("click",updateScreen);
    }
    return;
  }
  if (!stillHere()) return;
  function paint() {
    const month=s.draft?.month || (demo?updateNext(s.history[0].month):s.history[0].month);
    const needs=s.draft?s.entries.filter(isUnresolved).length:(ledger?.unresolved||0);
    const last=s.collection?.finished||s.collection?.started;
    const collectionLabel=collecting(s.collection)?"Начало сбора":"Последний сбор";
    const mode=demo?'<a href="'+hash({page:"update",area:"live"})+'">К рабочим данным</a>':'<a href="'+hash({page:"update",area:"demo"})+'">Деморежим</a>';
    const menu=s.read_only?'':'<details class="more-menu"><summary>Ещё <span class="chev" aria-hidden="true"></span></summary><div>'+mode+'<button type="button" class="soft" data-import-jump>Импорт вакансий</button><button type="button" class="soft" data-month-jump>Отчётный месяц</button></div></details>';
    const collectButton=s.read_only?'':'<button class="btnprimary" data-action="collect" type="button">'+icon("update")+'Собрать данные</button>';
    main.innerHTML='<div class="update-page"><div class="heading update-heading"><h1>Обновление</h1>'+menu+'</div>'+
      (demo?'<p class="demo-context">Учебные данные</p>':'')+
      '<section class="update-collection" aria-label="Сбор вакансий"><div class="collect-line">'+collectButton+'<p>'+collectionLabel+' <span>'+(last?esc(updateTime(last))+' МСК':'ещё не выполнялся')+'</span></p></div>'+
      '<p class="meta" role="status" data-collection-progress></p><p class="error" data-collect-error role="alert"></p>'+updateMetrics(s,needs)+'</section>'+updateReports(s)+
      (s.read_only?'':updateQueue(s,ledger,latest)+updatePublish(s,month))+updateSourceList(s,(s.draft_report||ledger)?.collection_coverage,s.draft?"draft":"collection")+
      (s.read_only?'':updateImport(demo,selectedArea))+'</div>';
    bind();showCollection();
  }
  let busy=false;
  function showCollection() {
    const line=main.querySelector("[data-collection-progress]"), button=main.querySelector('[data-action="collect"]');
    if(!line)return;
    const message=collectionMessage(s.collection);
    if(line.textContent!==message)line.textContent=message;
    line.hidden=!message;
    if(button && !busy) {
      const active=collecting(s.collection);
      button.disabled=active;
      const title=active?"Идёт сбор…":"Собрать данные";
      if(button.textContent!==title)button.innerHTML=icon("update")+title;
    }
  }
  let displayedCycle=s.collection?.id, displayedState=s.collection?.state;
  async function pollCollection() {
    if(!stillHere())return;
    try {
      const run=await api("/api/collection-status");
      if(!stillHere())return;
      s.collection=run;
      showCollection();
      const completed=run && !collecting(run) && (run.id!==displayedCycle || run.state!==displayedState);
      const editing=main.querySelector("form :focus, .reviewrow[open], #update-month-panel[open], #update-import[open]");
      const explanation=main.querySelector("#update-publish textarea");
      if(completed && !busy && !editing && !explanation?.value) {
        const journalOpen=main.querySelector(".update-sources")?.open;
        const tabId=main.querySelector('.journal-tabs [aria-selected="true"]')?.id;
        s=await api("/api/state");
        await syncReports();
        if(!stillHere())return;
        paint();
        if(journalOpen) {
          main.querySelector(".update-sources").open=true;
          if(tabId)main.querySelector("#"+tabId)?.click();
        }
        displayedCycle=s.collection?.id;displayedState=s.collection?.state;
      }
    } catch {
      // The next poll resumes after a transient connection error.
    }
    if(stillHere())setTimeout(pollCollection,collecting(s.collection)||busy?1100:4000);
  }
  async function perform(task, form, message) {
    if (busy) return;
    busy=true;
    const errEl=form?.matches(".update-page")?form.querySelector("[data-collect-error]"):form?.querySelector("[data-form-error]")||main.querySelector("#update-import-error");
    if (errEl) errEl.textContent="";
    const buttons=[...main.querySelectorAll("button:not(:disabled)")]; buttons.forEach(b=>b.disabled=true);
    const previous=document.activeElement?.closest("button"), original=previous?[...previous.childNodes]:[];
    if (previous) previous.textContent=previous.dataset.action==="collect"?"Идёт сбор…":"Сохраняем…";
    const surface=main.querySelector(".update-page");
    surface.setAttribute("aria-busy","true");
    try {
      await task();
      if (stillHere() && message) toast(message);
    } catch(err) {
      if (stillHere() && errEl) { errEl.textContent=err.message; errEl.scrollIntoView({block:"nearest"}); }
      if (stillHere()) toast(err.message);
    } finally {
      busy=false; surface.removeAttribute("aria-busy"); buttons.forEach(b=>b.disabled=false); if (previous) previous.replaceChildren(...original);
      if(stillHere())showCollection();
    }
  }
  async function mutate(url,body,section) {
    s=await api(url,body);
    await syncReports();
    if (!stillHere()) return;
    paint();
    if (section) {
      const target=main.querySelector(section);
      if (target) {
        const disclosure=target.closest("details");
        if (disclosure) {disclosure.hidden=false;disclosure.open=true;}
        target.scrollIntoView({block:"nearest"});
        if (section==="#update-draft") target.focus({preventScroll:true});
      }
    }
  }
  async function importFile(file) {
    if (!file) return;
    await perform(async()=>{
      if (!/\.(csv|xlsx)$/i.test(file.name)) throw new Error(file.name+" — выберите CSV в UTF-8 или XLSX.");
      if (file.size>8*1024*1024) throw new Error(file.name+" — размер файла превышает 8 МБ.");
      try { await mutate("/api/import",{name:file.name,file:await updateBase64(file)},"#update-draft"); }
      catch(err) { throw new Error(file.name+" — "+err.message); }
      if (stillHere()) toast(s.runs[0]?.detail||"Пакет загружен на проверку");
    });
  }
  function bind() {
    const tabs=[...main.querySelectorAll(".journal-tabs [role=tab]")];
    function selectTab(tab) {
      for (const item of tabs) {
        const active=item===tab;
        item.setAttribute("aria-selected",String(active));item.tabIndex=active?0:-1;
        main.querySelector("#"+item.getAttribute("aria-controls")).hidden=!active;
      }
    }
    for (const [index,tab] of tabs.entries()) {
      tab.onclick=()=>selectTab(tab);
      tab.onkeydown=event=>{
        const position={ArrowRight:(index+1)%tabs.length,ArrowLeft:(index+tabs.length-1)%tabs.length,Home:0,End:tabs.length-1}[event.key];
        if (position==null) return;
        event.preventDefault();selectTab(tabs[position]);tabs[position].focus();
      };
    }
    if(s.read_only)return;
    const menu=main.querySelector(".more-menu");
    menu.onkeydown=event=>{
      if(event.key==="Escape" && menu.open) {event.preventDefault();menu.open=false;menu.querySelector("summary").focus();}
    };
    menu.onfocusout=event=>{if(event.relatedTarget && !menu.contains(event.relatedTarget)) menu.open=false;};
    main.querySelector(".update-page").onpointerdown=event=>{if(!menu.contains(event.target)) menu.open=false;};
    for(const [command,id] of [["import","update-import"],["month","update-month-panel"]]){
      const target=main.querySelector("#"+id);target.hidden=true;
      main.querySelector("[data-"+command+"-jump]").onclick=()=>{
        main.querySelector(".more-menu").open=false;target.hidden=false;target.open=true;
        target.querySelector("summary").focus();target.scrollIntoView({block:"nearest"});
      };
    }
    const file=main.querySelector("#update-file"), drop=main.querySelector("#update-drop");
    main.querySelector('[data-action="choose"]').onclick=()=>file.click();
    file.onchange=()=>{ const selected=file.files[0];file.value="";importFile(selected); };
    drop.ondragover=e=>{e.preventDefault();drop.classList.add("drop-active");};
    drop.ondragleave=()=>drop.classList.remove("drop-active");
    drop.ondrop=e=>{e.preventDefault();drop.classList.remove("drop-active");importFile(e.dataTransfer.files[0]);};
    const sample=main.querySelector('[data-action="demo"]');
    if (sample) sample.onclick=()=>perform(()=>mutate("/api/demo",{},"#update-draft"),null,"Учебный пакет загружен на проверку");
    const reviewLink=main.querySelector("[data-review-jump]");
    if (reviewLink) reviewLink.onclick=()=>{
      const queue=main.querySelector("#update-draft");
      queue.focus({preventScroll:true});
      queue.scrollIntoView({block:"start"});
    };
    main.querySelector('[data-action="prepare"]').onclick=()=>perform(
      ()=>mutate("/api/prepare",{},"#update-draft"),main.querySelector("#update-preview"),"Черновик подготовлен"
    );
    main.querySelector('[data-action="collect"]').onclick=()=>perform(async()=>{
      const runs=await api("/api/collect",{});
      s=await api("/api/state");
      await syncReports();
      if(stillHere()) {
        paint();
        if(runs.some(r=>r.status==="running"))toast("Сбор уже идёт.");
      }
    },main.querySelector(".update-page"));
    const resolved=main.querySelector(".queue-resolved");
    if(resolved) resolved.ontoggle=()=>{
      const list=resolved.querySelector("[data-resolved-entries]");
      if(resolved.open && !list.firstElementChild) list.innerHTML=s.entries.filter(e=>!isUnresolved(e)).map(updateEntry).join("");
    };
    const queue=main.querySelector("#update-draft");
    if(queue) queue.onsubmit=e=>{
      const f=e.target.closest("form[data-review]");
      if (!f) return;
      e.preventDefault();
      const action=e.submitter?.value||"approve",values=new FormData(f),reason=String(values.get("reason")||"").trim();
      if(!reason) { f.querySelector("[data-form-error]").textContent="Укажите причину решения, чтобы сохранить её в истории.";f.elements.reason.focus();return; }
      const edits={};
      const entry=s.entries.find(x=>x.id===Number(f.dataset.review));
      if(action==="approve") for(const [k,v] of values) {
        if(k!=="reason" && String(entry.data[k]??"")!==String(v)) edits[k]=v;
      }
      perform(()=>mutate("/api/decision",{entry:entry.id,action,reason,edits},"#update-draft"),f,action==="approve"?"Строка подтверждена":"Строка исключена");
    };
    main.querySelector("#update-month").onsubmit=e=>{
      e.preventDefault();const f=e.currentTarget;
      perform(()=>mutate("/api/month",{month:f.elements.month.value},"#update-month"),f,"Месяц сохранён");
    };
    const publish=main.querySelector("#update-publish");
    if (publish) publish.onsubmit=e=>{
      e.preventDefault(); const f=e.currentTarget;
      perform(async()=>{
        const result=await api("/api/publish",{draft_id:s.draft.id,version:s.draft_version,reason:f.elements.reason.value.trim()});
        if (!stillHere()) return;
        toast(demo?"Учебный снимок опубликован":"Месячный снимок опубликован");
        goto({page:"overview",snapshot:result.id,area:selectedArea});
      },f);
    };
  }
  paint();
  setTimeout(pollCollection,collecting(s.collection)?600:2500);
}

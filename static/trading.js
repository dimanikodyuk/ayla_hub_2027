"use strict";
(function(global){
const E=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const F=v=>typeof v==="number"&&Number.isFinite(v)?v.toLocaleString("uk-UA",{minimumFractionDigits:2,maximumFractionDigits:4}):"—";
const P=v=>v==null?"—":(v>0?"+":v<0?"−":"")+F(Math.abs(v));
const sign=v=>v>0?"tc-positive":v<0?"tc-negative":"";
const money=(v,c)=>v==null?"—":P(v)+" "+c;
const date=v=>{if(!v)return"—";try{return new Intl.DateTimeFormat("uk-UA",{timeZone:"Europe/Kyiv",dateStyle:"short",timeStyle:"short"}).format(new Date(v))}catch{return"—"}};
const periods={"24h":"24 години","7d":"7 днів","30d":"30 днів",all:"Увесь час"};
const units={closed:"Закриті угоди",cycles:"Цикли",matched_sell:"Зіставлені SELL"};
const ddScopes={max_coin:"макс. серед монет",equity:"equity",retained_samples:"збережені заміри"};
const basis={equity:"Equity",closed_balance:"Закритий баланс",cycles:"Результат циклів"};
const statusLabels={ok:"Підʼєднано",partial:"Частково",missing:"БД не знайдено",error:"Недоступно",unconnected:"Не підʼєднано",limited:"Ліміт"};
const statusClass=s=>s==="ok"?"good":s==="error"?"bad":"warn";
const val=(a,k)=>a?.periods?.[k]||null;
function aggregate(accounts,selected,period,currency){
  const by={};let count=0,missing=0;
  // Selection is keyed by project. Even if manipulated, include at most one account per project.
  const seen=new Set();
  for(const a of accounts){
    if((currency!=="all"&&a.currency!==currency)||selected[a.project_id]!==a.id||seen.has(a.project_id))continue;
    seen.add(a.project_id);count++;
    const p=val(a,period);
    const g=by[a.currency]??(by[a.currency]={currency:a.currency,pnl:0,included:0,missing:0,units:{}});
    if(p&&p.pnl!=null&&Number.isFinite(p.pnl)){
      g.pnl+=p.pnl;g.included++;g.units[a.unit]=(g.units[a.unit]||0)+p.closed;
    }else{g.missing++;missing++}
  }
  return {groups:Object.values(by),count,missing};
}
function curve(a){
  const d=a?.daily||[];
  if(!d.length)return '<div class="tc-empty-chart"><strong>Немає закритих результатів для графіка</strong><small>Дані зʼявляться після закриття угод.</small></div>';
  // Relative cumulative closed PnL over displayed observations, not equity or full lifetime PnL.
  let v=0;const points=[{day:d[0].day,t:Date.parse(d[0].day)-86400000,y:0},...d.map(r=>({day:r.day,t:Date.parse(r.day),y:(v+=r.pnl)}))];
  const high=Math.max(0,...points.map(p=>p.y)),low=Math.min(0,...points.map(p=>p.y));
  const pad=Math.max(.05,(high-low)*.08),max=high+pad,min=low-pad;
  const x=p=>64+(p.t-points[0].t)/Math.max(1,points.at(-1).t-points[0].t)*520;
  const y=n=>16+(max-n)/(max-min)*152;
  const poly=points.map(p=>x(p).toFixed(2)+","+y(p.y).toFixed(2)).join(" ");
  const grid=[min,min+(max-min)/4,(max+min)/2,max-(max-min)/4,max].map(n=>'<line x1="64" y1="'+y(n).toFixed(2)+'" x2="584" y2="'+y(n).toFixed(2)+'" class="tc-grid"/><text x="57" y="'+(y(n)+4).toFixed(2)+'" text-anchor="end">'+E(F(n))+'</text>').join("");
  return '<svg class="tc-chart" viewBox="0 0 600 183" role="img" aria-label="Накопичений закритий PnL на доступних днях">'+grid+'<line class="tc-zero" x1="64" x2="584" y1="'+y(0)+'" y2="'+y(0)+'"/><polyline class="tc-line '+sign(v)+'" points="'+poly+'"/>'+points.slice(1).map(p=>'<circle class="tc-point '+sign(v)+'" cx="'+x(p)+'" cy="'+y(p.y)+'" r="2.2"><title>'+E(p.day+" · "+money(p.y,a.currency))+'</title></circle>').join("")+'</svg><div class="tc-chart-dates"><small>'+E(d[0].day)+'</small><small>'+E(d.at(-1).day)+'</small></div>';
}
function sourceStatus(s){return '<span class="badge '+statusClass(s.status)+'">'+E(statusLabels[s.status]||s.status)+'</span>'}
function mount(host,deps){
  let data=null,dead=false,busy=false,refreshing=false,timer=null,selected={},detailId="",period="7d",currency="all",project="all",sort="name",query="",tab="accounts",lastAuto=0,err="",savedSelection=false;
  try{const raw=global.localStorage?.getItem("aylaTradingSelection");if(raw){const parsed=JSON.parse(raw);if(parsed&&typeof parsed==="object"&&!Array.isArray(parsed)){for(const [k,v] of Object.entries(parsed))if(/^\d+$/.test(k)&&typeof v==="string")selected[k]=v;savedSelection=true}}}catch{}
  function persist(){savedSelection=true;try{global.localStorage?.setItem("aylaTradingSelection",JSON.stringify(selected))}catch{}}
  const q=s=>host.querySelector(s);
  const alive=()=>!dead&&host.isConnected;
  function list(){return data?.snapshot?.accounts||[]}
  function sources(){return data?.snapshot?.sources||[]}
  function detail(){return list().find(a=>a.id===detailId)}
  function visible(){
    const a=list().filter(a=>(currency==="all"||a.currency===currency)&&(project==="all"||String(a.project_id)===project)&&(!query||(a.project+" "+a.label+" "+a.strategy).toLowerCase().includes(query.toLowerCase())));
    if(sort==="roi")return a.sort((a,b)=>(b.roi_pct??-Infinity)-(a.roi_pct??-Infinity));
    if(sort==="pnl"&&currency!=="all")return a.sort((a,b)=>(val(b,period)?.pnl??-Infinity)-(val(a,period)?.pnl??-Infinity));
    if(sort==="trades")return a.sort((a,b)=>(val(b,period)?.closed??-1)-(val(a,period)?.closed??-1));
    if(sort==="win")return a.sort((a,b)=>(val(b,period)?.win_rate??-1)-(val(a,period)?.win_rate??-1));
    return a.sort((a,b)=>a.project.localeCompare(b.project)||a.label.localeCompare(b.label));
  }
  function summary(){
    const target=q("#tcSummary");if(!target)return;
    const ag=aggregate(list(),selected,period,currency);
    const a=list(),s=sources(),linked=s.filter(x=>x.account_count>0).length;
    target.innerHTML='<div class="tc-summary-head"><div><h3>Порівняння вибраних портфелів</h3><small>'+ag.count+' вибрано · '+E(periods[period])+' · по одному рахунку від проєкту</small></div><button id="tcClear" '+(ag.count?"":"disabled")+'>Скинути вибір</button></div><div class="tc-summary-cards">'+(ag.groups.length?ag.groups.map(g=>'<article class="card tc-total"><small>Закритий Net PnL · '+E(g.currency)+'</small><strong class="'+sign(g.included?g.pnl:null)+'">'+E(g.included?money(g.pnl,g.currency):"—")+'</strong><small>'+g.included+' з даними'+(g.missing?" · "+g.missing+" без повного зрізу":"")+'</small><div class="tc-total-units">'+Object.entries(g.units).map(([u,n])=>E(units[u]||u)+': '+n).join(" · ")+'</div></article>').join(""):'<article class="card tc-total tc-no-selection"><strong>Обери портфелі у списку</strong><small>Не сумуємо незалежні альтернативні стратегії або різні валюти.</small></article>')+'<article class="card tc-total"><small>Підключені проєкти</small><strong>'+linked+' / '+s.length+'</strong><small>'+a.length+' незалежних paper-рахунків</small></article></div>';
    q("#tcClear").onclick=()=>{selected={};persist();summary();renderList()};
  }
  function drawDetails(){
    const a=detail(),el=q("#tcDetail");if(!el)return;
    if(!a){el.innerHTML='<div class="tc-empty-chart"><strong>Обери рахунок</strong><small>Тут буде статистика стратегії й журнал угод.</small></div>';return}
    const p=val(a,period),eqLabel=basis[a.equity_basis]||"Equity";
    const stat=(label,v)=>'<div><small>'+E(label)+'</small><b>'+E(v)+'</b></div>';
    const cost=a.fees_total==null?"—":F(a.fees_total)+" "+a.currency;
    el.innerHTML='<div class="tc-detail-title"><div><small>'+E(a.project)+'</small><h3>'+E(a.label)+'</h3><small class="path">'+E(a.source)+'</small></div><span class="badge good">PAPER</span></div><div class="tc-detail-main"><div><small>'+E(a.equity_basis==="cycles"?"Net циклів, увесь час":"PnL рахунку, увесь час")+'</small><strong class="'+sign(a.net_pnl)+'">'+E(money(a.net_pnl,a.currency))+'</strong><small>'+E(a.roi_pct==null?"":P(a.roi_pct)+"% · "+eqLabel)+'</small></div><div><small>Закритий PnL · '+E(periods[period])+'</small><strong class="'+sign(p?.pnl)+'">'+E(money(p?.pnl,a.currency))+'</strong><small>'+E(p?units[a.unit]+": "+p.closed:"Неповна історія")+'</small></div></div><div class="tc-detail-stats">'+
       stat("Капітал",a.capital!=null?F(a.capital)+" "+a.currency:a.allocated!=null?"Виділено "+F(a.allocated)+" "+a.currency:"—")+
       stat(eqLabel,a.equity==null?"—":F(a.equity)+" "+a.currency)+stat("Win Rate",p?.win_rate==null?"—":F(p.win_rate)+"%")+
       stat("Profit Factor",F(p?.pf))+stat("Витрати закритих · період",p?.fees==null?"—":F(p.fees)+" "+a.currency)+stat("Max DD"+(a.drawdown_scope?" · "+ddScopes[a.drawdown_scope]:""),a.max_drawdown_pct==null?"—":F(a.max_drawdown_pct)+"%")+
       stat(a.fee_label+" · увесь час",cost)+stat(a.open_label||"Відкриті позиції",a.open_positions==null?"—":String(a.open_positions))+
       stat("Останні дані",date(a.updated||a.last_trade))+'</div><div class="tc-note">'+E(a.note)+'</div>'+
       '<div class="tc-subhead"><h3>Накопичений закритий PnL</h3><small>До 90 днів · UTC'+(a.history_complete?"":" · часткова історія")+'</small></div>'+curve(a)+
       '<div class="tc-subhead"><h3>Останні результати</h3><small>До 25 · незалежно від періоду</small></div><div class="tc-journal">'+(a.recent?.length?a.recent.map(r=>'<div class="tc-trade"><div><b>'+E(r.symbol||"—")+(r.side?' · '+E(r.side):'')+'</b><small>'+E(date(r.time))+(r.fee==null?"":" · витрати "+E(F(r.fee)))+'</small></div><strong class="'+sign(r.pnl)+'">'+E(money(r.pnl,a.currency))+'</strong></div>').join(""):'<small>Закритих результатів ще немає.</small>')+'</div><button id="tcOpenProject">Керувати проєктом →</button>';
    q("#tcOpenProject").onclick=()=>deps.openProject(a.project_id);
  }
  function renderList(){
    const el=q("#tcRows");if(!el)return;
    const items=visible();
    if(!items.some(a=>a.id===detailId))detailId=items[0]?.id||"";
    el.innerHTML=items.length?items.map((a,i)=>{
      const p=val(a,period),active=detailId===a.id,checked=selected[a.project_id]===a.id;
      return '<div class="tc-row '+(active?"active":"")+'"><label class="tc-select" title="Додати в порівняння (одна стратегія на проєкт)"><input type="checkbox" data-tc-pick="'+i+'" '+(checked?"checked":"")+' aria-label="Порівняти '+E(a.project+" "+a.label)+'"></label><button type="button" data-tc-row="'+i+'" class="tc-row-button"><span class="tc-name"><small>'+E(a.project)+'</small><b>'+E(a.label)+'</b><small>'+E(a.currency)+' · '+E(p?units[a.unit]+": "+p.closed:"Неповна історія")+'</small></span><span class="tc-amount"><strong class="'+sign(p?.pnl)+'">'+E(money(p?.pnl,a.currency))+'</strong><small>'+E(a.roi_pct==null?"ROI —":"ROI "+P(a.roi_pct)+"% · весь час")+'</small></span><span class="tc-arrow">›</span></button></div>';
    }).join(""):'<div class="empty"><strong>Рахунків не знайдено</strong><p>Перевір «Джерела» чи зміни фільтри.</p></div>';
    el.querySelectorAll("[data-tc-row]").forEach(b=>b.onclick=()=>{detailId=items[Number(b.dataset.tcRow)].id;renderList()});
    el.querySelectorAll("[data-tc-pick]").forEach(b=>b.onchange=()=>{const a=items[Number(b.dataset.tcPick)];if(b.checked)selected[a.project_id]=a.id;else delete selected[a.project_id];persist();summary();renderList()});
    if(q("#tcCount"))q("#tcCount").textContent=items.length+" з "+list().length;
    drawDetails();
  }
  function renderSources(){
    const el=q("#tcSources");if(!el)return;
    const s=sources();
    el.innerHTML=s.length?s.map((v,i)=>'<article class="card tc-source"><div class="tc-source-top"><div><h3>'+E(v.name)+'</h3><small>'+E(data.adapters.find(a=>a.id===v.adapter)?.name||"Адаптер не обрано")+(v.manual?" · вручну":" · авто")+'</small></div>'+sourceStatus(v)+'</div><p class="muted">'+E(v.message)+'</p>'+(v.files.length?'<div class="tc-source-paths">'+v.files.map(f=>'<small>'+E(f)+'</small>').join("")+'</div>':'')+'<div class="actions"><button data-tc-source="'+i+'">Налаштувати джерело</button><button data-tc-project="'+i+'">Проєкт →</button></div></article>').join(""):'<div class="card empty"><strong>Немає торгових проєктів</strong><p>Додай бот у Hub або вибери категорію «Трейдинг».</p></div>';
    el.querySelectorAll("[data-tc-source]").forEach(b=>b.onclick=()=>configure(s[Number(b.dataset.tcSource)]));
    el.querySelectorAll("[data-tc-project]").forEach(b=>b.onclick=()=>deps.openProject(s[Number(b.dataset.tcProject)].id));
  }
  function configure(s){
    const ads=data.adapters;
    deps.modal("Paper-джерело · "+s.name,'<div class="tc-config"><p class="alert">Тільки SQLite для paper trading. База читається без змін. Демо, бектести та резервні копії не підключаються.</p><label>Адаптер<select id="tcAdapter">'+ads.map(a=>'<option value="'+E(a.id)+'">'+E(a.name)+'</option>').join("")+'</select></label><label>Шлях відносно папки проєкту<input id="tcDbPath" placeholder="data/paper.sqlite3"></label><small id="tcHint"></small><label class="inline"><input type="checkbox" id="tcPaperConfirm"> Це саме paper-БД, не реальні угоди</label><div class="actions"><button id="tcSaveSource" class="primary" disabled>Зберегти</button><button id="tcAutoSource">Автовиявлення</button></div></div>');
    const m=id=>document.getElementById(id),adapter=m("tcAdapter"),path=m("tcDbPath"),hint=m("tcHint"),check=m("tcPaperConfirm"),save=m("tcSaveSource");
    if(s.adapter)adapter.value=s.adapter;
    path.value=s.db_path||s.files[0]||ads.find(a=>a.id===adapter.value)?.paths[0]||"";
    const tip=()=>{hint.textContent="Типові шляхи: "+(ads.find(a=>a.id===adapter.value)?.paths||[]).join(", ");save.disabled=!check.checked||!path.value.trim()};
    adapter.onchange=()=>{path.value=ads.find(a=>a.id===adapter.value)?.paths[0]||"";tip()};path.oninput=tip;check.onchange=tip;tip();
    const submit=async(body)=>{save.disabled=true;m("tcAutoSource").disabled=true;try{await deps.api("trading/source",{id:s.id,...body});deps.closeModal();deps.toast("Джерело оновлено");if(alive()){lastAuto=0;await update(true)}}catch(e){deps.toast(e.message,true);m("tcAutoSource").disabled=false;tip()}};
    save.onclick=()=>{if(!check.checked)return;submit({adapter:adapter.value,db_path:path.value.trim(),paper_confirmed:true})};
    m("tcAutoSource").onclick=()=>submit({auto:true});
  }
  function controls(){
    if(!q("#tcRefresh"))return;
    const running=!!(data?.running||refreshing),retry=data?.retry_in||0;
    q("#tcRefresh").disabled=running||retry>0;
    q("#tcRefresh").textContent=running?"Читаю…":"↻ Оновити";
    q("#tcStatus").textContent=running?"Читання джерел у фоні":err||data?.error||(data?.snapshot?"Зріз: "+date(data.snapshot.time)+(retry?" · повтор через "+retry+" с":""):"Очікується перше читання");
  }
  function render(){
    if(!alive()||!data)return;
    const s=sources(),a=list();
    const currencies=[...new Set(a.map(v=>v.currency))].sort();
    if(currency!=="all"&&!currencies.includes(currency))currency="all";
    if(project!=="all"&&!s.some(v=>String(v.id)===project))project="all";
    if(currency==="all"&&sort==="pnl")sort="name";
    if(data.snapshot)for(const k of Object.keys(selected))if(!a.some(x=>x.id===selected[k]))delete selected[k];
    host.innerHTML='<div class="tc-top"><div><h2>Ayla Trading Center <span class="badge good">PAPER ONLY</span></h2><small id="tcStatus"></small></div><button class="primary" id="tcRefresh">↻ Оновити</button></div><div class="tc-tabs"><button id="tcAccountsTab" class="'+(tab==="accounts"?"active":"")+'">Портфелі та статистика</button><button id="tcSourcesTab" class="'+(tab==="sources"?"active":"")+'">Джерела · '+s.length+'</button></div>'+
      (tab==="accounts"?'<div class="card tc-toolbar"><div class="tc-periods">'+Object.entries(periods).map(([key,label])=>'<button data-tc-period="'+key+'" class="'+(period===key?"active":"")+'">'+E(label)+'</button>').join("")+'</div><div class="toolbar"><input id="tcSearch" placeholder="Пошук стратегії…" aria-label="Пошук"><select id="tcCurrency"><option value="all">Усі валюти</option>'+currencies.map(v=>'<option>'+E(v)+'</option>').join("")+'</select><select id="tcProject"><option value="all">Усі проєкти</option>'+s.map(v=>'<option value="'+v.id+'">'+E(v.name)+'</option>').join("")+'</select><select id="tcSort"><option value="name">За назвою</option><option value="roi">За ROI (увесь час)</option><option value="pnl" '+(currency==="all"?"disabled":"")+'>За Net PnL</option><option value="trades">За кількістю</option><option value="win">За Win Rate</option></select></div></div><div id="tcSummary"></div><div class="tc-section"><h2>Рахунки та стратегії</h2><small id="tcCount"></small></div><div class="tc-inventory"><article class="card tc-list" id="tcRows"></article><article class="card tc-detail" id="tcDetail"></article></div><p class="tc-footnote muted">Порівняння вибраних paper-рахунків, а не реальний спільний депозит. PnL після модельних витрат. ROI і Max DD можуть охоплювати різні періоди. Відсутні значення — не нулі. USDT, USDC та USD не конвертуються.</p>':
      '<div class="alert">Стандартні paper-БД відомих ботів визначаються автоматично. Якщо файл не знайдено — вкажи шлях відносно папки проєкту. Реальні угоди та бектести не імпортуються.</div><div id="tcSources" class="tc-sources"></div>');
    q("#tcRefresh").onclick=()=>trigger();
    q("#tcAccountsTab").onclick=()=>{tab="accounts";render()};q("#tcSourcesTab").onclick=()=>{tab="sources";render()};
    if(tab==="accounts"){
      q("#tcSearch").value=query;q("#tcCurrency").value=currency;q("#tcProject").value=project;q("#tcSort").value=sort;
      q("#tcSearch").oninput=e=>{query=e.target.value;renderList()};
      q("#tcCurrency").onchange=e=>{currency=e.target.value;render()};
      q("#tcProject").onchange=e=>{project=e.target.value;renderList()};
      q("#tcSort").onchange=e=>{sort=e.target.value;renderList()};
      host.querySelectorAll("[data-tc-period]").forEach(b=>b.onclick=()=>{period=b.dataset.tcPeriod;render()});
      summary();renderList();
    }else renderSources();
    controls();
  }
  async function trigger(){
    if(!alive()||refreshing||data?.running)return;
    refreshing=true;err="";lastAuto=Date.now();controls();
    try{const r=await deps.api("trading/refresh",{});if(!r.accepted)err=r.reason;else if(data)data.running=true}
    catch(e){err=e.message;deps.toast(e.message,true)}
    finally{refreshing=false;if(alive()){controls();update()}}
  }
  async function update(force=false){
    if(!alive()||busy)return;busy=true;
    try{
      const next=await deps.api("trading");if(!alive())return;
      const redraw=force||!data||next.snapshot?.epoch!==data.snapshot?.epoch||Boolean(next.snapshot)!==Boolean(data.snapshot);
      const prev=data?.snapshot;data=next;
      if(redraw){
        // Automatically select only projects with a single unambiguous paper account on the first nonempty load.
        if(!prev&&data.snapshot&&!savedSelection&&!Object.keys(selected).length){
          const groups={};for(const a of list())(groups[a.project_id]??=[]).push(a);
          for(const [id,g] of Object.entries(groups))if(g.length===1)selected[id]=g[0].id;
        }
        render();
      }else controls();
      if(!data.running&&!data.retry_in&&!refreshing&&Date.now()-lastAuto>60000&&(!data.snapshot||Date.now()/1000-data.snapshot.epoch>60))queueMicrotask(()=>trigger());
    }catch(e){if(alive()){err=e.message;if(!data)host.innerHTML='<div class="alert warn">'+E(e.message)+'</div>';else controls()}}
    finally{busy=false;if(alive()){clearTimeout(timer);timer=setTimeout(()=>update(),data?.running||refreshing?2500:15000)}}
  }
  host.innerHTML='<div class="card"><h3>Завантаження Trading Center…</h3><p class="muted">Перевіряємо доступні paper-джерела.</p></div>';
  update(true);
  return {refresh:()=>update(true),destroy(){dead=true;clearTimeout(timer)},hasView:()=>alive()&&!!q("#tcRefresh")};
}
const exported={mount,aggregate,curve,F,P};
if(typeof module!=="undefined"&&module.exports)module.exports=exported;else global.AylaTrading=exported;
})(typeof window!=="undefined"?window:globalThis);

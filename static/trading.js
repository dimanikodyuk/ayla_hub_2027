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
const pretty=s=>String(s??"").replace(/_/g," ");
const statText=p=>p?.closed==null?"Неповні дані":p.closed===0?"Немає закритих результатів":p.closed+" результатів";
const pct=v=>v==null?"—":F(v)+"%";
const minimum=30;
function analyst(a,k,epoch){
  const p=val(a,k);
  if(!p)return {level:"warn",label:"Неповні дані",text:"Журнал не покриває весь обраний період.",sample:false};
  if(!p.closed)return {level:"warn",label:"Без результатів",text:"У доступному журналі немає закритих результатів за цей період.",sample:false};
  const sample=p.closed>=minimum;
  const extra=[];
  if(p.pnl<0&&p.win_rate>=50)extra.push("Високий Win Rate не компенсував величину збитків.");
  if(a.max_drawdown_pct>=10)extra.push("Зафіксована просадка "+pct(a.max_drawdown_pct)+" (за доступною історією).");
  const updated=Date.parse(a.updated);
  if(Number.isFinite(updated)&&epoch*1000-updated>6*3600000)extra.push("Останні дані старші за 6 годин.");
  const message="Закритий PnL "+money(p.pnl,a.currency)+"; "+p.closed+" результатів"+(p.win_rate==null?"":", Win Rate "+pct(p.win_rate))+(p.pf==null?"":", PF "+F(p.pf))+".";
  return {level:!sample?"warn":p.pnl<0?"bad":p.pnl>0?"good":"warn",
          label:!sample?"Мала вибірка":p.pnl<0?"Збитковий період":p.pnl>0?"Додатний PnL":"Нульовий PnL",
          text:message+" "+(!sample?"Менше "+minimum+" результатів — недостатньо для порівняння. ":"")+extra.join(" "),sample};
}
function compareCandidates(accounts,k,epoch){
  // Observed performance, not predictions. Normalize by initial capital only within a bot and currency.
  const valid=accounts.filter(a=>analyst(a,k,epoch).sample&&a.capital>0&&Number.isFinite(val(a,k)?.pnl));
  if(valid.length<2 || new Set(valid.map(a=>a.currency)).size!==1)return null;
  const ordered=valid.map(a=>({account:a,returnPct:100*val(a,k).pnl/a.capital})).sort((a,b)=>b.returnPct-a.returnPct);
  return {first:ordered[0],count:ordered.length};
}
function buildReport(snapshot,reference,day){
  const totals={},rows=[];
  for(const s of snapshot?.sources||[]){
    const a=(snapshot.accounts||[]).find(v=>v.project_id===s.id&&v.id===reference[s.id]);
    const stat=a?.calendar?.[day]??null;
    rows.push({source:s,account:a,stat});
    if(a){
      const g=totals[a.currency]??(totals[a.currency]={pnl:0,available:0,missing:0});
      if(stat){g.pnl+=stat[0];g.available++}else g.missing++;
    }
  }
  return {rows,totals};
}
function heatView(a,window,metric,zone){
  const h=a?.heat?.[window];
  if(!h)return '<div class="tc-empty-chart"><strong>Теплова карта недоступна</strong><small>Потрібен журнал закритих результатів.</small></div>';
  const cells=new Map((h.cells||[]).map(v=>[v[0],v.slice(1)]));
  const value=c=>metric==="pnl"?c[0]:metric==="count"?c[1]:100*c[2]/c[1];
  const max=Math.max(1,...[...cells.values()].map(c=>Math.abs(value(c))));
  const levels=n=>Math.max(1,Math.min(4,Math.ceil(4*Math.abs(n)/max)));
  const dayNames=["Пн","Вт","Ср","Чт","Пт","Сб","Нд"];
  let html='<div class="tc-heat-scroll"><table class="tc-heat"><thead><tr><th scope="col">День</th>'+Array.from({length:24},(_,i)=>'<th scope="col">'+String(i).padStart(2,"0")+'</th>').join("")+'</tr></thead><tbody>';
  for(let d=0;d<7;d++){
    html+='<tr><th scope="row">'+dayNames[d]+'</th>';
    for(let hr=0;hr<24;hr++){
      const c=cells.get(d*24+hr);let cls="empty",label=h.complete?"Немає закритих результатів":"Невідомо",v="·";
      if(c){
        const n=value(c);cls=metric==="pnl"?(n>0?"pos":n<0?"neg":"zero"):metric==="win"?(n>=50?"pos":"neg"):"pos";
        if(metric==="win")cls+=Math.max(1,Math.ceil(Math.abs(n-50)/50*4));
        else if(cls!=="zero")cls+=levels(n);
        label=money(c[0],a.currency)+" · "+c[1]+" результатів · Win Rate "+pct(100*c[2]/c[1]);
        const compact=x=>Math.abs(x)>=1000?(Math.abs(x)/1000).toFixed(1).replace(/\.0$/,"")+"k":Math.abs(x)>=10?String(Math.round(Math.abs(x))):Math.abs(x)>=.1?Math.abs(x).toFixed(1):Math.abs(x)>0?"<.1": "0";
        v=metric==="pnl"?(n>0?"+":n<0?"−":"")+compact(n):metric==="count"?(c[1]>=1000?compact(c[1]):String(c[1])):String(Math.round(n))+"%";
      }
      const caption=dayNames[d]+" "+String(hr).padStart(2,"0")+":00 · "+label;
      html+='<td><button class="tc-heat-cell '+cls+'" data-tc-cell="'+E(caption)+'" title="'+E(caption)+'" aria-label="'+E(caption)+'">'+E(v)+'</button></td>';
    }
    html+='</tr>';
  }
  html+='</tbody></table></div><p id="tcHeatHint" class="tc-heat-hint muted">Натисни на комірку для точних даних.</p><div class="tc-heat-legend">'+(metric==="count"?"":'<span class="neg4">−</span> '+(metric==="win"?"Win Rate &lt; 50%":"Збиток"))+' <span class="empty">·</span> '+(h.complete?"Без закриттів":"Невідомо")+' <span class="pos4">+</span> '+(metric==="count"?"Більше результатів":metric==="win"?"Win Rate ≥ 50%":"Прибуток")+'</div>';
  return '<p class="muted tc-small">'+E(zone)+' · час закриття, не входу'+(h.complete?"":" · часткова історія: активні комірки — лише збережені записи")+'</p>'+html;
}
function mount(host,deps){
  let data=null,dead=false,busy=false,refreshing=false,timer=null,detailId="",period="7d",tab="overview",projectId=null,query="",lastAuto=0,err="",heatId="",heatWindow="7d",heatMetric="pnl",reportDay="",settingsOpen=false,reportDraft=null,actionBusy=false;
  const q=s=>host.querySelector(s),alive=()=>!dead&&host.isConnected;
  const list=()=>data?.snapshot?.accounts||[],sources=()=>data?.snapshot?.sources||[],refs=()=>data?.reference||{};
  const detail=()=>list().find(a=>a.id===detailId);
  const findRef=s=>list().find(a=>a.project_id===s.id&&a.id===refs()[s.id]);
  const accountsFor=id=>list().filter(a=>a.project_id===id);
  const tabNames={overview:"Огляд ботів",analyst:"AI Analyst",report:"Daily Report",heatmap:"Heatmap",sources:"Джерела"};
  function openBot(id){
    projectId=id;detailId=findRef(sources().find(s=>s.id===id)||{})?.id||accountsFor(id)[0]?.id||"";
    render();
  }
  async function request(path,body){
    if(actionBusy)return;
    actionBusy=true;
    try{
      const r=await deps.api(path,body);
      if(path==="trading/report")reportDraft=null;
      if(alive()){deps.toast("Збережено");await update(true)}
      return r;
    }catch(e){deps.toast(e.message,true)}
    finally{actionBusy=false}
  }
  function summary(){
    const el=q("#tcSummary");if(!el)return;
    const ag=aggregate(list(),refs(),period,"all"),s=sources(),linked=s.filter(x=>x.account_count>0).length;
    el.innerHTML='<div class="tc-summary-cards"><article class="card tc-total"><small>Підключені боти</small><strong>'+linked+' / '+s.length+'</strong><small>'+ag.count+' довідкових рахунків · '+list().length+' стратегій</small></article>'+
      ag.groups.map(g=>'<article class="card tc-total"><small>Закритий PnL · '+E(g.currency)+'</small><strong class="'+sign(g.included?g.pnl:null)+'">'+E(g.included?money(g.pnl,g.currency):"—")+'</strong><small>'+g.included+' з даними'+(g.missing?' · '+g.missing+' без даних':'')+'</small></article>').join("")+'</div>';
  }
  function renderBots(){
    const el=q("#tcBots");if(!el)return;
    const bots=sources().filter(s=>!query||s.name.toLowerCase().includes(query.toLowerCase()));
    el.innerHTML=bots.map((s,i)=>{
      const a=findRef(s),p=val(a,period);
      return '<article class="card tc-bot"><div class="tc-bot-head"><div class="tc-bot-icon">'+(s.adapter==="grid"?"▦":s.adapter==="radar"?"◉":s.adapter==="arbitrage"?"⇄":s.adapter==="smart"?"◇":"↗")+'</div><div class="tc-bot-title"><h3>'+E(pretty(s.name))+'</h3><small>'+s.account_count+' стратегій</small></div>'+sourceStatus(s)+'</div>'+
        '<div class="tc-bot-pnl"><small>Закритий PnL · '+E(periods[period])+'</small><strong class="'+sign(p?.pnl)+'">'+E(a?money(p?.pnl,a.currency):"—")+'</strong><small>'+E(a?"Довідкова: "+a.label:"Обери довідковий рахунок")+'</small></div>'+
        '<div class="tc-bot-metrics"><div><small>'+E(units[a?.unit]||"Закрито")+'</small><b>'+E(p?.closed??"—")+'</b></div><div><small>Win Rate</small><b>'+E(pct(p?.win_rate))+'</b></div><div><small>ROI · весь час</small><b class="'+sign(a?.roi_pct)+'">'+E(pct(a?.roi_pct))+'</b></div></div>'+
        '<button class="tc-bot-open" data-tc-bot="'+i+'">Деталі та стратегії <span>→</span></button></article>';
    }).join("")||'<div class="card empty"><strong>Ботів не знайдено</strong><p>Перевір джерела або пошук.</p></div>';
    el.querySelectorAll("[data-tc-bot]").forEach(b=>b.onclick=()=>openBot(bots[Number(b.dataset.tcBot)].id));
  }
  function renderBot(){
    const s=sources().find(x=>x.id===projectId);
    const rows=accountsFor(projectId);
    if(!s){projectId=null;render();return}
    const primary=findRef(s);
    if(!rows.some(a=>a.id===detailId))detailId=primary?.id||rows[0]?.id||"";
    const el=q("#tcBotDetail");
    el.innerHTML='<div class="tc-section"><div><button id="tcBack">← Усі боти</button><h2 class="tc-bot-detail-name">'+E(pretty(s.name))+'</h2><small>'+rows.length+' незалежних стратегій</small></div>'+sourceStatus(s)+'</div>'+
      (!rows.length?'<div class="card empty">'+E(s.message)+'</div>':
      '<div class="tc-detail-layout"><article class="card tc-strategy-card"><h3>Стратегії</h3><p class="muted tc-small">Обери рахунок для перегляду. Довідковий використовується в огляді та звітах.</p><div id="tcStrategies">'+rows.map((a,i)=>{
        const p=val(a,period);
        return '<button class="tc-strategy '+(a.id===detailId?"active":"")+'" data-tc-strategy="'+i+'"><span><b>'+E(a.label)+'</b><small>'+E(statText(p))+(a.id===primary?.id?" · Довідкова":"")+'</small></span><strong class="'+sign(p?.pnl)+'">'+E(money(p?.pnl,a.currency))+'</strong></button>';
      }).join("")+'</div><button id="tcPrimary" class="wide" '+(detailId===primary?.id?"disabled":"")+'>'+ (detailId===primary?.id?"Це довідковий рахунок":"Зробити довідковим")+'</button><button id="tcAutoPrimary" class="wide subtle">Автовибір</button></article><article class="card tc-detail" id="tcDetail"></article></div>');
    q("#tcBack").onclick=()=>{projectId=null;render()};
    if(rows.length){
      el.querySelectorAll("[data-tc-strategy]").forEach(b=>b.onclick=()=>{detailId=rows[Number(b.dataset.tcStrategy)].id;renderBot()});
      q("#tcPrimary").onclick=()=>request("trading/primary",{id:projectId,account_id:detailId});
      q("#tcAutoPrimary").onclick=()=>request("trading/primary",{id:projectId,account_id:null});
      drawDetails();
    }
  }
  function renderAnalyst(){
    const el=q("#tcAnalyst"),epoch=data.snapshot?.epoch??Date.now()/1000;
    el.innerHTML='<div class="tc-intro"><h3>Аналіз стратегій</h3><p>Локальні правила аналізують фактичний paper PnL, вибірку, Profit Factor та доступну просадку. Без зовнішнього AI API і без торгових команд.</p></div>'+
      '<div class="tc-analysis-grid">'+sources().map((s,i)=>{
        const a=findRef(s),observed=a?analyst(a,period,epoch):{level:"warn",label:"Немає рахунку",text:"Перевір джерело або довідкову стратегію."};
        const best=compareCandidates(accountsFor(s.id),period,epoch);
        return '<article class="card tc-analysis-card"><div class="tc-source-top"><h3>'+E(pretty(s.name))+'</h3><span class="badge '+observed.level+'">'+E(observed.label)+'</span></div><small>'+E(a?.label||"—")+'</small><p>'+E(observed.text)+'</p>'+
          (best?'<div class="tc-insight"><small>Найвищий спостережений PnL / поч. капітал</small><b>'+E(best.first.account.label)+'</b><strong class="'+sign(best.first.returnPct)+'">'+E(P(best.first.returnPct)+"%")+'</strong><small>'+best.count+' зіставних стратегій · ≥ '+minimum+' результатів кожна</small></div>':'<div class="tc-insight muted">Недостатньо зіставних стратегій для лідера.</div>')+
          '<button data-tc-analysis="'+i+'">Переглянути стратегії →</button></article>';
      }).join("")+'</div><p class="tc-footnote muted">Лідер — лише спостережений результат за обраний період, не прогноз. Відлік стратегій і модель витрат можуть різнитися. Просадка — за доступною історією, не обов’язково за періодом. '+minimum+' закриттів — орієнтир достатності, не статистична гарантія.</p>';
    el.querySelectorAll("[data-tc-analysis]").forEach(b=>b.onclick=()=>{tab="overview";openBot(sources()[Number(b.dataset.tcAnalysis)].id)});
  }
  function renderReport(){
    const el=q("#tcReport"),dates=data.snapshot?.calendar_days||[],cfg=data.report||{};
    if(!dates.includes(reportDay))reportDay=dates[1]||dates[0]||"";
    const report=buildReport(data.snapshot,refs(),reportDay),today=reportDay===dates[0];
    el.innerHTML='<div class="tc-section"><div><h3>Щоденний звіт</h3><small>'+E(data.snapshot?.timezone||cfg.timezone||"Europe/Kyiv")+' · '+(today?"сьогодні, день ще триває":"закритий календарний день")+'</small></div><button id="tcReportSettings">'+(settingsOpen?"Закрити налаштування":"Telegram · "+(cfg.enabled?"увімкнено":"вимкнено"))+'</button></div>'+
      (settingsOpen?'<article class="card tc-report-config"><h3>Автоматичний звіт у Telegram</h3><p class="muted">'+(cfg.credentials_ready?"Захищені облікові дані налаштовані.":"Спочатку створи data/trading_telegram.secret.json на Raspberry Pi (інструкція README).")+'</p><div class="tc-report-fields"><label><input id="tcReportEnabled" type="checkbox" '+((reportDraft?.enabled??cfg.enabled)?"checked":"")+'> Надсилати щодня</label><label>Час <input id="tcReportTime" type="time" value="'+E(reportDraft?.send_time||cfg.send_time||"09:00")+'"></label><button id="tcSaveReport" class="primary">Зберегти</button></div><small>Вчорашні результати. Один запит на день після обраного часу, коли Hub працює та є свіжі дані. '+E(cfg.last_day?("Остання спроба: "+cfg.last_day+" · "+({sent:"надіслано",sending:"доставка не підтверджена",uncertain:"доставка не підтверджена"}[cfg.last_state]||"—")):"Спроб ще не було")+'</small></article>':'')+
      '<div class="tc-report-day"><label>Дата <select id="tcReportDay">'+dates.map(d=>'<option value="'+E(d)+'" '+(d===reportDay?"selected":"")+'>'+E(d)+(d===dates[0]?" · сьогодні":d===dates[1]?" · вчора":"")+'</option>').join("")+'</select></label><small>Закритий PnL довідкових рахунків</small></div>'+
      '<div class="tc-summary-cards">'+Object.entries(report.totals).map(([c,g])=>'<article class="card tc-total"><small>'+E(c)+'</small><strong class="'+sign(g.available?g.pnl:null)+'">'+E(g.available?money(g.pnl,c):"—")+'</strong><small>'+g.available+' з даними'+(g.missing?" · "+g.missing+" без даних":"")+'</small></article>').join("")+'</div>'+
      '<article class="card tc-report-table"><div class="tc-report-row tc-report-header"><span>Бот / рахунок</span><span>PnL</span><span>Закрито</span><span>Win Rate</span></div>'+
      report.rows.map(r=>'<div class="tc-report-row"><div><b>'+E(pretty(r.source.name))+'</b><small>'+E(r.account?.label||"Немає рахунку")+'</small></div><strong class="'+sign(r.stat?.[0])+'">'+E(r.stat?money(r.stat[0],r.account.currency):"—")+'</strong><div><b>'+E(r.stat?.[1]??"—")+'</b><small>'+E(r.account?({closed:"угод",cycles:"циклів",matched_sell:"SELL"}[r.account.unit]||"результатів"):"")+'</small></div><span>'+E(r.stat?.[1]?pct(100*r.stat[2]/r.stat[1]):"—")+'</span></div>').join("")+'</article>'+
      '<p class="tc-footnote muted">Нуль закритих результатів означає відсутність записів, а не підтвердження безперервної роботи бота. Окремі валюти та paper-рахунки.</p>';
    q("#tcReportSettings").onclick=()=>{settingsOpen=!settingsOpen;renderReport()};
    q("#tcReportDay").onchange=e=>{reportDay=e.target.value;renderReport()};
    if(settingsOpen){
      const draft=()=>{reportDraft={enabled:q("#tcReportEnabled").checked,send_time:q("#tcReportTime").value}};
      q("#tcReportEnabled").onchange=draft;q("#tcReportTime").oninput=draft;
      q("#tcSaveReport").onclick=()=>{draft();request("trading/report",reportDraft)};
    }
  }
  function renderHeat(){
    const el=q("#tcHeat"),a=list();
    if(!a.some(v=>v.id===heatId))heatId=Object.values(refs())[0]||a[0]?.id||"";
    const selected=a.find(v=>v.id===heatId);
    el.innerHTML='<div class="tc-intro"><h3>Trading Heatmap</h3><p>День тижня × година закриття. Обери один рахунок — альтернативні paper-стратегії не змішуються.</p></div><article class="card tc-heat-card"><div class="tc-heat-controls"><label>Бот і стратегія<select id="tcHeatAccount">'+sources().map(s=>'<optgroup label="'+E(pretty(s.name))+'">'+accountsFor(s.id).map(v=>'<option value="'+E(v.id)+'" '+(v.id===heatId?"selected":"")+'>'+E(v.label)+(v.id===refs()[s.id]?" · довідкова":"")+'</option>').join("")+'</optgroup>').join("")+'</select></label><label>Період<select id="tcHeatWindow"><option value="7d">7 днів</option><option value="30d">30 днів</option></select></label><label>Показник<select id="tcHeatMetric"><option value="pnl">Net PnL</option><option value="count">Кількість</option><option value="win">Win Rate</option></select></label></div>'+heatView(selected,heatWindow,heatMetric,data.snapshot?.timezone||"Europe/Kyiv")+'</article>';
    q("#tcHeatWindow").value=heatWindow;q("#tcHeatMetric").value=heatMetric;
    q("#tcHeatAccount").onchange=e=>{heatId=e.target.value;renderHeat()};
    q("#tcHeatWindow").onchange=e=>{heatWindow=e.target.value;renderHeat()};
    q("#tcHeatMetric").onchange=e=>{heatMetric=e.target.value;renderHeat()};
    el.querySelectorAll("[data-tc-cell]").forEach(b=>b.onclick=()=>q("#tcHeatHint").textContent=b.dataset.tcCell);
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
    const showPeriods=tab==="overview"||tab==="analyst";
    const heatScroll=tab==="heatmap"?(q(".tc-heat-scroll")?.scrollLeft||0):0;
    host.innerHTML='<div class="tc-top"><div><span class="badge good">PAPER ONLY</span><small id="tcStatus"></small></div><button class="primary" id="tcRefresh">↻ Оновити</button></div>'+
      '<div class="tc-tabs tc-nav-tabs">'+Object.entries(tabNames).map(([k,label])=>'<button data-tc-tab="'+k+'" class="'+(tab===k?"active":"")+'">'+E(label)+(k==="sources"?" · "+sources().length:"")+'</button>').join("")+'</div>'+
      (showPeriods?'<div class="tc-overview-toolbar"><div class="tc-periods">'+Object.entries(periods).map(([key,label])=>'<button data-tc-period="'+key+'" class="'+(period===key?"active":"")+'">'+E(label)+'</button>').join("")+'</div>'+
        (tab==="overview"&&projectId==null?'<input id="tcSearch" placeholder="Пошук бота…" aria-label="Пошук бота">':'')+'</div>':'')+
      ({overview:projectId==null?'<div id="tcSummary"></div><div class="tc-section"><h3>Торгові боти</h3><small>Один довідковий рахунок на бота</small></div><div class="tc-bots" id="tcBots"></div><p class="tc-footnote muted">Підсумки показують вибрані довідкові paper-рахунки, не спільний реальний депозит. Валюти — окремо. Неповні дані позначено «—».</p>':'<div id="tcBotDetail"></div>',analyst:'<div id="tcAnalyst"></div>',report:'<div id="tcReport"></div>',heatmap:'<div id="tcHeat"></div>',sources:'<div class="alert">Стандартні paper-БД визначаються автоматично. Якщо файл не знайдено — вкажи шлях відносно папки проєкту.</div><div id="tcSources" class="tc-sources"></div>'}[tab]);
    q("#tcRefresh").onclick=()=>trigger();
    host.querySelectorAll("[data-tc-tab]").forEach(b=>b.onclick=()=>{tab=b.dataset.tcTab;projectId=null;render()});
    host.querySelectorAll("[data-tc-period]").forEach(b=>b.onclick=()=>{period=b.dataset.tcPeriod;render()});
    if(tab==="overview"){if(projectId==null){q("#tcSearch").value=query;q("#tcSearch").oninput=e=>{query=e.target.value;renderBots()};summary();renderBots()}else renderBot()}
    else if(tab==="analyst")renderAnalyst();
    else if(tab==="report")renderReport();
    else if(tab==="heatmap"){renderHeat();const sc=q(".tc-heat-scroll");if(sc)sc.scrollLeft=heatScroll}
    else renderSources();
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
      const redraw=force||!data||next.snapshot?.epoch!==data.snapshot?.epoch||JSON.stringify(next.reference)!==JSON.stringify(data.reference)||
          JSON.stringify(next.report)!==JSON.stringify(data.report)||Boolean(next.snapshot)!==Boolean(data.snapshot);
      data=next;
      if(redraw)render();else controls();
      if(!data.running&&!data.retry_in&&!refreshing&&Date.now()-lastAuto>60000&&(!data.snapshot||Date.now()/1000-data.snapshot.epoch>60))queueMicrotask(()=>trigger());
    }catch(e){if(alive()){err=e.message;if(!data)host.innerHTML='<div class="alert warn">'+E(e.message)+'</div>';else controls()}}
    finally{busy=false;if(alive()){clearTimeout(timer);timer=setTimeout(()=>update(),data?.running||refreshing?2500:15000)}}
  }
  host.innerHTML='<div class="card"><h3>Завантаження Trading Center…</h3><p class="muted">Перевіряємо доступні paper-джерела.</p></div>';
  update(true);
  return {refresh:()=>update(true),destroy(){dead=true;clearTimeout(timer)},hasView:()=>alive()&&!!q("#tcRefresh")};
}
const exported={mount,aggregate,curve,F,P,analyst,compareCandidates,buildReport,heatView};
if(typeof module!=="undefined"&&module.exports)module.exports=exported;else global.AylaTrading=exported;
})(typeof window!=="undefined"?window:globalThis);

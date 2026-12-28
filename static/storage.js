"use strict";
(function(global){
const labels={database:"Бази + WAL",logs:"Логи",environment:"Середовища",git:"Git",cache:"Кеш",backup:"Копії",other:"Інше"};
const kinds={project:"Проєкт",folder:"Папка",hub:"Hub",system:"Система"};
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=n=>{if(n==null||!Number.isFinite(Number(n)))return"—";let i=0;n=Number(n);while(Math.abs(n)>=1024&&i<4){n/=1024;i++}return n.toFixed(i?1:0)+" "+["Б","КБ","МБ","ГБ","ТБ"][i]};
const signed=n=>n==null?"—":(n>0?"+":n<0?"−":"")+fmt(Math.abs(n));
const pct=(a,b)=>b>0?Math.max(0,Math.min(100,a/b*100)):0;
function date(v){if(!v)return"—";try{return new Intl.DateTimeFormat("uk-UA",{timeZone:"Europe/Kyiv",dateStyle:"short",timeStyle:"short"}).format(new Date(v))}catch{return"—"}}
function bar(row){
  const total=row.allocated||0;let x=0;
  if(!total)return '<div class="storage-emptybar"></div>';
  const parts=Object.keys(labels).map(k=>{const w=Math.max(0,(row.categories[k]||0)/total*1000);const r='<rect class="st-'+k+'" x="'+x.toFixed(3)+'" y="0" width="'+w.toFixed(3)+'" height="10"/>';x+=w;return r}).join("");
  return '<svg class="storage-bar" viewBox="0 0 1000 10" preserveAspectRatio="none" aria-label="Структура використання диска" role="img">'+parts+'</svg>';
}
function graph(history){
  if(history.length<2)return '<div class="storage-chart-empty"><strong>Поки недостатньо історії</strong><small>Після другого сканування зʼявиться графік вільного місця.</small></div>';
  const oldest=history[0].epoch,last=history.at(-1).epoch;
  const max=Math.max(...history.map(h=>h.total),1), w=600,h=166;
  const x=p=>46+(p.epoch-oldest)/Math.max(1,last-oldest)*(w-58),y=p=>12+(1-p.free/max)*h;
  const coords=history.map(p=>x(p).toFixed(2)+","+y(p).toFixed(2)).join(" ");
  const levels=[0,.25,.5,.75,1].map(v=>{const yy=12+(1-v)*h;return '<line x1="46" y1="'+yy+'" x2="588" y2="'+yy+'" class="st-grid"/><text x="39" y="'+(yy+4)+'" text-anchor="end">'+esc(fmt(max*v).replace(" ",""))+'</text>'}).join("");
  return '<svg class="storage-chart" viewBox="0 0 600 194" role="img" aria-label="Історія вільного місця">'+levels+'<polyline points="'+coords+'" class="st-line"/>'+history.map(p=>'<circle cx="'+x(p).toFixed(2)+'" cy="'+y(p).toFixed(2)+'" r="2.7" class="st-point"><title>'+esc(date(p.time)+" · "+fmt(p.free))+'</title></circle>').join("")+'</svg><div class="storage-chart-dates"><small>'+esc(date(history[0].time))+'</small><small>'+esc(date(history.at(-1).time))+'</small></div>';
}
function rowStatus(r){
  if(r.complete)return "";
  const info=[r.limited?"Ліміт сканування":"",r.errors?r.errors+" недоступних обʼєктів":"",r.skipped_mounts?r.skipped_mounts+" інших файлових систем":""].filter(Boolean).join(" · ");
  return '<span class="badge warn" title="'+esc(info)+'">Частково</span>';
}
function metric(label,value,detail,warning=false){
  return '<article class="card st-metric"><small>'+esc(label)+'</small><strong class="'+(warning?"st-warn":"")+'">'+esc(value)+'</strong><small>'+esc(detail)+'</small></article>';
}
function mount(host,deps){
  let data=null, dead=false, busy=false, timer=null, selected="",query="",kind="all",sort="size";
  let scanPending=false, scanError="";
  const q=s=>host.querySelector(s);
  const isLive=()=>!dead&&host.isConnected;
  function currentRow(){return data?.snapshot?.folders.find(r=>r.path===selected)}
  function listRows(){
    let rows=(data?.snapshot?.folders||[]).filter(r=>(kind==="all"||r.kind===kind)&&(!query||[r.name,r.path].join(" ").toLowerCase().includes(query.toLowerCase())));
    if(sort==="growth")rows=[...rows].sort((a,b)=>(data.folder_growth?.[b.path]?.delta??-Infinity)-(data.folder_growth?.[a.path]?.delta??-Infinity));
    else if(sort==="name")rows=[...rows].sort((a,b)=>a.name.localeCompare(b.name));
    else rows=[...rows].sort((a,b)=>b.allocated-a.allocated);
    return rows;
  }
  function details(){
    const target=q("#storageDetail");
    if(!target)return;
    const r=currentRow();
    if(!r){target.innerHTML='<div class="storage-chart-empty"><strong>Обери папку</strong><small>Деталізація розміру та найбільших файлів.</small></div>';return}
    const growth=data.folder_growth?.[r.path];
    target.innerHTML='<div class="st-detail-head"><div><h3>'+esc(r.name)+'</h3><small class="path">'+esc(r.path)+'</small></div>'+rowStatus(r)+'</div><div class="st-detail-total"><strong>'+esc((r.complete?"":"≥ ")+fmt(r.allocated))+'</strong><small>'+esc(r.estimated?"Логічний розмір (Windows)":"Зайнято на диску")+' · '+esc(r.files.toLocaleString("uk-UA"))+' файлів</small></div>'+bar(r)+'<div class="st-category-list">'+Object.entries(labels).map(([k,n])=>'<div><span><i class="st-swatch st-'+k+'"></i>'+esc(n)+'</span><b>'+esc(fmt(r.categories[k]))+'</b></div>').join("")+'</div><div class="st-detail-foot"><small>Логічний розмір файлів: '+esc(fmt(r.logical))+'</small><small>Зміна: '+esc(growth?signed(growth.delta)+" за "+growth.hours+" год":"потрібен повний зріз ≥ 6 год тому")+'</small>'+(r.overlap?'<small>Входить до іншої папки зі списку. Не додавай розміри разом.</small>':'')+(r.skipped_links?'<small>Пропущено посилань: '+r.skipped_links+'</small>':'')+'</div><h3>Найбільші файли</h3><div class="st-files">'+(r.largest?.length?r.largest.map(f=>'<div class="st-file"><div><b>'+esc(f.path)+'</b><small>'+esc(labels[f.category]||"Інше")+'</small></div><strong>'+esc(fmt(f.allocated))+'</strong></div>').join(""):'<small>Немає доступних файлів для показу.</small>')+'</div><div class="actions">'+(r.project_ids?.length?'<button id="storageProject">Керувати проєктом →</button>':'')+(r.project_ids?.length&&data.cleanup_supported?'<button id="storagePreview">⌫ Перегляд Python-кешу</button>':'')+'</div>';
    q("#storageProject")?.addEventListener("click",()=>deps.openProject(r.project_ids[0]));
    q("#storagePreview")?.addEventListener("click",()=>preview(r));
  }
  function renderList(){
    const root=q("#storageRows");
    if(!root)return;
    const rows=listRows();
    if(!selected||!rows.some(r=>r.path===selected))selected=rows[0]?.path||"";
    root.innerHTML=rows.length?rows.map((r,i)=>{
      const g=data.folder_growth?.[r.path],prefix=r.complete?"":"≥ ";
      return '<button class="st-row '+(r.path===selected?"active":"")+'" data-storage-row="'+i+'"><span class="st-row-name"><b>'+esc(r.name)+'</b><small>'+esc(r.path)+'</small><span class="st-row-meta"><span>'+esc(kinds[r.kind]||r.kind)+'</span>'+rowStatus(r)+(r.overlap?'<span>Вкладена</span>':'')+'</span></span><span class="st-row-size"><strong>'+esc(prefix+fmt(r.allocated))+'</strong><small class="'+(g?.delta>0?"st-warn":g?.delta<0?"st-good":"")+'">'+esc(g?signed(g.delta)+" / "+g.hours+" год":"—")+'</small>'+bar(r)+'</span><span class="st-arrow">›</span></button>';
    }).join(""):'<div class="empty">За цим фільтром папок немає.</div>';
    root.querySelectorAll("[data-storage-row]").forEach(b=>b.onclick=()=>{selected=rows[Number(b.dataset.storageRow)].path;renderList()});
    if(q("#storageCount"))q("#storageCount").textContent=rows.length+" з "+(data.snapshot?.folders.length||0);
    details();
  }
  function controls(){
    const current=data?.current_disk;
    if(!current)return;
    const running=data.running||scanPending,retry=data.retry_in||0;
    q("#storageScan").disabled=running||retry>0;
    q("#storageSystemScan").disabled=running||retry>0;
    q("#storageScan").textContent=running?"Сканування…":"↻ Сканувати";
    q("#storageScanState").textContent=running?"Сканування у фоні — можна залишити вкладку":scanError||data.error||(retry>0?"Новий запуск через ≈ "+retry+" с":data.snapshot?"Останнє сканування: "+date(data.snapshot.time)+(data.snapshot.system?" · розширений зріз":""):"Очікується перше сканування");
  }
  function render(){
    if(!isLive()||!data)return;
    const s=data.snapshot,d=data.current_disk||s?.disk,used=pct(d.used,d.total),hist=data.disk_history||[];
    const forecast=data.forecast_days;
    host.innerHTML='<div class="st-top"><div><h2>Storage Intelligence</h2><small id="storageScanState"></small></div><div class="actions"><button id="storageSystemScan">Сканувати також систему</button><button class="primary" id="storageScan">↻ Сканувати</button></div></div><div class="st-metrics">'+metric("Вільно зараз",fmt(d.free),"З "+fmt(d.total)+" · "+used.toFixed(1)+"% зайнято",used>=85)+metric("Зміна вільного місця",signed(data.free_change_per_day),data.free_change_per_day==null?"Потрібно ≥24 год та 3 виміри":"Середня зміна за добу")+metric("Прогноз заповнення",forecast==null?"—":forecast<1?"< 1 доби":forecast>365?"> 365 днів":Math.ceil(forecast)+" днів",forecast==null?"Недостатньо даних або не зростає":"За поточним темпом, орієнтовно",forecast!=null&&forecast<14)+metric("Перевірено папок",s?String(s.folders.length):"—",s?s.folders.filter(r=>!r.complete).length+" часткових · "+s.duration+" с":"Кожні "+data.interval_hours+" год")+'</div>'+
      '<div class="st-overview"><article class="card"><div class="section st-section"><h3>Основний диск</h3><span class="badge '+(used>=85?"warn":"good")+'">'+(used>=85?"Мало місця":"У нормі")+'</span></div><div class="st-disk-number"><b>'+esc(fmt(d.used))+'</b><small>з '+esc(fmt(d.total))+'</small></div><progress max="100" value="'+used.toFixed(2)+'"></progress><div class="st-disk-meta"><span>Зайнято '+used.toFixed(1)+'%</span><span>Вільно '+esc(fmt(d.free))+'</span></div><small class="path">'+esc(d.path)+'</small>'+(s?.volumes?.filter(v=>v.device!==d.device).map(v=>'<div class="st-other-disk"><small class="path">'+esc(v.path)+'</small><strong>'+esc(fmt(v.free))+' вільно / '+esc(fmt(v.total))+'</strong><progress max="100" value="'+pct(v.used,v.total).toFixed(1)+'"></progress></div>').join("")||"")+'</article><article class="card"><div class="section st-section"><h3>Історія вільного місця</h3><small>До '+data.retention_days+' днів · '+hist.length+' вимірів</small></div>'+graph(hist)+'</article></div>'+
      (s?.special?.length?'<div class="alert">'+s.special.map(v=>'<b>'+esc(v.path)+'</b> · '+esc(fmt(v.allocated))+' · '+esc(v.note)).join(" ")+'</div>':'')+
      '<div class="st-section-title"><div><h2>Папки та проєкти</h2><small>Зайняте місце, а не сумарний розмір логічних файлів'+(s?.folders.some(r=>r.estimated)?' (Windows: логічний розмір)':'')+'. Не підсумовуй вкладені папки.</small></div><small id="storageCount"></small></div><div class="toolbar st-filter"><input id="storageSearch" placeholder="Пошук папки…" aria-label="Пошук папки"><select id="storageKind" aria-label="Тип папки"><option value="all">Усі папки</option><option value="project">Мої проєкти</option><option value="folder">Інші папки</option><option value="hub">Hub</option><option value="system">Системні</option></select><select id="storageSort" aria-label="Сортування"><option value="size">За розміром ↓</option><option value="growth">За зростанням ↓</option><option value="name">За назвою</option></select></div><div class="st-legend">'+Object.entries(labels).map(([k,n])=>'<span><i class="st-swatch st-'+k+'"></i>'+esc(n)+'</span>').join("")+'</div><div class="st-inventory"><article class="card st-list" id="storageRows"></article><article class="card st-detail" id="storageDetail"></article></div><p class="st-note muted">'+(s?.omitted?esc(s.omitted)+" каталогів пропущено або не вмістилося в ліміт. ":"")+'Скануються зареєстровані проєкти та папки дозволених коренів. Посилання та інші монтування не обходяться; чутливі назви приховані. Для часткових зрізів розмір є нижньою оцінкою. Нічого не видаляється автоматично.</p>';
    q("#storageSearch").value=query;q("#storageKind").value=kind;q("#storageSort").value=sort;
    q("#storageSearch").oninput=e=>{query=e.target.value;renderList()};
    q("#storageKind").onchange=e=>{kind=e.target.value;renderList()};
    q("#storageSort").onchange=e=>{sort=e.target.value;renderList()};
    q("#storageScan").onclick=()=>scan(false);
    q("#storageSystemScan").onclick=()=>scan(true);
    renderList();controls();
  }
  async function update(force=false){
    if(!isLive()||busy)return;
    busy=true;
    try{
      const next=await deps.api("storage");
      if(!isLive())return;
      const redraw=force||!data||next.snapshot?.epoch!==data.snapshot?.epoch||next.current_disk?.free!==data.current_disk?.free&&document.activeElement?.id!=="storageSearch";
      data=next;
      if(redraw)render();else controls();
    }catch(e){if(isLive()){scanError=e.message;if(!data)host.innerHTML='<div class="alert warn">'+esc(e.message)+'</div>';else controls()}}
    finally{busy=false;if(isLive()){clearTimeout(timer);timer=setTimeout(()=>update(),data?.running||scanPending?3000:15000)}}
  }
  async function scan(system){
    if(scanPending||data.running)return;
    scanPending=true;scanError="";controls();
    try{
      const r=await deps.api("storage/scan",{system});
      if(!r.accepted){scanError=r.reason;deps.toast(r.reason,true)}else{data.running=true}
    }catch(e){scanError=e.message;deps.toast(e.message,true)}
    finally{scanPending=false;if(isLive()){controls();update(true)}}
  }
  async function preview(row){
    const btn=q("#storagePreview");if(btn)btn.disabled=true;
    try{
      const r=await deps.api("storage/preview",{id:row.project_ids[0]});
      if(!isLive())return;
      deps.modal("Перегляд очищення Python-кешу",'<div class="alert">Лише старі файли .pyc (від 7 днів) у __pycache__ із наявним .py. Без .venv, баз даних і логів. Python може створити кеш знову.</div><h3>'+esc(r.name)+' · '+r.files.length+' файлів · до '+esc(fmt(r.allocated))+'</h3>'+(r.limited||r.errors?'<p class="muted">Перегляд частковий. Лише показані кандидати можуть бути видалені.</p>':'')+'<div class="st-preview-files">'+r.files.map(f=>'<div class="st-file"><b>'+esc(f.path)+'</b><strong>'+esc(fmt(f.allocated))+'</strong></div>').join("")+'</div>'+(r.files.length?'<label>Введи CLEAR PYC для підтвердження<input id="storageConfirm" autocomplete="off" placeholder="CLEAR PYC"></label><button class="danger" id="storageClean" disabled>Видалити показаний кеш</button><small>Перегляд дійсний 5 хвилин.</small>':'<p class="muted">Безпечних кандидатів не знайдено.</p>'));
      const input=document.getElementById("storageConfirm"),confirmBtn=document.getElementById("storageClean");
      if(input&&confirmBtn){input.oninput=()=>{confirmBtn.disabled=input.value!=="CLEAR PYC"};confirmBtn.onclick=async()=>{
        if(input.value!=="CLEAR PYC")return;confirmBtn.disabled=true;input.disabled=true;
        try{const result=await deps.api("storage/clean",{token:r.token,confirm:input.value});deps.closeModal();deps.toast("Видалено "+result.removed+" файлів · до "+fmt(result.allocated)+" · пропущено "+result.skipped+". Розміри папок оновляться після сканування.");if(isLive())update(true)}
        catch(e){deps.toast(e.message,true);deps.closeModal()}
      }}
    }catch(e){deps.toast(e.message,true)}
    finally{if(btn)btn.disabled=false}
  }
  host.innerHTML='<div class="card"><h3>Завантаження сховища…</h3><p class="muted">Читаємо останній накопичений зріз.</p></div>';
  update(true);
  return {refresh:()=>update(true),destroy(){dead=true;clearTimeout(timer)},hasView:()=>isLive()&&!!q("#storageScan")};
}
const exported={mount,fmt,signed,pct,graph,bar,rowStatus};
if(typeof module!=="undefined"&&module.exports)module.exports=exported;else global.AylaStorage=exported;
})(typeof window!=="undefined"?window:globalThis);

"use strict";
const assert=require("node:assert/strict");
const t=require("../static/trading.js");
const flush=()=>new Promise(r=>setImmediate(r));
function node(){
  let html="",cache=new Map();return {
    get innerHTML(){return html},set innerHTML(v){html=v;cache=new Map()},
    textContent:"",value:"",checked:false,disabled:false,isConnected:true,onclick:null,oninput:null,onchange:null,
    querySelectorAll(sel){
      if(cache.has(sel))return cache.get(sel);
      const attr=sel.slice(1,-1),key=attr.slice(5).replace(/-([a-z])/g,(_,v)=>v.toUpperCase());
      const results=Array.from(html.matchAll(new RegExp(attr+'="([^"]*)"','g'))).map(m=>{const n=node();n.dataset={[key]:m[1]};return n});
      cache.set(sel,results);return results;
    }
  };
}
(async()=>{
  const a=(id,p,c,pnl)=>({id,project_id:p,project:"Bot "+p,label:"<img onerror=x>",strategy:id,currency:c,mode:"paper",unit:"closed",capital:100,equity:100+pnl,net_pnl:pnl,roi_pct:pnl,fees_total:.2,fee_label:"Комісії",equity_basis:"equity",periods:{"7d":{pnl,closed:40,wins:20,win_rate:50,pf:2,fees:.2},all:{pnl,closed:40}},daily:[{day:"2027-01-01",pnl}],history_complete:true,recent:[{symbol:"<script>",time:"2027-01-01T10:00:00Z",pnl,side:"LONG",fee:.2}],source:"data/paper.sqlite3",calendar:{"2027-01-01":[pnl,40,20]},heat:{"7d":{complete:true,cells:[[0,pnl,40,20]]},"30d":{complete:false,cells:[[24,pnl,40,20]]}}});
  const accounts=[a("a",1,"USDT",1),a("b",1,"USDT",10),a("c",2,"USD",5)];
  const g=t.aggregate(accounts,{1:"b",2:"c"},"7d","all");
  assert.equal(g.count,2);assert.equal(g.groups.length,2);
  assert.equal(g.groups.find(v=>v.currency==="USDT").pnl,10);
  assert.equal(t.aggregate(accounts,{1:"b",2:"c"},"24h","all").missing,2);
  assert.match(t.curve(accounts[0]),/<polyline/);
  assert.equal(t.analyst(accounts[0],"7d",Date.now()/1000).sample,true);
  assert.equal(t.analyst(accounts[0],"24h",Date.now()/1000).label,"Неповні дані");
  assert.equal(t.compareCandidates(accounts.slice(0,2),"7d",Date.now()/1000).first.account.id,"b");
  assert.equal(t.compareCandidates(accounts,"7d",Date.now()/1000),null);
  // Insufficient samples do not qualify as comparison leaders.
  const low={...accounts[1],periods:{"7d":{pnl:100,closed:1}}};
  assert.equal(t.compareCandidates([accounts[0],low],"7d",Date.now()/1000),null);
  const html=t.heatView(accounts[0],"7d","pnl","Europe/Kyiv");
  assert.equal((html.match(/data-tc-cell=/g)||[]).length,168);
  assert.match(html,/pos4/);assert.match(t.heatView(accounts[0],"30d","count","Europe/Kyiv"),/часткова історія/);
  console.log("OK currency-safe summaries, rule-based analyst and all 168 heatmap buckets");

  const nodes=new Map(),host=node(),calls=[],get=s=>{if(!nodes.has(s))nodes.set(s,node());return nodes.get(s)};
  host.querySelector=get;
  global.document={getElementById:id=>get("#"+id)};
  const source={id:1,name:"Bot 1",adapter:"rsi",manual:false,files:["data/paper.sqlite3"],account_count:2,status:"ok",message:"Читання успішне"};
  let shown="";
  const d={running:false,retry_in:0,error:"",adapters:[{id:"rsi",name:"RSI Hunter",paths:["data/paper.sqlite3"]}],
    snapshot:{epoch:Date.now()/1000,time:"2027-01-02T10:00:00Z",timezone:"Europe/Kyiv",calendar_days:["2027-01-02","2027-01-01"],accounts,sources:[source,{...source,id:2,name:"Bot 2",account_count:1}]},
    reference:{1:"a",2:"c"},report:{enabled:false,send_time:"09:00",credentials_ready:false,timezone:"Europe/Kyiv",primary:{}}};
  assert.equal(t.buildReport(d.snapshot,d.reference,"2027-01-01").totals.USDT.pnl,1);
  assert.equal(t.buildReport(d.snapshot,d.reference,"2027-01-02").totals.USDT.missing,1);
  const v=t.mount(host,{api:async(path,body)=>{
    calls.push([path,body]);if(path==="trading")return d;
    if(path==="trading/primary"){d.reference[body.id]=body.account_id||"a";return {ok:true}}
    if(path==="trading/report"){d.report={...d.report,...body};return d.report}
    if(path==="trading/source")return {ok:true};if(path==="trading/refresh")return {accepted:true};throw Error(path)
  },toast:()=>{},modal:(_,h)=>{shown=h},closeModal:()=>{},openProject:()=>{}});
  try{
    await flush();
    const clickTab=k=>host.querySelectorAll("[data-tc-tab]").find(b=>b.dataset.tcTab===k).onclick();
    assert.match(host.innerHTML,/PAPER ONLY/);
    assert.equal(get("#tcBots").querySelectorAll("[data-tc-bot]").length,2);
    assert.match(get("#tcBots").innerHTML,/&lt;img/);
    assert.doesNotMatch(get("#tcBots").innerHTML,/<img/);
    assert.doesNotMatch(get("#tcBots").innerHTML,/data-tc-strategy/);
    get("#tcBots").querySelectorAll("[data-tc-bot]")[0].onclick();
    assert.equal(get("#tcBotDetail").querySelectorAll("[data-tc-strategy]").length,2);
    assert.match(get("#tcDetail").innerHTML,/&lt;script&gt;/);
    get("#tcBotDetail").querySelectorAll("[data-tc-strategy]")[1].onclick();
    get("#tcPrimary").onclick();await flush();
    assert.equal(d.reference[1],"b");
    get("#tcBack").onclick();
    get("#tcSearch").oninput({target:{value:"absent"}});assert.match(get("#tcBots").innerHTML,/не знайдено/);
    clickTab("analyst");assert.match(get("#tcAnalyst").innerHTML,/Найвищий спостережений/);
    clickTab("report");assert.match(get("#tcReport").innerHTML,/2027-01-01/);
    get("#tcReportSettings").onclick();get("#tcReportTime").value="08:00";get("#tcReportEnabled").checked=false;get("#tcSaveReport").onclick();await flush();
    assert.equal(calls.find(x=>x[0]==="trading/report")[1].send_time,"08:00");
    clickTab("heatmap");assert.match(get("#tcHeat").innerHTML,/data-tc-cell/);
    get("#tcHeat").querySelectorAll("[data-tc-cell]")[0].onclick();assert.match(get("#tcHeatHint").textContent,/Пн/);
    clickTab("sources");get("#tcSources").querySelectorAll("[data-tc-source]")[0].onclick();
    assert.match(shown,/Це саме paper-БД/);
    const check=get("#tcPaperConfirm");get("#tcSaveSource").onclick();assert.equal(calls.filter(x=>x[0]==="trading/source").length,0);
    check.checked=true;check.onchange();get("#tcSaveSource").onclick();await flush();
    assert.equal(calls.find(x=>x[0]==="trading/source")[1].paper_confirmed,true);
    console.log("OK project-first layout, detail navigation, primary selection, report settings, heatmap and source confirmation");
  }finally{v.destroy()}
  assert.equal(v.hasView(),false);
})().catch(e=>{console.error(e);process.exitCode=1});

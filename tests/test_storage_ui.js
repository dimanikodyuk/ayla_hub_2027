"use strict";
const assert=require("node:assert/strict");
const st=require("../static/storage.js");
const flush=()=>new Promise(r=>setImmediate(r));
function makeNode(){return {innerHTML:"",textContent:"",value:"",disabled:false,isConnected:true,onclick:null,oninput:null,onchange:null,addEventListener(k,fn){this["on"+k]=fn},querySelectorAll(){return []}}}
(async()=>{
  assert.equal(st.fmt(1024),"1.0 КБ");
  assert.equal(st.signed(-2048),"−2.0 КБ");
  assert.equal(st.pct(2,1),100);
  assert.match(st.graph([]),/недостатньо історії/);
  assert.match(st.graph([{epoch:1,time:"2026-12-27T10:00:00Z",total:100,free:90},{epoch:2,time:"2026-12-28T10:00:00Z",total:100,free:80}]),/<polyline/);
  assert.match(st.rowStatus({complete:false,limited:true}),/Частково/);
  assert.match(st.bar({allocated:100,categories:{database:50,logs:50}}),/width="500.000"/);
  console.log("OK storage formatting, bounded graph and category bar");
  const nodes=new Map(),host=makeNode(),calls=[],toasts=[];
  const get=s=>{if(!nodes.has(s))nodes.set(s,makeNode());return nodes.get(s)};
  host.querySelector=get;
  Object.defineProperty(get("#storageRows"),"innerHTML",{get(){return this.html||""},set(v){this.html=v;this.children=Array.from(v.matchAll(/data-storage-row="(\d+)"/g)).map(m=>{const n=makeNode();n.dataset={storageRow:m[1]};return n})}});
  get("#storageRows").querySelectorAll=()=>get("#storageRows").children||[];
  global.document={activeElement:null,getElementById:id=>get("#"+id)};
  const row={path:"/bot",name:'<img onerror="oops">',kind:"project",project_ids:[3],allocated:1024,logical:2048,files:2,complete:true,categories:{database:512,other:512},largest:[{path:"data/<script>.sqlite",allocated:512,category:"database"}]};
  const d={current_disk:{used:900,free:100,total:1000,path:"/disk",device:"1"},snapshot:{epoch:1,time:"2026-12-28T10:00:00Z",folders:[row],duration:.1,omitted:0,volumes:[],special:[]},disk_history:[],folder_growth:{},running:false,retry_in:0,retention_days:30,interval_hours:6,cleanup_supported:true};
  let shownModal="",closed=0;
  const api=async(path,body)=>{
    calls.push([path,body]);
    if(path==="storage")return {...d};
    if(path==="storage/scan"){d.running=true;return {accepted:true}}
    if(path==="storage/preview")return {name:row.name,id:3,token:"preview",files:[{path:"__pycache__/main.cpython-313.pyc",allocated:1024}],allocated:1024};
    if(path==="storage/clean")return {removed:1,allocated:1024,skipped:0};
    throw Error(path)
  };
  const view=st.mount(host,{api,toast:(...v)=>toasts.push(v),modal:(_,html)=>{shownModal=html},closeModal:()=>closed++,openProject:()=>{}});
  await flush();
  assert.match(host.innerHTML,/Storage Intelligence/);
  assert.match(get("#storageRows").innerHTML,/&lt;img/);
  assert.doesNotMatch(get("#storageRows").innerHTML,/<img/);
  assert.match(get("#storageDetail").innerHTML,/&lt;script&gt;/);
  assert.match(host.innerHTML,/Мало місця/);
  get("#storageSearch").oninput({target:{value:"absent"}});
  assert.match(get("#storageRows").innerHTML,/папок немає/);
  get("#storageSearch").oninput({target:{value:"bot"}});
  await get("#storagePreview").onclick();
  assert.match(shownModal,/CLEAR PYC/);
  assert.deepEqual(calls.find(c=>c[0]==="storage/preview")[1],{id:3});
  const confirm=get("#storageConfirm"),button=get("#storageClean");
  confirm.value="bad";confirm.oninput();assert.equal(button.disabled,true);
  confirm.value="CLEAR PYC";confirm.oninput();assert.equal(button.disabled,false);
  await button.onclick();
  assert.equal(closed,1);
  assert.deepEqual(calls.find(c=>c[0]==="storage/clean")[1],{token:"preview",confirm:"CLEAR PYC"});
  await flush();
  await get("#storageSystemScan").onclick();
  await flush();
  assert.deepEqual(calls.find(c=>c[0]==="storage/scan")[1],{system:true});
  assert.equal(get("#storageScan").disabled,true);
  view.destroy();
  assert.equal(view.hasView(),false);
  console.log("OK storage mount, search, escaped paths, preview confirmation, extended scan and cleanup");
})().catch(e=>{console.error(e);process.exitCode=1});

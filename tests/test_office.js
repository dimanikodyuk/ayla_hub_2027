"use strict";
// Dependency-free tests; run with node tests/test_office.js (Node is not required at runtime).
const assert=require("node:assert/strict"),of=require("../static/office.js");
function p(id,active="active",extra={}){return {id,name:"Worker "+id,service:"bot-"+id+".service",status:{ActiveState:active,MainPID:100+id,NRestarts:"0",CPUPercent:10,...extra}}}
let tests=0;function test(name,fn){fn();tests++;console.log("OK",name)}
test("state mappings",()=>{
  assert.equal(of.modeFor(p(1)),"work");assert.equal(of.modeFor(p(1,"active",{CPUPercent:70})),"busy");
  assert.equal(of.modeFor(p(1),100,200),"coffee");assert.equal(of.modeFor(p(1),200,200),"work");
  assert.equal(of.modeFor(p(1,"activating")),"enter");assert.equal(of.modeFor(p(1,"activating",{SubState:"auto-restart"})),"coffee");
  assert.equal(of.modeFor(p(1,"failed"),0,500),"error");assert.equal(of.modeFor(p(1,"inactive")),"idle");
  assert.equal(of.modeFor(p(1,"deactivating")),"leaving");assert.equal(of.modeFor({...p(1),service:""}),"unbound");
  assert.equal(of.modeFor(p(1,"unknown")),"unknown");
});
test("restart detection is based on process identity or restart count",()=>{
  assert.equal(of.restartObserved(p(1),p(1,"active",{MainPID:300})),true);
  assert.equal(of.restartObserved(p(1),p(1,"active",{NRestarts:"1"})),true);
  assert.equal(of.restartObserved(p(1),p(1)),false);
  assert.equal(of.restartObserved(p(1,"inactive",{MainPID:0}),p(1)),false);
  assert.equal(of.restartObserved(p(1),p(1,"failed",{MainPID:0})),false);
  assert.equal(of.restartObserved(p(1),{...p(1),service:"other.service"}),false);
});
test("walk to coffee and return; errors override break",()=>{
  const L=of.layout(6),d=L.desks[0],a=of.initialActor(p(1),d,L,0);
  of.syncActor(a,p(1,"active",{MainPID:300}),d,L,100,true);
  assert.equal(a.mode,"coffee");assert.ok(a.route.length>=3);
  for(let i=0;i<100;i++)of.move(a,.1);
  assert.deepEqual({x:a.x,y:a.y},of.target(d,"coffee",L));
  of.syncActor(a,p(1,"active",{MainPID:300}),d,L,16000,true);
  assert.equal(a.mode,"work");
  for(let i=0;i<100;i++)of.move(a,.1);
  assert.deepEqual({x:a.x,y:a.y},of.seat(d));
  of.syncActor(a,p(1,"failed"),d,L,16001,true);assert.equal(a.mode,"error");
});
test("stop, start, reduced-motion, lobby positions",()=>{
  const L=of.layout(6),d=L.desks[5],a=of.initialActor(p(6),d,L,0);
  of.syncActor(a,p(6,"inactive"),d,L,1,false);assert.equal(a.mode,"idle");
  assert.deepEqual({x:a.x,y:a.y},of.target(d,"idle",L));
  of.syncActor(a,p(6,"activating"),d,L,2,true);assert.equal(a.mode,"enter");
  for(let i=0;i<100;i++)of.move(a,.1);
  assert.deepEqual({x:a.x,y:a.y},of.target(d,"enter",L));
  of.syncActor(a,p(6),d,L,3,false);assert.deepEqual({x:a.x,y:a.y},of.seat(d));
});
test("layout and pointer hit testing",()=>{
  for(const n of [0,1,6,7,12]){
    const L=of.layout(n);assert.equal(L.desks.length,n);assert.ok(L.H>=342);
    for(const d of L.desks){assert.ok(d.x+99<380);assert.ok(d.y+70<L.H-25)}
  }
  const L=of.layout(3),actors=new Map([1,2,3].map((id,i)=>[id,of.initialActor(p(id),L.desks[i],L,0)]));
  const canvas={getBoundingClientRect:()=>({left:10,top:20,width:1120,height:L.H*2})},d=L.desks[1];
  assert.equal(of.identify(canvas,{clientX:10+2*(d.x+12),clientY:20+2*(d.y+10)},L,actors),2);
  assert.equal(of.identify(canvas,{clientX:12,clientY:22},L,actors),null);
});
test("day/night Kyiv time",()=>{
  assert.equal(of.nightAt(new Date("2026-12-28T12:00:00Z")),false);
  assert.equal(of.nightAt(new Date("2026-12-28T22:00:00Z")),true);
});
test("HD resolution and memory bounds",()=>{
  assert.equal(of.resolutionScale(1200,1,342),3);
  assert.equal(of.resolutionScale(600,3,342),4);
  assert.equal(of.resolutionScale(1600,3,542),3);
  assert.equal(of.resolutionScale(0,1,342),1);
  const L=of.layout(6),scale=of.resolutionScale(1280,2,L.H);
  assert.ok(of.W*L.H*scale*scale<=4200000);
});
test("Ayla patrol and bed animation",()=>{
  const L=of.layout(6),walk=(L.H-132)/22,side=40/25;
  let reachedBed=false;
  for(let t=0;t<40000;t+=100){const pos=of.dogPosition(L,t,true);assert.ok(pos.x>=348&&pos.x<=388);assert.ok(pos.y>=87&&pos.y<=L.H-45);if(pos.mode==="rest")reachedBed=true}
  assert.ok(reachedBed);assert.equal(of.dogPosition(L,(walk+side+1)*1000,true).mode,"rest");
});
test("family visits cover every desk and return on repeat",()=>{
  for(const n of [0,1,6,12]){
    const L=of.layout(n),plan=of.buildVisitPlan(L),start=1800;
    const checks=plan.tracks.flat().filter(s=>s.phase==="inspect").map(s=>s.desk).sort((a,b)=>a-b);
    assert.deepEqual(checks,Array.from({length:n},(_,i)=>i));
    for(const track of plan.tracks){
      for(let i=1;i<track.length;i++){
        assert.deepEqual(track[i].from,track[i-1].to);
        assert.equal(track[i].start,track[i-1].end);
      }
    }
    assert.equal(of.visitScene(L,plan,start-1,start),null);
    assert.equal(of.visitScene(L,plan,start, start).owners.length,2);
    const coffee=of.visitScene(L,plan,start+plan.coffeeStart+100,start);
    assert.ok(coffee.owners.every(a=>a.phase==="coffee"));
    const play=of.visitScene(L,plan,start+plan.playStart+1000,start);
    assert.ok(play.owners.every(a=>a.phase==="play"));
    assert.ok(play.ball.x>=443&&play.ball.x<=496);
    assert.ok(play.dog.x>=438&&play.dog.x<=501);
    const before=of.visitScene(L,plan,start+plan.playStart-.01,start).dog;
    const after=of.visitScene(L,plan,start+plan.playStart,start).dog;
    assert.ok(Math.hypot(before.x-after.x,before.y-after.y)<.1);
    assert.equal(of.visitScene(L,plan,start+plan.end+.1,start),null);
    assert.equal(of.visitScene(L,plan,start+plan.cycle+1,start).owners.length,2);
  }
});
test("mount lifecycle, roster, pagination and offline controls",()=>{
  const noop=()=>{},ctx={setTransform:noop,fillRect:noop,beginPath:noop,moveTo:noop,lineTo:noop,stroke:noop,fillText:noop,drawImage:noop,measureText:t=>({width:String(t).length*5})};
  const nodes=new Map(),listeners=new Map(),queue=new Map();let next=0;
  function node(){return {innerHTML:"",textContent:"",isConnected:true,disabled:false,onclick:null,classList:{toggle:noop},setAttribute:noop,addEventListener:noop,getContext:()=>ctx,getBoundingClientRect:()=>({left:0,top:0,width:560,height:342})}}
  const host=node();host.querySelector=s=>{if(!nodes.has(s))nodes.set(s,node());return nodes.get(s)};
  global.document={hidden:false,createElement:node,addEventListener:(n,f)=>listeners.set(n,f),removeEventListener:(n)=>listeners.delete(n)};
  global.requestAnimationFrame=f=>{queue.set(++next,f);return next};global.cancelAnimationFrame=i=>queue.delete(i);
  global.matchMedia=()=>({matches:false});
  const projects=Array.from({length:13},(_,i)=>p(i+1));
  projects[0].name='<img src=x onerror=alert(1)>';
  const data={projects,events:[],metrics:{cpu:10,ram:20,temp:48}};
  const app=of.mount(host,data,{ram:()=> "10 МБ",uptime:()=> "5 хв",links:()=>""});
  assert.equal(host.querySelector("#officePage").textContent,"1 / 2");
  assert.ok(!host.querySelector("#officeRoster").innerHTML.includes("<img"));
  assert.ok(host.querySelector("#officeRoster").innerHTML.includes("&lt;img"));
  assert.equal(queue.size,1);
  assert.equal(host.querySelector("#officeVisit").disabled,false);
  host.querySelector("#officeVisit").onclick();
  assert.match(host.querySelector("#officeFamilyStatus").textContent,/Дмитро й Наталка в офісі/);
  host.querySelector("#officeNext").onclick();assert.equal(host.querySelector("#officePage").textContent,"2 / 2");
  assert.match(host.querySelector("#officeRoster").innerHTML,/Worker 13/);
  host.querySelector("#officePrev").onclick();assert.equal(host.querySelector("#officePage").textContent,"1 / 2");
  host.querySelector("#officePause").onclick();assert.equal(queue.size,0);assert.equal(host.querySelector("#officeVisit").disabled,true);
  host.querySelector("#officePause").onclick();assert.equal(queue.size,1);
  document.hidden=true;listeners.get("visibilitychange")();assert.equal(queue.size,0);
  document.hidden=false;listeners.get("visibilitychange")();assert.equal(queue.size,1);
  app.update(data,false);assert.equal(queue.size,0);assert.equal(host.querySelector("#officeVisit").disabled,true);assert.match(host.querySelector("#officeLive").textContent,/Немає зв’язку/);
  assert.match(host.querySelector("#officeDetail").innerHTML,/disabled/);
  app.update(data,true);assert.equal(queue.size,1);
  app.destroy();assert.equal(queue.size,0);assert.equal(listeners.size,0);assert.equal(app.hasCanvas(),false);
});
console.log(tests+" office tests passed.");

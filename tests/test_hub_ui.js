"use strict";
// Exercise reconnect logic in isolation, with a mocked browser and HTTP responses.
const vm=require("node:vm"),fs=require("node:fs"),assert=require("node:assert/strict");
const script=fs.readFileSync(require("node:path").join(__dirname,"../static/app.js"),"utf8");
const code=script.slice(script.indexOf("function resumeHubRefresh"),script.indexOf("function navigate(p)"));
async function scenario(responses,postError=null){
  let now=0,requests=[],toasts=[],login=0,render=0,dialog=0,sessionReads=0;
  const notice={hidden:true,textContent:""},msg={textContent:""},btn={disabled:false};
  const ctx=vm.createContext({
    hubStatus:{managed_here:true,permission:true,instance_id:"old"},
    hubRestarting:false,timer:1,logsTimer:2,page:"settings",csrf:"old-token",
    confirm:()=>true,clearInterval:()=>{},setInterval:()=>3,
    setTimeout:(fn,ms)=>{if(ms===1600){now+=ms;queueMicrotask(fn)}return 1},clearTimeout:()=>{},
    Date:{now:()=>now},
    AbortController,fetch:async path=>{
      assert.equal(path,"/api/session");sessionReads++;
      const response=responses.shift();
      if(response instanceof Error||!response)throw response||Error("offline");
      return {ok:true,json:async()=>response};
    },
    api:async (path,body)=>{requests.push([path,body]);if(postError)throw postError;return {accepted:true,instance_id:"old"}},
    modal:()=>{dialog++},closeModal:()=>{dialog=0},
    showLogin:()=>{login++},showApp:async()=>{},toast:(s,b)=>toasts.push([s,b]),
    renderSettings:()=>{render++},refresh:()=>{},$:s=>s==="#loginNotice"?notice:msg,
    btn
  });
  vm.runInContext(code,ctx);
  await vm.runInContext("restartHub(btn)",ctx);
  return {requests,toasts,login,render,dialog,sessionReads,notice,btn,ctx};
}
(async()=>{
  let r=await scenario([Error("offline"),{instance_id:"old",authenticated:true,hub_restart:{state:"queued"}},{instance_id:"new",authenticated:false}]);
  assert.equal(r.login,1);assert.equal(r.notice.hidden,false);assert.match(r.notice.textContent,/успішно/);
  assert.equal(r.requests.length,1);assert.equal(r.requests[0][0],"hub/restart");assert.equal(r.requests[0][1].confirm,"ayla-hub-2027.service");assert.equal(r.dialog,0);
  console.log("OK confirms a new Hub process before success");
  r=await scenario([{instance_id:"old",authenticated:true,hub_restart:{state:"failed",message:"sudo denied"}}]);
  assert.equal(r.login,0);assert.equal(r.btn.disabled,false);assert.equal(r.toasts[0][0],"sudo denied");assert.equal(r.toasts[0][1],true);
  console.log("OK reports denied restart without false success");
  const denied=Error("Дозвіл потрібен");denied.status=403;
  r=await scenario([],denied);assert.equal(r.sessionReads,0);assert.equal(r.btn.disabled,false);assert.equal(r.login,0);
  console.log("OK no reconnect loop for explicit HTTP refusal");
  r=await scenario([{instance_id:"new",authenticated:false}],Error("connection reset"));
  assert.equal(r.login,1);assert.equal(r.notice.hidden,false);
  console.log("OK verifies success if restart response was lost");
})().catch(error=>{console.error(error);process.exitCode=1});

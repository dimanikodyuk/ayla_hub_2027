/* Ayla Living Office — original pixel-art visualization. All animation runs locally. */
(function(global){
"use strict";
const W=560, PAGE_SIZE=12, STEP=100, FIRST_Y=99;
const colors={work:"#75edb8",busy:"#ffca74",coffee:"#c7a1ff",enter:"#6bbcff",idle:"#95a5b9",error:"#ff8793",unknown:"#e4bb7d",unbound:"#a1aec0",leaving:"#95a5b9"};
const modes={work:"За роботою",busy:"Інтенсивно працює",coffee:"Кава · рестарт",enter:"Заходить в офіс",idle:"Відпочиває",error:"Потрібна увага",unknown:"Стан невідомий",unbound:"Без сервісу",leaving:"Йде відпочивати"};
const outfits=["#52bfa6","#659ee9","#e3a75f","#ad90e8","#e67885","#63b5d1","#a5c66c","#d995c0"];
const skin=["#edc6a2","#cb946d","#e3b495","#b67558","#f2d1b5"];
const hair=["#49362e","#272d3a","#8b5b3d","#c68a4e","#695777"];
const hash=v=>{let n=2166136261;for(const c of String(v))n=Math.imul(n^c.charCodeAt(0),16777619);return n>>>0};
const finite=v=>typeof v==="number"&&Number.isFinite(v);
const percent=v=>finite(v)?v.toFixed(1)+"%":"—";
const actual=p=>!p.service?"unbound":p.status?.ActiveState==="active"?"active":p.status?.ActiveState==="failed"?"failed":p.status?.ActiveState==="inactive"?"inactive":p.status?.ActiveState==="activating"?"activating":p.status?.ActiveState==="deactivating"?"deactivating":"unknown";
const actualLabel=p=>({unbound:"Без сервісу",active:"Активний",failed:"Помилка",inactive:"Зупинений",activating:"Запускається",deactivating:"Зупиняється",unknown:"Невідомо"})[actual(p)];
const modeFor=(p,now=0,coffeeUntil=0)=>{
  switch(actual(p)){
    case "active":return now<coffeeUntil?"coffee":finite(p.status?.CPUPercent)&&p.status.CPUPercent>=65?"busy":"work";
    case "activating":return p.status?.SubState==="auto-restart"||now<coffeeUntil?"coffee":"enter";
    case "failed":return "error";
    case "deactivating":return "leaving";
    case "inactive":return "idle";
    default:return actual(p);
  }
};
function restartObserved(old,p){
  if(!old||!p.service||old.service!==p.service||actual(p)!=="active")return false;
  const a=old.status||{},b=p.status||{};
  const pidA=Number(a.MainPID),pidB=Number(b.MainPID);
  return (actual(old)==="active"&&pidA>0&&pidB>0&&pidA!==pidB)||
    (a.NRestarts!=null&&b.NRestarts!=null&&Number.isFinite(Number(a.NRestarts))&&Number(b.NRestarts)>Number(a.NRestarts));
}
function layout(count){
  const rows=Math.max(2,Math.ceil(count/3)),H=FIRST_Y+rows*STEP+43;
  const desks=Array.from({length:count},(_,i)=>({i,x:37+(i%3)*116,y:FIRST_Y+Math.floor(i/3)*STEP}));
  return {H,rows,desks};
}
function seat(d){return {x:d.x+43,y:d.y+42}}
function target(d,mode,L){
  if(["work","busy","error","unknown"].includes(mode))return seat(d);
  if(mode==="coffee")return {x:428+(d.i%4)*29,y:131+Math.floor(d.i/4)*12};
  if(mode==="enter")return {x:390,y:L.H-35};
  return {x:426+(d.i%4)*30,y:215+Math.floor(d.i/4)*14};
}
function route(from,d,mode,L){
  const dest=target(d,mode,L),s=seat(d);
  if(Math.abs(from.x-dest.x)+Math.abs(from.y-dest.y)<2)return [];
  const inWork=from.x<380,goingWork=dest.x<380;
  const points=[];
  if(inWork&&(Math.abs(from.x-s.x)>2||Math.abs(from.y-s.y)>2)&&goingWork){
    // Aborted walking transition: return via the corridor, not across furniture.
    points.push({x:from.x,y:Math.max(from.y,d.y+72)},{x:390,y:Math.max(from.y,d.y+72)});
  }else if(inWork&&!goingWork){
    points.push({x:from.x,y:d.y+72},{x:390,y:d.y+72});
  }else if(!inWork&&Math.abs(from.x-390)>2){
    points.push({x:390,y:from.y});
  }
  if(goingWork)points.push({x:390,y:d.y+72},{x:s.x,y:d.y+72});
  else if(dest.x!==390)points.push({x:390,y:dest.y});
  points.push(dest);
  return points;
}
function move(actor,seconds){
  let travel=Math.max(0,seconds)*80;
  while(actor.route.length&&travel>0){
    const p=actor.route[0],dx=p.x-actor.x,dy=p.y-actor.y,d=Math.hypot(dx,dy);
    if(d<.01||travel>=d){actor.x=p.x;actor.y=p.y;actor.route.shift();travel-=d}
    else{actor.x+=dx/d*travel;actor.y+=dy/d*travel;travel=0}
  }
}
function nightAt(date=new Date()){
  try{const h=Number(new Intl.DateTimeFormat("en-GB",{timeZone:"Europe/Kyiv",hour:"2-digit",hourCycle:"h23"}).format(date));return h<7||h>=19}catch{return date.getHours()<7||date.getHours()>=19}
}
// Keep the logical pixel-art map unchanged, while rendering text and subpixel
// details into a DPR-aware backing store. Limit memory on phones/large floors.
function resolutionScale(cssWidth,dpr,height){
  cssWidth=Number(cssWidth)||W;dpr=Math.max(1,Number(dpr)||1);
  const max=Math.max(1,Math.min(4,Math.floor(Math.sqrt(4200000/(W*height)))));
  return Math.max(1,Math.min(max,Math.ceil(cssWidth*dpr/W)));
}
function painter(ctx){
  function rect(x,y,w,h,c){ctx.fillStyle=c;const x1=Math.round(x*2)/2,y1=Math.round(y*2)/2,x2=Math.round((x+w)*2)/2,y2=Math.round((y+h)*2)/2;ctx.fillRect(x1,y1,x2-x1,y2-y1)}
  function line(x1,y1,x2,y2,c){ctx.strokeStyle=c;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(Math.round(x1)+.5,Math.round(y1)+.5);ctx.lineTo(Math.round(x2)+.5,Math.round(y2)+.5);ctx.stroke()}
  function txt(t,x,y,size=8,c="#dbe5ea",align="left",bold=false){ctx.font=(bold?"bold ":"")+size+"px system-ui, sans-serif";ctx.textAlign=align;ctx.textBaseline="middle";ctx.fillStyle=c;ctx.fillText(String(t),Math.round(x),Math.round(y))}
  function trim(t,width,size=8){ctx.font="bold "+size+"px system-ui, sans-serif";t=String(t||"");if(ctx.measureText(t).width<=width)return t;const chars=Array.from(t);while(chars.length&&ctx.measureText(chars.join("")+"…").width>width)chars.pop();return chars.join("")+"…"}
  function fit(t,x,y,width,size=8,c="#e2ecec"){t=String(t||"");let f=size;while(f>6.4){ctx.font="bold "+f+"px system-ui, sans-serif";if(ctx.measureText(t).width<=width)break;f-=.2}txt(trim(t,width,f),x,y,f,c,"left",true)}
  return {rect,line,txt,trim,fit};
}
function drawScene(ctx,L,night){
  const {rect:r,line:l,txt:t}=painter(ctx),H=L.H;
  // Cutaway shell, warm timber floor, contrasting lounge tiles.
  r(0,0,W,H,"#0b121c");r(12,11,536,H-22,"#09111a");r(16,17,528,H-33,"#243648");
  r(21,66,518,H-87,night?"#273b46":"#384b53");
  for(let y=67;y<H-22;y+=12){r(21,y,518,1,night?"#30434d":"#40535b");for(let x=21+((y/12|0)%2)*20;x<539;x+=40)r(x,y,1,12,night?"#30434d":"#40535b")}
  r(20,17,520,48,night?"#26364c":"#425870");r(20,61,520,6,"#63778c");r(20,67,520,3,"#1b2939");
  // Windows and distant city silhouettes.
  for(const x of [31,164,297]){
    r(x,23,114,33,"#0c1724");r(x+3,26,108,27,night?"#132940":"#84b5cd");
    if(night){
      r(x+85,29,10,10,"#f1daa0");r(x+90,27,6,9,"#132940");
      for(let i=0;i<7;i++)r(x+7+(i*23)%98,28+(i*7)%12,1,1,"#d7e6f1");
    }else{r(x+77,29,12,12,"#ffe1a4");r(x+8,29,19,3,"#d7e8ed");r(x+38,34,26,3,"#d7e8ed")}
    for(let i=0;i<8;i++){const k=5+((i*17+x)%15);r(x+4+i*13,53-k,12,k,night?"#243c50":"#577c91");if(night)r(x+7+i*13,55-k,2,2,i%2?"#edc781":"#6ab7b8")}
    r(x+55,26,2,27,"#65768b");r(x+3,41,108,2,"#65768b");r(x-1,56,116,3,"#879cab");
  }
  // Office entrance sign.
  r(424,24,106,31,"#172839");r(426,26,102,27,"#20394b");r(430,30,18,18,"#14483f");
  t("A.",439,39,12,"#79e8b5","center",true);t("AYLA OFFICE",455,36,8,"#e5f0f5","left",true);t(night?"NIGHT SHIFT":"DAY SHIFT",455,45,6,"#80aab3");
  // Workspace: carpet panels under each row, clear right walking corridor.
  for(let row=0;row<L.rows;row++){
    const y=FIRST_Y+row*STEP;
    r(29,y-12,345,67,"#314955");r(30,y-11,343,1,"#54707a");r(30,y+53,343,1,"#203946");
    for(let x=33;x<373;x+=12)r(x,y+50,3,1,"#415e69");
  }
  t("РОБОЧА ЗОНА",34,80,8,"#b5d2d6","left",true);
  r(378,72,22,H-94,"#263844");for(let y=82;y<H-25;y+=16)r(387,y,3,6,"#405762");
  // Lounge and server alcove.
  r(402,73,135,176,"#43504c");for(let x=402;x<537;x+=15)l(x,73,x,249,"#506059");for(let y=73;y<249;y+=15)l(402,y,537,y,"#506059");
  r(402,73,135,3,"#a17855");r(402,73,3,176,"#70827a");r(535,73,3,176,"#263e40");
  t("КАВА & ВІДПОЧИНОК",411,83,8,"#e4ddc7","left",true);
  // Coffee counter, espresso machine, cups and little refrigerator.
  r(410,91,118,23,"#1c2d36");r(411,89,116,21,"#ae855c");r(411,89,116,3,"#d6b27c");r(414,110,110,5,"#695449");
  r(420,91,29,15,"#2a333f");r(422,90,25,10,"#8d9a9f");r(425,92,10,8,"#192630");r(437,93,6,4,"#75edb8");r(425,103,18,3,"#4b5a60");r(429,100,5,4,"#e6d6b6");
  for(let i=0;i<3;i++){r(458+i*9,97,6,7,"#e8decb");r(464+i*9,99,2,3,"#c4b8a7");r(459+i*9,98,4,2,"#755541")}
  r(500,90,26,19,"#718b8e");r(502,91,22,14,"#9eb2ad");r(519,94,2,8,"#405653");
  r(410,160,119,26,"#2d454a");r(412,157,115,24,"#52736e");
  r(412,157,115,7,"#6f9387");r(412,172,115,8,"#45605f");r(412,159,7,22,"#76998d");r(520,159,7,22,"#76998d");
  r(423,162,21,8,"#d5ad74");r(495,162,20,8,"#ad8ec6");r(450,173,37,2,"#63847e");
  r(426,191,88,24,"#293e49");r(428,193,84,20,"#5c777b");
  r(433,198,74,1,"#7b9091");r(456,200,16,6,"#cbad7d");r(469,199,6,4,"#dacfc3");r(474,200,2,2,"#b29a7d");
  // Plant pots, quiet floor spaces and server racks.
  function plant(x,y){r(x-7,y-2,14,14,"#52656a");r(x-5,y+3,10,8,"#b18764");r(x-2,y-13,4,18,"#497d66");r(x-9,y-8,8,5,"#77aa79");r(x+2,y-12,8,6,"#619b76");r(x-6,y-16,9,6,"#83b689");r(x-1,y-20,4,8,"#659e77")}
  plant(521,142);plant(29,H-40);
  // Ayla's own little corner next to the entrance.
  r(329,H-57,38,31,"#1b2e38");r(330,H-56,36,28,"#987b6b");
  r(332,H-54,32,24,"#b69b88");r(334,H-52,28,20,"#785f5c");
  r(336,H-50,24,16,"#a78379");r(334,H-32,28,2,"#d0ad95");
  r(369,H-35,8,5,"#273a43");r(370,H-35,6,3,"#6faeb8");
  r(332,H-61,31,5,"#20363f");t("АЙЛА",347,H-58.5,5.5,"#e4dcd2","center",true);
  const sy=H-87;
  r(402,sy-13,135,70,"#24333f");r(402,sy-13,135,2,"#617485");t("СЕРВЕРНА",412,sy-5,8,"#c0cfdc","left",true);
  for(let i=0;i<3;i++){
    const x=412+i*38;r(x,sy+3,32,49,"#131f2b");r(x+2,sy+5,28,42,"#344857");r(x+4,sy+7,24,38,"#1c2c3a");
    for(let j=0;j<5;j++){r(x+6,sy+9+j*7,20,5,"#475d6b");r(x+8,sy+11+j*7,2,2,"#7be9b0");r(x+12,sy+11+j*7,2,2,j===3?"#e2c785":"#688ba1");r(x+18,sy+10+j*7,6,1,"#1f3947")}
    r(x+4,sy+49,24,1,"#637b86");
  }
  // Exit / hallway.
  r(365,H-26,33,5,"#101e2b");r(367,H-26,29,10,"#7c685a");r(373,H-23,17,3,"#b2a391");t("ВХІД",382,H-8,7,"#859cb0","center",true);
  r(17,H-21,345,4,"#142738");r(399,H-21,140,4,"#142738");r(17,17,3,H-34,"#718297");r(539,17,3,H-34,"#172838");
}
function desk(ctx,d,p,mode,selected,now){
  const {rect:r,txt:t,line:l,fit}=painter(ctx),x=d.x,y=d.y,c=colors[mode]||colors.unknown;
  if(selected){r(x-4,y-7,103,66,"#77d9bb");r(x-3,y-6,101,64,"#355460")}
  // Chair shadow and desk legs / wooden edge.
  r(x+31,y+28,24,20,"#1f343e");r(x+34,y+28,18,18,"#506c75");r(x+36,y+42,14,7,"#64808a");r(x+36,y+47,2,3,"#202d38");r(x+48,y+47,2,3,"#202d38");
  r(x+1,y+2,92,27,"#182b36");r(x+4,y+5,5,32,"#5c4940");r(x+83,y+5,5,32,"#5c4940");r(x,y,94,26,"#af815c");r(x,y,94,3,"#d1aa79");r(x,y+24,94,4,"#745746");
  // Fine wood grain, bevels and slim legs retain the pixel-art shape.
  r(x+1,y+3,92,.5,"#e2bc8b");r(x+2,y+23.5,90,.5,"#d09c6d");
  for(let i=0;i<9;i++){const yy=y+5+(i*7)%18,xx=x+3+(i*19)%74;r(xx,yy,5+(i%3)*4,.5,i%2?"#c7996e":"#967253")}
  r(x+4,y+28,1,8,"#9b7761");r(x+86,y+28,1,8,"#392c29");
  const on=["work","busy","coffee","enter","error"].includes(mode);
  // Two monitors with differing pixel dashboards.
  const main=mode==="error"?"#6a323f":"#193f48",screen=on?main:"#1e2d38";
  for(const k of [12,42]){r(x+k,y-10,27,18,"#15232e");r(x+k+2,y-8,23,13,screen);r(x+k+11,y+8,5,4,"#334955");r(x+k+7,y+12,13,2,"#0f2733");r(x+k+22,y+6,2,1,on?c:"#76838a");r(x+k+.5,y-9,26,.5,"#4d6671");r(x+k+1,y-8,.5,15,"#3a5661");r(x+k+3,y-7,20,.5,on?"#547a80":"#374955")}
  if(on){
    for(let j=0;j<4;j++)r(x+15,y-6+j*3,7+(hash(p.id+j)%10),1,j%3===0?"#80cba8":"#5b969d");
    const phase=Math.floor(now/250)%4;
    for(let j=0;j<6;j++)r(x+45+j*3,y+3-(2+(hash(p.id+j+phase)%8)),2,2+(hash(p.id+j+phase)%8),mode==="error"?"#e67c88":"#6ac2b1");
    r(x+15,y+3,2,1,"#d6e6d3");
  }
  r(x+27,y+17,29,5,"#334754");for(let j=0;j<11;j++){r(x+29+j*2.15,y+18,1.5,.7,"#abbdbc");r(x+29+j*2.15,y+19.5,1.5,.6,"#8fa6aa")}r(x+34,y+20.8,14,.6,"#adc3c3");
  r(x+60,y+17,6,5,"#475e67");r(x+76,y+7,7,8,"#d7d6bd");r(x+77,y+8,5,2,"#694f38");r(x+83,y+9,2,3,"#cabca7");
  // Small name tag and status dot, no untrusted HTML.
  r(x,y+55,94,13,selected?"#24495a":"#20363f");
  r(x+4,y+59,5,5,c);fit(p.name,x+12,y+61.5,79,8.1);
}
function person(ctx,a,p,mode,now,selected){
  const {rect:r,txt:t}=painter(ctx),n=hash(p.service||p.id),shirt=outfits[n%outfits.length],sk=skin[(n>>>4)%skin.length],hr=hair[(n>>>9)%hair.length];
  const walking=!!a.route.length,step=walking?Math.floor(now/105)%2:0,working=!walking&&["work","busy"].includes(mode),fidget=working?Math.floor(now/(mode==="busy"?110:250))%2:0;
  const x=Math.round(a.x),y=Math.round(a.y)-(walking&&step?1:0);
  r(x-9,y+1,18,3,"#1b2e3b");if(selected){r(x-11,y+3,22,1,"#85e9cf");r(x-11,y+2,1,2,"#85e9cf");r(x+10,y+2,1,2,"#85e9cf")}
  // 16 x 25 original pixel character: shoes, trousers, shirt, arms, face and hair.
  r(x-6,y-5,5,6+step,"#263344");r(x+1,y-5,5,6+(walking?1-step:0),"#263344");
  r(x-7,y-1+step,6,2,"#14232e");r(x+1,y-1+(walking?1-step:0),7,2,"#14232e");
  r(x-7,y-14,14,10,shirt);r(x-6.5,y-12,1,7,"#ffffff25");r(x+5,y-12,1.5,7,"#15232e38");r(x-5,y-14,10,2,"#c4d8d7");r(x-1,y-11,2,7,"#334a55");
  r(x-10,y-12,4,7,shirt);r(x+6,y-12,4,7,shirt);
  r(x-10,y-7-(working?fidget*3:0),4,3,sk);r(x+6,y-7-(working?(1-fidget)*3:0),4,3,sk);
  r(x-7,y-23,14,9,sk);r(x-5,y-25,10,2,hr);r(x-7,y-24,14,4,hr);r(x-7,y-21,3,3,hr);r(x+5,y-21,2,3,hr);
  r(x-4,y-19,2,2,"#27303a");r(x+3,y-19,2,2,"#27303a");r(x-1,y-16,3,1,"#a1665f");
  if(n%3===0){r(x-5,y-20,5,1,"#3a5265");r(x+1,y-20,5,1,"#3a5265");r(x-1,y-19,3,1,"#3a5265")}
  // At a desk the worker faces the monitors, sits on the chair, and types.
  if(working){
    r(x-7,y-24,14,8,hr);r(x-5,y-16,10,3,hr);r(x-6,y-23,3,2,"#ffffff22");r(x-3,y-22,1,5,"#ffffff18");r(x+2,y-23,1,5,"#ffffff18");
    r(x-8,y-12,4,7,shirt);r(x+4,y-12,4,7,shirt);
    r(x-10,y-15-fidget*2,4,4,sk);r(x+6,y-15-(1-fidget)*2,4,4,sk);
    r(x-8,y-4,16,4,"#71868c");r(x-7,y-5,14,2,"#90a3a6");
  }
  if(mode==="error"){r(x-7,y-39,14,12,"#753e49");r(x-2,y-27,3,3,"#753e49");t("!",x,y-33,9,"#ffbcbc","center",true)}
  else if(mode==="coffee"&&!walking){r(x-6,y-38,12,10,"#514758");r(x-3,y-35,6,5,"#e8d5b6");r(x+3,y-34,2,3,"#dfcdb1");if(Math.floor(now/300)%2)r(x-1,y-39,1,3,"#c5b5cc")}
  else if(mode==="busy"){r(x-3,y-32,7,8,"#4f5143");t("↑",x,y-28,8,"#ffcc76","center",true)}
  else if(mode==="idle"&&!walking){t("z",x+8,y-28,8,"#b0bfc9","center",true)}
}
function dogPosition(L,now,animate=true){
  const length=L.H-132,walk=length/22,side=40/25,rest=4,cycle=walk*2+side*2+rest;
  let t=animate?(now/1000)%cycle:2.0,x=388,y=87,dir=1,mode="walk";
  if(t<walk)y+=t*22;
  else if((t-=walk)<side){x-=t*25;y+=length;dir=-1}
  else if((t-=side)<rest){x=348;y+=length;mode="rest";dir=1}
  else if((t-=rest)<side){x=348+t*25;y+=length;dir=1}
  else{t-=side;y+=Math.max(0,length-t*22);dir=-1}
  return {x,y,direction:dir,mode,step:animate?Math.floor(now/120)%4:0};
}
// A family visit is a local, deterministic animation, never a server action.
// The two tracks split the desks between them, then meet for coffee and play.
const familyNames=["Дмитро","Наталка"];
const familyColors=["#69c5de","#e3a0c1"];
function familyTrack(start){
  const segments=[];let at={...start},clock=0;
  function go(x,y,phase="walk"){
    const distance=Math.hypot(x-at.x,y-at.y);
    if(distance<.1)return;
    const duration=distance/67*1000;
    segments.push({from:{...at},to:{x,y},start:clock,end:clock+duration,phase,moving:true});
    clock+=duration;at={x,y};
  }
  function hold(ms,phase,desk=null){
    if(ms<=0)return;
    segments.push({from:{...at},to:{...at},start:clock,end:clock+ms,phase,desk,moving:false});
    clock+=ms;
  }
  return {segments,go,hold,get time(){return clock}};
}
function buildVisitPlan(L){
  const tracks=[0,1].map(owner=>{
    const lane=owner===0?380:399,track=familyTrack({x:owner===0?374:394,y:L.H-24});
    track.go(lane,L.H-33,"entry");track.go(lane,L.H-68,"entry");
    // Split work by desk index; the free aisle below each row is used
    // for navigation and the gap to its right for inspection.
    for(const d of L.desks.filter(d=>d.i%2===owner)){
      const x=d.x+103,aisle=d.y+80;
      track.go(lane,aisle,"patrol");track.go(x,aisle,"patrol");
      track.go(x,d.y+45,"patrol");track.hold(1900,"inspect",d.i);
      track.go(x,aisle,"patrol");track.go(lane,aisle,"patrol");
    }
    track.go(lane,145,"coffee-walk");track.go(owner===0?451:485,145,"coffee-walk");
    return {owner,lane,track};
  });
  const coffeeStart=Math.max(...tracks.map(v=>v.track.time));
  for(const {track} of tracks){track.hold(coffeeStart-track.time,"waiting");track.hold(7400,"coffee")}
  const approachStart=coffeeStart+7400;
  for(const {owner,lane,track} of tracks){
    track.go(lane,145,"play-walk");track.go(lane,228,"play-walk");track.go(owner===0?418:521,228,"play-walk");
  }
  const playStart=Math.max(...tracks.map(v=>v.track.time))+750;
  for(const {track} of tracks){track.hold(playStart-track.time,"waiting-play");track.hold(9000,"play")}
  const playEnd=playStart+9000,dogEnd=playEnd+3500;
  for(const {owner,lane,track} of tracks){
    track.go(lane,228,"leave");track.go(lane,L.H-33,"leave");track.go(owner===0?374:394,L.H-24,"leave");
  }
  const end=Math.max(dogEnd,...tracks.map(v=>v.track.time));
  return {tracks:tracks.map(v=>v.track.segments),coffeeStart,approachStart,playStart,playEnd,dogEnd,end,cycle:end+39000};
}
function trackPose(track,t,owner){
  const seg=track.find(s=>t>=s.start&&t<s.end);
  if(!seg)return null;
  const k=seg.moving?(t-seg.start)/(seg.end-seg.start):0;
  return {owner,name:familyNames[owner],x:seg.from.x+(seg.to.x-seg.from.x)*k,y:seg.from.y+(seg.to.y-seg.from.y)*k,
    moving:seg.moving,phase:seg.phase,desk:seg.desk,direction:seg.to.x<seg.from.x?-1:1};
}
function pathPose(points,progress){
  const lengths=points.slice(1).map((p,i)=>Math.hypot(p.x-points[i].x,p.y-points[i].y)),total=lengths.reduce((a,b)=>a+b,0);
  let remaining=Math.max(0,Math.min(1,progress))*total;
  for(let i=0;i<lengths.length;i++){
    if(remaining<=lengths[i]||i===lengths.length-1){
      const p=points[i],q=points[i+1],k=lengths[i]?Math.min(1,remaining/lengths[i]):1;
      return {x:p.x+(q.x-p.x)*k,y:p.y+(q.y-p.y)*k,direction:q.x<p.x?-1:1};
    }
    remaining-=lengths[i];
  }
  return {...points[0],direction:1};
}
function ballPose(t){
  const a=Math.max(0,t)%3600/1800,k=a<1?a:2-a;
  return {x:443+53*k,y:224-9*Math.sin(Math.PI*k),direction:a<1?1:-1};
}
function playDog(t){
  // Chase a ball with a short reaction delay, staying between the owners.
  const ball=ballPose(Math.max(0,t-280));
  return {x:Math.max(438,Math.min(501,ball.x+(ball.direction===1?-12:12))),y:237,direction:ball.direction};
}
function visitScene(L,plan,clock,start){
  if(!plan||clock<start)return null;
  const t=(clock-start)%plan.cycle,base=clock-t;
  if(t>=plan.end)return null;
  const owners=plan.tracks.map((v,i)=>trackPose(v,t,i)).filter(Boolean);
  let dog=null,ball=null;
  const pawStep=Math.floor(clock/120)%4;
  if(t>=plan.approachStart&&t<plan.playStart){
    const from=dogPosition(L,base+plan.approachStart,true),to=playDog(0);
    dog={...pathPose([from,{x:388,y:from.y},{x:388,y:237},to],(t-plan.approachStart)/(plan.playStart-plan.approachStart)),mode:"walk",step:pawStep};
  }else if(t>=plan.playStart&&t<plan.playEnd){
    ball=ballPose(t-plan.playStart);
    dog={...playDog(t-plan.playStart),mode:"walk",step:pawStep};
  }else if(t>=plan.playEnd&&t<plan.dogEnd){
    const from=playDog(plan.playEnd-plan.playStart),to=dogPosition(L,base+plan.dogEnd,true);
    dog={...pathPose([from,{x:388,y:237},{x:388,y:to.y},to],(t-plan.playEnd)/(plan.dogEnd-plan.playEnd)),mode:"walk",step:pawStep};
  }
  const phase=t<plan.coffeeStart?(owners.some(p=>p.phase==="inspect"||p.phase==="patrol")?"Обхід робочих місць":"Дмитро й Наталка в офісі"):t<plan.approachStart?"Розмова за кавою":t<plan.playStart?"Айла поспішає до родини":t<plan.playEnd?"Гра з Айлою": "Родина прощається";
  return {owners,dog,ball,phase,t};
}
function ownerSprite(ctx,a,projects,now,play){
  const {rect:r,txt:t}=painter(ctx),x=Math.round(a.x*2)/2,y=Math.round(a.y*2)/2;
  const female=a.owner===1,shirt=familyColors[a.owner],hair=female?"#765041":"#3b3338",sk="#edc1a0";
  const step=a.moving?Math.floor(now/125)%2:0,gesture=a.phase==="play"?Math.floor(now/250)%2:0;
  // Original two-tone outfits, slightly taller than the worker sprites.
  r(x-9,y+1,18,2.5,"#172832");
  if(female){r(x-8,y-25,16,14,hair);r(x-9,y-18,3,9,hair);r(x+6,y-18,3,10,hair)}
  r(x-7,y-6,5,6+step,"#293b4b");r(x+2,y-6,5,7-step,"#293b4b");
  r(x-7,y-1+step,6,2,"#202a35");r(x+1,y-step,7,2,"#202a35");
  r(x-7.5,y-16,15,10.5,shirt);r(x-6.5,y-14,2,7,"#ffffff25");r(x+5,y-15,2,8,"#25334030");
  r(x-2,y-16,4,2.5,sk);r(x-9.5,y-14,4,7,shirt);r(x+5.5,y-14-gesture*2,4,7,shirt);
  r(x-10,y-8,4,3,sk);r(x+6,y-8-gesture*2,4,3,sk);
  r(x-7,y-25,14,10,sk);r(x-5.5,y-27,11,3,hair);r(x-7,y-25,14,4,hair);
  r(x-7,y-21,2.5,3,hair);r(x+5,y-21,2,3,hair);
  if(female){r(x-8,y-21,3,9,hair);r(x+5.5,y-22,3,10,hair);r(x-6,y-25,1.5,9,"#ffffff18")}
  r(x-4,y-20,2,2,"#26303a");r(x+3,y-20,2,2,"#26303a");r(x-1.5,y-17,3,1,"#9f645e");
  if(!female)r(x-5,y-16,10,1.2,"#8d6557");
  // Distinguish family visitors from project workers by named labels.
  const labelWidth=female?32:32;
  r(x-labelWidth/2,y+4,labelWidth,9,"#142937");r(x-labelWidth/2,y+12,labelWidth,.7,shirt);
  t(a.name,x,y+8.5,6.7,shirt,"center",true);
  let bubble="",bc="#e9f1f2",bg="#294452";
  if(a.phase==="inspect"){
    const p=projects[a.desk],status=p?actual(p):"unknown";
    bubble=status==="active"?"✓":status==="failed"?"!":status==="inactive"?"—":"?";
    bc=status==="active"?"#8ff2bb":status==="failed"?"#ffb1b3":"#efcf90";
  }else if(a.phase==="coffee"){
    // Tiny cup at the hand; the talk bubbles alternate.
    r(x+7,y-13,5,5,"#eee2ce");r(x+12,y-12,2,3,"#d6c4a8");r(x+8,y-13,3,1,"#7b5740");
    if(Math.floor(now/1200)%2===a.owner){bubble="…";bc="#f4ddc2"}
  }else if(a.phase==="play"&&play&&Math.floor(now/850)%2===a.owner){
    bubble="♥";bc="#f5a9ca";
  }
  if(bubble){r(x-9,y-40,18,11,bg);r(x-1,y-29,3,2,bg);t(bubble,x,y-34.5,9,bc,"center",true)}
}
function dog(ctx,L,now,animate,override=null,sceneClock=now){
  // Ayla: an original white-and-russet Jack Russell, with floppy ears and
  // alert eyes. A small side-facing trot with alternating paws and wagging tail.
  const {rect:r,txt:t}=painter(ctx),pos=override||dogPosition(L,sceneClock,animate);
  const {direction:dir,step}=pos,x=Math.round(pos.x),y=Math.round(pos.y)-(pos.mode==="walk"&&(step===1||step===3)?.5:0);
  function px(a,b,w,h,c){r(x+(dir===1?a:-a-w),y+b,w,h,c)}
  const white="#f6f2e7",shade="#d4c9b8",tan="#c48b54",dark="#33414a",brown="#94623c";
  if(pos.mode==="rest"){
    // A curled-up puppy in her bed: little breathing motion and sleepy eyes.
    r(x-13,y+5,26,3,"#493f3c");r(x-12,y-3,23,9,shade);r(x-11,y-4,21,8,white);
    r(x-9,y-3,6,5,tan);r(x-12,y+1,4,5,white);r(x-7,y+3,15,3,white);
    r(x+2,y-6,13,10,tan);r(x+6,y-6,6,9,white);r(x+1,y-6,4,5,brown);r(x+12,y-6,4,5,brown);
    r(x+6,y-1,10,4,white);r(x+12,y-1,3,2,dark);r(x+5,y-3,4,.8,dark);
    r(x+1,y+2,3,2,"#59c7ad");t("z",x+13,y-7-step*.5,5.5,"#e0e4df","center",true);return;
  }
  // Shadow and far-side paws.
  px(-14,8,28,2.5,"#172831");px(-10,2,4,5+(step%2),shade);px(4,2,3.5,6-(step%2),shade);
  // Short upright tail, body silhouette and characteristic white coat.
  px(-15,-9-(step%2),3,9,dark);px(-14.5,-10-(step%2),2,7,white);px(-13,-6,3.5,3.5,tan);
  px(-12,-6,22,11,dark);px(-11,-7,19,11,white);px(-10,-7,16,2,"#ffffff");
  px(-9,-4,5,5,tan);px(-7,-5,4,3,brown);px(-11,2,16,2,shade);px(5,-4,4,7,white);
  // Near-side legs, tan toes/white socks.
  const lift=step===1||step===2?1.5:0;
  px(-10,3,4,6-lift,white);px(-10,8-lift,4.5,1.5,shade);
  px(3,3,4,5+lift,white);px(3,7+lift,5,1.5,shade);
  // Head, tan eye patch, dropped triangular ears, white muzzle and nose.
  px(6,-11,10,10,dark);px(7,-13,9,12,tan);px(9,-14,7,6,tan);px(11,-12,4,8,white);
  px(6,-13,4,6,brown);px(5,-11,4,5,brown);px(6,-7,2.5,2.5,"#805333");
  px(14,-12,4,7,brown);px(15,-11,2,4,tan);
  px(13,-7,7,5,white);px(17,-7,3,3,"#242c34");px(15,-3,4,1,"#bcae9c");
  px(12,-10,2,2,"#252d34");px(12.5,-10,1,1,"#ffffff");
  px(15,-2,1.5,.5,"#80594f");px(6,-5,2,5,"#59c7ad");px(7,-1,2,2,"#f2c87c");
  // Name tag is rendered as real HD text, not a scaled bitmap.
  r(x-12,y-24,24,8,"#1c303b");t("Айла",x,y-20,6.7,"#e3f0ec","center",true);
}
function formatMetric(v,suffix=""){return finite(v)?v.toFixed(1)+suffix:"—"}
function drawFrame(ctx,L,projects,actors,metrics,now,opts={}){
  const {rect:r,txt:t}=painter(ctx);
  if(opts.backdrop)ctx.drawImage(opts.backdrop,0,0,W,L.H);else drawScene(ctx,L,opts.night??nightAt());
  for(let i=0;i<projects.length;i++){
    const p=projects[i],a=actors.get(p.id),m=a.mode;
    desk(ctx,L.desks[i],p,m,opts.selected===p.id,now);
  }
  // Characters sorted by feet for readable overlapping sprites.
  const visit=opts.visit;
  const draw=[...projects.map(p=>({p,a:actors.get(p.id)})),...(visit?.owners||[]).map(a=>({p:null,a}))].sort((a,b)=>a.a.y-b.a.y);
  for(const {p,a} of draw){
    if(p)person(ctx,a,p,a.mode,now,opts.selected===p.id);
    else ownerSprite(ctx,a,projects,now,visit?.ball);
  }
  dog(ctx,L,now,opts.animate!==false,visit?.dog,opts.sceneClock??now);
  if(visit?.ball){
    const {x,y}=visit.ball;r(x-3,235,6,1.5,"#253a3e");r(x-2.5,y-2.5,5,5,"#f0bd6d");r(x-1.5,y-2,2,1,"#fff0b7");r(x+1,y,1.5,1.5,"#bb8249");
  }
  // Rack LEDs and a brief espresso steam plume remain purely decorative.
  const sy=L.H-87,blink=Math.floor(now/350)%5;
  for(let i=0;i<3;i++)r(420+i*38,sy+11+((blink+i)%5)*7,2,2,metrics?.temp>=75?"#ff9e83":"#acffcf");
  if(projects.some(p=>actors.get(p.id).mode==="coffee")||visit?.owners.some(a=>a.phase==="coffee")){
    const f=Math.floor(now/220)%4;
    r(431+(f%2),98-f*2,2,2,"#d9d7c6");r(434-(f%2),95-f*2,2,2,"#b9c3c0");
  }
  // Actual system metrics on a display in the workspace, separate from fiction.
  const y=L.H-43;
  r(47,y-5,275,21,"#132b38");r(48,y-4,273,19,"#1b3948");
  t("RPi4",55,y+5,8,"#83e9b8","left",true);
  t("CPU "+formatMetric(metrics?.cpu,"%"),87,y+5,8,"#a9cbd2");t("RAM "+formatMetric(metrics?.ram,"%"),158,y+5,8,"#a9cbd2");t("SoC "+formatMetric(metrics?.temp,"°C"),230,y+5,8,metrics?.temp>=75?"#ff9e83":"#a9cbd2");
  if(!projects.length){r(62,142,279,69,"#203747");t("Офіс поки порожній",201,163,13,"#e3efef","center",true);t("Додай проєкт до Hub, щоб отримати працівника.",201,184,10,"#a9c8ce","center")}
}
function initialActor(p,d,L,now){const m=modeFor(p,now,0),pos=target(d,m,L);return {id:p.id,p,mode:m,x:pos.x,y:pos.y,route:[],coffeeUntil:0}}
function syncActor(a,p,d,L,now,animate,coffee=false){
  if((coffee||restartObserved(a.p,p))&&actual(p)==="active"&&now>=a.coffeeUntil)a.coffeeUntil=now+14000;
  if(actual(p)==="failed"||actual(p)==="inactive"||actual(p)==="unbound")a.coffeeUntil=0;
  // External automatic restart can be observed before it returns to active.
  if(actual(p)==="activating"&&p.status?.SubState==="auto-restart")a.coffeeUntil=Math.max(a.coffeeUntil,now+14000);
  const mode=modeFor(p,now,a.coffeeUntil),old=a.mode;a.p=p;a.mode=mode;
  if(!animate){Object.assign(a,target(d,mode,L));a.route=[]}
  else if(mode!==old)a.route=route(a,d,mode,L);
}
function identify(canvas,event,L,actors){
  const rect=canvas.getBoundingClientRect(),x=(event.clientX-rect.left)/rect.width*W,y=(event.clientY-rect.top)/rect.height*L.H;
  for(const [id,a] of [...actors.entries()].reverse())if(Math.abs(x-a.x)<=12&&y>=a.y-29&&y<=a.y+5)return id;
  for(let i=0;i<L.desks.length;i++){const d=L.desks[i];if(x>=d.x-5&&x<=d.x+99&&y>=d.y-12&&y<=d.y+70)return [...actors.keys()][i]}
  return null;
}
const e=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function makeOffice(host,data,actions){
  host.innerHTML='<section class="office-shell"><div class="office-top"><div><div class="office-title"><span class="office-live-dot"></span><h2>Ayla Bot Office</h2></div><p class="muted" id="officeLive">Завантаження…</p></div><div class="office-controls"><button id="officeVisit" type="button" title="Запустити декоративний візит Дмитра та Наталки">◇ Візит зараз</button><button id="officePause" type="button">Ⅱ Пауза</button><button id="officePrev" type="button" aria-label="Попередній поверх">‹</button><span id="officePage" class="muted"></span><button id="officeNext" type="button" aria-label="Наступний поверх">›</button></div></div><div class="office-counts" id="officeCounts"></div><div class="office-layout"><div class="office-map-card"><div class="office-map-scroll" tabindex="0" aria-label="Карта офісу, можна прокручувати горизонтально"><canvas id="officeCanvas" width="560" height="342" aria-label="Піксельний офіс ботів. Для керування обери працівника у списку."></canvas></div><div class="office-map-footer"><span>Натисни на працівника або його стіл, щоб керувати проєктом.</span><span id="officeShift"></span></div><div class="office-family-strip"><span class="family-symbol">♡</span><div><b>Дмитро, Наталка та Айла</b><small id="officeFamilyStatus">В очікуванні візиту</small></div></div></div><div class="office-panel"><h3>Працівники</h3><div id="officeRoster"></div><div id="officeDetail"></div></div></div><div class="office-legend"><span><i class="office-dot work"></i>Робота</span><span><i class="office-dot coffee"></i>Рестарт / кава</span><span><i class="office-dot idle"></i>Відпочинок</span><span><i class="office-dot error"></i>Помилка</span><span>Анімація — метафора стану сервісу. Сімейні візити декоративні, не керують ботами.</span></div></section>';
  const q=s=>host.querySelector(s),canvas=q("#officeCanvas"),ctx=canvas.getContext("2d");
  if(!ctx){q("#officeLive").textContent="Canvas не підтримується цим браузером";return {update(){},destroy(){}}}
  const backing=document.createElement("canvas"),backCtx=backing.getContext("2d");
  let current=data,projects=[],visible=[],selected=null,index=0,L=layout(0),actors=new Map(),allHistory=new Map(),coffeeTimes=new Map(),seenEvents=new Set(),first=true,connected=true,paused=global.matchMedia?.("(prefers-reduced-motion: reduce)").matches||false,raf=0,lastFrame=0,dead=false,night=nightAt(),lastNightCheck=-Infinity,listKey="",newIds=new Set(),scale=1,sceneClock=0,visitStart=1800,visitPlan=buildVisitPlan(L),familyLabel="";
  function recache(){
    const width=canvas.getBoundingClientRect().width||W;
    scale=resolutionScale(width,global.devicePixelRatio||1,L.H);
    canvas.width=W*scale;canvas.height=L.H*scale;backing.width=W*scale;backing.height=L.H*scale;
    ctx.setTransform(scale,0,0,scale,0,0);backCtx.setTransform(scale,0,0,scale,0,0);
    drawScene(backCtx,L,night);ctx.imageSmoothingEnabled=false;
  }
  function rebuild(now){
    projects=[...(current.projects||[])].sort((a,b)=>Number(a.id)-Number(b.id));index=Math.max(0,Math.min(index,Math.ceil(projects.length/PAGE_SIZE)-1));
    visible=projects.slice(index*PAGE_SIZE,(index+1)*PAGE_SIZE);
    if(!visible.some(p=>p.id===selected))selected=visible[0]?.id??null;
    const keys=visible.map(p=>p.id).join(",");
    if(keys!==listKey||L.H!==layout(visible.length).H){
      listKey=keys;L=layout(visible.length);visitPlan=buildVisitPlan(L);visitStart=sceneClock+1800;actors=new Map(visible.map((p,i)=>{
        const a=initialActor(p,L.desks[i],L,now);
        a.coffeeUntil=coffeeTimes.get(p.id)||0;
        syncActor(a,p,L.desks[i],L,now,false);
        if(newIds.has(p.id)&&!paused&&connected&&actual(p)==="active"){
          Object.assign(a,{x:390,y:L.H-35});
          a.route=route(a,L.desks[i],a.mode,L);
        }
        return [p.id,a];
      }));recache();
    }
  }
  function sync(data,ok=true){
    if(dead)return;
    current=data||current;connected=ok;
    const now=performance.now(),incoming=current.projects||[];
    if(ok){
      newIds=new Set(first?[]:incoming.filter(p=>!allHistory.has(p.id)).map(p=>p.id));
      const ids=new Set(incoming.map(p=>p.id));
      for(const id of [...allHistory.keys()])if(!ids.has(id)){allHistory.delete(id);coffeeTimes.delete(id)}
      for(const p of incoming){
        if(restartObserved(allHistory.get(p.id),p))coffeeTimes.set(p.id,now+14000);
        if(actual(p)==="activating"&&p.status?.SubState==="auto-restart")coffeeTimes.set(p.id,now+14000);
        if(["inactive","failed","unbound"].includes(actual(p)))coffeeTimes.delete(p.id);
        allHistory.set(p.id,p)
      }
      for(const event of current.events||[]){
        if(seenEvents.has(event.id))continue;
        seenEvents.add(event.id);
        // On first opening, show only a fresh successful restart, not historical events.
        const age=Date.now()-Date.parse(event.created_at);
        if(event.ok&&event.kind==="service"&&/^restart\s/.test(event.message||"")&&ids.has(event.project_id)&&age>=-5000&&age<45000&&(!first||age<15000)){
          const p=incoming.find(p=>p.id===event.project_id);
          if(["active","activating"].includes(actual(p)))coffeeTimes.set(event.project_id,now+14000)
        }
      }
      if(seenEvents.size>300)seenEvents=new Set((current.events||[]).map(ev=>ev.id));
      first=false;
    }
    rebuild(now);newIds.clear();
    for(let i=0;i<visible.length;i++){const p=visible[i],a=actors.get(p.id);a.coffeeUntil=coffeeTimes.get(p.id)||0;syncActor(a,p,L.desks[i],L,now,!paused&&connected)}
    renderPanel();paint(now,0);start();
  }
  function uiMode(p){return modeFor(p,performance.now(),coffeeTimes.get(p.id)||0)}
  function renderPanel(){
    host.querySelector(".office-live-dot").classList.toggle("offline",!connected);
    q("#officeLive").textContent=connected?(projects.length?"Синхронізація зі станами сервісів Hub · кожні ~12 с":"Додай проєкт, щоб заселити офіс"):"Немає зв’язку · показано останні отримані стани";
    q("#officeCounts").innerHTML=[["Працівники",projects.length,""],["Активні",projects.filter(p=>actual(p)==="active").length,"work"],["Зупинені",projects.filter(p=>actual(p)==="inactive").length,"idle"],["Помилки",projects.filter(p=>actual(p)==="failed").length,"error"]].map(([label,value,cls])=>'<div><span>'+label+'</span><strong class="'+cls+'">'+value+'</strong></div>').join("");
    q("#officePage").textContent=(index+1)+" / "+Math.max(1,Math.ceil(projects.length/PAGE_SIZE));
    q("#officePrev").disabled=index===0;q("#officeNext").disabled=(index+1)*PAGE_SIZE>=projects.length;
    q("#officeVisit").disabled=paused||!connected;
    q("#officePause").textContent=paused?"▶ Рух":"Ⅱ Пауза";q("#officePause").setAttribute("aria-pressed",String(paused));
    q("#officeShift").textContent=night?"☾ Нічна зміна · Київ":"☀ Денна зміна · Київ";
    q("#officeRoster").innerHTML=visible.length?visible.map(p=>{const mode=uiMode(p);return '<button type="button" data-office-id="'+Number(p.id)+'" class="office-worker '+(selected===p.id?"selected":"")+'" aria-pressed="'+(selected===p.id)+'"><span class="office-dot '+mode+'"></span><span><b>'+e(p.name)+'</b><small>'+e(actualLabel(p))+' · <span data-office-mode="'+Number(p.id)+'">'+e(modes[mode])+'</span></small></span><span>›</span></button>'}).join(""):'<p class="muted">Немає проєктів.</p><button data-action="add" class="primary">＋ Додати проєкт</button>';
    const p=visible.find(p=>p.id===selected);
    if(!p){q("#officeDetail").innerHTML="";return}
    const mode=uiMode(p),id=Number(p.id),links=actions.links(p);
    q("#officeDetail").innerHTML='<div class="office-detail-head"><div><small>Обраний працівник</small><h3>'+e(p.name)+'</h3><small class="office-unit">'+e(p.service||"Сервіс не прив’язано")+'</small></div><span class="office-status '+mode+'" id="officeCurrentMode">'+e(modes[mode])+'</span></div><div class="office-kpis"><div><small>RAM</small><b>'+e(actions.ram(p))+'</b></div><div><small>CPU</small><b>'+e(percent(p.status?.CPUPercent))+'</b></div><div><small>Робота</small><b>'+e(actions.uptime(p))+'</b></div></div><div class="office-detail-actions">'+links+(p.service?'<button data-action="service" data-id="'+id+'" data-op="'+(actual(p)==="active"?"stop":"start")+'" '+(!connected||["activating","deactivating","unknown"].includes(actual(p))?"disabled":"")+'>'+(actual(p)==="active"?"■ Стоп":"▶ Старт")+'</button><button data-action="service" data-id="'+id+'" data-op="restart" '+(!connected||["activating","deactivating","unknown"].includes(actual(p))?"disabled":"")+'>↻ Рестарт</button>':"")+'<button class="primary" data-action="detail" data-id="'+id+'" '+(!connected?"disabled":"")+'>Керувати →</button></div>';
  }
  function choose(id){if(visible.some(p=>p.id===id)){selected=id;renderPanel();paint(performance.now(),0)}}
  function paint(now,dt){
    if(now-lastNightCheck>30000){lastNightCheck=now;const newNight=nightAt();
      if(newNight!==night){night=newNight;recache();q("#officeShift").textContent=night?"☾ Нічна зміна · Київ":"☀ Денна зміна · Київ"}}
    for(let i=0;i<visible.length;i++){
      const p=visible[i],a=actors.get(p.id),old=a.mode;
      syncActor(a,p,L.desks[i],L,now,!paused&&connected);
      if(!paused&&connected)move(a,dt);
      if(old!==a.mode){
        const node=q('[data-office-mode="'+Number(p.id)+'"]');if(node){node.textContent=modes[a.mode];const dot=node.closest("button")?.querySelector(".office-dot");if(dot)dot.className="office-dot "+a.mode}
        if(selected===p.id){const badge=q("#officeCurrentMode");if(badge){badge.textContent=modes[a.mode];badge.className="office-status "+a.mode}}
      }
    }
    if(!paused&&connected)sceneClock+=Math.max(0,dt)*1000;
    const visit=visitScene(L,visitPlan,sceneClock,visitStart);
    const label=!connected?"Поза зв’язком · сценки призупинено":paused?"На паузі":visit?visit.phase:"Родина поза офісом";
    if(label!==familyLabel){familyLabel=label;q("#officeFamilyStatus").textContent=label}
    drawFrame(ctx,L,visible,actors,current.metrics||{},(!paused&&connected)?now:0,{backdrop:backing,selected,night,animate:!paused&&connected,visit,sceneClock});
  }
  function loop(now){
    raf=0;if(dead||!host.isConnected||!canvas.isConnected){destroy();return}
    if(document.hidden||paused||!connected){lastFrame=0;return;}
    if(!lastFrame||now-lastFrame>=50){const dt=lastFrame?Math.min(.25,(now-lastFrame)/1000):0;lastFrame=now;paint(now,dt)}
    raf=global.requestAnimationFrame(loop);
  }
  function start(){if(!raf&&!paused&&connected&&!document.hidden&&!dead){lastFrame=0;raf=global.requestAnimationFrame(loop)}}
  function stop(){if(raf)global.cancelAnimationFrame(raf);raf=0;lastFrame=0}
  function visibility(){if(document.hidden)stop();else{paint(performance.now(),0);start()}}
  function resize(){
    if(dead||!canvas.isConnected)return;
    const want=resolutionScale(canvas.getBoundingClientRect().width,global.devicePixelRatio||1,L.H);
    if(want!==scale){recache();paint(performance.now(),0)}
  }
  const observer=typeof global.ResizeObserver==="function"?new global.ResizeObserver(resize):null;
  observer?.observe(canvas);
  global.addEventListener?.("resize",resize);
  function destroy(){dead=true;stop();observer?.disconnect();global.removeEventListener?.("resize",resize);document.removeEventListener("visibilitychange",visibility)}
  q("#officeVisit").onclick=()=>{if(paused||!connected)return;visitStart=sceneClock;paint(performance.now(),0)};
  q("#officePause").onclick=()=>{paused=!paused;if(paused)stop();sync(current,connected)};
  function turn(delta){index+=delta;selected=null;listKey="!";rebuild(performance.now());renderPanel();paint(performance.now(),0)}
  q("#officePrev").onclick=()=>turn(-1);q("#officeNext").onclick=()=>turn(1);
  q("#officeRoster").addEventListener("click",event=>{const b=event.target.closest("[data-office-id]");if(b)choose(Number(b.dataset.officeId))});
  canvas.addEventListener("click",event=>{const id=identify(canvas,event,L,actors);if(id!=null)choose(id)});
  document.addEventListener("visibilitychange",visibility);
  // Initialize the empty scene too (a zero-project account is valid).
  recache();sync(data,true);
  return {update(data,ok=true){if(!ok)stop();sync(data,ok)},destroy,hasCanvas(){return canvas.isConnected&&!dead}};
}
const exported={mount:makeOffice,layout,seat,target,route,move,modeFor,actual,actualLabel,restartObserved,nightAt,initialActor,syncActor,drawScene,drawFrame,identify,resolutionScale,dogPosition,buildVisitPlan,visitScene,ownerSprite,W,PAGE_SIZE};
if(typeof module!=="undefined"&&module.exports)module.exports=exported;else global.AylaOffice=exported;
})(typeof window!=="undefined"?window:globalThis);

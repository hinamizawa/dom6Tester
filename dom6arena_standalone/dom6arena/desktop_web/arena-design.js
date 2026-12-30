/* Adapted from the Dom6Tester OneAge community scenario editor (D6Arena1). */
"use strict";
const $=id=>document.getElementById(id),copy=x=>structuredClone(x),esc=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const zeros=n=>Array(n).fill(0),END=65535,WAIT=65533,STEP=65531,paths='FAWESDNGBH',pathNames=['火','气','水','地','星','死','自然','幻','血','圣'];
const special=new Map([[END,'结束脚本'],[0,'自由施法 / 等待'],[WAIT,'等待一轮'],[STEP,'攻击一轮'],[65530,'飞行攻击一轮'],[65532,'射击一轮'],[65534,'变形']]);
const squadOrders=[[0,'无指定命令 · None'],[1,'攻击 · Attack'],[6,'等待后攻击 · Hold and Attack'],[2,'射击 · Fire'],[11,'等待后射击 · Hold and Fire'],[9,'射击并保持距离 · Fire and Keep Distance'],[7,'撤退 · Retreat'],[4,'护卫指挥官 · Guard Commander'],[3,'飞行攻击 · Fly Attack']];
const mainOrders=[[0,'默认 · None'],[10,'留在部队后方 · Stay Behind Troops'],[1,'攻击 · Attack'],[5,'施法 · Cast Spells'],[13,'前进施法 · Advance and Cast Spells'],[7,'撤退 · Retreat'],[2,'射击 · Fire'],[9,'射击并保持距离 · Fire and Keep Distance'],[3,'飞行攻击 · Fly Attack']];
const targets=[[0,'不指定 · None'],[1,'指挥官'],[2,'敌方弓手 · Archers'],[3,'敌方骑兵 · Cavalry'],[4,'飞行单位 · Fliers'],[7,'法师'],[8,'大型敌人 · Large Monsters'],[5,'最近敌人 · Closest'],[9,'最后排 · Rearmost']];
const forms=[[0,'方阵 · Box'],[1,'单线 · Line'],[2,'疏线 · Sparse Line'],[4,'双线 · Double Line'],[3,'散兵 · Skirmish']];
const label=(ls,v)=>ls.find(x=>x[0]===(v??0))?.[1].split(' · ')[0]||'';
const aims=o=>'order' in o?![0,4,7].includes(o.order):[1,2,3,9].includes(o.final);
const options=(entries,v)=>entries.map(([k,t])=>'<option value="'+esc(k)+'" '+(String(v)===String(k)?'selected':'')+'>'+esc(t)+'</option>').join('');
function targetInput(o){
 return '<label>攻击目标<select id="aim" class="wide compact" '+(!aims(o)?'disabled':'')+'>'+options(targets,o.target||0)+'</select></label>';
}
function preview(o){
 const f=o.formation||0;
 const cols=[4,1,1,3,2][f],rows=[4,7,4,4,7][f];
 let dots='';
 for(let y=0;y<rows;y++)for(let x=0;x<cols;x++){
  let cx=38+(x-(cols-1)/2)*(f===3?17:9),cy=28+(y-(rows-1)/2)*[9,7,14,13,7][f];
  if(f===3){cx+=(y%2?3:-3);cy+=(x%2?2:-2)}
  dots+='<circle cx="'+cx+'" cy="'+cy+'" r="2.7" fill="#ffe3a3"/>';
 }
 return '<div class="preview"><svg aria-hidden="true" viewBox="0 0 76 56">'+dots+'</svg><span><b>'+label(forms,f)+'</b>　阵型示意<br>实际宽度由游戏按体型和人数展开。</span></div>';
}
const terrains={plains:'平原',forest:'森林',mountains:'山地',swamp:'沼泽',highland:'高地',waste:'荒地',farm:'农田',sea:'海洋'};
const researchKeys=['conj','alt','evo','cons','enc','thau','blood'];
const scales={cold:'寒冷',turmoil:'动荡',death:'死亡',sloth:'懒惰',misfortune:'厄运',drain:'魔流衰竭'};
const newKey=()=>crypto.randomUUID();
const unitsOf=s=>s.leaders.flatMap(c=>[c,...c.squads]);
const tagOf=(s,n)=>'AB'[s]+String(n+1).padStart(2,'0');

function identify(draft) {
 const seen=new Set();
 for(const side of draft.sides) for(const unit of unitsOf(side)) {
  if(!unit.key) unit.key=newKey();
  if(typeof unit.key!=='string'||seen.has(unit.key)) throw Error('单位标识重复或无效');
  seen.add(unit.key);
 }
 return draft;
}
function duplicate(entry) {
 const t=copy(entry);
 for(const u of [t,...(t.squads||[])])u.key=newKey();
 return t;
}
function fixedPaths(request,roster,{legacy=false}={}) {
 const out=copy(request), list=new Map();
 if(!Array.isArray(roster)||!roster.length)throw Error('本次试战缺少已生成道系');
 for(const c of roster) {
  const id=legacy?c.tag:c.key;
  if(!id||list.has(id))throw Error('道系记录的指挥官标识缺失或重复');
  list.set(id,c);
 }
 out.sides.forEach((s,b)=>s.leaders.forEach((c,n)=>{
  const id=legacy?tagOf(b,n):c.key, roll=list.get(id);
  if(!roll||roll.id!==c.id||!Array.isArray(roll.paths)||roll.paths.length!==10||
     roll.paths.some(x=>!Number.isInteger(x)||x<0||x>9))
   throw Error(tagOf(b,n)+' 的兵种或道系与方案不匹配，保留原方案。');
  list.delete(id);
  if(c.paths===null)c.paths=copy(roll.paths);
 }));
 if(list.size)throw Error('道系记录包含其他指挥官');
 out.pathsMode='batch';
 return out;
}
function rigidMove(rows,anchor,pos) {
 return pos.map((v,k)=>Math.min(15-Math.max(...rows.map(o=>o.pos[k])),Math.max(-15-Math.min(...rows.map(o=>o.pos[k])),v-anchor[k])));
}
function previewScripts(scenario,spells,scan) {
 return scenario.sides.map((s,b)=>{
  const casters=s.leaders.map((c,n)=>({unit:{...c,label:tagOf(b,n),script:{slots:c.script.map(id=>special.has(id)?{}:{id})}}}));
  return scan(casters,spells||{},Object.fromEntries(researchKeys.map((k,n)=>[k,s.research[n]])),s.nation);
 });
}
function positions(draft) {
 return new Map(draft.sides.flatMap(unitsOf).map(o=>[o.key,copy(o.pos)]));
}
function compareDrafts(left,right) {
 const changes=[];
 function walk(a,b,where){
  if(a===b)return;
  if(a&&b&&typeof a==='object'&&typeof b==='object'){
   for(const key of new Set([...Object.keys(a),...Object.keys(b)])){
    if(key!=='key')walk(a[key],b[key],where?where+'.'+key:key);
   }
  } else changes.push([where,a,b]);
 }
 walk(left,right,'');
 return changes;
}
if (typeof module!=='undefined') module.exports={identify,duplicate,fixedPaths,rigidMove,compareDrafts,previewScripts,positions};
else {
let C,U,N,I,S,plan,a=0,i=0,j=-1,tab=0,undo=[],redo=[],slotsCache={},busy=false,version=0;
let record={},baseline=new Map(),batch='',loading=0,dialogSerial=0;
const catalogs=new Map(),modKey=mods=>JSON.stringify(mods||[]);
const draftKey='dom6-lab-v1';
function useCatalog(c) {
 C=c;N=Object.fromEntries(c.nations.map(n=>[n.id,n]));U=Object.fromEntries(c.units.map(t=>[t[0],t]));
 I=Object.fromEntries(c.items);S=Object.fromEntries(c.spells);slotsCache={};
}
async function catalogFor(mods) {
 const key=modKey(mods);
 if(!catalogs.has(key))catalogs.set(key,await api('catalog',{mods:mods||[]}));
 return catalogs.get(key);
}
function remember(){try{sessionStorage.setItem(draftKey,JSON.stringify(plan))}catch{}}
function fromSaved(){return record.ref&&record.fingerprint===JSON.stringify(plan)?record.ref:undefined}
function showSummary() {
 const name=record.ref?record.name+' · v'+record.ref.version+(fromSaved()?'':' · 已修改'):'未保存的自建方案';
 $('revision').textContent=name;
 const indep={player:'A 独立军',enemy:'B 独立军'}[plan.independent];
 $('profile').textContent=[allAges()?'One Age':eraName[N[plan.sides[0].nation].era],
    ...(plan.mods||[]),indep,plan.fort?'城堡 #'+plan.fort:'野战','省防 '+(plan.pd||0),'神域 '+(plan.dominion||0),
    plan.pathsMode==='trial'?'每场抽取':plan.sides.some(s=>s.leaders.some(c=>c.paths===null))?'每批抽取':'指定道系',
    plan.journal?'详细日志':''].filter(Boolean).join(' · ');
}
const side=()=>plan.sides[a],lead=()=>side().leaders[i],selected=()=>j<0?lead():lead().squads[j],tag=(n=i,q=j)=>'AB'[a]+String(n+1).padStart(2,'0')+(q<0?'':'·'+(q+1));
const btn=(id,text,cls='')=>'<button class="'+cls+'" id="'+id+'">'+esc(text)+'</button>';
const on=(id,fn)=>$(id).onclick=fn;
const pathText=arr=>arr===null?'自然道系':arr.map((v,i)=>v?paths[i]+v:'').join(' ')||'无道系';
const commander=(id,x=-4,y=0,cmd=[],final=0)=>({id,pos:[x,y],script:cmd.concat(Array(5-cmd.length).fill(END)),final,target:0,gear:zeros(23),paths:null,gems:zeros(9),squads:[]});
const squad=(id,count=10,x=0,y=0)=>({id,count,pos:[x,y],order:1,target:0,formation:0});
function example(type){
 const form=(nation,leaders)=>({nation,leaders,research:[2,2,2,2,2,2,2]});
 let red=commander(34,-7,5),blue=commander(34,-7,5);
 red.squads=[squad(28,14)];blue.squads=[squad(28,14)];
 const p={format:'D6Arena1',terrain:'plains',sides:[form(50,[red]),form(60,[blue])]};
 if(type==='holy'){
  const c=commander(240,10,0,Array(5).fill(224),5);
  c.paths=zeros(10);c.paths[9]=4;
  p.sides[0].divine=3;p.sides[0].leaders.push(c);blue.squads[0].count=30;
 }else if(type==='formations'||type==='guards'){
  red.id=3222;
  red.squads=[28,38,29,30,31].map((u,i)=>({...squad(u,4,i*2,-7+i*3),formation:i,order:1}));
  if(type==='guards')Object.assign(red.squads[0],{order:4,pos:red.pos.slice()});
 }else if(type==='thug'){
  red.squads=[];red.id=3225;
  for(const [slot,item] of [[0,4],[1,176],[12,207],[15,252],[17,342],[18,309]])red.gear[slot]=item;
 }else if(type==='fort'){
  p.fort=1;red.squads[0].count=50;
 }else if(type==='expansion'){
  p.independent='enemy';p.sides[1].research=Array(7).fill(8);
 }else if(type==='communion'||type==='sabbath'){
  const blood=type==='sabbath';
  for(let n=0;n<3;n++){
   const c=commander(478,-7,-5+3*n,[n?(blood?1382:1264):(blood?1381:1263)],5);
   c.paths=zeros(10);c.paths[blood?8:4]=2;
   if(blood)c.gems[8]=3;
   p.sides[0].leaders.push(c);
  }
  p.sides[0].research=Array(7).fill(5);
 }else if(type==='gems'){
  const c=commander(478,5,0,[STEP,779,762,762,762]);
  c.paths=zeros(10);c.paths[3]=2;c.gems[3]=5;c.conservative=true;
  p.sides[0].leaders.push(c);
 }else if(['ph','phLight','phIron','phWind'].includes(type)){
  const army=[-5,-2,1,4].map(y=>commander(3220,-9,y));
  for(const y of [-2,2])army.push({...commander(3222,0,y,[838,1109],1),target:5},{...commander(3223,0,y,[WAIT,WAIT],1),target:5});
  if(type==='phIron'||type==='phWind'){
   army[4].squads=[-4,4].map(y=>({...squad(3216,10,3,y),order:6,target:5,formation:4}));
  }
  blue.squads=[squad(type==='phLight'?28:38,24)];
  p.sides=[form(96,army),form(95,[blue])];p.sides[0].research=[0,5,0,0,5,0,0];
  if(type==='phWind'){
   p.allAges=true;
   p.sides[1]=form(5,[{...commander(1075,-7,5,[],3),target:9,
    squads:[{...squad(1074,6),order:3,target:9}]}]);
  }
 }else if(type!=='basic'){
  const mage=commander(478,5,0,type==='earth'?[STEP,779,762,762,762]:[STEP,656,656,656,656]);
  mage.paths=zeros(10);mage.paths[type==='earth'?3:6]=1;p.sides[0].leaders.push(mage);
 }
 return p;
}
function notify(msg='',cls=''){
 $('notice').textContent=msg;$('notice').hidden=!msg;$('notice').className=cls;
 if(cls==='err')$('notice').scrollIntoView({block:'nearest'});
}
async function api(op,body={}){
 const r=await fetch('arena-design',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op,...body})});
 if(!r.ok)throw Error((await r.json()).error||'请求失败');
 return r.headers.get('Content-Type').includes('zip')?r.blob():r.json();
}
function download(blob,file){
 const t=document.createElement('a');t.href=URL.createObjectURL(blob);t.download=file;t.click();setTimeout(()=>URL.revokeObjectURL(t.href),30000);
}
function snap(){return copy({plan,a,i,j,tab,group,record,baseline})}
function change(fn){
 undo.push(snap());if(undo.length>70)undo.shift();redo=[];fn();finish();
}
function finish(){
 version++;identify(plan);
 if(C!==catalogs.get(modKey(plan.mods)))useCatalog(catalogs.get(modKey(plan.mods)));
 if($('freeze'))$('freeze').disabled=true;
 if($('variant'))$('variant').disabled=true;
 if(!busy)notify();draw();remember();
}
function back(from,to){
 if(!from.length)return;to.push(snap());({plan,a,i,j,tab,group,record,baseline}=from.pop());finish();
}
function modal(title,content){
 dialogSerial++;
 $('ptitle').textContent=title;$('inside').innerHTML=content;if(!$('popup').open)$('popup').showModal();
}
const closePop=()=>$('popup').close();
function choose(title,entries,done,recommended=[],allLabel='全部',home=null,spells=false){
 const best=new Set(recommended),cap=home?.cap||{},later=home?.later||{};
 const local=id=>best.has(id)||!!cap[id]||!!later[id];
 const list=entries.map(([id,name,t])=>({id,name,t,find:(id+' '+name+' '+(t||'')+' '+(cap[id]||later[id]||'')).toLowerCase()}));
 const counts=[['all','全部兵种'],['home','本国招募'],['cap','首都限定 · Cap only'],['regular','常规招募'],['later','后续解锁']];
 modal(title,'<input type="search" id="search" placeholder="搜索编号、英文名'+(home?'或地点':'')+'…" autocomplete="off"><div class="between"><small id="searchInfo"></small>'+(home?'<select aria-label="招募筛选" id="scope">'+options(counts.filter(([k])=>k!=='later'||Object.keys(later).length),'all')+'</select>':'')+'</div><div id="choices"></div>');
 if(spells){
  $('choices').insertAdjacentHTML('beforebegin','<div class="row"><select id="school" aria-label="法术学派">'+
   options([['','全部学派'],...[...researchKeys,'holy'].map((k,n)=>[String(n),k])],'')+
   '</select><select id="path" aria-label="法术道系">'+options([['','全部道系'],...[...paths].map((k,n)=>[String(n),k])],'')+
   '</select><label><input id="combat" type="checkbox"> 战斗法术</label></div>');
  for(const id of ['school','path','combat'])$(id).onchange=filter;
 }
 function filter(){
  const term=$('search').value.trim().toLowerCase().replace(/^#/,'');
  const scope=$('scope')?.value||'all';
  let rows=list.filter(r=>({all:true,home:local(r.id),cap:!!cap[r.id],regular:best.has(r.id),later:!!later[r.id]})[scope]&&(!term||r.find.includes(term)));
  if(spells){
   const school=$('school').value,path=$('path').value;
   rows=rows.filter(r=>{
    const s=C.spellInfo?.[r.id];
    return (!school||String(s?.school)===school)&&(!path||[s?.path1,s?.path2].map(String).includes(path))&&
      (!$('combat').checked||s?.school!=null&&!+s.ritual);
   });
   if(/^[1-9]\d{0,4}$/.test(term)&&Number(term)<16384&&!S[term])
    rows.unshift({id:Number(term),name:'#'+term,t:'资料库中未列出，按 Mod 编号指定，请核实。'});
  }
  const score=r=>String(r.id)===term||r.name.toLowerCase()===term?-10:cap[r.id]?-6:best.has(r.id)?-5:later[r.id]?-4:term&&r.name.toLowerCase().startsWith(term)?-1:0;
  rows.sort((x,y)=>score(x)-score(y));$('searchInfo').textContent=allLabel+' · '+rows.length+' 项'+(home?'　首都 '+Object.keys(cap).length:'');
  const box=$('choices');box.innerHTML='';box.scrollTop=0;
  let n=0;
  function more(){
    $('more')?.remove();
    box.insertAdjacentHTML('beforeend',rows.slice(n,n+120).map(r=>'<button class="'+(cap[r.id]?'cap':'')+'" data-value="'+r.id+'">'+esc(r.name)+(cap[r.id]?'<strong>首都限定 · Cap only</strong>':later[r.id]?'<strong>后续解锁</strong>':best.has(r.id)?'　◆':'')+'<small>'+esc(r.t||'')+esc(cap[r.id]||later[r.id]?'　'+(cap[r.id]||later[r.id]):'')+'</small></button>').join(''));
    n+=120;
    if(n<rows.length){box.insertAdjacentHTML('beforeend',btn('more','显示更多'));on('more',more)}
    if(!rows.length)box.textContent=scope==='cap'?'该国此类别没有已收录的首都限定单位。':'未找到符合条件的条目。';
  }
  more();box.onclick=e=>{const b=e.target.closest('[data-value]');if(b){closePop();done(+b.dataset.value)}};
 }
 $('search').oninput=filter;if($('scope'))$('scope').onchange=filter;$('search').onkeydown=e=>{if(e.key==='Enter')$('choices').querySelector('[data-value]')?.click()};filter();$('search').focus();
}
function pickUnit(troop,replace=false){
 const nation=N[side().nation],category=troop?'troops':'commanders';
 const arr=C.units.map(([id,name,skills,hp,leadership])=>[id,name,'#'+id+'　HP '+hp+'　统率 '+leadership+'　'+pathText(skills)]);
 choose(troop?'选择士兵':'选择指挥官',arr,k=>change(()=>{
  if(troop){
   if(replace)selected().id=k;
   else{const s=lead().squads;j=s.length;s.push(squad(k,10,0,Math.min(j*3,12)))}
  }else{
   if(replace){const c=lead();c.id=k;c.gear=zeros(23);c.paths=null}
   else{i=side().leaders.length;side().leaders.push(commander(k,-4,(i*3+9)%21-9))}
   j=-1;tab=0;
  }
 }),nation[category],nationName(nation),{cap:nation['cap'+category],later:nation['later'+category]});
}
function setSide(index){group.clear();a=index;i=0;j=-1;tab=0;draw()}
function select(n,q){group.clear();i=n;j=q;tab=0;draw()}
function drawNations(){
 const mixed=allAges();
 $('era').value=mixed?0:N[side().nation].era;$('terrain').value=plan.terrain;
 ['left','right'].forEach((key,b)=>{
  const id=plan.sides[b].nation,era=N[id].era,filter=$(key+'Era');
  filter.hidden=!mixed;filter.value=era;
  const list=C.nations.filter(n=>n.era===era&&n.id!==plan.sides[1-b].nation).map(n=>[n.id,n.name+'   #'+n.id]);
  $(key+'Nation').innerHTML=options(list,id);
 });
}
function draw(){
 syncGuards();if(!group.has(selected()))group=new Set([selected()]);else group=new Set(picked().map(m=>m.entry));
 multiBar();
 document.body.classList.toggle('defender',!!a);
 drawNations();showSummary();$('restore').disabled=!unitsOf(side()).some(o=>baseline.has(o.key)&&o.pos.some((x,k)=>x!==baseline.get(o.key)[k]));
 $('sideA').classList.toggle('active',a===0);$('sideB').classList.toggle('active',a===1);
 $('army').textContent=nationName(N[side().nation]);$('undo').disabled=!undo.length;$('redo').disabled=!redo.length;
 const leaders=side().leaders;
 $('totals').textContent=leaders.length+' 名指挥官　·　'+leaders.flatMap(c=>c.squads).reduce((sum,s)=>sum+s.count,0)+' 名士兵';
 $('newLeader').disabled=leaders.length>=40;$('newSquad').disabled=lead().squads.length>=5;
 function line(obj,n,q=-1){
  const desc=q<0?pathText(obj.paths):obj.count+' 人 · '+label(squadOrders,obj.order)+(guard(obj)?'':' · '+label(forms,obj.formation));
  return '<button data-c="'+n+'" data-s="'+q+'" class="rosterEntry '+(q<0?'':'troop ')+(i===n&&j===q?'chosen':group.has(obj)?'picked':'')+'"><span class="badge">'+tag(n,q)+'</span><span><b>'+esc(U[obj.id][1])+'</b><small>'+desc+'　('+obj.pos.join(', ')+')</small></span></button>';
 }
 $('armyList').innerHTML=leaders.map((c,n)=>line(c,n)+c.squads.map((g,z)=>line(g,n,z)).join('')).join('');
 for(const r of $('armyList').querySelectorAll('button'))r.onclick=e=>(e.ctrlKey||e.metaKey||e.shiftKey?toggle:select)(+r.dataset.c,+r.dataset.s);
 const listBox=$('armyList'),active=listBox.querySelector('.chosen');
 if(active){const y=active.getBoundingClientRect().top-listBox.getBoundingClientRect().top;if(y<0||y>listBox.clientHeight-active.offsetHeight)listBox.scrollTop+=y-listBox.clientHeight/2}
 drawMap();details();
}
const coord=([x,y])=>[403+26*(a?-x:x),403+26*y],clamp=x=>Math.max(-15,Math.min(15,x));
function points(){
 const cells=new Map();
 side().leaders.forEach((c,n)=>[c,...c.squads].forEach((entry,h)=>{
  const key=entry.pos.join();if(!cells.has(key))cells.set(key,[]);
  cells.get(key).push({n,q:h-1,entry});
 }));return cells;
}
function drawMap(){
 $('edge').innerHTML=a?'<span>◀ 敌军方向　+15</span><span>后排　−15</span>':'<span>−15　后排</span><span>+15　敌军方向 ▶</span>';
 let body='<defs><pattern id="grid" width="26" height="26" patternUnits="userSpaceOnUse"><path d="M26 0H0V26" stroke="#dfedcc" stroke-opacity=".32" fill="none"/></pattern></defs><rect width="806" height="806" fill="url(#grid)"/><path d="M0 403H806 M403 0V806" stroke="#edcc87" stroke-dasharray="5 6" stroke-opacity=".75"/>';
 if($('ghost').checked)for(const u of unitsOf(side()))if(baseline.has(u.key)){
  const [x,y]=coord(baseline.get(u.key));
  body+='<rect class="shadow" x="'+(x-12)+'" y="'+(y-12)+'" width="24" height="24"/>';
 }
 const cells=points();
 for(const box of cells.values()){
  const cur=box.find(l=>l.n===i&&l.q===j),part=box.find(r=>group.has(r.entry)),{entry,n,q}=cur||part||box[0],[cx,cy]=coord(entry.pos);
  const tone=a?'#ac422e':'#0a7169',stroke=cur?'#ffd277':'#e4e6d5',label=q<0?n+1:(n+1)+'.'+(q+1);
  body+='<g class="marker'+(part?' group':'')+'" transform="translate('+cx+','+cy+')" data-cell="'+entry.pos.join()+'" data-c="'+n+'" data-s="'+q+'"><title>'+esc(box.map(r=>tag(r.n,r.q)+' '+U[r.entry.id][1]).join(' / '))+'</title>'+
  (cur?'<circle r="16" stroke="#ffd377" fill="none" stroke-width="2"/>':'')+
  '<rect x="-12" y="-12" width="24" height="24" rx="'+(q<0?12:3)+'" fill="'+tone+'" stroke="'+stroke+'" stroke-width="2"/><text text-anchor="middle" y="5" font-size="'+(q<0?16:n<9?13:10)+'" fill="white" font-weight="bold">'+label+'</text>'+
  (box.length>1?'<circle cx="10" cy="-10" r="8" fill="#f9cf7c"/><text x="10" y="-6" font-size="11" font-weight="bold" text-anchor="middle">'+box.length+'</text>':'')+'</g>';
 }
 $('map').innerHTML=body;
 const [x,y]=selected().pos,stack=cells.get([x,y].join());
 $('coords').innerHTML='<b>'+tag()+'　'+(stack.length>1?'同格 '+stack.length+' 组':'')+'</b><div class="line"><label>X <input id="px" type="number" value="'+x+'" min="-15" max="15"></label><label>Y <input id="py" type="number" value="'+y+'" min="-15" max="15"></label>'+btn('zero','居中')+'</div>';
 $('px').onchange=$('py').onchange=()=>move([clamp(Math.round(+$('px').value)),clamp(Math.round(+$('py').value))]);
 on('zero',()=>move([0,0]));
}
let group=new Set();
const members=()=>side().leaders.flatMap((c,n)=>[c,...c.squads].map((entry,z)=>({n,q:z-1,entry})));
const picked=()=>members().filter(m=>group.has(m.entry));
const guard=o=>o.order===4;
function point(m){return guard(m.entry)?side().leaders[m.n].pos:m.entry.pos}
function syncGuards(){
 for(const s of plan.sides)for(const c of s.leaders)for(const sq of c.squads)if(guard(sq))sq.pos=c.pos.slice();
}
function setGroup(rows,anchor){
 if(!rows.length)return;
 const keep=anchor||rows.find(m=>m.entry===selected())||rows[0];
 group=new Set(rows.map(m=>m.entry));i=keep.n;j=keep.q;tab=0;draw();
}
function toggle(n,q){
 const m=members().find(x=>x.n===n&&x.q===q);
 const list=picked();
 if(group.has(m.entry))return setGroup(list.filter(x=>x.entry!==m.entry));
 setGroup(list.concat(m),m);
}
const moving=()=>[...new Set(picked().map(m=>guard(m.entry)?side().leaders[m.n]:m.entry))];
function boundShift(pos,anchor=selected().pos){
 return rigidMove(moving(),anchor,pos);
}
function shiftAll(dx,dy){
 if(!dx&&!dy){draw();return}
 const rows=moving();
 change(()=>{for(const o of rows)o.pos=[o.pos[0]+dx,o.pos[1]+dy]});
}
function arrange(mode){
 const rows=moving(),anchor=selected().pos.slice(),gap=readNum($('gap'),12,1);
 const axis=mode==='lineY'?1:0,span=(rows.length-1)*gap;
 if(mode.startsWith('line')&&span>30)return notify('排布超出 31 格，请缩小间隔或减少选择数量。','err');
 const start=Math.max(-15,Math.min(15-span,anchor[axis]-Math.floor(span/2)));
 change(()=>rows.forEach((o,r)=>{
  if(mode==='stack')o.pos=anchor.slice();
  if(mode==='alignX')o.pos[0]=anchor[0];
  if(mode==='alignY')o.pos[1]=anchor[1];
  if(mode.startsWith('line')){o.pos=anchor.slice();o.pos[axis]=start+r*gap}
  if(mode==='flipY')o.pos[1]=-o.pos[1];
 }));
}
let gapValue=2;
function multiBar(){
 const list=members(),parts=picked(),n=parts.length;
 $('pickRow').innerHTML='<b>已选 '+n+' / '+list.length+'</b>'+[['all','全军'],['generals','指挥官'],['troops','小队'],['sub','所部'],['alike','同型'],['single','单选']].map(([k,v])=>btn('pick'+k,v)).join('');
 for(const [k,f] of Object.entries({all:()=>true,generals:m=>m.q<0,troops:m=>m.q>=0,sub:m=>m.n===i,alike:m=>m.entry.id===selected().id&&(j<0)===(m.q<0),single:m=>m.entry===selected()})){
  const rows=list.filter(f);$('pick'+k).disabled=!rows.length||(k==='single'&&n===1);
  on('pick'+k,()=>setGroup(rows));
 }
 // Keep the grid fixed while selecting or dragging. When this row appeared
 // only after a multiple selection, the battlefield moved under the pointer.
 $('groupOps').hidden=false;
 $('groupOps').innerHTML='<select aria-label="批量站位方式" id="layoutMode">'+options([['lineY','上下排开'],['lineX','前后排开'],['stack','同格叠放'],['alignX','对齐 X'],['alignY','对齐 Y'],['flipY','上下镜像']],layoutMode)+'</select><label>间隔 <input type="number" id="gap" min="1" max="12" value="'+gapValue+'"></label>'+btn('arrange','应用')+btn('batchOrders','批量命令与阵型');
 $('gap').onchange=e=>{gapValue=readNum(e.target,12,1);e.target.value=gapValue};
 $('layoutMode').onchange=e=>layoutMode=e.target.value;
 for(const field of $('groupOps').querySelectorAll('button, input, select'))field.disabled=n<=1;
 $('groupOps').title=n>1?'拖动或修改当前坐标，整组会按相同距离平移。':'在空白处拖动框选，或按 Ctrl / Shift 增选。';
 on('arrange',()=>arrange(layoutMode));on('batchOrders',batchOrders);
}
let layoutMode='lineY';
function batchOrders(){
 const ls=picked(),cs=ls.filter(x=>x.q<0),ss=ls.filter(x=>x.q>=0);
 const field=(id,title,values)=>'<label>'+title+'<select class="wide" id="'+id+'">'+options([[-1,'保持原设置'],...values],-1)+'</select></label>';
 modal('批量命令与阵型',(ss.length?'<h3>'+ss.length+' 支小队</h3>'+field('massOrd','小队命令',squadOrders)+field('massAim','小队目标',targets)+field('massForm','阵型',forms):'')+
 (cs.length?'<h3>'+cs.length+' 名指挥官</h3>'+field('massMain','脚本结束后',mainOrders)+field('massTarget','指挥官目标',targets)+
  field('massPolicy','宝石使用',[[0,'按需使用'],[1,'节约宝石']])+field('massGems','携带量',[[0,'清空'],[1,'每种 3 个，含血奴'],[2,'指定每人携带量']])+
  '<div id="massQuantities" class="nums" hidden>'+nums(cs[0].entry.gems,[...paths.slice(0,9)],'massGem',30)+'</div>'+
  (clipboard?'<label><input type="checkbox" id="massClip"> 粘贴已复制的五格开场命令</label>':''):'')+
 '<p class="sub">仅对可指定目标的命令设置目标。贴身护卫跟随指挥官。低统率、无纪律或不具备相应武器时，游戏可能调整指令。</p><div class="row">'+btn('massApply','应用到所选','primary')+'<span id="massError"></span></div>');
 if(cs.length)$('massGems').onchange=()=>$('massQuantities').hidden=$('massGems').value!=='2';
 on('massApply',()=>{
  const get=id=>$(id)?+$(id).value:-1,ord=get('massOrd');
  if(ord===4&&side().leaders.some(c=>c.squads.filter(s=>group.has(s)||guard(s)).length>1)){$('massError').textContent='同一指挥官仅可设置一支护卫队。';return}
  const paste=$('massClip')?.checked;
  const gems=get('massGems'),policy=get('massPolicy');
  const quantities=gems===2?zeros(9).map((_,n)=>readNum($('massGem'+n),30)):zeros(9).fill(gems===1?3:0);
  if(quantities.reduce((a,b)=>a+b,0)>30){$('massError').textContent='每人至多携带 30 颗宝石。';return}
  closePop();change(()=>{
   for(const {entry:o,q} of ls){
    const v=get(q<0?'massMain':'massOrd'),t=get(q<0?'massTarget':'massAim');
    if(v>=0)o[q<0?'final':'order']=v;
    if(!aims(o))o.target=0;else if(t>=0)o.target=t;
    if(q>=0&&get('massForm')>=0&&!guard(o))o.formation=get('massForm');
    if(guard(o))o.formation=0;
    if(q<0&&paste)o.script=copy(clipboard.script);
    if(q<0&&gems>=0)o.gems=copy(quantities);
    if(q<0&&policy>=0)o.conservative=!!policy;
   }
  });
 });
}
function move(pos){shiftAll(...boundShift(pos))}
let drag;
function mouse(e){const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(drag?.inverse||$('map').getScreenCTM().inverse());return [clamp(Math.floor(p.x/26)-15)*(a?-1:1),clamp(Math.floor(p.y/26)-15)]}
$('map').onpointerdown=e=>{
 if(e.button!==0||drag)return;
 const start=mouse(e),plus=e.ctrlKey||e.metaKey||e.shiftKey;
 const obj=e.target.closest('.marker')||$('map').querySelector('[data-cell="'+start.join()+'"]');
 drag={id:e.pointerId,obj,start,inverse:$('map').getScreenCTM().inverse(),cx:e.clientX,cy:e.clientY,plus,n:obj?+obj.dataset.c:-1,q:obj?+obj.dataset.s:-1};
 $('map').setPointerCapture(e.pointerId);$('map').focus({preventScroll:true});
};
$('map').onpointermove=e=>{
 if(!drag||e.pointerId!==drag.id)return;
 const {obj,start,n,q}=drag;
 if(!drag.moved){
  if(Math.hypot(e.clientX-drag.cx,e.clientY-drag.cy)<=4)return;
  drag.moved=true;
  if(obj){
   const m=members().find(x=>x.n===n&&x.q===q);
   if(!group.has(m.entry)){if(drag.plus)toggle(n,q);else select(n,q)}
   drag.nodes=[...$('map').querySelectorAll('.marker')].filter(x=>x.classList.contains('group')||(+x.dataset.c===n&&+x.dataset.s===q)).map(x=>[x,x.getAttribute('transform')]);
  }else{
   const r=document.createElementNS('http://www.w3.org/2000/svg','rect');r.setAttribute('class','selectRegion');$('map').appendChild(r);drag.rect=r;
  }
 }
 const end=mouse(e);
 if(obj){
   const [dx,dy]=boundShift(end,start);
   for(const [node,base] of drag.nodes)node.setAttribute('transform',base+' translate('+(a?-dx:dx)*26+','+dy*26+')');
 }else{
   const p=coord(start),t=coord(end);
   for(const [k,v] of Object.entries({x:Math.min(p[0],t[0])-13,y:Math.min(p[1],t[1])-13,width:Math.abs(p[0]-t[0])+26,height:Math.abs(p[1]-t[1])+26}))drag.rect.setAttribute(k,v);
 }
};
$('map').onpointercancel=()=>{drag=null;drawMap()};
$('map').onlostpointercapture=e=>{if(drag?.id===e.pointerId){drag=null;drawMap()}};
$('map').onpointerup=e=>{
 if(!drag||drag.id!==e.pointerId)return;
 const end=mouse(e);
 const {obj,moved,start,plus,n,q}=drag;drag=null;
 if(!obj&&moved){
   const rows=members().filter(m=>plus&&group.has(m.entry)||point(m).every((v,k)=>v>=Math.min(start[k],end[k])&&v<=Math.max(start[k],end[k])));
   if(rows.length)setGroup(rows);else drawMap();return;
 }
 if(obj&&moved)return shiftAll(...boundShift(end,start));
 if(obj){
   if(plus)return toggle(n,q);
   if(n===i&&q===j&&group.size===1){const box=points().get(selected().pos.join());const t=box[(box.findIndex(v=>v.n===i&&v.q===j)+1)%box.length];return select(t.n,t.q)}
   return select(n,q);
 }
 move(end);
};
$('map').onkeydown=e=>{
 if(e.key==='Escape'){select(i,j);return}
 if((e.ctrlKey||e.metaKey)&&e.key==='a'){e.preventDefault();setGroup(members());return}
 const dir={ArrowUp:[0,-1],ArrowDown:[0,1],ArrowLeft:[a?1:-1,0],ArrowRight:[a?-1:1,0]}[e.key];
 if(dir){e.preventDefault();move(selected().pos.map((x,k)=>clamp(x+dir[k])))}
};
function nums(values,labels,prefix,max){
 return labels.map((v,k)=>'<label title="'+esc(v)+'">'+esc(v)+'<input id="'+prefix+k+'" type="number" min="0" max="'+max+'" value="'+values[k]+'"></label>').join('');
}
const readNum=(el,max,lo=0)=>Math.max(lo,Math.min(max,Math.round(+el.value||0)));
const spell=x=>special.get(x)||S[x]||('#'+x);
let clipboard=null;
function troopPanel(o,el){
 const weak=U[lead().id][4]<100;
 const warn=weak&&[1,2,4].includes(o.formation);
 el.innerHTML='<div class="bar"><label>小队人数<input class="wide compact" type="number" min="1" max="250" id="count" value="'+o.count+'"></label><label>部队命令<select id="sqorder" class="wide compact">'+options(squadOrders,o.order)+'</select></label>'+targetInput(o)+
 '<label>阵型<select class="wide compact" id="formation" '+(guard(o)?'disabled':'')+'>'+options(forms,o.formation||0)+'</select></label>'+
 (guard(o)?'<p class="sub">护卫跟随指挥官，移动护卫会一起移动指挥官。</p>':preview(o))+
 (weak?'<p class="'+(warn?'warn':'sub')+'">本将基础统率 '+U[lead().id][4]+'，建议方阵或散兵阵。线阵可能被引擎改写。</p>':'')+
 '<label>转交指挥官<select id="give" class="wide compact">'+options(side().leaders.map((c,n)=>[n,tag(n,-1)+' '+U[c.id][1]]),i)+'</select></label><p class="sub">最多 5 队。请检查部队纪律、武器、飞行和带兵条件。</p>'+btn('toLead','编辑指挥官脚本','wide')+'</div>';
 $('count').onchange=e=>change(()=>o.count=readNum(e.target,250,1));
 $('sqorder').onchange=e=>{
   if(+e.target.value===4&&lead().squads.some(g=>g!==o&&guard(g))){e.target.value=o.order;return notify('该指挥官已有一支护卫队。','err')}
   change(()=>{o.order=+e.target.value;if(!aims(o))o.target=0;if(guard(o))o.formation=0});
 };
 $('aim').onchange=e=>change(()=>o.target=+e.target.value);
 $('formation').onchange=e=>change(()=>o.formation=+e.target.value);
 $('give').onchange=e=>{const n=+e.target.value,to=side().leaders[n];if(n===i)return;if(to.squads.length>=5||guard(o)&&to.squads.some(guard)){e.target.value=i;return notify('目标指挥官已带满或已有护卫队。','err')}change(()=>{lead().squads.splice(j,1);to.squads.push(o);i=n;j=to.squads.length-1})};
 on('toLead',()=>select(i,-1));
}
function details(){
 const o=selected(),unit=U[o.id],troop=j>=0;
 $('detail').innerHTML='<div class="between"><b>'+tag()+'　#'+o.id+'</b><div class="row">'+btn('swap','更换','plain')+btn('dup','复制','plain')+btn('del','移除','plain')+'</div></div><h2 class="name">'+esc(unit[1])+'</h2><p class="sub">HP '+unit[3]+(troop?'　隶属 '+tag(i,-1):'　基础统率 '+unit[4]+'　·　'+pathText(o.paths))+'</p><div id="tabs"></div><div id="params"></div>';
 on('swap',()=>pickUnit(troop,true));
 $('dup').disabled=troop?lead().squads.length>=5:side().leaders.length>=40;
 on('dup',()=>change(()=>{const t=duplicate(o);t.pos[1]=t.pos[1]>=15?-15:t.pos[1]+1;if(troop){if(guard(t))t.order=1;lead().squads.push(t);j=lead().squads.length-1}else{side().leaders.push(t);i=side().leaders.length-1}}));
 $('del').disabled=!troop&&side().leaders.length===1;
 on('del',()=>change(()=>{if(troop){lead().squads.splice(j,1);j=-1}else{side().leaders.splice(i,1);i=Math.min(i,side().leaders.length-1)}tab=0}));
 const el=$('params');
 if(troop)return troopPanel(o,el);
 $('tabs').innerHTML='<div class="tabs">'+['五格脚本','道系与宝石','装备'].map((v,k)=>btn('t'+k,v,k===tab?'active':'')).join('')+'</div>';
 for(let k=0;k<3;k++)on('t'+k,()=>{tab=k;details()});
 if(tab===0){
  el.innerHTML='<div class="between"><h3>开场命令</h3>'+btn('copyScript','复制脚本','plain')+btn('pasteScript','粘贴','plain')+'</div>'+
    o.script.map((x,k)=>'<div class="script"><span>0'+(k+1)+'</span>'+btn('s'+k,spell(x),x===END?'':'cast')+btn('up'+k,'↑')+btn('remove'+k,'×')+'</div>').join('')+
    '<div class="bar"><label>脚本结束后<select class="wide" id="final">'+options(mainOrders,o.final)+'</select></label>'+targetInput(o)+'</div><p class="sub">点击脚本格可搜索法术、等待、攻击或飞行攻击一轮。前面的空格自动补为等待。飞行和远射命令需要相应能力。</p>';
  on('copyScript',()=>{clipboard=copy({script:o.script,final:o.final,target:o.target||0});$('pasteScript').disabled=false;notify('脚本已复制，可切换到其他指挥官粘贴。')});
  $('pasteScript').disabled=!clipboard;
  on('pasteScript',()=>change(()=>Object.assign(o,copy(clipboard))));
  o.script.forEach((x,k)=>{
   $('up'+k).disabled=k===0||x===END;$('remove'+k).disabled=x===END;
   $('up'+k).title='向前移动';$('remove'+k).title='删除这格';
   on('up'+k,()=>change(()=>{[o.script[k],o.script[k-1]]=[o.script[k-1],x]}));
   on('remove'+k,()=>change(()=>{o.script.splice(k,1);o.script.push(END)}));
   on('s'+k,()=>choose('第 '+(k+1)+' 格 · 施法或行动',[...Array.from(special,([n,v])=>[n,v,'行动']),...C.spells.map(([n,v])=>[n,v,'#'+n])],id=>change(()=>{
    if(id===END)o.script.fill(END,k);else{for(let h=0;h<k;h++)if(o.script[h]===END)o.script[h]=WAIT;o.script[k]=id}
   }),[],'含非战斗法术，请核对可用性',null,true));
  });
  $('final').onchange=e=>change(()=>{o.final=+e.target.value;if(!aims(o))o.target=0});
  $('aim').onchange=e=>change(()=>o.target=+e.target.value);
 }else if(tab===1){
  el.innerHTML='<label><input type="checkbox" id="natural" '+(o.paths===null?'checked':'')+'> 游戏自然生成道系</label><p class="sub">取消勾选后覆盖全部基础与随机道系。圣系用 H 表示。</p><div class="nums">'+nums(o.paths||unit[2],[...paths],'path',9)+'</div><h3>携带宝石　'+o.gems.reduce((m,n)=>m+n,0)+' / 30</h3><div class="nums">'+nums(o.gems,[...paths.slice(0,9)],'gem',30)+'</div><p class="sub">F 火　A 气　W 水　E 地　S 星　D 死<br>N 自然　G 幻　B 血　H 圣</p>';
  el.insertAdjacentHTML('beforeend','<label><input type="checkbox" id="conservative"> 节约宝石</label>');
  $('conservative').checked=!!o.conservative;
  $('conservative').onchange=e=>change(()=>o.conservative=e.target.checked);
  $('natural').onchange=e=>change(()=>o.paths=e.target.checked?null:copy(unit[2]));
  for(let z=0;z<10;z++){
   $('path'+z).disabled=o.paths===null;
   $('path'+z).onchange=e=>change(()=>o.paths[z]=readNum(e.target,9));
   if(z<9)$('gem'+z).onchange=e=>change(()=>o.gems[z]=readNum(e.target,30));
  }
 }else{
  el.innerHTML='<p>正在读取可用装备槽…</p>';
  const cache=slotsCache,kind=o.id;
  Promise.resolve(cache[kind]||api('slots',{id:kind,mods:plan.mods||[]})).then(v=>{
   cache[kind]=v;if(tab!==2||el!==$('params')||cache!==slotsCache||o.id!==kind)return;
   el.innerHTML=v.slots.map(slot=>'<div class="gear"><span>'+esc(slot.label)+'</span>'+btn('item'+slot.index,I[o.gear[slot.index]]||'＋ 装备')+'</div>').join('')+'<p class="sub">'+esc(v.reason||'物品已按装备槽和体型筛选。双手武器占两格手部。引擎按装备名称分配实际位置。')+'</p>';
   for(const slot of v.slots)on('item'+slot.index,()=>choose(slot.label,[[0,'卸下装备','空槽'],...C.items.filter(([id,name,t])=>slot.types.includes(t)&&!v.blocked.includes(id)).map(([id,name,t])=>[id,name,'#'+id+' · '+t])],id=>change(()=>o.gear[slot.index]=id)));
  }).catch(e=>notify(e.message,'err'));
 }
}
function researchPanel(){
 const fields=['Conj','Alt','Evo','Cons','Ench','Thau','Blood'];
 modal('双方科研等级',plan.sides.map((s,k)=>'<h3>'+('AB'[k])+' · '+esc(N[s.nation].name)+'</h3><div class="nums res">'+nums(s.research,fields,'res'+k,9)+'</div>').join('')+'<p class="sub">依次为召唤、变化、塑能、建造、附魔、奇术、血魔法。每项 0–9 级。</p><div class="between">'+btn('all9','全部设为 9')+btn('same','将 A 复制到 B')+btn('resOK','应用','primary')+'</div>');
 on('all9',()=>document.querySelectorAll('#inside input').forEach(el=>el.value=9));
 on('same',()=>fields.forEach((_,k)=>$('res1'+k).value=$('res0'+k).value));
 on('resOK',()=>{closePop();change(()=>plan.sides.forEach((s,t)=>s.research=fields.map((_,k)=>readNum($('res'+t+k),9))))});
}
on('close',closePop);
on('sideA',()=>setSide(0));on('sideB',()=>setSide(1));
on('undo',()=>back(undo,redo));on('redo',()=>back(redo,undo));
on('newLeader',()=>pickUnit(false));on('newSquad',()=>pickUnit(true));on('research',researchPanel);
on('example',()=>{
 const defs=[
  ['web','Web · 前进一步','N1 Sage 对轻步兵，攻击一轮后点名 Web'],
  ['earth','Earth Grip · 前出控制','E1 / Personal Stoneskin → Earth Grip'],
  ['ph','LA Phlegra · 对重步兵','4 × 3220，2 × 3222，2 × 3223，同格配对，Alt 5 / Ench 5，迎战 24 名重步兵'],
  ['phLight','LA Phlegra · 对轻步兵','相同布阵和脚本，改为 24 名轻步兵。自然道系会重新抽取'],
  ['phIron','LA Phlegra · 铁卫布阵','另加两队首都铁卫，各 10 人。已选中两队，可直接拖动或批量修改双线阵和等待后攻击命令。'],
  ['phWind','全时代 · LA Phlegra 对 EA Arcoscephale','One Age · 双线铁卫迎战 Wind Lord 率领的 6 名 Wind Rider。'],
  ['basic','基础对阵','双方各一名指挥官和一队轻步兵'],
  ['holy','国家神术 · Watery Death','H4 祭司与水系神术，核对实际施法'],
  ['formations','五队五阵型','五种兵，比较准备与战斗记录'],
  ['guards','护卫与四队士兵','第一队贴身护卫，移动将领时跟随'],
  ['thug','单将装备','六件装备对轻步兵'],
  ['gems','保守用宝石','E2 贤者，携带 5 颗地宝石'],
  ['communion','共鸣','1 名主法师与 2 名从法师'],
  ['sabbath','巫宴','3 名血法师各带 3 名血奴'],
  ['fort','木栅堡','假设已破墙强攻，也可单独估算围城时间'],
  ['expansion','独立军扩张','B 为独立军，选 B 后可用独立军谱替换守军']
 ];
 modal('选择起始阵容',defs.map(([key,t,h])=>'<button id="ex'+key+'" class="preset">'+t+'<small>'+h+'</small></button>').join('')+'<small>载入会替换当前阵容，可使用撤销返回。</small>');
 for(const [k] of defs)on('ex'+k,()=>{closePop();change(()=>{
  resetDraft(example(k));a=0;i=k.startsWith('ph')?4:Math.min(1,side().leaders.length-1);j=-1;tab=0;
  if(k==='phIron'||k==='phWind'){j=0;group=new Set(lead().squads)}
 })});
});
const eraName=['','EA','MA','LA'];
function allAges(){return !!plan.allAges||N[plan.sides[0].nation].era!==N[plan.sides[1].nation].era}
function nationName(n){return (allAges()?eraName[n.era]+' ':'')+n.name}
function switchEra(index,era){
 const s=plan.sides[index],old=N[s.nation];
 if(old.era===era)return;
 const pool=C.nations.filter(n=>n.era===era&&n.id!==plan.sides[1-index].nation);
 s.nation=(pool.find(n=>n.name===old.name)||pool[0]).id;
}
$('era').onchange=e=>change(()=>{
 const era=+e.target.value;
 plan.allAges=era===0;
 if(era){switchEra(0,era);switchEra(1,era)}
});
['leftEra','rightEra'].forEach((id,n)=>$(id).onchange=e=>change(()=>{
 plan.allAges=true;switchEra(n,+e.target.value);a=n;i=0;j=-1;tab=0;
}));
['leftNation','rightNation'].forEach((id,n)=>$(id).onchange=e=>change(()=>{
 const v=+e.target.value;if(!N[v]||plan.sides[1-n].nation===v)return;
 plan.sides[n].nation=v;a=n;i=0;j=-1;tab=0;
}));
$('terrain').onchange=e=>change(()=>plan.terrain=e.target.value);
on('mapZip',()=>job('map'));on('readyZip',()=>job('ready'));on('run',()=>job('run'));

on('ghost',drawMap);
on('restore',()=>change(()=>{
 for(const u of unitsOf(side()))if(baseline.has(u.key))u.pos=copy(baseline.get(u.key));
}));
const notes=w=>(w||[]).join('\n');
function safe(fn){return async(...args)=>{
 const serial=dialogSerial;
 try{await fn(...args)}catch(err){
  if(serial!==dialogSerial)return;
  if($('popup').open)closePop();notify(err.message,'err');
 }
}}
function downloadJson(value,prefix){
 download(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}),prefix+'-'+Date.now()+'.json');
}
function resetDraft(t,meta={}) {
 plan=identify(t);a=i=tab=0;j=-1;group=new Set();baseline=positions(plan);record=meta;
 if(record.ref)record.fingerprint=JSON.stringify(plan);
}
function legacyNote(t){
 return t.sides.some(s=>s.leaders.some(c=>c.target==null&&c.final===3||c.squads.some(g=>g.target==null&&g.order===11)))?
   '旧版命令按当前游戏定义显示。指挥官 3 为飞行攻击，小队 11 为等待后射击，请复核。':'';
}
// Commit a parsed response only if neither a subsequent load nor an intervening
// draft edit changed its destination. Resolve all dependencies before mutation.
function checkpoint(){
 const stamp=++loading,v=version,serial=dialogSerial;
 return ()=>{if(stamp!==loading||v!==version||serial!==dialogSerial)throw Error('当前方案已改变，已丢弃较早的载入请求。')};
}
async function validated(t,check){
 const result=await api('validate',{plan:t});
 const draft=identify(result.plan||t),catalog=await catalogFor(draft.mods);
 const ids=new Set(catalog.units.map(u=>u[0]));
 for (const s of draft.sides) {
  if(!catalog.nations.some(n=>n.id===s.nation)||!s.leaders.length||unitsOf(s).some(u=>!ids.has(u.id)))
    throw Error('所选模组中找不到对应国家或兵种。');
 }
 check();return {draft,warnings:result.warnings};
}
on('check',()=>{
 const preview=previewScripts(plan,C.spellInfo,ScriptCheck.scan);
 const changes=[];
 const sides=preview.map(({rows,changes:levels},b)=>{
  for(const [k,v] of Object.entries(levels))changes.push({b,k,v});
  const lines=rows.map(r=>'<p class="'+(r.issues.length?'warn':'')+'"><b>'+esc(r.unit.label)+' · 第 '+r.round+' 格</b> '+
   esc(r.name||S[r.id]||'#'+r.id)+'　'+esc(r.need.join(' '))+' '+esc(r.issues.join('、'))+'</p>');
  return '<h3>'+('AB'[b])+' · '+esc(N[plan.sides[b].nation].name)+'</h3>'+(lines.join('')||'<p>没有指定法术。</p>');
 });
 modal('核对脚本','<p>按资料库检查科研、基础道系和累计宝石。自然道系待抽取，神术以实际国家法术表为准。装备、模组和共鸣可能改变结果。</p>'+
  sides.join('')+(changes.length?'<p>'+changes.map(c=>'AB'[c.b]+' '+c.k+' → '+c.v).join(' · ')+'</p>'+btn('applyMinimum','只提高不足的科研','primary'):''));
 if(changes.length)on('applyMinimum',()=>{closePop();change(()=>{
  for(const {b,k,v} of changes)plan.sides[b].research[researchKeys.indexOf(k)]=v;
 })});
});
on('siege',safe(async()=>{
 const check=checkpoint(),result=await api('siege',{plan});check();
 modal('围城计算','<p class="notes">'+esc(result.text)+'</p>');
}));
function blessingFields(s,b) {
 const divine=[['','按路径或开局记录'],[0,'默认神术'],...[...'FAWESDNGB'].map((p,k)=>[k+1,p+' '+pathNames[k]])];
 return '<fieldset><legend>'+('AB'[b])+' · 国家假设</legend><label>国家神术<select id="divine'+b+'" class="wide">'+
   options(divine.map(([k,n])=>[String(k),n]),String(s.divine??''))+'</select></label>'+
   '<label><input id="god'+b+'" type="checkbox" '+(s.pretenderPaths?'checked':'')+'> 指定伪神道系</label>'+
   '<div class="nums" id="godPaths'+b+'">'+nums(s.pretenderPaths||zeros(10),[...paths],'godPath'+b+'-',9)+'</div>'+
   '<div class="row"><select aria-label="祝福" id="bless'+b+'">'+options(C.blesses||[],false)+'</select>'+
   btn('addBless'+b,'加入祝福')+'</div><div id="blesses'+b+'"></div></fieldset>';
}
function conditionsPanel() {
 const draft=copy(plan);
 const value=(id,title,n,min,max)=>'<label>'+title+'<input type="number" id="'+id+'" value="'+esc(n??0)+'" min="'+min+'" max="'+max+'"></label>';
 const forts=Object.entries(C.availableForts||{}).filter(([id])=>Number(id)>0);
 const mods=[...new Set([...(plan.mods||[]),...(C.availableMods||[])])];
 modal('战场设置','<div class="fields">'+value('pd','防守方省防',plan.pd,0,125)+value('candles','神域 (正为 A，负为 B)',plan.dominion,-10,10)+
   Object.entries(scales).map(([key,name])=>value(key,name,plan.conditions?.[key],-3,3)).join('')+
   '<label>守方要塞<select id="fort">'+options([[0,'无'],...forts],plan.fort||0)+'</select></label>'+
   '<label>独立军<select id="independent">'+options([['','无'],['player','A 进攻'],['enemy','B 防守']],plan.independent||'')+'</select></label>'+
   '<label>自然道系<select id="pathsMode">'+options([['batch','每批生成'],['trial','每场生成']],plan.pathsMode||'batch')+'</select></label>'+
   '<label><span><input id="journal" type="checkbox" '+(plan.journal?'checked':'')+'> 详细日志</span></label></div>'+
   '<p class="sub">独立军保留所选国家作准备局占位。特殊规则或场地可能需要占位国家参战，请核对实际战报。</p>'+
   '<fieldset><legend>模组 · 按勾选顺序加载</legend><div class="scroll">'+
   (mods.map((m,n)=>'<label><input id="mod'+n+'" type="checkbox" '+(draft.mods?.includes(m)?'checked':'')+'>'+esc(m)+'</label>').join('')||'未找到额外模组')+
   '</div><p id="modOrder" class="notes sub"></p></fieldset>'+
   '<details><summary>伪神、神术与祝福</summary><p class="sub">仅作假设，不检查设计点或祝福合法性。直接指定的国家神术优先于伪神道系。</p>'+
   draft.sides.map(blessingFields).join('')+'</details><div class="row">'+btn('applyField','应用设置','primary')+btn('resetField','恢复中性战场')+'</div>');
 const updateMods=()=>$('modOrder').textContent=(draft.mods||[]).join(' → ');updateMods();
 mods.forEach((name,k)=>$('mod'+k).onchange=e=>{
  draft.mods=(draft.mods||[]).filter(n=>n!==name);if(e.target.checked)draft.mods.push(name);updateMods();
 });
 draft.sides.forEach((s,b)=>{
  const redraw=()=>{
   const list=s.blesses||[];
   $('blesses'+b).innerHTML=list.map((id,n)=>btn('delBless'+b+'-'+n,(C.blesses||[]).find(p=>p[0]===id)?.[1]||'#'+id,'plain')).join('');
   list.forEach((id,n)=>{
    const key='delBless'+b+'-'+n;
    $(key).textContent+=' ×';$(key).title='移除此祝福';
    on(key,()=>{list.splice(n,1);redraw()});
   });
   $('addBless'+b).disabled=list.length>=16||!$('bless'+b).options.length;
  };
  on('addBless'+b,()=>{(s.blesses??=[]).push(+$('bless'+b).value);redraw()});
  $('god'+b).onchange=()=>$('godPaths'+b).hidden=!$('god'+b).checked;
  $('god'+b).onchange();redraw();
 });
 on('resetField',()=>{closePop();change(()=>{
  for(const name of ['pd','dominion','conditions','fort','independent'])delete plan[name];
  for(const s of plan.sides)for(const name of ['divine','pretenderPaths','blesses'])delete s[name];
 })});
 on('applyField',safe(async()=>{
  const check=checkpoint();
  draft.pd=readNum($('pd'),125);draft.dominion=readNum($('candles'),10,-10);
  draft.fort=+$('fort').value;draft.independent=$('independent').value;
  draft.conditions=Object.fromEntries(Object.keys(scales).map(k=>[k,readNum($(k),3,-3)]));
  draft.journal=$('journal').checked;draft.pathsMode=$('pathsMode').value;
  draft.sides.forEach((s,b)=>{
   if($('god'+b).checked)s.pretenderPaths=zeros(10).map((_,k)=>readNum($('godPath'+b+'-'+k),9));
   else delete s.pretenderPaths;
   if($('divine'+b).value==='')delete s.divine;else s.divine=+$('divine'+b).value;
  });
  const apply=$('applyField');apply.disabled=true;
  const res=await validated(draft,check);
  if(!$('popup').open||apply!==$('applyField'))return;
  closePop();change(()=>{plan=res.draft;group.clear()});notify(notes(res.warnings));
 }));
}
on('conditions',conditionsPanel);
on('independentLab',()=>{
 const check=checkpoint(),sideIndex=a;
 LabIndependents.open(plan,sideIndex,(next,message)=>{
  check();
  change(()=>{plan=next;setSide(sideIndex)});
  notify(message);
 },error=>notify(error.message,'err'));
});

function saveDialog(branch=false){
 const editing=!!record.ref;
 modal('保存本地方案','<p class="sub">保存两军设计与战场条件。已生成道系请先固定。存档与个人命令不写入方案。</p>'+
  '<label>名称<input type="text" id="planName" maxlength="80"></label><label>标签<input type="text" id="planTag" maxlength="60"></label>'+
  '<label>实验备注<input type="text" id="planNote" maxlength="500"></label><div class="row">'+
  btn('commitPlan',branch&&editing?'建立对照分支':editing?'保存新版本':'保存方案','primary')+(editing&&!branch?btn('branchPlan','另建分支'):'')+'</div>');
 $('planName').value=(record.name||plan.sides.map(s=>N[s.nation].name).join(' vs '))+(branch?' · 对照':'');
 $('planTag').value=record.tag||'';$('planNote').value=record.note||'';
 const save=safe(async fork=>{
  const name=$('planName').value.trim(),note=$('planNote').value.trim(),tag=$('planTag').value.trim();
  if(!name)return $('planName').focus();
  const check=checkpoint(),button=$('commitPlan');
  button.disabled=true;if($('branchPlan'))$('branchPlan').disabled=true;
  const {ref}=await api('save',{plan,name,note,tag,ref:record.ref,fork});
  check();
  if(!$('popup').open||button!==$('commitPlan'))return;
  closePop();record={ref,name,note,tag,fingerprint:JSON.stringify(plan)};
  baseline=positions(plan);draw();notify('已保存 '+name+' · v'+ref.version);
 });
 on('commitPlan',()=>save(branch&&editing));
 if(editing&&!branch)on('branchPlan',()=>save(true));
}
on('save',()=>saveDialog());
function comparePanel(left,right,label){
 const diffs=compareDrafts(left,right);
 const value=x=>esc(x===undefined?'—':JSON.stringify(x));
 modal('比较方案','<p>'+esc(label)+' 与当前方案 · '+diffs.length+' 项不同</p><p class="sub">sides.0 为进攻方，sides.1 为防守方。指挥官和小队按名册顺序比较，序号从 0 开始。</p>'+
  (diffs.length?'<table class="compare"><thead><tr><th>字段</th><th>选定版本</th><th>当前</th></tr></thead><tbody>'+
   diffs.slice(0,300).map(([k,a,b])=>'<tr><td>'+esc(k)+'</td><td>'+value(a)+'</td><td>'+value(b)+'</td></tr>').join('')+'</tbody></table>'+
   (diffs.length>300?'<p>仅显示前 300 项。</p>':''):''));
}
on('library',safe(async()=>{
 const check=checkpoint();
 const {plans,warnings}=await api('plans');check();
 modal('自建战场方案库','<p class="warn notes">'+esc(notes(warnings))+'</p>'+(plans.length?'<p class="sub">载入将替换双方，撤销可返回原稿。旧版本建议另建分支。</p>'+
  plans.map((p,k)=>'<fieldset><legend>'+esc(p.name)+' · '+esc(p.tag||'')+'</legend><p class="notes">'+esc(p.note||'')+'</p>'+
   (p.parent?'<p class="sub">分支来源 '+esc(plans.find(v=>v.id===p.parent.id)?.name||p.parent.id)+' · v'+esc(p.parent.version)+'</p>':'')+
   '<div class="row"><label>版本 <input type="number" id="pickVersion'+k+'" min="1" max="'+p.version+'" value="'+p.version+'"></label>'+
   btn('load'+k,'载入')+btn('diff'+k,'对比')+'</div></fieldset>').join(''):'还没有本地方案。请先点击「保存版本」。'));
 plans.forEach((p,k)=>{
  function choose(compare){return safe(async()=>{
   const check=checkpoint(),input=$('pickVersion'+k),version=readNum(input,p.version,1);
   const {plan:t,ref,note,tag,name}=await api('load',{id:p.id,version});
   const {draft,warnings}=await validated(t,check);
   if(!$('popup').open||input!==$('pickVersion'+k)||readNum(input,p.version,1)!==version)return;
   if(compare)return comparePanel(draft,plan,name+' v'+ref.version);
   closePop();change(()=>resetDraft(draft,{ref,name,note,tag}));
   notify(notes(warnings));
  })}
  on('load'+k,choose(false));on('diff'+k,choose(true));
 });
}));
function communityWarnings(t){
 const warnings=[];
 if(t.pd||t.dominion||t.fort||t.independent||Object.values(t.conditions||{}).some(x=>x))warnings.push('战场条件');
 if(t.mods?.length||t.terrain==='sea')warnings.push('额外模组或水域');
 if(t.sides.some(s=>s.blesses?.length||s.pretenderPaths||s.divine!=null))warnings.push('神术和祝福');
 if(t.sides.some(s=>unitsOf(s).some(o=>o.id>=5000||o.pos.some(x=>Math.abs(x)>12)||o.conservative||
   [1,7].includes(o.target)||o.script?.some(x=>x===65532||x===65534||x>0&&x<16384&&!S[x]))))warnings.push('单位编号、站位、命令或节约宝石设置');
 return warnings;
}
on('export',()=>{
 const warnings=communityWarnings(plan);
 modal('导出可编辑方案','<p>完整方案包含当前的两军与战场设置。要保留已生成的随机道系，请先在战报中固定。</p>'+
   btn('exportFull','完整方案 · Dom6Tester-scenario-2','primary')+
   '<p>D6Arena1 兼容基础配置。'+(warnings.length?'旧编辑器可能忽略或无法载入'+warnings.join('、')+'。':'')+'</p>'+
   btn('exportLegacy','社区格式 · D6Arena1'));
 on('exportFull',()=>{closePop();downloadJson({format:'Dom6Tester-scenario-2',plan},'Dom6Tester')});
 on('exportLegacy',()=>{closePop();downloadJson(plan,'D6Arena1')});
});
on('armyExport',safe(async()=>{
 const check=checkpoint(),side=a;
 const response=await api('army',{plan,side});check();
 downloadJson(response,'Dom6Tester-army-'+('AB'[side]));
 notify('导出单方模板。道系、组织结构及装备请在接收端复核。'+notes(response.warnings));
}));
on('import',()=>$('file').click());
$('file').onchange=safe(async e=>{
 const f=e.target.files[0];if(!f)return;
 e.target.value='';
 const check=checkpoint(),target=a;
 if(f.size>8_000_000)throw Error('方案文件过大');
 const data=JSON.parse(await f.text());check();
 const army=data?.format==='Dom6Tester-custom-1',report=data?.format==='D6ArenaReport1';
 const value=army?await api('import-army',{plan,side:target,groups:data.groups}):data;
 const t=army||report||data?.format==='Dom6Tester-scenario-2'?value.plan:data;
 const original=t?.sides?.every?.(s=>Array.isArray(s?.leaders))?legacyNote(t):'';
 const {draft,warnings}=await validated(t,check);
 const apply=next=>{
  applyCheck();closePop();
  if(army)change(()=>{plan=next;a=target;i=tab=0;j=-1;group.clear()});
  else change(()=>resetDraft(next));
  notify(['已载入 '+f.name,original,notes(warnings),army?notes(value.warnings):''].filter(Boolean).join('\n'));
 };
 let fixed,msg='';
 if(report){
  try{
   const legacy=t.sides.every(s=>s.leaders.every(c=>!c.key))&&data.roster?.every(c=>!c.key);
   fixed=fixedPaths(draft,data.roster,{legacy});
   msg=legacy?'旧报告按原名册标记和兵种核对。':'报告可按指挥官编号固定已生成道系。';
  }catch(err){msg=err.message}
 }
 modal('确认导入','<p>'+esc(f.name)+'</p><p>'+(army?'替换 '+('AB'[target])+' 方的自建军。':'将替换双方与战场设置。')+' 可撤销。</p>'+
   '<p class="sub">'+esc(msg)+'</p><div class="row">'+btn('importOriginal',report?'载入原方案 (保留重新抽取)':'确认载入','primary')+
   (fixed?btn('importFixed','载入并固定报告道系'):'')+'</div>');
 const applyCheck=checkpoint();
 on('importOriginal',safe(()=>apply(draft)));
 if(fixed)on('importFixed',safe(()=>apply(fixed)));
});

function renderResults(result,request,v,catalog,ref){
 const rows=result.rows||[],total=rows.length,jobId=result.directory;
 const leaderNames=Object.fromEntries(catalog.units.map(u=>[u[0],u[1]]));
 const itemNames=Object.fromEntries(catalog.items);
 const matchup=request.sides.map((s,b)=>{
  const nation=catalog.nations.find(n=>n.id===s.nation);
  return request.independent===['player','enemy'][b]?'独立军':eraName[nation.era]+' '+nation.name;
 }).join(' 对 ');
 const fraction=n=>rows.filter(r=>r.winner===n).length;
 const avg=k=>total&&rows.every(r=>Number.isFinite(r.losses?.[k]))?(rows.reduce((s,r)=>s+r.losses[k],0)/total).toFixed(2):'—';
 const warnings=lines=>(lines||[]).map(w=>'<p class="warn">'+esc(w)+'</p>').join('');
 const rolls=rows.flatMap((r,i)=>r.roster?.length?[{label:'第 '+(i+1)+' 场',list:r.roster}]:[]);
 if(!rolls.length&&result.roster?.length)rolls.push({label:'本批',list:result.roster});
 const variable=request.sides.some(s=>s.leaders.some(c=>c.paths===null));
 const output=$('results');
 output.innerHTML='<p class="sub">'+esc(matchup)+' · '+esc(jobId)+(ref?' · 方案 v'+esc(ref.version):'')+'</p>'+
  '<h2>已核实 '+total+' 场</h2><div class="stats"><span>A 胜 '+fraction(0)+'</span><span>B 胜 '+fraction(1)+
  '</span><span>其他 '+(total-fraction(0)-fraction(1))+'</span><span>场均减员 A '+avg(0)+' / B '+avg(1)+'</span></div>'+
  '<p class="sub">'+(request.pathsMode==='trial'?'每场单独准备自然道系。':'本批共用一组道系。')+
  '战果对应点击试战时的配置。修改后可比较差异，固定道系不会固定战斗种子。</p>'+
  warnings(result.warnings)+'<div class="row">'+btn('showReports','在主界面查看战报')+btn('report','导出战报与方案')+
  btn('compareRun','对比当前草稿')+btn('variant','建立对照实验')+'</div>'+
  (rolls.length?'<div class="row"><select id="roll" aria-label="选择已生成道系">'+options(rolls.map((p,k)=>[k,p.label]),0)+'</select>'+
    btn('freeze','固定本批道系')+'<span class="sub" id="rollReason"></span></div><details><summary>准备后的道系、装备和布阵</summary><div id="loadouts"></div></details>':'')+
  rows.map((r,n)=>'<details '+(n?'':'open')+'><summary>第 '+(n+1)+' 场 · '+
   (r.winner===0||r.winner===1?'AB'[r.winner]+' 胜':'其他')+' · 减员 '+esc(r.losses?.join(' / ')||'—')+' · 种子 '+esc(r.seed)+'</summary>'+
   '<p>战报人数 A / B　'+esc(r.totals?.join(' / ')||'—')+'</p>'+warnings(r.warnings)+
   ((r.casts||[]).map(([who,ar])=>'<p><b>'+esc(who)+'</b>　'+esc(ar.join(' → '))+'</p>').join('')||'<p>无可核实的施法记录</p>')+'</details>').join('');
 let fixed;
 function selectRoll(){
  const roster=rolls[+$('roll').value].list;
  $('loadouts').innerHTML=roster.map(c=>'<p>'+esc(c.tag+'　'+(leaderNames[c.id]||'#'+c.id)+'　'+pathText(c.paths)+'　'+
   (c.items||[]).map(id=>itemNames[id]||'#'+id).join(' / ')+
   (c.layout?'　('+c.layout.x+', '+c.layout.y+')':'')+
   (c.squads||[]).map(s=>'　队'+(s.slot+1)+' '+(s.stance===4?'护卫':label(forms,s.formation))+' ('+s.x+', '+s.y+')').join(''))+'</p>').join('');
  fixed=null;
  try{fixed=fixedPaths(request,roster);$('rollReason').textContent=variable?'':'全部道系已指定。'}
  catch(error){$('rollReason').textContent=error.message}
  $('freeze').disabled=!fixed||!variable||v!==version;
  $('variant').disabled=v!==version||variable&&!fixed;
 }
 function applyRoll(){
  if(!fixed||v!==version)return;
  change(()=>{
   const byKey=new Map(fixed.sides.flatMap(s=>s.leaders).map(c=>[c.key,c.paths]));
   for(const c of plan.sides.flatMap(s=>s.leaders))c.paths=copy(byKey.get(c.key));
   plan.pathsMode='batch';
  });
  notify('已固定选定道系。可修改阵型或对手后再比较。');
 }
 $('variant').disabled=v!==version||variable&&!rolls.length;
 if(rolls.length){
  $('roll').onchange=selectRoll;selectRoll();on('freeze',applyRoll);
 }
 on('variant',()=>{if(v!==version)return;if(variable)applyRoll();saveDialog(true)});
 on('compareRun',()=>comparePanel(request,plan,'运行时方案'));
 on('showReports',()=>{
  const channel=new BroadcastChannel('dom6-'+location.pathname.split('/')[1]);
  channel.postMessage({type:'lab-reports',batch:jobId});channel.close();
  notify('已通知主界面。也可在「测试存档」查找 '+jobId);
 });
 on('report',()=>{
  const report={format:'D6ArenaReport1',engine:result.engine,engineHash:result.engineHash,plan:request,ref,rows,roster:result.roster,warnings:result.warnings,
                modHashes:result.modHashes,batch:jobId};
  if(rolls.length)report.roster=rolls[+$('roll').value].list;
  downloadJson(report,'Arena-report');
 });
 output.hidden=false;output.scrollIntoView({block:'nearest'});
}

function progress(text){
 $('progress').textContent=text;$('progress').hidden=!text;
}
on('stop',safe(async()=>{
 if(!batch)return;
 $('stop').disabled=true;
 try{await api('cancel',{batch});progress('正在停止，保留已核实的战果。')}
 catch(err){$('stop').disabled=false;throw err}
}));
async function job(op){
 if(busy)return;
 const v=version,count=readNum($('repeats'),500,1);$('repeats').value=count;
 const request=copy(plan),catalog=C,ref=fromSaved();
 busy=true;
 for(const k of ['mapZip','readyZip','run'])$(k).disabled=true;
 progress(op==='map'?'正在导出地图与方案…':op==='ready'?'正在生成已布阵存档…':'正在准备实验…');
 try{
  const res=await api(op,{plan:request,n:count,ref});
  if(op!=='run'){
   download(res,'Arena-'+op+'-'+Date.now()+'.zip');
   notify(op==='map'?'地图包已导出。地图独立开局不能恢复详细部署、脚本、宝石或科研。':'已打包本地准备局。请核对所需模组，勿用于联机。');
   return;
  }
  batch=res.batch;$('stop').disabled=false;$('stop').hidden=false;
  let transient=0;
  while(true){
   let status;
   try{status=await api('status',{batch});transient=0}
   catch(error){
    if(++transient>3)throw Error(error.message+'　请在「测试存档」查看已完成的战斗。');
    await new Promise(resolve=>setTimeout(resolve,1200));continue;
   }
   if(status.done){
    if(status.rows?.length)renderResults(status,request,v,catalog,ref);
    if(status.error)notify(status.error,'err');
    else if(!status.rows?.length)notify('没有可计分战斗。'+notes(status.warnings),'err');
    else notify('试战结束。'+(version!==v?'配置已修改，战报对应原请求。':'')+notes(status.warnings));
    return;
   }
   progress(status.progress||'等待引擎…');
   await new Promise(resolve=>setTimeout(resolve,800));
  }
 }catch(err){notify(err.message,'err')}
 finally{
  busy=false;batch='';progress('');$('stop').hidden=true;
  for(const k of ['mapZip','readyZip','run'])$(k).disabled=false;
 }
}
on('help',()=>modal('从空白方案到实战',
 '<h3>1　配置双方</h3><p>不需要现有回合。单时代用对应的 EA、MA 或 LA。全时代允许双方分别选年代和国家，启用 One Age 后按 MA 开局。切换国家保留兵种，请复核招募、装备和脚本。</p>'+
 '<h3>2　部署与命令</h3><p>圆形为将领，方形为小队。X 正方向始终朝向对手。拖动框选，Ctrl 或 Shift 增选，方向键移动整个选择。可选择同型、所部、全军并统一排布或调整命令。护卫跟随将领。用「移除」临时排除单位，「撤销」恢复。</p>'+
 '<h3>3　控制变量</h3><p>默认每批生成一组自然道系。在战报中固定实际道系后另存对照版本，修改一个条件，再比较战果。每场抽取模式下先选场次。「核对脚本」只作提示。</p>'+
 '<h3>4　保存和导出</h3><p>本地方案库可比较或派生版本。导入 JSON 可打开两军配置、报告或替换当前一方的自建军。独立地图无法恢复脚本、阵型、宝石或科研。请使用已布阵存档保留详细配置。</p>'+
 '<p class="sub">自建战场界面改编自社区 OneAge 版 Dom6Tester。</p>'));
const token=crypto.randomUUID();
function update(closed){
 fetch('tab',{method:'POST',headers:{'Content-Type':'application/json'},keepalive:true,body:JSON.stringify({token,closed})}).catch(()=>{});
}
window.addEventListener('pageshow',()=>update(false));window.addEventListener('pagehide',()=>update(true));
async function start(){
 useCatalog(await catalogFor([]));
 $('terrain').innerHTML=options(Object.entries(terrains),'plains');
 resetDraft(example('web'));i=1;
 $('repeats').value=C.trials||1;
 if(C.pathsMode==='trial')plan.pathsMode='trial';
 let message='';
 const previous=new URLSearchParams(location.search).get("batch");
 if(previous){
  const result=await api("history",{batch:previous});
  const {draft}=await validated(result.plan,checkpoint());
  resetDraft(draft,{ref:result.ref,name:result.name});
  useCatalog(await catalogFor(plan.mods));
  $('workspace').hidden=false;draw();
  if(result.rows.length)renderResults(result,copy(plan),version,C,result.ref);
  notify("已打开原试战方案。复用自然道系请先选择场次并固定。");
  return;
 }
 try{
  const cached=JSON.parse(sessionStorage.getItem(draftKey));
  if(cached){
   const {draft}=await validated(cached,checkpoint());resetDraft(draft);useCatalog(await catalogFor(plan.mods));
   message='已恢复此标签页的临时草稿，请保存版本以便下次使用。';
  }
 }catch(err){message='临时草稿无法恢复。'+err.message}
 $('workspace').hidden=false;draw();notify(message);
}
start().catch(e=>notify('无法打开自建战场　'+e.message,'err'));
}

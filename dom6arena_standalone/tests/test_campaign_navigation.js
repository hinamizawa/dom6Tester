"use strict";

const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const script=name=>fs.readFileSync(require.resolve("../dom6arena/desktop_web/"+name+".js"),"utf8");

function deferred() {
  const request={};
  request.promise=new Promise((resolve,reject)=>Object.assign(request,{resolve,reject}));
  return request;
}

function section(name,start,end) {
  const src=script(name), a=src.indexOf(start), b=src.indexOf(end,a+1);
  assert.ok(a>=0 && b>a,start);
  return src.slice(a,b);
}

function navigation() {
  const controls=new Map(), queue=[];
  function id(key) {
    if (!controls.has(key)) controls.set(key,{value:"",addEventListener(){},querySelectorAll(){return []},
      setCustomValidity(message){this.error=message;}, reportValidity(){}});
    return controls.get(key);
  }
  const src={id:"t",planes:[{first:1,last:2},{first:3,last:4}]};
  const frame={plane:null,planeLoad:0,info:src,province:null,pointer:{},view:{scale:1},
    canvas:id("canvas"),document:id("doc"),armies:{},id,on(){},showEmpty(){},refreshProvince(){},
    render(){},flagAnchors(){},Atlas:{prepare(){}},refreshLegend(){},paintPlane(){},fit(){},
    fetchPlane(){const request=deferred();queue.push(request);return request.promise;}};
  vm.runInNewContext(section("app","async function readPlane(","function rgb(")+script("map-tools"),frame);
  return {frame,queue,id};
}

const raster=()=>({first:3,anchors:[[12,13,["farm"]],[25,32,["sea"]]]});

test("out-of-order jumps on the same plane keep the latest destination",async()=>{
  const {frame,queue,id}=navigation();
  const earlier=frame.locateProvince(3),later=frame.locateProvince(4);
  queue[1].resolve(raster());
  await later;
  queue[0].resolve(raster());
  await earlier;
  assert.equal(frame.province,4);
  assert.equal(+id("province-id").value,4);
  assert.equal(frame.pointer,null);
});

test("an observer change suppresses obsolete map errors and direct plane changes clear stale validity",async()=>{
  const {frame,queue,id}=navigation();
  const old=frame.locateProvince(3);
  frame.info={...frame.info,id:"different"};
  id("province-id").setCustomValidity("stale");
  const next=frame.readPlane();
  queue[1].resolve(raster());
  await next;
  queue[0].reject(Error("obsolete map"));
  await old;
  assert.equal(frame.province,null);
  assert.equal(id("province-id").value,"");
  assert.equal(id("province-id").error,"");
});

test("an invalid jump or an archived preview does not change the map in use",async()=>{
  const {frame,queue,id}=navigation();
  frame.plane=raster();
  frame.province=4;
  await frame.locateProvince(999);
  assert.ok(id("province-id").error);
  const other=frame.locateProvince(3,{...frame.info,id:"archive"});
  queue[0].resolve(raster());
  assert.equal((await other).x,12);
  assert.equal(frame.province,4);
  assert.notEqual(frame.plane,await queue[0].promise);
});

test("a current map error still reaches the caller and the next search can recover",async()=>{
  const {frame,queue}=navigation();
  const failed=frame.locateProvince(3);
  queue[0].reject(Error("incomplete raster"));
  await assert.rejects(failed,/incomplete raster/);
  const retry=frame.locateProvince(4);
  queue[1].resolve(raster());
  await retry;
  assert.equal(frame.province,4);
});

test("closing a planner during roster verification does not replace its prior selection",async()=>{
  const pending=deferred();
  const source={id:"first",turn:5}, previous={kind:"scout",nation:0,province:6,units:[],excluded:[]};
  const candidate={kind:"scout",nation:0,province:6,formation:{}};
  const context={addingPick:false, selections:{enemy:[previous]}, turns:{enemy:source}, armies:{enemy:{pretender:{},nation:{value:"0"}}},
    api:()=>pending.promise,pickInfo:()=>source,Strategy:require("../dom6arena/desktop_web/strategy.js"),
    Workbench:{keepChanges(){return 0}},refreshPhase(){},
    refreshArmies(){},status(){}};
  vm.runInNewContext(section("app","async function addPick(","canvas.addEventListener("),context);
  let open=true;
  const apply=context.addPick("enemy",candidate,source,"before",()=>open);
  open=false;
  pending.resolve({units:[{uid:null,key:"f1"}],rosterHash:"hash"});
  await apply;
  assert.equal(context.selections.enemy[0],previous);
  assert.equal(context.addingPick,false);
});

test("closing archive transfer during inspection leaves the current timeline alone",async()=>{
  const pending=deferred(), main={id:"main",turn_hash:"one",signature:{campaign:"a"}};
  const context={turns:{player:main},viewing:{player:main},historyTurns:{player:[]},
    inspectHistory:()=>pending.promise,showSource(){},status(){},armies:{player:{label:"P"}}};
  vm.runInNewContext(section("app","async function appendHistory(",'on(id("linked"),'),context);
  let open=true;
  const transfer=context.appendHistory("player",[],()=>{},()=>open);
  open=false;
  pending.resolve([{...main,id:"added",turn_hash:"two"}]);
  await transfer;
  assert.equal(context.viewing.player,main);
  assert.equal(context.historyTurns.player.length,0);
});

test("a late national report cannot enter a newly selected campaign",async()=>{
  const pending=deferred();
  const source={turn:4,nation:5,signature:{campaign:"a"},research:{8:{source:"turn",sha256:"report"}}};
  const choice={kind:"battle",nation:8,province:6,copy:"attacker",seed:3};
  const context={turns:{player:source},historyTurns:{player:[]},keepIds:()=>"",api:()=>pending.promise};
  context.loadedTurns=()=>[context.turns.player,...context.historyTurns.player];
  vm.runInNewContext(section("workbench","function sameReport(","function keepChanges("),context);
  const load=context.preferred(source,choice,"player");
  context.turns.player={...source,signature:{campaign:"b"}};
  pending.resolve({...source,nation:8,turn_hash:"report",reports:{6:[choice]}});
  await load;
  assert.equal(context.historyTurns.player.length,0);
});

function roster(uid) {
  class Control extends EventTarget {
    value="";
    classList={toggle(){}};
    add(name){ this.dispatchEvent(new Event(name)); }
    append(){}
    focus(){}
    replaceChildren(){}
    setAttribute(){}
    showModal(){}
    close(){ this.add("close"); }
  }
  const nodes=new Map();
  function id(key) {
    if (!nodes.has(key)) nodes.set(key,new Control());
    return nodes.get(key);
  }
  const pick={kind:"scout",sourceId:"one",turn:3,excluded:["leader"],units:[
    {id:30,key:"leader",uid,name:"Iris",commander:"Iris"},
    {id:31,key:"troop",uid:uid==null?null:uid+1,name:"Guard",leader:"leader",squad:2}
  ]};
  const context={id,element:()=>new Control(),options(){},window:{},AbortController,Metrics:{star(){}},
    pickInfo:()=>({catalog:[]}),turns:{enemy:{id:"one"}},armies:{enemy:{pretender:{}}},refreshArmies(){},
    selections:{enemy:[pick]},Strategy:require("../dom6arena/desktop_web/strategy.js"),battleScript(){}};
  vm.runInNewContext(script("roster"),context);
  context.editRoster("enemy",pick);
  id("roster-role").value="loose";
  id("roster-role").add("change");
  return {pick,id};
}

for (const uid of [0,null]) test("loose troop filter follows a restored "+(uid===null?"synthetic":"recorded")+" commander",()=>{
  const {pick,id}=roster(uid);
  assert.match(id("roster-scope").textContent,/匹配 1 个单位/);
  id("roster-team-include").add("click");
  assert.match(id("roster-scope").textContent,/匹配 0 个单位/);
  assert.equal(id("roster-team-only").disabled,true);
  id("roster-cancel").add("click");
  assert.deepEqual(pick.excluded,["leader"]);
});

test("roster restore changes a draft before applying and respects local formation links",()=>{
  const {pick,id}=roster(null);
  id("roster-restore").add("click");
  assert.match(id("roster-scope").textContent,/匹配 0 个单位/);
  assert.deepEqual(pick.excluded,["leader"]);
  id("roster-apply").add("click");
  assert.equal(pick.excluded.length,0);
});

"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const Custom=require("../dom6arena/desktop_web/custom.js");
const {prepare}=require("../dom6arena/desktop_web/retest.js");
const {compareUnits}=require("../dom6arena/desktop_web/order-comparison.js");

test("portable templates preserve stable groups and fork a separate copy",()=>{
  const first={...Custom.fresh([],true),items:[1],prophet:true};
  const copy=Custom.fresh([first],true,first);
  assert.notEqual(first.id,copy.id);
  assert.equal(copy.prophet,false);
  copy.items[0]=10;
  assert.deepEqual(first.items,[1]);
  const groups=[first,copy];
  assert.deepEqual(Custom.template(JSON.parse(JSON.stringify({format:"Dom6Tester-custom-1",groups}))),groups);
  assert.throws(()=>Custom.template({format:"other",groups}));
  assert.throws(()=>Custom.template({format:"Dom6Tester-custom-1",groups:[null]}));
});

test("captains bind to a specific source identity, excluding filtered commanders",()=>{
  const pick={kind:"own",province:18,turn:12,excluded:["u7"],units:[
    {key:"u7",id:34,uid:7,commander:"A"},{key:"u8",id:44,uid:8,commander:"B"}]};
  const candidates=Custom.references([pick],()=>({turn_hash:"one"}));
  assert.equal(candidates.length,1);
  const {ref}=candidates[0];
  assert.equal(ref.uid,8);
  assert(Custom.sameRef({...ref},ref));
  assert(!Custom.sameRef({...ref,digest:"two"},ref));
});

test("a different chassis resets base paths and keeps the prophet's holy level",()=>{
  assert.deepEqual(Custom.prophetPaths([]),[0,0,0,0,0,0,0,0,0,3]);
  const base=[2,0,0,0,0,0,0,0,0,4];
  assert.deepEqual(Custom.prophetPaths(base),base);
  base[9]=1;
  assert.equal(Custom.prophetPaths(base)[9],3);
  assert.equal(base[9],1);
});

test("script details identify the custom editor as their source",()=>{
  const file=require.resolve("../dom6arena/desktop_web/equipment.js");
  const element=(tag,textContent)=>({tag,textContent,children:[],append(...nodes){this.children.push(...nodes);}});
  const render=require("node:vm").runInNewContext(require("node:fs").readFileSync(file,"utf8")+"\nbattleScript",{element});
  const details=render({source:"custom",slots:[{marker:65535}]},42);
  assert.match(details.children[0].textContent,/T42 自建军/);
});

test("filtered roster assigns each custom group to the first available compatible slot",()=>{
  const commanders=["a","b"].map(key=>({key,custom_group:1,commander:key}));
  const troops=[2,3,4,5,6,7].map(custom_group=>({custom_group,id:38}));
  const groups=troops.map(u=>({id:u.custom_group,leader:1,stance:u.custom_group===7?4:1}));
  const full=Custom.assignments(groups,[...commanders,...troops],[]);
  assert.deepEqual([...full.values()].map(c=>c.key),["a","a","a","a","b","a"]);
  assert.equal(full.get(7).slot,1);
  const filtered=Custom.assignments(groups,[commanders[1],...troops],[]);
  assert.equal(filtered.get(2).key,"b");
  assert.equal(filtered.has(6),false);
  const cut=Custom.assignments(groups,[commanders[1],...troops.slice(1)],[]);
  assert.equal(cut.get(6).slot,5);
});

test("separate custom groups keep separate quantity controls, including external links and loose troops",()=>{
  const ref={uid:12,type:34,digest:"primary"};
  const captains=[{ref,label:"Captain",free:[0,3]}];
  const groups=[{id:1,captain:ref},{id:2,captain:ref},{id:3,captain:ref,stance:4},{id:4}];
  const units=[1,2,3,4,4].map(custom_group=>({custom_group,id:38}));
  const links=Custom.assignments(groups,units,captains);
  assert.equal(links.get(1).label,"Captain");
  assert.equal(links.get(3).slot,1);
  assert.equal(links.size,2);
  assert.deepEqual(captains[0].free,[0,3]);
  const pick={kind:"custom"};
  const file=require.resolve("../dom6arena/desktop_web/roster.js");
  const rosterLines=require("node:vm").runInNewContext(require("node:fs").readFileSync(file,"utf8")+"\nrosterLines");
  const lines=rosterLines(units.map(unit=>({unit,group:{winner:pick}})),pick);
  assert.deepEqual(Array.from(lines,line=>line.length),[1,1,1,2]);
});

test("custom-only retest keeps templates and filters bound to their original archive",()=>{
  const group={id:900,type:34,count:2,commander:true,hero:1};
  const pick={kind:"custom",province:0,phase:"before",copy:"custom",file_index:0,nation:67,
    groups:[group],excluded:["c900.1"],rosterHash:"fingerprint"};
  const settings={player:{nation:67,picks:[pick]},enemy:{nation:0,picks:[{...pick,nation:0}]}};
  const {body}=prepare({settings,warnings:[],sources:[{id:"saved"},{id:"other"}],live:{id:"now",groups:[]}});
  assert.equal(body.request.retest_orders_hash,undefined);
  for(const side of ["player","enemy"]) {
    const restored=body.request[side].picks[0];
    assert.equal(restored.sourceId,"saved");
    assert.deepEqual(restored.groups,[group]);
    assert.deepEqual(restored.excluded,pick.excluded);
  }
});

test("compare one synthetic identity across templates, including assigned source commander",()=>{
  const units=[
    {kind:34,uid:12,source:1,commander:true,name:"Leader",squads:[{slot:2,count:1}]},
    {kind:22,uid:2**32+9000000,source:0,group:900,commander:false,name:"Rider",leader:12,slot:2,
      leader_source:1,barding:[485],inside:true}
  ];
  const before={sources:["old","commander"],player:{nation:67,units,estimates:[]}};
  const after=structuredClone(before);
  after.sources[0]="new";
  after.player.units[1].barding=[486];
  const result=compareUnits(before,after,"player");
  assert.equal(result.length,3);
  assert.equal(result.filter(x=>x.status==="changed").length,1);
  assert(result.find(x=>x.squad).fields.some(f=>f.label==="成员编号" && f.old===String(units[1].uid)));
});
